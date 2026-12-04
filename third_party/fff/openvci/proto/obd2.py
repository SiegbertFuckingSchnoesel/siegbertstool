"""Classic OBD-II (SAE J1979): mode 01/03/04/09 over the functional ID 0x7DF."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from ..backend.elm327 import Elm327
from ..util import log, parse_hex

FUNCTIONAL_ID = 0x7DF
#: responses may come from any emissions ECU
POSSIBLE_RX = [0x7E8 + i for i in range(8)]


class ObdPid:
    def __init__(self, pid: int, name: str, unit: str,
                 formula, min_bytes: int) -> None:
        self.pid, self.name, self.unit = pid, name, unit
        self.formula = formula
        self.min_bytes = min_bytes

    def decode(self, data: bytes):
        try:
            return self.formula(data)
        except Exception:
            return None


def _temp(a):  # temperatures: A - 40 °C
    return a - 40


#: commonly used PIDs (subset, all with standard formulas)
PIDS = {
    0x04: ObdPid(0x04, "Motorlast (berechnet)", "%", lambda a: a[0] * 100 / 255, 1),
    0x05: ObdPid(0x05, "Kühlwassertemperatur", "°C", lambda a: _temp(a[0]), 1),
    0x06: ObdPid(0x06, "Kurzzeit-Kraftstofftrimm B1", "%",
                 lambda a: (a[0] - 128) * 100 / 128, 1),
    0x07: ObdPid(0x07, "Langzeit-Kraftstofftrimm B1", "%",
                 lambda a: (a[0] - 128) * 100 / 128, 1),
    0x0A: ObdPid(0x0A, "Kraftstoffdruck", "kPa", lambda a: a[0] * 3, 1),
    0x0B: ObdPid(0x0B, "SAUGROHRDRUCK", "kPa", lambda a: a[0], 1),
    0x0C: ObdPid(0x0C, "Drehzahl", "rpm", lambda a: (a[0] * 256 + a[1]) / 4, 2),
    0x0D: ObdPid(0x0D, "Geschwindigkeit", "km/h", lambda a: a[0], 1),
    0x0E: ObdPid(0x0E, "Zündwinkel", "°", lambda a: a[0] / 2 - 64, 1),
    0x0F: ObdPid(0x0F, "Ansauglufttemperatur", "°C", lambda a: _temp(a[0]), 1),
    0x10: ObdPid(0x10, "Luftmassenstrom (MAF)", "g/s",
                 lambda a: (a[0] * 256 + a[1]) / 100, 2),
    0x11: ObdPid(0x11, "Drosselklappenstellung", "%", lambda a: a[0] * 100 / 255, 1),
    0x1F: ObdPid(0x1F, "Laufzeit seit Start", "s",
                 lambda a: a[0] * 256 + a[1], 2),
    0x2F: ObdPid(0x2F, "Füllstand Kraftstoff", "%", lambda a: a[0] * 100 / 255, 1),
    0x33: ObdPid(0x33, "Barometrischer Druck", "kPa", lambda a: a[0], 1),
    0x42: ObdPid(0x42, "Bordspannung (Modul)", "V",
                 lambda a: (a[0] * 256 + a[1]) / 1000, 2),
    0x46: ObdPid(0x46, "Außentemperatur", "°C", lambda a: _temp(a[0]), 1),
    0x5C: ObdPid(0x5C, "Motoröltemperatur", "°C", lambda a: _temp(a[0]), 1),
}
for p in PIDS.values():
    p.name = p.name.title()  # consistent casing


def decode_supported(mask_response: bytes) -> List[int]:
    """Decode one '41 XX BB BB BB BB' bitmask response into PID numbers."""
    pids = []
    data = mask_response[2:6]
    for i, byte in enumerate(data):
        for bit in range(8):
            if byte & (0x80 >> bit):
                pids.append(i * 8 + bit + 1)
    return pids


def read_supported(elm: Elm327) -> List[int]:
    """Ask 01 00/20/40/60/80/A0 and return the supported PID list."""
    supported: List[int] = []
    for pid in (0x00, 0x20, 0x40, 0x60, 0x80, 0xA0):
        try:
            resp = _request(elm, [0x01, pid])
        except Exception:
            continue
        for ecu_resp in resp.values():
            if ecu_resp[:2] == bytes([0x41, pid]):
                data = ecu_resp[2:6]
                for i, byte in enumerate(data):
                    for bit in range(8):
                        if byte & (0x80 >> bit):
                            supported.append(pid + i * 8 + bit + 1)
        if pid + 0x20 not in supported:
            break
    return sorted(set(supported))


def _request(elm: Elm327, payload: bytes, timeout: float = 1.5
             ) -> Dict[int, bytes]:
    """Functional request to all ECUs, returns every answering address."""
    return elm.request(FUNCTIONAL_ID, POSSIBLE_RX, payload, timeout=timeout)


def read_pid(elm: Elm327, pid: int) -> Optional[float]:
    """Single-shot PID read from the (first) answering ECU."""
    spec = PIDS.get(pid)
    resp = _request(elm, [0x01, pid])
    for ecu_resp in resp.values():
        if ecu_resp[:2] == bytes([0x41, pid]) and len(ecu_resp) >= 2 + (spec.min_bytes if spec else 1):
            data = ecu_resp[2:]
            if spec:
                return spec.decode(data)
            return data[0]
    return None


def read_pids(elm: Elm327, pids: List[int]) -> Dict[int, Optional[float]]:
    return {pid: read_pid(elm, pid) for pid in pids}


def read_dtcs(elm: Elm327) -> List[Tuple[str, str]]:
    """Mode 03: confirmed emission DTCs from all ECUs -> [(dtc, source)]."""
    out: List[Tuple[str, str]] = []
    resp = _request(elm, [0x03])
    for rx, data in resp.items():
        if not data.startswith(b"\x43"):
            continue
        body = data[1:]
        # some KWP ECUs prepend a count byte; standard J1979 does not
        if len(body) >= 2 and 1 + 2 * body[0] == len(body):
            body = body[1:]
        for i in range(0, len(body) - 1, 2):
            b1, b2 = body[i], body[i + 1]
            if b1 == 0 and b2 == 0:
                continue
            dtc = format_dtc(b1, b2)
            out.append((dtc, f"0x{rx:X}"))
    return out


def clear_dtcs(elm: Elm327) -> bool:
    resp = _request(elm, [0x04])
    return any(data.startswith(b"\x44") for data in resp.values())


def read_vin(elm: Elm327) -> Optional[str]:
    """Mode 09 02 (functional). VIN comes multi-frame; the ELM reassembles."""
    resp = _request(elm, [0x09, 0x02], timeout=2.5)
    for rx, data in sorted(resp.items()):
        if data[:2] == bytes([0x49, 0x02]):
            try:
                count = data[2]
                vin = data[3:3 + 17]
                return vin.decode("ascii", "replace").strip("\x00 ")
            except Exception:
                continue
    return None


def format_dtc(b1: int, b2: int) -> str:
    """2-byte OBD-II DTC -> 'P0301' text form."""
    kind = ["P", "C", "B", "U"][b1 >> 6]
    second = (b1 >> 4) & 0x3
    third = b1 & 0xF
    fourth = b2 >> 4
    fifth = b2 & 0xF
    return f"{kind}{second}{third:X}{fourth:X}{fifth:X}"


def protocol_autodetect(elm: Elm327) -> Optional[int]:
    """ATSP0 + '0100' -> returns the ELM protocol number found."""
    elm.cmd("ATSP0")
    text = elm.cmd("0100", timeout=8.0)
    if "UNABLE" in text or NO_DATAISH(text):
        return None
    # the ELM prints the found protocol via ATDP
    dp = elm.cmd("ATDP").lower()
    for num, name in [(1, "j1850 pwm"), (2, "j1850 vpw"), (3, "iso 9141"),
                      (4, "kwp"), (5, "kwp"), (0xA, "j1939"),
                      (8, "11 bit, 250"), (9, "29 bit, 250"),
                      (6, "11 bit, 500"), (7, "29 bit, 500")]:
        if name in dp:
            return num
    return 6


def NO_DATAISH(text: str) -> bool:
    return "NO DATA" in text.upper()
