"""DoIP gateway (ISO 13400-2): presents the vehicle behind the ELM327 as a
DoIP diagnostic endpoint — handy for modern DoIP-based workflows and for
tools that expect an ISO 13400 node on the network.

* UDP 13400: vehicle identification / diagnostic power mode responses
* TCP 13400: routing activation, alive check, entity status,
  diagnostic messages (UDS over the ELM ISO-TP layer)
"""

from __future__ import annotations

import socket
import struct
import threading
import time
from typing import TYPE_CHECKING, List, Optional, Tuple

from ..backend.elm327 import Elm327, VciError
from ..diag.profiles import DEFAULT_DOIP_TARGET, DOIP_MAP
from ..util import h, log, timestamp_ms
from .. import WORKER_NAME

if TYPE_CHECKING:
    pass

DOIP_PORT = 13400
PROTO_VERSION = 0x02
PROTO_INV = 0xFD

# payload types (ISO 13400-2, Annex G)
VehIdReq, VehIdResp = 0x0001, 0x0002
RoutingActReq, RoutingActResp = 0x0005, 0x0006
AliveCheckReq, AliveCheckResp = 0x0007, 0x0008
DiagPowerModeReq, DiagPowerModeResp = 0x0403, 0x0404
EntityStatusReq, EntityStatusResp = 0x4001, 0x4002
DiagMessage = 0x8001
DiagPositiveAck = 0x8002
DiagNegativeAck = 0x8003
GenericNack = 0x0000

#: this gateway's own logical address (server side)
GW_LOGICAL_ADDR = 0x0E80


def _header(ptype: int, payload: bytes) -> bytes:
    """Build a DoIP PDU: version, inverse, payload type, length, payload."""
    return struct.pack(">BBHI", PROTO_VERSION, PROTO_INV, ptype,
                       len(payload)) + payload


class DoipGateway:
    """Bridges DoIP clients to the ELM327 CAN world."""

    def __init__(self, elm: Elm327, host: str = "0.0.0.0",
                 port: int = DOIP_PORT, vin: bytes = b"OPENVCI0000000000\0\0"
                 ) -> None:
        self.elm = elm
        self.host, self.port = host, port
        self.vin = vin[:17].ljust(17, b"\0")
        self.logical = GW_LOGICAL_ADDR
        self._clients: List[Tuple[socket.socket, Tuple[str, int]]] = []
        self._running = False
        self._threads: List[threading.Thread] = []
        self._sock_tcp: Optional[socket.socket] = None

    # ------------------------------------------------------------- mapping

    @staticmethod
    def can_pair_for(target_logical: int) -> Tuple[int, int]:
        for logical, tx, rx in DOIP_MAP:
            if logical == target_logical:
                return tx, rx
        return DEFAULT_DOIP_TARGET

    # ------------------------------------------------------------- lifecycle

    def start(self) -> None:
        self._running = True
        t_udp = threading.Thread(target=self._udp_loop, daemon=True,
                                name=f"{WORKER_NAME}-doip-udp")
        t_tcp = threading.Thread(target=self._tcp_loop, daemon=True,
                                 name=f"{WORKER_NAME}-doip-tcp")
        t_udp.start()
        t_tcp.start()
        self._threads = [t_udp, t_tcp]
        log.info("%s: DoIP-Gateway auf udp/tcp:%d (logische Adresse 0x%04X)",
                 WORKER_NAME, self.port, self.logical)

    def stop(self) -> None:
        self._running = False
        if self._sock_tcp:
            try:
                self._sock_tcp.close()
            except OSError:
                pass

    # ------------------------------------------------------------- UDP

    def _udp_loop(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((self.host, self.port))
        except OSError as e:
            log.error("DoIP UDP bind fehlgeschlagen: %s", e)
            return
        sock.settimeout(0.5)
        while self._running:
            try:
                data, addr = sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                resp = self._udp_dispatch(data)
            except Exception:
                log.exception("DoIP UDP")
                continue
            if resp:
                sock.sendto(resp, addr)

    def _udp_dispatch(self, data: bytes) -> Optional[bytes]:
        if len(data) < 8:
            return None
        ver, inv, ptype, length = struct.unpack(">BBHI", data[:8])
        if ver != PROTO_VERSION:
            return _header(GenericNack, bytes([0x00]))
        payload = data[8:8 + length]
        if ptype == VehIdReq:
            vin = self._current_vin() or self.vin
            body = struct.pack(">H", self.logical) + b"\x00" * 6 + b"\x00" * 6
            # VIN field length = 17
            body += vin.ljust(17, b"\0")[:17]
            return _header(VehIdResp, body)
        if ptype == DiagPowerModeReq:
            return _header(DiagPowerModeResp, bytes([0x01]))  # normal
        return None

    def _current_vin(self) -> Optional[bytes]:
        try:
            from ..proto.obd2 import read_vin
            vin = read_vin(self.elm)
            return vin.encode() if vin else None
        except Exception:
            return None

    # ------------------------------------------------------------- TCP

    def _tcp_loop(self) -> None:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind((self.host, self.port))
        except OSError as e:
            log.error("DoIP TCP bind fehlgeschlagen: %s", e)
            return
        srv.listen(4)
        srv.settimeout(0.5)
        self._sock_tcp = srv
        while self._running:
            try:
                conn, addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._tcp_client, args=(conn, addr),
                             daemon=True).start()

    def _tcp_client(self, conn: socket.socket,
                    addr: Tuple[str, int]) -> None:
        log.info("DoIP-Client %s:%d verbunden", addr[0], addr[1])
        try:
            while self._running:
                data = self._recv_exact(conn)
                if data is None:
                    break
                if len(data) < 8:
                    continue
                ver, inv, ptype, length = struct.unpack(">BBHI", data[:8])
                payload = data[8:]
                if inv != PROTO_INV:
                    conn.sendall(_header(GenericNack, bytes([0x02])))
                    continue
                resp = self._tcp_dispatch(conn, ptype, payload)
                if resp:
                    conn.sendall(resp)
        except (ConnectionResetError, BrokenPipeError, OSError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
            log.info("DoIP-Client %s:%d getrennt", addr[0], addr[1])

    @staticmethod
    def _recv_exact(conn: socket.socket) -> Optional[bytes]:
        """Read one DoIP PDU (header + length)."""
        buf = b""
        while len(buf) < 8:
            chunk = conn.recv(8 - len(buf))
            if not chunk:
                return None
            buf += chunk
        length = struct.unpack(">I", buf[4:8])[0]
        while len(buf) < 8 + length:
            chunk = conn.recv(8 + length - len(buf))
            if not chunk:
                return None
            buf += chunk
        return buf

    def _tcp_dispatch(self, conn: socket.socket, ptype: int,
                      payload: bytes) -> Optional[bytes]:
        if ptype == RoutingActReq:
            if len(payload) < 3:
                conn.sendall(_header(RoutingActResp,
                                     struct.pack(">HBB", self.logical, 0x00, 0x02)))
                return None
            source = struct.unpack(">H", payload[:2])[0]
            act_type = payload[2]
            body = struct.pack(">HBB", self.logical, act_type, 0x10)
            return _header(RoutingActResp, body)
        if ptype == AliveCheckReq:
            return _header(AliveCheckResp, b"")
        if ptype == EntityStatusReq:
            body = bytes([0x01, 0x01]) + struct.pack(">HH", 1, 4095)
            return _header(EntityStatusResp, body)
        if ptype == DiagMessage:
            return self._diag_message(conn, payload)
        return None

    def _diag_message(self, conn: socket.socket, payload: bytes
                      ) -> Optional[bytes]:
        if len(payload) < 6:
            conn.sendall(_header(DiagNegativeAck,
                                 struct.pack(">HI", self.logical, 0x03)))
            return None
        source, target = struct.unpack(">HH", payload[:4])
        uds_req = payload[4:]
        tx, rx = self.can_pair_for(target)
        log.debug("DoIP 0x%04X -> 0x%04X: CAN 0x%X/0x%X  UDS %s",
                  source, target, tx, rx, h(uds_req))
        try:
            responses = self.elm.request(tx, [rx], uds_req, timeout=3.0)
        except VciError as e:
            log.debug("DoIP: keine Antwort (%s)", e)
            conn.sendall(_header(DiagNegativeAck,
                                 struct.pack(">HI", self.logical, 0x10)))
            return None
        resp = responses.get(rx, b"")
        # positive ack for the request (DoIP convention)
        conn.sendall(_header(DiagPositiveAck,
                             struct.pack(">HI", source, 0x00)))
        return _header(DiagMessage,
                       struct.pack(">HH", self.logical, source) + resp)
