"""ELM327 simulator: a TCP server that behaves like a WiFi ELM327 adapter
connected to a virtual (VAG-flavoured) vehicle.

Two purposes:

1. lets you test every openvci function on the couch, no car needed
2. regression test target (see tests/)

Launch with ``openvci simulate`` and connect with ``--backend sim://``.
"""

from __future__ import annotations

import socket
import socketserver
import threading
import time
from typing import List, Optional, Tuple

from ..proto.isotp import (RxAssembler, encode_cf, encode_fc, encode_ff,
                            encode_sf)
from ..util import h, hx, log

VIN = "WVWZZZ1KZAW567890"


def _resp_for(req_id: int) -> int:
    """Physical response address for a request address (OBD-II scheme)."""
    if req_id == 0x7DF:
        return 0x7E8
    if 0x7E0 <= req_id <= 0x7E7:
        return req_id + 8
    return req_id


class VirtualEcu:
    """One UDS-ish ECU on the virtual powertrain bus."""

    def __init__(self, phys_req: int, name: str, seed: bytes,
                 extras: Optional[dict] = None) -> None:
        self.phys_req = phys_req
        self.resp_id = _resp_for(phys_req)
        self.name = name
        self.seed = seed
        self.extras = extras or {}
        self.session = 0x01
        #: 3-byte UDS DTC + status byte (P0301, P0442)
        self.dtcs: List[Tuple[bytes, int]] = [
            (bytes([0x03, 0x01, 0x00]), 0x2F),
            (bytes([0x04, 0x42, 0x00]), 0x2D),
        ]
        # --- Kalibrierbereich (nur Motor-MSG 0x7E0) ----------------------
        self.security_unlocked = False
        self.pending_seed = b""
        self.cal: dict = {}   # did -> Kennfeld
        self._crc = 0
        if phys_req == 0x7E0:
            self._init_calibration()

    # ------------------------------------------------------------ calibration

    def _init_calibration(self) -> None:
        from ..kennfeld.manager import DID_CHECKSUM, DID_INDEX
        from ..kennfeld.maps import Kennfeld

        def mk(did, name, typ, unit, xl, xu, yl, yu, build_z):
            x = [int(xl + (xu - xl) * i / 11) for i in range(12)]
            y = ([int(yl + (yu - yl) * i / 7) for i in range(8)]
                 if yu is not None else [])
            ny = len(y) or 1
            z = build_z(x, y or [0])
            self.cal[did] = Kennfeld(name=name, did=did, type=typ, unit=unit,
                                     x_label="Drehzahl", x_unit="rpm",
                                     y_label="Last" if y else "", y_unit="%" if y else "",
                                     x_axis=x, y_axis=y, z=z)

        # Zündwinkel: früh im Teillast, spät bei hoher Last (kloppschonend)
        mk(0xF201, "Zündwinkel", "ignition_advance", "°KW", 800, 6400, 10, 100,
           lambda x, y: [[round(42 - 0.0026 * (rpm - 800) - 0.16 * lo)
                          for rpm in x] for lo in y])
        # Ladedruck-Soll: linear mit Last, Ende absinkend
        mk(0xF202, "Ladedruck-Soll", "boost_target", "mbar", 1000, 6000, 10, 100,
           lambda x, y: [[round(min(2400, 900 + 15 * lo + 0.18 * max(0, rpm - 1500)))
                          for rpm in x] for lo in y])
        # Einspritzmenge 1D
        mk(0xF203, "Einspritzmenge", "injection_quantity", "mm³", 800, 6000,
           None, None,
           lambda x, y: [[round(12 + 0.013 * max(0, rpm - 800) ** 0.9)
                          for rpm in x]])
        # Drehmomentbegrenzer
        mk(0xF204, "Drehmomentbegrenzer", "torque_limit", "Nm", 800, 6000,
           10, 100,
           lambda x, y: [[round(min(420, 150 + 2.6 * lo + 0.02 * (rpm - 800)))
                          for rpm in x] for lo in y])
        self._crc = self._calc_crc()

    def _cal_bytes(self) -> bytes:
        out = bytearray()
        for did in sorted(self.cal):
            out += self.cal[did].to_bytes()
        return bytes(out)

    def _calc_crc(self) -> int:
        data = self._cal_bytes()
        crc = 0xFFFF
        for b in data:
            crc ^= b << 8
            for _ in range(8):
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 \
                    else (crc << 1) & 0xFFFF
        return crc

    def handle_uds(self, payload: bytes) -> Optional[bytes]:
        if not payload:
            return None
        sid = payload[0]
        if sid == 0x10:  # diagnostic session control
            self.session = payload[1] if len(payload) > 1 else 1
            if self.session == 0x01:
                # UDS-konform: zurück in die Default Session => SecurityAccess
                # wird wieder verriegelt
                self.security_unlocked = False
            return bytes([0x50, self.session, 0x00, 0x32, 0x01, 0xF4])
        if sid == 0x3E:
            if len(payload) > 1 and payload[1] & 0x80:
                return None  # suppressPosRspMsgIndicationBit
            return bytes([0x7E, payload[1] if len(payload) > 1 else 0])
        if sid == 0x11:  # ECU reset
            self.session = 0x01
            self.security_unlocked = False
            return bytes([0x51, payload[1] if len(payload) > 1 else 1])
        if sid == 0x2E:  # WDBI (inkl. Kalibrierbereich mit Zugriffschutz)
            if len(payload) < 3:
                return bytes([0x7F, 0x2E, 0x13])
            did = int.from_bytes(payload[1:3], "big")
            if did in self.cal:
                if self.session < 0x03:
                    return bytes([0x7F, 0x2E, 0x7F])  # nur in Extended Session
                if not self.security_unlocked:
                    return bytes([0x7F, 0x2E, 0x33])  # SecurityAccess nötig
                from ..kennfeld.maps import Kennfeld
                try:
                    kf = Kennfeld.from_bytes(did, self.cal[did].name, payload[3:])
                except ValueError as e:
                    log.debug("Simulator 2E: %s", e)
                    return bytes([0x7F, 0x2E, 0x31])
                self.cal[did] = kf
                self._crc = self._calc_crc()
                log.info("Simulator: Kennfeld %s (0x%04X) neu programmiert",
                         kf.name, did)
                return bytes([0x6E]) + payload[1:3]
            return bytes([0x6E]) + payload[1:3]
        if sid == 0x27:  # security access (echte Key-Prüfung)
            level = payload[1] if len(payload) > 1 else 1
            if level % 2 == 1:  # Seed anfordern
                self.pending_seed = self.seed[:4] if self.seed else b"\x12\x34"
                self.security_unlocked = False
                return bytes([0x67, level]) + self.pending_seed
            # Schlüssel prüfen: key[i] = ((seed[i] ^ 0x5A) + 3) & 0xFF
            from ..kennfeld.manager import security_key
            expected = security_key(self.pending_seed)
            got = payload[2:] if len(payload) > 2 else b""
            if got == expected and self.pending_seed:
                self.security_unlocked = True
                self.pending_seed = b""
                return bytes([0x67, level])
            return bytes([0x7F, 0x27, 0x35])  # invalid key
        if sid == 0x22:  # RDBI
            if len(payload) < 3:
                return bytes([0x7F, 0x22, 0x13])
            did = int.from_bytes(payload[1:3], "big")
            if did == 0xF200 and self.cal:  # Kalibrier-Index
                out = bytearray([len(self.cal)])
                for cdid in sorted(self.cal):
                    out += cdid.to_bytes(2, "big")
                    nm = self.cal[cdid].name.encode()
                    out += bytes([len(nm)]) + nm
                return bytes([0x62, 0xF2, 0x00]) + bytes(out)
            if did == 0xF206 and self.cal:  # CRC-Prüfsumme
                return bytes([0x62]) + bytes([0xF2, 0x06]) \
                    + self._crc.to_bytes(2, "big")
            if did in self.cal:
                return bytes([0x62]) + did.to_bytes(2, "big") \
                    + self.cal[did].to_bytes()
            if did == 0xF190:
                return bytes([0x62, 0xF1, 0x90]) + VIN.encode()
            if did == 0xF187:
                return bytes([0x62, 0xF1, 0x87]) + b"VW\0\0\0\0\0"
            if did == 0xF191:
                return bytes([0x62, 0xF1, 0x91]) + b"20251103"
            if did in self.extras:
                return bytes([0x62]) + did.to_bytes(2, "big") + self.extras[did]
            return bytes([0x7F, 0x22, 0x31])
        if sid == 0x19:  # read DTC information
            sub = payload[1] if len(payload) > 1 else 0
            if sub == 0x02:  # reportDTCByStatusMask
                mask = payload[2] if len(payload) > 2 else 0xFF
                recs = bytearray([0xFF])  # status availability mask
                for dtc, status in self.dtcs:
                    if status & mask:
                        recs += dtc + bytes([status])
                return bytes([0x59, 0x02]) + bytes(recs)
            if sub == 0x01:  # reportNumberOfDTCByStatusMask
                return bytes([0x59, 0x01, 0xFF, len(self.dtcs), 0, 0, 0])
            return bytes([0x7F, 0x19, 0x12])
        if sid == 0x14:  # clearDiagnosticInformation
            self.dtcs.clear()
            return bytes([0x54])
        if sid == 0x31:  # routine control
            return bytes([0x71]) + payload[1:]
        if sid == 0x2F:  # input/output control
            return bytes([0x6F]) + payload[1:]
        if sid == 0x01:  # OBD-II mode 01
            return self._obd2(payload)
        return bytes([0x7F, sid, 0x11])

    def _obd2(self, payload: bytes) -> Optional[bytes]:
        if len(payload) < 2:
            return None
        mode, pid = payload[0], payload[1]
        if mode != 0x01:
            return None
        vals = {
            0x00: bytes([0xBE, 0x3E, 0xB8, 0x13]),
            0x05: bytes([88 + 40]),               # coolant 88 °C
            0x0C: bytes([(1500 * 4) >> 8, (1500 * 4) & 0xFF]),  # 1500 rpm
            0x0D: bytes([42]),                    # 42 km/h
            0x11: bytes([15 * 255 // 100]),       # 15 % throttle
        }
        if pid in vals:
            return bytes([0x41, pid]) + vals[pid]
        return None


class VirtualObdEcu(VirtualEcu):
    """Classic OBD-II responder (functional requests, modes 01/03/04/09)."""

    def __init__(self) -> None:
        super().__init__(0x7DF, "OBD-II", b"\x12\x34")

    def handle_uds(self, payload: bytes) -> Optional[bytes]:
        if not payload:
            return None
        mode = payload[0]
        if mode == 0x01:
            return self._obd2(payload)
        if mode == 0x03:  # two DTCs (P0301, P0442), one empty slot
            return bytes([0x43, 0x03, 0x01, 0x04, 0x42, 0x00, 0x00])
        if mode == 0x04:
            return bytes([0x44])
        if mode == 0x09 and len(payload) > 1 and payload[1] == 0x02:
            return bytes([0x49, 0x02, 0x01]) + VIN.encode()
        return None


class VirtualBus:
    """All virtual ECUs on one CAN bus (500 kbit/s, 11-bit)."""

    def __init__(self) -> None:
        self.ecus: List[VirtualEcu] = []
        self.add(VirtualEcu(0x7E0, "Motor MSG (Sim)", b"\xAA\xBB\xCC"))
        self.add(VirtualEcu(0x7E1, "Getriebe (Sim)", b"\x11\x22"))
        self.add(VirtualEcu(0x7E2, "Bremsen (Sim)", b"\x33\x44"))
        self.functional: List[VirtualEcu] = [VirtualObdEcu()]

    def add(self, ecu: VirtualEcu) -> None:
        self.ecus.append(ecu)

    def find(self, can_id: int) -> List[VirtualEcu]:
        if can_id == 0x7DF:
            return self.functional
        if 0x7E0 <= can_id <= 0x7E7:
            return [e for e in self.ecus if e.phys_req == can_id]
        return []

    def send(self, can_id: int, payload: bytes) -> List[Tuple[int, bytes]]:
        """Feed one assembled UDS/OBD request; return [(resp_id, payload)]."""
        out: List[Tuple[int, bytes]] = []
        for ecu in self.find(can_id):
            resp = ecu.handle_uds(payload)
            if resp is not None:
                out.append((ecu.resp_id, resp))
        return out


class ElmSimulatorHandler(socketserver.BaseRequestHandler):
    """Speaks the ELM327 AT command set over TCP like a WiFi adapter."""

    def setup(self) -> None:
        self.echo = True
        self.headers = False
        self.linefeeds = False
        self.spaces = True
        self.proto = 0
        self.caf = 1
        self.cfc = 1
        self.header_tx = 0x7DF
        self.cra: Optional[int] = None
        self._recv_buf = b""  # Zeilenreste über mehrere recv()-Aufrufe
        self.bus: VirtualBus = self.server.bus  # type: ignore[attr-defined]

    # ------------------------------------------------------------ output

    def _send(self, text: str) -> None:
        try:
            self.request.sendall(text.encode("ascii"))
        except OSError:
            pass

    def _prompt(self) -> None:
        self._send(">")

    def _frame_line(self, cid: int, data: bytes) -> str:
        return f"{cid:03X} {h(data)}" if self.headers else h(data)

    def _emit(self, frames: List[Tuple[int, bytes]]) -> None:
        """Send response frames to the client, honouring CAF mode.

        CAF1: one line per ECU, long payloads pre-assembled (like the ELM).
        CAF0: raw ISO-TP frames; multi-frame responses wait for the
        tester's flow-control frame.
        """
        for cid, payload in frames:
            if self.caf:
                self._send("\r" + self._frame_line(cid, payload))
                continue
            if len(payload) <= 7:
                self._send("\r" + self._frame_line(cid, encode_sf(payload)))
                continue
            ff = encode_ff(payload)
            self._send("\r" + self._frame_line(cid, ff))
            fc = self._read_fc()
            if fc is None:
                return
            bs, stmin = (fc[1], fc[2]) if len(fc) >= 3 else (0, 0)
            for part in encode_cf(payload, bs):
                if part == "WAIT_FC":  # type: ignore[comparison-overlap]
                    fc2 = self._read_fc()
                    if fc2 is None:
                        return
                    bs = fc2[1]
                    continue
                time.sleep(0.002)
                self._send("\r" + self._frame_line(cid, part))
        self._prompt()

    # ------------------------------------------------------------ input

    def _recv_line(self, timeout: float) -> Optional[str]:
        """Liest eine '\\r'-terminierte Zeile (best effort).

        Überstände aus vorherigen recv()-Aufrufen (mehrere Zeilen in einem
        TCP-Paket!) bleiben im Puffer und werden NICHT verworfen.
        """
        end = time.monotonic() + timeout
        while True:
            if b"\r" in self._recv_buf:
                line, self._recv_buf = self._recv_buf.split(b"\r", 1)
                text = line.decode("ascii", "replace").strip()
                return text or None
            remaining = end - time.monotonic()
            if remaining <= 0:
                return None
            try:
                self.request.settimeout(remaining)
                chunk = self.request.recv(4096)
            except (socket.timeout, OSError):
                return None
            if not chunk:
                return None
            self._recv_buf += chunk

    def _read_fc(self) -> Optional[bytes]:
        """Wait for the tester's flow-control frame (manual mode)."""
        line = self._recv_line(1.5)
        if not line:
            return None
        parts = line.split()
        try:
            data = bytes.fromhex("".join(parts[1:]) if len(parts) > 1 else parts[0])
        except ValueError:
            return None
        if data and (data[0] >> 4) == 3:
            return data
        return None

    # ------------------------------------------------------------ main loop

    def handle(self) -> None:
        self._send("\rELM327 v1.5 (openvci Simulator)")
        self._prompt()
        buf = b""
        try:
            while True:
                try:
                    chunk = self.request.recv(4096)
                except socket.timeout:
                    continue  # settimeout-Reste aus _recv_line: kein Grund zu beenden
                if not chunk:
                    break
                # Überstände aus _recv_line zuerst verarbeiten
                if self._recv_buf:
                    buf = self._recv_buf + buf
                    self._recv_buf = b""
                buf += chunk
                while b"\r" in buf:
                    raw_line, buf = buf.split(b"\r", 1)
                    line = raw_line.decode("ascii", "replace").strip()
                    if not line:
                        self._prompt()
                        continue
                    if self.echo:
                        self._send("\r" + line)
                    try:
                        self._dispatch(line)
                    except Exception as e:  # never kill the session
                        log.debug("Simulator: %s", e)
                        self._send("\r?")
                    self._prompt()
        except (ConnectionResetError, BrokenPipeError, OSError):
            pass

    def _dispatch(self, line: str) -> None:
        up = line.upper().replace(" ", "")
        if up.startswith("AT"):
            self._at_cmd(up[2:])
        else:
            self._data_line(line)

    # ------------------------------------------------------------ AT cmds

    def _at_cmd(self, cmd: str) -> None:
        if cmd == "Z":
            self._send("\rELM327 v1.5 (openvci Simulator)")
            self.echo = True
            self.headers = False
            self.caf = self.cfc = 1
        elif cmd in ("I", "I01", "I01A"):
            self._send("\rELM327 v1.5 (openvci Simulator)")
        elif cmd == "RV":
            self._send("\r13.8V")
        elif cmd.startswith("E"):
            self.echo = cmd[1:] != "0"
            self._send("\rOK")
        elif cmd.startswith("H"):
            self.headers = cmd[1:] != "0"
            self._send("\rOK")
        elif cmd.startswith("L"):
            self.linefeeds = cmd[1:] != "0"
            self._send("\rOK")
        elif cmd.startswith("M") or cmd.startswith("AT") or cmd == "WS":
            self._send("\rOK")
        elif cmd.startswith("SP"):
            try:
                self.proto = int(cmd[2:], 16) if cmd[2:] else 0
            except ValueError:
                self.proto = 6
            self._send("\rOK")
        elif cmd.startswith("SH"):
            if len(cmd) > 2:
                self.header_tx = int(cmd[2:], 16)
            self._send("\rOK")
        elif cmd.startswith("CRA"):
            self.cra = int(cmd[3:], 16) if len(cmd) > 3 else None
            self._send("\rOK")
        elif cmd.startswith("CAF"):
            self.caf = cmd[3:] != "0"
            self._send("\rOK")
        elif cmd.startswith("CFC"):
            self.cfc = cmd[3:] != "0"
            self._send("\rOK")
        elif cmd.startswith("ST"):
            self._send("\rOK")
        elif cmd in ("SI", "FI"):
            self._send("\rOK 08 08 EB")  # keybytes ISO 9141/KWP
        elif cmd.startswith("IIA") or cmd.startswith("SW") or cmd == "AR":
            self._send("\rOK")
        elif cmd.startswith("DP"):
            self._send("\rISO 15765-4 (CAN) 11 bit, 500 k")
        elif cmd == "MA":
            self._send("\rSTOPPED")
        else:
            self._send("\rOK")

    # ------------------------------------------------------------ data

    def _data_line(self, line: str) -> None:
        parts = line.split()
        hexish = "".join(parts).upper()
        if not hexish or not all(c in "0123456789ABCDEF" for c in hexish):
            self._send("\r?")
            return

        # manual mode: header included in the line
        if not self.caf and len(parts) >= 2 and len(parts[0]) in (3, 8):
            can_id = int(parts[0], 16)
            data = bytes.fromhex("".join(parts[1:]))
        else:
            can_id = self.header_tx
            data = bytes.fromhex(hexish)

        if not data:
            self._send("\rNO DATA")
            return

        payload: Optional[bytes] = data
        if not self.caf and (data[0] >> 4) in (1, 2):
            # tester performs manual ISO-TP: FF / CF handling on our side
            if (data[0] >> 4) == 2:
                self._send("\rNO DATA")  # stray consecutive frame
                return
            asm = RxAssembler(can_id)
            asm.feed(data)  # first frame
            fc_id = _resp_for(can_id)
            self._send("\r" + self._frame_line(fc_id, encode_fc(0, 0x14)))
            payload = self._collect_cfs(asm)
            if payload is None:
                self._send("\rNO DATA")
                return

        responses = self.bus.send(can_id, payload)
        if self.cra is not None:
            responses = [(cid, pl) for cid, pl in responses if cid == self.cra]
        if not responses:
            self._send("\rNO DATA")
            return
        self._emit(responses)

    def _collect_cfs(self, asm: RxAssembler) -> Optional[bytes]:
        """Collect consecutive frames of an incoming multi-frame request.

        Returns the assembled payload or None on timeout/garbage.
        """
        deadline = time.monotonic() + 5.0
        while asm.total and len(asm.buf) < asm.total:
            if time.monotonic() > deadline:
                return None
            had = len(asm.buf)
            line = self._recv_line(0.4)
            if not line:
                continue
            parts = line.split()
            try:
                data = bytes.fromhex("".join(parts[1:]) if len(parts) > 1 else parts[0])
            except ValueError:
                continue
            if data and (data[0] >> 4) == 2:
                try:
                    msg = asm.feed(data)
                except ValueError:
                    return None
                if msg is not None:
                    return msg
                deadline = max(deadline,
                                time.monotonic() + 2.0)  # Fortschritt verlängert
        if asm.total and len(asm.buf) >= asm.total:
            return bytes(asm.buf[:asm.total])
        return None


def start_simulator(host: str = "127.0.0.1", port: int = 35000):
    bus = VirtualBus()

    class Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = Srv((host, port), ElmSimulatorHandler)
    srv.bus = bus  # type: ignore[attr-defined]
    threading.Thread(target=srv.serve_forever, daemon=True, name="sim").start()
    log.info("Simulator lauscht auf tcp://%s:%d (ELM327 v1.5, %d ECUs)",
             host, port, len(bus.ecus))
    return srv
