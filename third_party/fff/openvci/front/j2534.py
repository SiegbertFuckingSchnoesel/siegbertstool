"""J2534 wire server: presents the backend as an SAE J2534-1 pass-thru device.

Wire protocol: newline-delimited JSON over TCP (default port 55555). The
Windows DLL (see windows-j2534/) and any other client speak "ops" that map
1:1 onto the J2534-1 API:

    Open, Close, Connect, Disconnect, ReadMsgs, WriteMsgs,
    StartMsgFilter, StopMsgFilter, SetProgrammingVoltage, ReadVersion,
    GetLastError, Ioctl, StartPeriodicMsg, StopPeriodicMsg

Supported protocols: ISO15765 (11/29-bit), ISO11898 (raw CAN),
ISO9141/ISO14230 (K-Line). Everything else returns ERR_NOT_SUPPORTED.

Message JSON: {"id":<req id>, "op":"...", ...}
Response:     {"id":<req id>, "err":0, ...}
PASSTHRU_MSG: {"protocolId":5, "rxStatus":0, "txFlags":256,
               "timestamp":<µs>, "data":"<hex>", "dataSize":n}
"""

from __future__ import annotations

import json
import queue
import socket
import socketserver
import threading
import time
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from ..backend import DEFAULT_URL, VciError, open_transport
from ..backend.elm327 import (Elm327, P_CAN_11_500, P_CAN_29_500,
                               P_ISO9141, P_KWP_SLOW, P_KWP_FAST)
from ..util import h, hx, log, timestamp_ms
from .. import WORKER_NAME

if TYPE_CHECKING:
    from ..backend.elm327 import Elm327

# ----------------------------------------------------------------- constants

# protocol IDs (SAE J2534-1 / -2)
J1850VPW = 0x01
J1850PWM = 0x02
ISO9141 = 0x03
ISO14230 = 0x04
ISO15765 = 0x05
ISO11898 = 0x07  # J2534-2 raw CAN

# connect / tx flags
FLAG_CAN_29BIT_ID = 0x00000100
FLAG_CAN_ID_BOTH = 0x00000800
FLAG_ISO15765_ADDR_TYPE = 0x00000080
FLAG_ISO15765_FRAME_PAD = 0x00000200
FLAG_ISO9141_KWP_ONLY = 0x00000001

# filter types
PASS_FILTER = 0
BLOCK_FILTER = 1
FLOW_CONTROL_FILTER = 2

# ioctl IDs
IOCTL_GET_CONFIG = 0x01
IOCTL_SET_CONFIG = 0x02
IOCTL_READ_VBATT = 0x04
IOCTL_FIVE_BAUD_INIT = 0x05
IOCTL_FAST_INIT = 0x06
IOCTL_CLEAR_TX_BUFFER = 0x07
IOCTL_CLEAR_RX_BUFFER = 0x08
IOCTL_CLEAR_PERIODIC_MSGS = 0x09
IOCTL_CLEAR_MSG_FILTERS = 0x0A
IOCTL_CLEAR_FUNCT_MSG_LOOKUP_TABLE = 0x0B
IOCTL_DELETE_FROM_FUNCT_MSG_LOOKUP_TABLE = 0x0C
IOCTL_READ_PROG_VOLTAGE = 0x0E

# error codes (SAE J2534-1 §5)
ERR_SUCCESS = 0x00
ERR_NOT_SUPPORTED = 0x01
ERR_INVALID_CHANNEL_ID = 0x02
ERR_INVALID_PROTOCOL_ID = 0x03
ERR_NULL_PARAMETER = 0x04
ERR_INVALID_IOCTL_VALUE = 0x05
ERR_INVALID_FLAGS = 0x06
ERR_FAILED = 0x07
ERR_DEVICE_NOT_CONNECTED = 0x08
ERR_TIMEOUT = 0x09
ERR_INVALID_MSG = 0x0A
ERR_INVALID_TIME_INTERVAL = 0x0B
ERR_EXCEEDED_LIMIT = 0x0C
ERR_INVALID_MSG_ID = 0x0D
ERR_DEVICE_IN_USE = 0x0E
ERR_INVALID_IOCTL_ID = 0x0F
ERR_BUFFER_EMPTY = 0x10
ERR_BUFFER_FULL = 0x11
ERR_BUFFER_OVERFLOW = 0x12
ERR_PIN_INVALID = 0x13
ERR_CHANNEL_IN_USE = 0x14
ERR_MSG_PROTOCOL_ID = 0x15
ERR_INVALID_FILTER_ID = 0x16
ERR_NO_FLOW_CONTROL = 0x17
ERR_NOT_UNIQUE = 0x18
ERR_INVALID_BAUDRATE = 0x19
ERR_INVALID_DEVICE_ID = 0x1A

ERR_TEXT = {
    0x00: "STATUS_NOERROR", 0x01: "ERR_NOT_SUPPORTED",
    0x02: "ERR_INVALID_CHANNEL_ID", 0x03: "ERR_INVALID_PROTOCOL_ID",
    0x04: "ERR_NULL_PARAMETER", 0x05: "ERR_INVALID_IOCTL_VALUE",
    0x06: "ERR_INVALID_FLAGS", 0x07: "ERR_FAILED",
    0x08: "ERR_DEVICE_NOT_CONNECTED", 0x09: "ERR_TIMEOUT",
    0x0A: "ERR_INVALID_MSG", 0x0B: "ERR_INVALID_TIME_INTERVAL",
    0x0C: "ERR_EXCEEDED_LIMIT", 0x0D: "ERR_INVALID_MSG_ID",
    0x0E: "ERR_DEVICE_IN_USE", 0x0F: "ERR_INVALID_IOCTL_ID",
    0x10: "ERR_BUFFER_EMPTY", 0x11: "ERR_BUFFER_FULL",
    0x12: "ERR_BUFFER_OVERFLOW", 0x13: "ERR_PIN_INVALID",
    0x14: "ERR_CHANNEL_IN_USE", 0x15: "ERR_MSG_PROTOCOL_ID",
    0x16: "ERR_INVALID_FILTER_ID", 0x17: "ERR_NO_FLOW_CONTROL",
    0x18: "ERR_NOT_UNIQUE", 0x19: "ERR_INVALID_BAUDRATE",
    0x1A: "ERR_INVALID_DEVICE_ID",
}

DEFAULT_PORT = 55555


def _msg(can_id: int, payload: bytes, protocol_id: int, ext: bool,
         rx: bool = True) -> Dict[str, Any]:
    """Build a PASSTHRU_MSG-shaped dict (CAN family: 4-byte ID prefix)."""
    data = can_id.to_bytes(4, "big") + payload
    return {
        "protocolId": protocol_id,
        "rxStatus": (FLAG_CAN_29BIT_ID if ext else 0) | 0x00,
        "txFlags": FLAG_CAN_29BIT_ID if ext else 0,
        "timestamp": timestamp_ms(),
        "dataSize": len(data),
        "extraDataIndex": 0,
        "data": hx(data),
    }


class Channel:
    """One J2534 communications channel (PassThruConnect)."""

    def __init__(self, chan_id: int, protocol_id: int, flags: int,
                 baud: int) -> None:
        self.chan_id = chan_id
        self.protocol_id = protocol_id
        self.flags = flags
        self.baud = baud
        self.ext = bool(flags & (FLAG_CAN_29BIT_ID))
        self.rx_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self.filters: List[Dict[str, Any]] = []
        self.next_filter_id = 1
        #: FLOW_CONTROL filter rx->tx map: rx_id -> (tx_id, bs, stmin)
        self.flow_map: Dict[int, Tuple[int, int, int]] = {}
        self.kline_ready = False
        self.last_error = ""

    @property
    def is_can(self) -> bool:
        return self.protocol_id in (ISO15765, ISO11898)

    @property
    def is_kline(self) -> bool:
        return self.protocol_id in (ISO9141, ISO14230)

    def rx_pass_ids(self) -> List[int]:
        return [f["pattern_id"] for f in self.filters
                if f["type"] == FLOW_CONTROL_FILTER]


class J2534Server:
    """TCP server exporting the backend as a J2534 device."""

    def __init__(self, elm: Elm327, port: int = DEFAULT_PORT,
                 host: str = "127.0.0.1") -> None:
        self.elm = elm
        self.host, self.port = host, port
        self.device_id = 1
        self.channels: Dict[int, Channel] = {}
        self.next_channel_id = 1
        self.config: Dict[int, int] = {
            0x01: 500000,  # DATA_RATE
            0x02: 0,        # LOOPBACK off
            0x03: 1000,     # NODE_FLAGS
            0x04: 0,        # NODE_ADDRESS?
        }
        self.last_error = "Kein Fehler"
        self.lock = threading.RLock()
        self._t0 = time.monotonic()

    # ------------------------------------------------------------------ serve

    def serve_forever(self) -> None:
        srv = _ThreadingServer((self.host, self.port), _Handler)
        srv.server_ = self  # type: ignore[attr-defined]
        log.info("%s: J2534-Server auf tcp://%s:%d (Protokoll: JSON-Zeilen)",
                 WORKER_NAME, self.host, self.port)
        srv.serve_forever()

    def start_background(self) -> "_ThreadingServer":
        srv = _ThreadingServer((self.host, self.port), _Handler)
        srv.server_ = self  # type: ignore[attr-defined]
        self.port = srv.server_address[1]  # real port (0 = ephemeral)
        threading.Thread(target=srv.serve_forever, daemon=True,
                        name=f"{WORKER_NAME}-j2534").start()
        log.info("%s: J2534-Server auf tcp://%s:%d",
                 WORKER_NAME, self.host, self.port)
        return srv

    # ------------------------------------------------------------------ ops

    def handle(self, req: Dict[str, Any]) -> Dict[str, Any]:
        op = req.get("op")
        rid = req.get("id", 0)
        try:
            handler = getattr(self, "op_" + str(op).lower(), None)
            if handler is None:
                return {"id": rid, "err": ERR_NOT_SUPPORTED}
            return handler(req)
        except Exception as e:  # pragma: no cover
            log.exception("J2534-Fehler")
            self.last_error = f"openvci interner Fehler: {e}"
            return {"id": rid, "err": ERR_FAILED, "lastError": self.last_error}

    def _err(self, rid: int, code: int, why: str = "") -> Dict[str, Any]:
        if why:
            self.last_error = why
            log.debug("J2534 %s (0x%02X) %s", ERR_TEXT.get(code, code), code, why)
        return {"id": rid, "err": code, "lastError": self.last_error}

    # -- device ----------------------------------------------------------

    def op_open(self, req: dict) -> dict:
        with self.lock:
            self.device_id += 1
            return {"id": req.get("id"), "err": ERR_SUCCESS,
                    "deviceId": 1, "deviceName": WORKER_NAME}

    def op_close(self, req: dict) -> dict:
        return {"id": req.get("id"), "err": ERR_SUCCESS}

    def op_readversion(self, req: dict) -> dict:
        return {"id": req.get("id"), "err": ERR_SUCCESS,
                "firmware": self.elm.version or "ELM327 v1.5",
                "firmwareSupplier": WORKER_NAME,
                "dllVersion": "0.1.0",
                "apiVersion": "04.04"}

    def op_getlasterror(self, req: dict) -> dict:
        return {"id": req.get("id"), "err": ERR_SUCCESS,
                "description": self.last_error}

    def op_setprogrammingvoltage(self, req: dict) -> dict:
        return self._err(req.get("id"), ERR_NOT_SUPPORTED,
                         "Programmierspannung vom ELM327 nicht unterstützbar")

    # -- channels ---------------------------------------------------------

    def op_connect(self, req: dict) -> dict:
        rid = req.get("id")
        proto = int(req.get("protocolId", 0))
        flags = int(req.get("flags", 0))
        baud = int(req.get("baud", 0))
        with self.lock:
            if proto not in (ISO15765, ISO11898, ISO9141, ISO14230):
                return self._err(rid, ERR_INVALID_PROTOCOL_ID)
            if flags & ~(FLAG_CAN_29BIT_ID | FLAG_CAN_ID_BOTH |
                         FLAG_ISO15765_ADDR_TYPE | FLAG_ISO15765_FRAME_PAD |
                         FLAG_ISO9141_KWP_ONLY):
                return self._err(rid, ERR_INVALID_FLAGS)
            chan = Channel(self.next_channel_id, proto, flags, baud)
            self.next_channel_id += 1
            self.channels[chan.chan_id] = chan
        try:
            if proto == ISO15765 or proto == ISO11898:
                ext = bool(flags & FLAG_CAN_29BIT_ID)
                if baud not in (0, 125000, 250000, 500000):
                    return self._err(rid, ERR_INVALID_BAUDRATE)
                self.elm.set_can(P_CAN_29_500 if ext else P_CAN_11_500)
            elif proto in (ISO9141, ISO14230):
                self.elm.cmd("ATSP" + ("4" if proto == ISO14230 else "3"))
        except VciError as e:
            return self._err(rid, ERR_FAILED, str(e))
        log.info("J2534 Connect: Kanal %d, Protokoll 0x%X, Flags 0x%X, %d baud",
                 chan.chan_id, proto, flags, baud or 500000)
        return {"id": rid, "err": ERR_SUCCESS, "channelId": chan.chan_id}

    def _channel(self, rid: int, req: dict) -> Optional[Channel]:
        cid = int(req.get("channelId", -1))
        chan = self.channels.get(cid)
        if chan is None:
            self._err(rid, ERR_INVALID_CHANNEL_ID, f"Kanal {cid} unbekannt")
        return chan

    def op_disconnect(self, req: dict) -> dict:
        rid = req.get("id")
        chan = self._channel(rid, req)
        if chan is None:
            return {"id": rid, "err": ERR_INVALID_CHANNEL_ID}
        with self.lock:
            self.channels.pop(chan.chan_id, None)
        return {"id": rid, "err": ERR_SUCCESS}

    # -- filters ----------------------------------------------------------

    def op_startmsgfilter(self, req: dict) -> dict:
        rid = req.get("id")
        chan = self._channel(rid, req)
        if chan is None:
            return {"id": rid, "err": ERR_INVALID_CHANNEL_ID}
        ftype = int(req.get("filterType", -1))
        mask = req.get("maskMsg") or {}
        pattern = req.get("patternMsg") or {}
        flow = req.get("flowControlMsg") or {}
        if ftype not in (PASS_FILTER, BLOCK_FILTER, FLOW_CONTROL_FILTER):
            return self._err(rid, ERR_INVALID_FLAGS, f"Filtertyp {ftype}")

        def _can_id_of(msg: dict) -> Optional[int]:
            if not msg or not msg.get("data"):
                return None
            raw = bytes.fromhex(msg["data"])
            if len(raw) < 4:
                return None
            return int.from_bytes(raw[:4], "big")

        mask_id = _can_id_of(mask)
        pattern_id = _can_id_of(pattern)
        flow_id = _can_id_of(flow)
        for f in chan.filters:
            if f.get("pattern_id") == pattern_id and f.get("type") == ftype:
                return self._err(rid, ERR_NOT_UNIQUE)

        flow_bs, flow_stmin = 0, 0
        if flow.get("data") and len(bytes.fromhex(flow["data"])) >= 7:
            fraw = bytes.fromhex(flow["data"])
            if fraw[4] >> 4 == 3:
                flow_bs, flow_stmin = fraw[5], fraw[6]

        filt = {"id": chan.next_filter_id, "type": ftype,
                "mask_id": mask_id, "pattern_id": pattern_id,
                "flow_id": flow_id, "bs": flow_bs, "stmin": flow_stmin}
        chan.next_filter_id += 1
        chan.filters.append(filt)

        if ftype == FLOW_CONTROL_FILTER and pattern_id and flow_id:
            chan.flow_map[pattern_id] = (flow_id, flow_bs, flow_stmin)
        if ftype == PASS_FILTER and pattern_id is not None and chan.is_can:
            try:
                self.elm.set_rx_filter(pattern_id, chan.ext)
            except VciError:
                pass
        log.debug("Filter %d (Typ %d) für Kanal %d: pattern=0x%X flow=0x%X",
                  filt["id"], ftype, chan.chan_id, pattern_id or -1, flow_id or -1)
        return {"id": rid, "err": ERR_SUCCESS, "filterId": filt["id"]}

    def op_stopmsgfilter(self, req: dict) -> dict:
        rid = req.get("id")
        chan = self._channel(rid, req)
        if chan is None:
            return {"id": rid, "err": ERR_INVALID_CHANNEL_ID}
        fid = int(req.get("filterId", -1))
        before = len(chan.filters)
        chan.filters = [f for f in chan.filters if f["id"] != fid]
        if len(chan.filters) == before:
            return self._err(rid, ERR_INVALID_FILTER_ID, f"Filter {fid}")
        if not any(f["type"] == PASS_FILTER for f in chan.filters) and chan.is_can:
            try:
                self.elm.clear_rx_filter()
            except VciError:
                pass
        return {"id": rid, "err": ERR_SUCCESS}

    # -- io ---------------------------------------------------------------

    def op_writemsgs(self, req: dict) -> dict:
        rid = req.get("id")
        chan = self._channel(rid, req)
        if chan is None:
            return {"id": rid, "err": ERR_INVALID_CHANNEL_ID}
        msgs = req.get("msgs") or []
        if not msgs:
            return self._err(rid, ERR_NULL_PARAMETER, "msgs fehlen")
        num = 0
        for m in msgs:
            if not m.get("data"):
                continue
            data = bytes.fromhex(m["data"])
            if chan.is_can:
                if len(data) < 4:
                    return self._err(rid, ERR_INVALID_MSG, "Daten < 4 Bytes")
                can_id = int.from_bytes(data[:4], "big")
                payload = data[4:]
                self._can_write(chan, can_id, payload)
            elif chan.is_kline:
                self._kline_write(chan, data)
            num += 1
        return {"id": rid, "err": ERR_SUCCESS, "numMsgs": num}

    def _can_write(self, chan: Channel, can_id: int, payload: bytes) -> None:
        """Send one ISO-TP (or raw CAN) message; queue all responses."""
        from ..proto.obd2 import POSSIBLE_RX

        tx_id = can_id
        if chan.protocol_id == ISO11898:
            frames = self.elm.send_frame(tx_id, payload, ext=chan.ext)
            for cid, fdata in frames:
                if self._filter_allows(chan, cid):
                    chan.rx_queue.put(_msg(cid, fdata, chan.protocol_id,
                                           chan.ext))
            return
        # ISO15765: find rx candidates via flow filters
        rx_ids: List[int] = []
        for rx, (tx, _, _) in chan.flow_map.items():
            if tx == tx_id:
                rx_ids.append(rx)
        if not rx_ids:
            if tx_id == 0x7DF:  # functional OBD-II
                rx_ids = list(POSSIBLE_RX)
            elif chan.ext:
                rx_ids = [tx_id ^ (1 << 31) ^ (1 << 24) ^ 0x100]  # best effort
                rx_ids = [tx_id]  # extended: assume direct response id
            else:
                rx_ids = [tx_id + 8]
        try:
            responses = self.elm.request(tx_id, rx_ids, payload,
                                         timeout=2.5, ext=chan.ext,
                                         allow_multi=True)
        except VciError as e:
            log.debug("Kein CAN-Echo/-Antwort für 0x%X: %s", tx_id, e)
            return
        for rx, resp in responses.items():
            if self._filter_allows(chan, rx):
                chan.rx_queue.put(_msg(rx, resp, chan.protocol_id, chan.ext))

    def _filter_allows(self, chan: Channel, rx_id: int) -> bool:
        if not chan.filters:
            return True
        for f in chan.filters:
            if f["type"] == FLOW_CONTROL_FILTER and f["pattern_id"] == rx_id:
                return True
            if f["type"] == PASS_FILTER:
                if f["mask_id"] is None or f["pattern_id"] is None:
                    return True
                if (rx_id & f["mask_id"]) == (f["pattern_id"] & f["mask_id"]):
                    return True
            if f["type"] == BLOCK_FILTER:
                if (rx_id & (f["mask_id"] or 0)) == (f["pattern_id"] or -1 & (f["mask_id"] or 0)):
                    return False
        return not any(f["type"] == PASS_FILTER for f in chan.filters)

    def _kline_write(self, chan: Channel, data: bytes) -> None:
        from ..proto.kline import build
        if not chan.kline_ready:
            try:
                self.elm.kline_init(0x01, fast=(chan.protocol_id == ISO14230))
                chan.kline_ready = True
            except VciError as e:
                log.debug("K-Line nicht initialisiert: %s", e)
        # append checksum if missing (device normally adds CS itself)
        frame = build(0x10, 0xF1, data)
        resp = self.elm.kline_request(data)
        if resp:
            chan.rx_queue.put({
                "protocolId": chan.protocol_id, "rxStatus": 0, "txFlags": 0,
                "timestamp": timestamp_ms(), "dataSize": len(resp),
                "extraDataIndex": 0, "data": hx(resp)})

    def op_readmsgs(self, req: dict) -> dict:
        rid = req.get("id")
        chan = self._channel(rid, req)
        if chan is None:
            return {"id": rid, "err": ERR_INVALID_CHANNEL_ID}
        timeout_ms = int(req.get("timeoutMs", 1000))
        count = int(req.get("numMsgs", 64))
        msgs: List[Dict[str, Any]] = []
        if chan.rx_queue.qsize() > 0:
            while len(msgs) < count:
                try:
                    msgs.append(chan.rx_queue.get_nowait())
                except queue.Empty:
                    break
            return {"id": rid, "err": ERR_SUCCESS, "msgs": msgs}
        try:
            item = chan.rx_queue.get(timeout=timeout_ms / 1000.0)
        except queue.Empty:
            return {"id": rid, "err": ERR_BUFFER_EMPTY, "msgs": []}
        msgs.append(item)
        while len(msgs) < count:
            try:
                msgs.append(chan.rx_queue.get_nowait())
            except queue.Empty:
                break
        err = ERR_SUCCESS if len(msgs) >= count else ERR_TIMEOUT
        return {"id": rid, "err": err, "msgs": msgs}

    # -- ioctl ------------------------------------------------------------

    def op_ioctl(self, req: dict) -> dict:
        rid = req.get("id")
        ioctl = int(req.get("ioctlId", -1))
        inp = req.get("input") or {}
        if ioctl == IOCTL_READ_VBATT:
            try:
                v = float(self.elm.voltage().replace("V", "").replace(",", "."))
            except Exception:
                v = 0.0
            return {"id": rid, "err": ERR_SUCCESS, "voltage": v}
        if ioctl == IOCTL_GET_CONFIG:
            vals = {str(k): self.config.get(int(k), 0)
                    for k in (inp.get("configIds") or list(self.config))}
            return {"id": rid, "err": ERR_SUCCESS, "config": vals}
        if ioctl == IOCTL_SET_CONFIG:
            for k, v in (inp.get("config") or {}).items():
                try:
                    self.config[int(k)] = int(v)
                except (TypeError, ValueError):
                    pass
            return {"id": rid, "err": ERR_SUCCESS}
        if ioctl in (IOCTL_CLEAR_RX_BUFFER, IOCTL_CLEAR_TX_BUFFER,
                     IOCTL_CLEAR_PERIODIC_MSGS, IOCTL_CLEAR_MSG_FILTERS,
                     IOCTL_CLEAR_FUNCT_MSG_LOOKUP_TABLE,
                     IOCTL_DELETE_FROM_FUNCT_MSG_LOOKUP_TABLE):
            return {"id": rid, "err": ERR_SUCCESS}
        if ioctl == IOCTL_READ_PROG_VOLTAGE:
            return {"id": rid, "err": ERR_SUCCESS, "voltage": 0.0}
        if ioctl in (IOCTL_FIVE_BAUD_INIT, IOCTL_FAST_INIT):
            chan = self._channel(rid, req)
            if chan is None:
                return {"id": rid, "err": ERR_INVALID_CHANNEL_ID}
            addr = int(inp.get("targetAddress", 0x01))
            try:
                kb = self.elm.kline_init(addr, fast=(ioctl == IOCTL_FAST_INIT))
            except VciError as e:
                return self._err(rid, ERR_FAILED, str(e))
            if chan:
                chan.kline_ready = True
            return {"id": rid, "err": ERR_SUCCESS,
                    "keybytes": hx(kb)}
        return self._err(rid, ERR_INVALID_IOCTL_ID, f"ioctl 0x{ioctl:X}")

    # -- periodic ----------------------------------------------------------

    def op_startperiodicmsg(self, req: dict) -> dict:
        return self._err(req.get("id"), ERR_NOT_SUPPORTED,
                         "Periodische Nachrichten werden nicht unterstützt")

    op_stopperiodicmsg = op_startperiodicmsg


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        server: J2534Server = self.server.server_  # type: ignore[attr-defined]
        buf = b""
        try:
            while True:
                chunk = self.request.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    raw, buf = buf.split(b"\n", 1)
                    if not raw.strip():
                        continue
                    try:
                        req = json.loads(raw.decode("utf-8"))
                    except json.JSONDecodeError:
                        self.request.sendall(
                            b'{"err":4,"lastError":"ungueltiges JSON"}\n')
                        continue
                    resp = server.handle(req)
                    self.request.sendall(
                        (json.dumps(resp) + "\n").encode("utf-8"))
        except (ConnectionResetError, BrokenPipeError, OSError):
            pass


class _ThreadingServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


# ---------------------------------------------------------------------------
# thin demo client (used by tests and `openvci j2534-test`)
# ---------------------------------------------------------------------------


class J2534Client:
    def __init__(self, host: str = "127.0.0.1", port: int = DEFAULT_PORT
                 ) -> None:
        self.sock = socket.create_connection((host, port), timeout=8.0)
        self._id = 0
        self.last: Dict[str, Any] = {}

    def call(self, op: str, **kwargs) -> Dict[str, Any]:
        self._id += 1
        req = {"id": self._id, "op": op}
        req.update(kwargs)
        self.sock.sendall((json.dumps(req) + "\n").encode())
        buf = b""
        while b"\n" not in buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("J2534-Server hat geschlossen")
            buf += chunk
        resp = json.loads(buf.split(b"\n")[0])
        self.last = resp
        if resp.get("err") not in (ERR_SUCCESS, ERR_BUFFER_EMPTY, ERR_TIMEOUT):
            raise J2534Error(resp.get("err"), resp.get("lastError", ""))
        return resp

    def close(self) -> None:
        self.sock.close()


class J2534Error(Exception):
    def __init__(self, err: int, text: str) -> None:
        self.err = err
        super().__init__(f"J2534-Fehler 0x{err:02X} {ERR_TEXT.get(err)}: {text}")
