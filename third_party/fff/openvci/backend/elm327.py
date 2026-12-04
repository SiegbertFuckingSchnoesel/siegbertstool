"""ELM327 core driver.

Talks to any ELM327-compatible adapter (AUTOGEN WiFi, generic clones, OBDLink)
and provides:

* AT-command handling with echo suppression and prompt synchronisation
* raw CAN frames (headers on) for the manual ISO-TP engine
* automatic ISO-TP (ELM CAF1) for short requests, which covers ~95% of
  diagnostic traffic (RDBI, DTC read, sessions, tester present, ...)
* manual ISO-TP (CAF0/CFC0) for long requests / writes
* K-Line init helpers (ISO 9141-2, ISO 14230 slow/fast init)
* bus monitoring (ATMA)
"""

from __future__ import annotations

import threading
import time
from typing import Dict, List, Optional, Tuple

from ..util import h, hx, log, parse_hex
from . import DEFAULT_URL, TcpTransport, Transport, VciError, open_transport

# ELM protocol select values
P_AUTO = 0
P_J1850PWM = 1
P_J1850VPW = 2
P_ISO9141 = 3
P_KWP_SLOW = 4
P_KWP_FAST = 5
P_CAN_11_500 = 6
P_CAN_29_500 = 7
P_CAN_11_250 = 8
P_CAN_29_250 = 9

BUS_NAMES = {
    1: "SAE J1850 PWM (41.6 k)",
    2: "SAE J1850 VPW (10.4 k)",
    3: "ISO 9141-2 (K-Leitung)",
    4: "ISO 14230-4 KWP (Slow Init)",
    5: "ISO 14230-4 KWP (Fast Init)",
    6: "ISO 15765-4 CAN 11-bit 500 k",
    7: "ISO 15765-4 CAN 29-bit 500 k",
    8: "ISO 15765-4 CAN 11-bit 250 k",
    9: "ISO 15765-4 CAN 29-bit 250 k",
}

NO_DATA = "NO DATA"


class ElmTimeout(VciError):
    """No (complete) response arrived in time."""


class Elm327:
    """Synchronous, thread-safe ELM327 session (one adapter, one owner)."""

    def __init__(self, transport: Transport, verbose: bool = False) -> None:
        self.tr = transport
        self.verbose = verbose
        self.version = "?"
        self._caf_mode: Optional[int] = None  # 1 auto, 0 manual (tracked)
        #: Serialisiert alle mehrstufigen Operationen (ATSH+ATCRA+Senden),
        #: damit mehrere Nutzer (GUI-Poller, J2534, DoIP) sich nicht vermischen
        self.op_lock = threading.RLock()

    # ------------------------------------------------------------------ low

    def _write(self, text: str) -> None:
        if self.verbose:
            log.debug("TX %r", text)
        self.tr.write((text + "\r").encode("ascii"))

    def _read(self, timeout: float) -> str:
        raw = self.tr.read_until_prompt(timeout)
        if self.verbose and raw:
            log.debug("RX %r", raw)
        return raw

    @staticmethod
    def _clean(raw: str, cmd: str) -> str:
        """Strip prompt, echo and empty lines."""
        out = []
        cmd_u = cmd.strip().upper()
        for line in raw.replace(">", "").replace("\x00", "").split("\r"):
            line = line.strip()
            if not line:
                continue
            if line.upper().replace(" ", "") == cmd_u.replace(" ", ""):
                continue  # echo
            out.append(line)
        return "\r".join(out)

    def cmd(self, command: str, timeout: float = 1.2) -> str:
        """Send an AT command / hex string, return cleaned response text."""
        command = command.strip()
        self.tr.flush_input()
        self._write(command)
        raw = self._read(timeout)
        text = self._clean(raw, command)
        if "?" in text and not text.startswith(("ELM", "AT")):
            # ELM answers '?' for unsupported commands
            log.warning("Adapter versteht %r nicht: %r", command, text)
        return text

    # ------------------------------------------------------------------ init

    def initialize(self) -> str:
        """Reset and detect the adapter. Returns firmware version string."""
        text = self.cmd("ATZ", timeout=2.5)
        time.sleep(0.2)
        self.tr.flush_input()
        self.version = self.cmd("ATI", timeout=1.0) or text or "?"
        # deterministic base configuration
        self.cmd("ATE0")  # no echo
        self.cmd("ATL0")  # no linefeeds
        self.cmd("ATM0")  # no memory
        self.cmd("ATH1")  # show headers (we parse them)
        self.cmd("ATAT1")  # adaptive timing
        return self.version

    def voltage(self) -> str:
        return self.cmd("ATRV", timeout=1.0).strip()

    def set_timeout_ms(self, ms: int) -> None:
        """Set ELM receive timeout (ATST), 4 ms steps, max 1020 ms."""
        steps = max(1, min(255, round(ms / 4)))
        self.cmd(f"ATST{steps:02X}")

    # ------------------------------------------------------------------ CAN

    def set_can(self, proto: int = P_CAN_11_500, tx_id: Optional[int] = None,
                rx_filter: Optional[int] = None) -> None:
        """Configure a CAN protocol, optional transmit header and RX filter."""
        if proto not in (P_CAN_11_500, P_CAN_29_500, P_CAN_11_250, P_CAN_29_250):
            raise VciError(f"Protokoll {proto} wird nicht unterstützt")
        ext = proto in (P_CAN_29_500, P_CAN_29_250)
        self.cmd(f"ATSP{proto}")
        self._caf_mode = None
        if tx_id is not None:
            self.set_header(tx_id, ext)
        if rx_filter is not None:
            self.set_rx_filter(rx_filter, ext)
        else:
            self.clear_rx_filter()

    def set_header(self, tx_id: int, ext: bool = False) -> None:
        self.cmd(f"ATSH{tx_id:08X}" if ext else f"ATSH{tx_id:03X}")

    def set_rx_filter(self, rx_id: int, ext: bool = False) -> None:
        self.cmd(f"ATCRA{rx_id:08X}" if ext else f"ATCRA{rx_id:03X}")

    def clear_rx_filter(self) -> None:
        self.cmd("ATCRA")

    # ------------------------------------------------------------------ raw CAN

    def _ensure_caf(self, auto: bool) -> None:
        want = 1 if auto else 0
        if self._caf_mode != want:
            self.cmd(f"ATCAF{want}")
            self.cmd(f"ATCFC{want}")
            self._caf_mode = want

    @staticmethod
    def _split_can_line(line: str) -> Optional[Tuple[int, bytes]]:
        """'7E8 62 F1 90 ...' -> (0x7E8, b'\\x62\\xf1\\x90'); None if not a frame."""
        parts = line.upper().replace(":", " ").split()
        if not parts:
            return None
        first = parts[0]
        if not all(c in "0123456789ABCDEF" for c in first) or len(first) not in (3, 8):
            return None
        cid = int(first, 16)
        data = parse_hex(" ".join(parts[1:]))
        return cid, data

    def _raw_response_frames(self, timeout: float) -> List[Tuple[int, bytes]]:
        """Read until prompt; return parsed CAN frames (headers-on mode)."""
        raw = self._read(timeout)
        frames = []
        for line in raw.split("\r"):
            line = line.strip()
            if not line or NO_DATA in line or "SEARCHING" in line or "STOPPED" in line:
                continue
            if "UNABLE TO CONNECT" in line or "BUS ERROR" in line or "CAN ERROR" in line:
                raise VciError(line)
            if line.upper() in ("OK", "?"):
                continue
            fr = self._split_can_line(line)
            if fr:
                frames.append(fr)
        return frames

    def send_frame(self, can_id: int, data: bytes, timeout: float = 1.5,
                   ext: bool = False) -> List[Tuple[int, bytes]]:
        """Send ONE raw CAN frame (manual mode) and collect answer frames."""
        with self.op_lock:
            self._ensure_caf(False)
            line = f"{can_id:08X} {hx(data)}" if ext else f"{can_id:03X} {hx(data)}"
            self.tr.flush_input()
            self._write(line)
            return self._raw_response_frames(timeout)

    # ------------------------------------------------------------------ ISO-TP

    def request(self, tx_id: int, rx_ids: List[int], payload: bytes,
                timeout: float = 2.0, ext: bool = False,
                allow_multi: bool = True) -> Dict[int, bytes]:
        """Send an ISO-TP message to *tx_id*; return {rx_id: response}.

        Short payloads use the ELM's built-in ISO-TP handling (CAF1):
        multi-frame responses are reassembled by the chip automatically.
        Long payloads (> 7 bytes) fall back to manual ISO-TP (CAF0/CFC0)
        with full flow-control handling.
        """
        with self.op_lock:
            return self._request_impl(tx_id, rx_ids, payload, timeout, ext,
                                      allow_multi)

    def _request_impl(self, tx_id: int, rx_ids: List[int], payload: bytes,
                      timeout: float, ext: bool, allow_multi: bool
                      ) -> Dict[int, bytes]:
        if not isinstance(rx_ids, (list, tuple, set)):
            rx_ids = [rx_ids]
        rx_ids = list(dict.fromkeys(rx_ids))
        if len(rx_ids) == 1 and not allow_multi:
            self.set_rx_filter(rx_ids[0], ext)
        else:
            self.clear_rx_filter()
        try:
            if len(payload) <= 7 and len(rx_ids) == 1:
                return self._req_auto(tx_id, rx_ids[0], payload, timeout, ext)
            if len(payload) <= 7:
                return self._req_auto_multi(tx_id, rx_ids, payload, timeout, ext)
            return self._req_manual(tx_id, rx_ids, payload, timeout, ext)
        finally:
            pass

    # -- auto mode: ELM handles ISO-TP framing for us ----------------------

    def _req_auto(self, tx_id: int, rx_id: int, payload: bytes,
                  timeout: float, ext: bool) -> Dict[int, bytes]:
        self._ensure_caf(True)
        self.set_header(tx_id, ext)
        self.set_timeout_ms(int(max(300, min(1000, timeout * 1000))))
        self.tr.flush_input()
        self._write(hx(payload))
        raw = self._read(timeout + 0.6)
        return self._parse_auto_response(raw, rx_id)

    def _req_auto_multi(self, tx_id: int, rx_ids: List[int], payload: bytes,
                        timeout: float, ext: bool) -> Dict[int, bytes]:
        self._ensure_caf(True)
        self.set_header(tx_id, ext)
        self.set_timeout_ms(int(max(300, min(1000, timeout * 1000))))
        self.tr.flush_input()
        self._write(hx(payload))
        raw = self._read(timeout + 0.6)
        out: Dict[int, bytes] = {}
        for line in raw.replace(">", "").split("\r"):
            line = line.strip()
            if not line or any(k in line for k in
                                (NO_DATA, "SEARCHING", "STOPPED", "UNABLE", "OK", "?")):
                continue
            fr = self._split_can_line(line)
            if fr and fr[0] in rx_ids:
                out.setdefault(fr[0], b"")
                # CAF1: ELM reassembles multi-frame; a source may still
                # split over lines if it sent several messages
                out[fr[0]] += fr[1]
        return {k: v for k, v in out.items()}

    def _parse_auto_response(self, raw: str, rx_id: int) -> Dict[int, bytes]:
        out: Dict[int, bytes] = {}
        for line in raw.replace(">", "").split("\r"):
            line = line.strip()
            if not line or any(k in line for k in
                               (NO_DATA, "SEARCHING", "STOPPED", "UNABLE", "OK", "?")):
                continue
            fr = self._split_can_line(line)
            if fr and fr[0] == rx_id:
                out[fr[0]] = fr[1]
        if not out:
            raise ElmTimeout(
                f"Keine Antwort von 0x{rx_id:X} (Antwort: {raw.strip()[:60]!r})")
        return out

    # -- manual mode: we do ISO-TP framing ourselves ------------------------

    def _req_manual(self, tx_id: int, rx_ids: List[int], payload: bytes,
                    timeout: float, ext: bool) -> Dict[int, bytes]:
        from ..proto.isotp import (decode_fc, encode_cf, encode_ff, encode_fc,
                                   encode_sf, expected_cf_count, stmin_seconds)

        self._ensure_caf(False)
        self.set_timeout_ms(120)

        # --- send our request -------------------------------------------------
        if len(payload) <= 7:
            frames: List[bytes] = [encode_sf(payload)]
        else:
            frames = [encode_ff(payload)]
            self.tr.flush_input()
            self._write(f"{tx_id:08X} {hx(frames[0])}" if ext
                        else f"{tx_id:03X} {hx(frames[0])}")
            # wait for the ECU's flow control frame
            fc = self._wait_fc(rx_ids, timeout)
            if fc is None:
                raise ElmTimeout("Kein Flow-Control-Rahmen (FC) vom Steuergerät")
            bs, stmin = decode_fc(fc)
            block_left = bs or -1
            for part in encode_cf(payload, bs):
                if part == "WAIT_FC":  # new FC after block size reached
                    fc2 = self._wait_fc(rx_ids, timeout)
                    if fc2 is None:
                        break
                    bs, stmin = decode_fc(fc2)
                    block_left = bs or -1
                    continue
                time.sleep(stmin_seconds(stmin) or 0.004)
                self._write(f"{tx_id:08X} {hx(part)}" if ext
                            else f"{tx_id:03X} {hx(part)}")
                # kein flush_input hier: würde pro CF 50 ms blocken und
                # den Transfer ausbremsen; die Antwort darf außerdem erst
                # NACH dem letzten CF kommen und nicht versehentlich
                # weggespült werden.

        # --- receive response(s) ---------------------------------------------
        if len(payload) <= 7:
            self.tr.flush_input()
            self._write(f"{tx_id:08X} {hx(frames[0])}" if ext
                        else f"{tx_id:03X} {hx(frames[0])}")

        return self._collect_isotp(rx_ids, timeout, tx_id, ext)

    def _wait_fc(self, rx_ids: List[int], timeout: float) -> Optional[bytes]:
        """Wait for a flow-control frame from the ECU (manual mode)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for cid, data in self._raw_response_frames(0.5):
                if cid in rx_ids and len(data) and (data[0] >> 4) == 0x3:
                    if (data[0] & 0x0F) == 2:  # FC status: overflow/abort
                        raise VciError("ECU hat die Übertragung abgebrochen (FC=Wait/Abort)")
                    return data
        return None

    def _collect_isotp(self, rx_ids: List[int], timeout: float,
                       tx_id: int, ext: bool) -> Dict[int, bytes]:
        """Collect raw frames and reassemble ISO-TP messages per source.

        If the ECU starts a multi-frame (FF) message, we answer the flow
        control frame ourselves (ATCFC0 disables the ELM's auto-FC).
        """
        from ..proto.isotp import RxAssembler, encode_fc

        assemblies = {rid: RxAssembler(rid) for rid in rx_ids}
        done: Dict[int, bytes] = {}
        deadline = time.monotonic() + timeout
        any_rx = None
        while time.monotonic() < deadline and len(done) < len(rx_ids):
            frames = self._raw_response_frames(0.3)
            if not frames:
                continue
            for cid, data in frames:
                if cid not in assemblies or cid in done:
                    continue
                asm = assemblies[cid]
                try:
                    msg = asm.feed(data)
                except ValueError as e:
                    log.debug("ISOTP-Fehler 0x%X: %s", cid, e)
                    continue
                if msg is not None:
                    done[cid] = msg
                    continue
                if asm.needs_flow_control:
                    fc = encode_fc(bs=0, stmin=0)  # as fast as possible
                    self.tr.flush_input()
                    self._write(f"{tx_id:08X} {hx(fc)}" if ext
                                else f"{tx_id:03X} {hx(fc)}")
        if not done:
            raise ElmTimeout(f"Keine ISO-TP-Antwort von {[f'0x{r:X}' for r in rx_ids]}")
        return done

    # ------------------------------------------------------------------ K-Line

    def kline_init(self, module_addr: int = 0x01, fast: bool = False) -> bytes:
        """Initialise a K-Line ECU. Returns the keybytes (2 bytes)."""
        proto = P_KWP_FAST if fast else P_KWP_SLOW
        self.cmd("ATE0")
        self.cmd("ATL0")
        self.cmd("ATH1")
        self.cmd("ATSP" + ("5" if fast else "4"))
        self.cmd(f"ATIIA{module_addr:02X}")
        self.cmd("ATSW00")  # max wake-up interval
        self.cmd("ATSTFF")  # 1020 ms timeout
        self.cmd("ATAR")  # auto receive address allocation
        text = self.cmd("ATSI" if not fast else "ATFI", timeout=6.0)
        kb = parse_hex(text.replace("BUS INIT", ""))
        if len(kb) >= 2:
            return kb[:2]
        if "NO DATA" in text or "FB ERROR" in text or "?" in text:
            raise VciError(f"K-Line-Initialisierung fehlgeschlagen: {text!r}")
        return kb

    def kline_request(self, payload: bytes, timeout: float = 2.0) -> bytes:
        """Send a KWP/OBD request on an initialised K-Line (headers shown)."""
        self.set_timeout_ms(int(min(1000, timeout * 1000)))
        text = self.cmd(hx(payload), timeout=timeout)
        data = parse_hex(text)
        return data

    # ------------------------------------------------------------------ monitor

    def monitor(self, seconds: float = 3.0) -> List[Tuple[int, bytes]]:
        """Listen to all bus traffic (ATMA). Returns [(can_id, data), ...]."""
        with self.op_lock:
            self._ensure_caf(False)
            self.set_timeout_ms(200)
            self.tr.flush_input()
            self._write("ATMA")
            end = time.monotonic() + seconds
            raw = bytearray()
            while time.monotonic() < end:
                raw += self.tr.read_until_prompt(0.3).encode()
            self.tr.write(b"\x20")  # any byte aborts the monitor
            raw += self.tr.read_until_prompt(1.0).encode()
            frames = []
            for line in raw.decode("ascii", "replace").split("\r"):
                fr = self._split_can_line(line.strip())
                if fr:
                    frames.append(fr)
            return frames

    # ------------------------------------------------------------------ misc

    def describe(self) -> dict:
        try:
            v = self.voltage()
        except Exception:
            v = "?"
        return {
            "backend": "elm327",
            "firmware": self.version,
            "voltage": v,
        }


def connect(url: str = DEFAULT_URL, verbose: bool = False) -> Elm327:
    """Open a transport and return an initialised Elm327 session."""
    tr = open_transport(url)
    elm = Elm327(tr, verbose=verbose)
    elm.initialize()
    return elm
