"""Kennfeld-Manager: liest/schreibt Kennfelder über UDS (DID-Bereich F2xx).

Zusammen mit der Simulator-ECU definiert:

    0xF200  Index: Liste verfügbarer Kennfelder
    0xF201  Zündwinkel (2D: Drehzahl × Last)
    0xF202  Ladedruck-Soll (2D)
    0xF203  Einspritzmenge (1D)
    0xF204  Drehmomentbegrenzer (2D)
    0xF206  CRC16-Prüfsumme über alle Kennfelder

Schreiben (0x2E) erfordert Extended Session + SecurityAccess; der
Simulator nutzt eine offene Demo-Seed/Key-Logik (siehe security_key()).
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional

from ..proto.uds import EXTENDED_SESSION, UdsClient, UdsError
from ..util import h
from .maps import Kennfeld

DID_INDEX = 0xF200
DID_CHECKSUM = 0xF206


def security_key(seed: bytes) -> bytes:
    """Offene DEMO-Seed/Key-Transformation des Simulators.

    Echte Steuergeräte kenne nur der Hersteller – hier bewusst simpel und
    dokumentiert, damit der Ablauf (27 01 → Seed → 27 02 → Key) real
    trainiert werden kann.
    """
    return bytes(((b ^ 0x5A) + 0x03) & 0xFF for b in seed)


class KennfeldManager:
    """High-Level-Zugriff auf den Kennfeld-Bereich eines Steuergeräts."""

    #: Metadaten je Kennfeld-DID (Name, Typ, Einheiten)
    META: Dict[int, dict] = {
        0xF201: dict(name="Zündwinkel", type="ignition_advance", unit="°KW",
                     x_label="Drehzahl", x_unit="rpm",
                     y_label="Last", y_unit="%"),
        0xF202: dict(name="Ladedruck-Soll", type="boost_target", unit="mbar",
                     x_label="Drehzahl", x_unit="rpm",
                     y_label="Last", y_unit="%"),
        0xF203: dict(name="Einspritzmenge", type="injection_quantity",
                     unit="mm³", x_label="Drehzahl", x_unit="rpm"),
        0xF204: dict(name="Drehmomentbegrenzer", type="torque_limit",
                     unit="Nm", x_label="Drehzahl", x_unit="rpm",
                     y_label="Last", y_unit="%"),
    }

    def __init__(self, uds: UdsClient) -> None:
        self.uds = uds

    # ---------------------------------------------------------------- read

    def list_maps(self) -> List[int]:
        raw = self.uds.read_did(DID_INDEX)
        # Format: [count][did u16 name_len u8 name…]*
        out = []
        n = raw[0] if raw else 0
        off = 1
        for _ in range(n):
            if off + 3 > len(raw):
                break
            did = int.from_bytes(raw[off:off + 2], "big")
            out.append(did)
            off += 2
            if off < len(raw):
                name_len = raw[off]
                off += 1 + name_len
        return out

    def read(self, did: int) -> Kennfeld:
        raw = self.uds.read_did(did)
        meta = self.META.get(did, {})
        kf = Kennfeld.from_bytes(did, meta.get("name", "?"), raw)
        # Metadaten kommen nicht über die Leitung -> aus Tabelle anreichern
        kf.type = meta.get("type", kf.type)
        kf.unit = meta.get("unit", kf.unit)
        kf.x_label = meta.get("x_label", kf.x_label)
        kf.x_unit = meta.get("x_unit", kf.x_unit)
        kf.y_label = meta.get("y_label", kf.y_label)
        kf.y_unit = meta.get("y_unit", kf.y_unit)
        return kf

    def read_all(self) -> List[Kennfeld]:
        return [self.read(d) for d in self.list_maps()]

    def checksum(self) -> int:
        raw = self.uds.read_did(DID_CHECKSUM)
        return int.from_bytes(raw[:2], "big") if len(raw) >= 2 else 0

    # ---------------------------------------------------------------- write

    def unlock(self) -> None:
        """Extended Session + SecurityAccess (Demo-Algorithmus)."""
        self.uds.session(EXTENDED_SESSION)
        self.uds.security_access(0x01, security_key)

    def write(self, kf: Kennfeld, force: bool = False) -> None:
        """Kennfeld zurückschreiben. Prüft Toleranz gegen das Original."""
        current = self.read(kf.did)
        if not force and not current.within_tolerance(kf):
            raise UdsError(
                f"Änderung > {kf.write_tolerance_pct:g} % Spanne – "
                "nutze --force nur wenn du weißt, was du tust")
        if kf.max_abs_diff(current) > 0:
            self.unlock()
        self.uds.write_did(kf.did, kf.to_bytes())

    def write_all(self, kfs: List[Kennfeld]) -> List[bool]:
        """Schreibt mehrere Kennfelder mit EINEM Unlock; byteweise Verifikation."""
        self.unlock()
        out: List[bool] = []
        for kf in kfs:
            if kf.max_abs_diff(self.read(kf.did)) > 0:
                self.uds.write_did(kf.did, kf.to_bytes())
            verify = self.read(kf.did)
            out.append(verify.to_bytes() == kf.to_bytes())
        return out

    def all_maps(self) -> List[Kennfeld]:
        """Liest alle Kalibrier-Kennfelder."""
        return [self.read(d) for d in self.list_maps()]
