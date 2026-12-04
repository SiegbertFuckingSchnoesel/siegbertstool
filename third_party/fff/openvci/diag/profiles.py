"""Brand/vehicle profiles: typical UDS address tables, functional IDs."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

#: functional (broadcast) request IDs
FUNCTIONAL = {
    "obd2": 0x7DF,       # SAE J1979 emissions
    "vag_uds": 0x7DF,
}

#: typical VAG (VW/Audi/Skoda/Seat) UDS physical request IDs 0x7E0..0x7E7.
#: The response is normally request_id + 8.
#: NOTE: model-year dependent! `openvci scan` shows what really answers.
VAG_UDS: Dict[int, str] = {
    0x7E0: "Motor (01)",
    0x7E1: "Getriebe (02)",
    0x7E2: "Bremsen/ABS (03)",
    0x7E3: "Zusatzheizung? (0x7E3)",
    0x7E4: "Airbag (15)",
    0x7E5: "Lenkung (16)",
    0x7E6: "Sicherungsträger (0x7E6)",
    0x7E7: "Wegfahrsperre (25)",
}

#: common DoIP logical target addresses (ISO 13400 convention) mapped onto
#: CAN request/response pairs; used by the DoIP front-end.
DOIP_MAP: List[Tuple[int, int, int]] = [
    # (logical target address, CAN tx, CAN rx)
    (0x0E80, 0x7E0, 0x7E8),   # central gateway
    (0x1001, 0x7E0, 0x7E8),   # engine (MB style)
]

DEFAULT_DOIP_TARGET = (0x7E0, 0x7E8)

#: UDS Data Identifiers of general interest
DID_NAMES = {
    0xF187: "Herstellerkennung",
    0xF18A: "Datum Softwarestand",
    0xF190: "VIN (Fahrgestellnummer)",
    0xF191: "Programmierdatum",
    0xF192: "Kalibrierungs-ID",
    0xF193: "Kalibrierungs-Sw-Nr. (CVN)",
    0xF194: "CVN",
    0xF195: "Systemhersteller",
    0xF197: "Systemname",
    0xF199: "Codierdaten-Kennung",
    0xF1A0: "Batteriekennung",
}

#: well-known active session levels
SESSIONS = {
    0x01: "Default Session",
    0x02: "Programming Session",
    0x03: "Extended Session",
    0x04: "Safety Session",
    0x40: "EOL Session (herstellerspezifisch)",
}


def guess_name(can_id: int) -> str:
    """Human readable guess for a CAN response ID."""
    if can_id in VAG_UDS:
        return VAG_UDS[can_id]
    if 0x7E8 <= can_id <= 0x7EF:
        off = can_id - 0x7E8
        return f"Steuergerät #{off} (0x{can_id:X})"
    if can_id == 0x7E8:
        return "Gateway/EMS"
    return f"0x{can_id:X}"


def default_scan_range() -> List[int]:
    """Physical request IDs probed by `openvci scan`."""
    return [0x7E0 + i for i in range(8)]


def did_name(did: int) -> str:
    return DID_NAMES.get(did, f"DID 0x{did:X}")


# --------------------------------------------------------------------------
# ECU-Familien-Datenbank (datengetrieben, offenes JSON)
# --------------------------------------------------------------------------


def load_ecu_db() -> List[dict]:
    """Lädt openvci/diag/ecu_db.json (Erkenntnis klassischer Flash-Tools:
    Marke -> ECU -> Protokoll gehört in DATEN, nicht in Code)."""
    import json
    import os
    path = os.path.join(os.path.dirname(__file__), "ecu_db.json")
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh).get("familien", [])


def find_ecu_families(query: str) -> List[dict]:
    """Suche ECU-Familien per Freitext (Marke, Name, Protokoll, Bus)."""
    q = query.lower().strip()
    out = []
    for fam in load_ecu_db():
        hay = " ".join([
            fam.get("name", ""), fam.get("hersteller", ""),
            fam.get("protokoll", ""), fam.get("bus", ""),
            " ".join(fam.get("marken", []))]).lower()
        if not q or q in hay:
            out.append(fam)
    return out
