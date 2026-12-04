"""ISO 14229 (UDS) client on top of an ELM327 ISO-TP transport."""

from __future__ import annotations

import time
from typing import Callable, Dict, List, Optional

from ..backend.elm327 import Elm327, ElmTimeout
from ..util import h, log

DEFAULT_SESSION = 0x01
PROGRAMMING_SESSION = 0x02
EXTENDED_SESSION = 0x03


class UdsError(Exception):
    pass


class UdsNegativeResponse(UdsError):
    def __init__(self, nrc: int, detail: str, raw: bytes) -> None:
        self.nrc = nrc
        self.raw = raw
        super().__init__(f"Negative Antwort NRC 0x{nrc:02X} ({detail})")


NRC = {
    0x10: "Allgemeine Ablehnung",
    0x11: "Service nicht unterstützt",
    0x12: "Sub-Funktion nicht unterstützt",
    0x13: "Falsche Länge / Format",
    0x14: "Antwort zu lang",
    0x21: "Steuergerät beschäftigt, Anfrage wiederholen",
    0x22: "Bedingungen nicht erfüllt",
    0x24: "Sequenzfehler",
    0x31: "Anfrage außerhalb des gültigen Bereichs",
    0x33: "Sicherheitszugriff verweigert",
    0x35: "Ungültiger Schlüssel",
    0x36: "Zu viele Fehlversuche",
    0x37: "Wartezeit nicht abgelaufen",
    0x70: "Upload/Download nicht erlaubt",
    0x71: "Datenübertragung abgebrochen",
    0x72: "Programmierfehler",
    0x73: "Ungültige Block-Sequenz",
    0x78: "Antwort später (RequestCorrectlyReceived-ResponsePending)",
    0x7E: "Sub-Funktion in aktiver Sitzung nicht unterstützt",
    0x7F: "Service in aktiver Sitzung nicht unterstützt",
}


class UdsClient:
    """UDS client bound to one request/response address pair.

    On top of the raw request() mechanism it adds:

    * automatic negative-response handling (``UdsNegativeResponse``)
    * automatic ``NRC 0x78 response pending`` retry with P2* budget
    * convenience methods for the common diagnostic services
    """

    def __init__(self, elm: Elm327, tx_id: int = 0x7E0, rx_id: int = 0x7E8,
                 ext: bool = False) -> None:
        self.elm = elm
        self.tx_id = tx_id
        self.rx_id = rx_id
        self.ext = ext
        self.timeout = 2.0
        self.p2star_budget = 5.0

    # ------------------------------------------------------------------ core

    def raw_request(self, payload: bytes, timeout: Optional[float] = None
                    ) -> bytes:
        """Send a UDS request, return the (positive or negative) response."""
        tmo = timeout or self.timeout
        deadline = time.monotonic() + max(tmo, self.p2star_budget)
        while True:
            resp = self.elm.request(self.tx_id, [self.rx_id], payload,
                                    timeout=tmo, ext=self.ext)[self.rx_id]
            if len(resp) >= 3 and resp[0] == 0x7F and resp[2] == 0x78:
                if time.monotonic() > deadline:
                    raise UdsError("Antwortzeit (P2*) überschritten")
                log.debug("NRC 0x78 – warte auf verspätete Antwort")
                time.sleep(0.1)
                tmo = max(0.5, deadline - time.monotonic())
                continue
            return resp

    def request(self, sid: int, data: bytes = b"",
                timeout: Optional[float] = None) -> bytes:
        """Send request for *sid*, verify the response, return its payload
        (without echo of the service id). Raises on negative responses."""
        resp = self.raw_request(bytes([sid]) + data, timeout)
        if not resp:
            raise UdsError("Leere Antwort")
        if resp[0] == 0x7F:
            nrc = resp[2] if len(resp) >= 3 else 0
            raise UdsNegativeResponse(nrc, NRC.get(nrc, "unbekannt"), resp)
        expect = sid + 0x40
        if resp[0] != expect:
            raise UdsError(f"Unerwartete Antwort {h(resp)} (erwartet {expect:02X})")
        return resp[1:]

    # ------------------------------------------------------------------ services

    def ecu_reset(self, reset_type: int = 0x01) -> bytes:
        return self.request(0x11, bytes([reset_type]))

    def session(self, level: int = EXTENDED_SESSION) -> bytes:
        return self.request(0x10, bytes([level]))

    def tester_present(self) -> bool:
        """Send Tester Present (suppress-positive bit set). Returns True if
        the ECU acknowledged."""
        try:
            resp = self.raw_request(bytes([0x3E, 0x80]))
            return not (resp and resp[0] == 0x7F)
        except ElmTimeout:
            return False

    def read_did(self, did: int) -> bytes:
        didb = did.to_bytes(2 if did <= 0xFFFF else (3 if did <= 0xFFFFFF else 4),
                            "big")
        resp = self.request(0x22, didb)
        # response: [did echo] + data
        return resp[len(didb):]

    def write_did(self, did: int, data: bytes) -> bytes:
        return self.request(0x2E, did.to_bytes(2, "big") + data)

    def security_access(self, level: int,
                        key_fn: Callable[[bytes], bytes]) -> bool:
        """Standard seed/key: request seed at *level*, compute key with
        *key_fn*, send at level+1. Returns True on success."""
        seed_resp = self.request(0x27, bytes([level]))
        if not seed_resp:
            raise UdsError("Kein Seed erhalten")
        seed = seed_resp[1:]
        key = key_fn(seed)
        if not key:
            return True  # ECU already unlocked (empty seed)
        self.request(0x27, bytes([level + 1]) + key)
        return True

    def read_dtc_info(self, mask: int = 0xFF) -> List[tuple[int, int]]:
        """0x19 0x02 (reportDTCByStatusMask) -> [(dtc3bytes, status), ...].

        Response layout: [sub(0x02)] [statusAvailabilityMask]
                        ([DTC(3)] [status(1)])*
        """
        resp = self.request(0x19, bytes([0x02, mask]))
        out = []
        if len(resp) >= 2:
            recs = resp[2:]  # skip sub-function echo + availability mask
            for i in range(0, len(recs) - 3, 4):
                dtc = int.from_bytes(recs[i:i + 3], "big")
                status = recs[i + 3]
                out.append((dtc, status))
        return out

    def clear_dtc(self, group: int = 0xFFFFFF) -> bytes:
        return self.request(0x14, group.to_bytes(3, "big"))

    def routine_control(self, rid: int, action: int = 0x01,
                        data: bytes = b"") -> bytes:
        resp = self.request(0x31, bytes([action]) + rid.to_bytes(2, "big") + data)
        return resp[3:] if len(resp) >= 3 else b""

    def io_control(self, did: int, control: int = 0x03,
                   value: bytes = b"") -> bytes:
        resp = self.request(0x2F, did.to_bytes(2, "big") + bytes([control]) + value)
        return resp[3:] if len(resp) >= 3 else b""

    def read_vin(self) -> str:
        data = self.read_did(0xF190)
        return data.decode("ascii", "replace").strip("\x00")

    # ------------------------------------------------------------------ helpers

    def try_session_and_vin(self) -> Optional[str]:
        """Convenience: extended session, then read VIN (F190)."""
        try:
            self.session(EXTENDED_SESSION)
        except UdsError as e:
            log.debug("Sitzung 0x03 nicht möglich: %s", e)
        try:
            return self.read_vin()
        except UdsError as e:
            log.debug("F190 nicht lesbar: %s", e)
            return None


def dtc_text(dtc: int) -> str:
    """Format a 3-byte UDS DTC (2-byte DTC number + failure type) as text.

    Layout per SAE J2012 / ISO 15031-6:
      bits 23-22: P/C/B/U, 21-20: 2nd digit, 19-16: 3rd digit,
      15-12: 4th digit, 11-8: 5th digit, 7-0: failure type byte.
    """
    num = (dtc >> 8) & 0xFFFF
    ft = dtc & 0xFF
    b1, b2 = num >> 8, num & 0xFF
    kind = "PCBU"[(b1 >> 6) & 0x3]
    text = f"{kind}{(b1 >> 4) & 0x3}{b1 & 0xF:X}{b2 >> 4:X}{b2 & 0xF:X}"
    return f"{text}-{ft:02X}" if ft else text


def dtc_status_bits(status: int) -> List[str]:
    names = ["testFailed", "testFailedThisCycle", "pendingDTC", "confirmedDTC",
             "testNotCompletedSinceClear", "testFailedSinceClear",
             "testNotCompletedThisCycle", "warningIndicatorRequested"]
    return [n for i, n in enumerate(names) if status & (1 << i)]
