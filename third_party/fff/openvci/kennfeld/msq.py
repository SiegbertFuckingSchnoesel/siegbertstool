"""TunerStudio-MSQ-Importer (.msq = XML, MegaSquirt/Speeduino/rusEFI-Welt).

Damit kann openvci aus ÖFFENTLICHEN Tune-Datenbanken lernen:
  * rusEFI Online   – https://rusefi.com/online (mehrere hundert Community-Tunes)
  * MiniECUMaps     – github.com/ClassicMiniDIY/MiniECUMaps (Base-Tunes)

MSQ-Struktur (Speeduino/Variant):
    <constant cols="16" rows="16" name="advanceTable1">…</constant>
    <constant cols="1"  rows="16" name="srpm_table1" units="RPM">…</constant>
3D-Tabellen sind zeilenmajor (x = RPM variiert am schnellsten), y = MAP [kPa].
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional

from .maps import Kennfeld

#: Bekannte 3D-Tabellen: Name -> (Typ, Einheit, x-Achse, y-Achse, Quelle)
MSQ_TABLES: Dict[str, dict] = {
    "advanceTable1": dict(type="ignition_advance", unit="°KW",
                          xaxis="srpm_table1", yaxis="smap_table1",
                          name="Zündwinkel (MSQ 1)"),
    "advanceTable2": dict(type="ignition_advance", unit="°KW",
                          xaxis="srpm_table2", yaxis="smap_table2",
                          name="Zündwinkel (MSQ 2)"),
    "advanceTable3": dict(type="ignition_advance", unit="°KW",
                          xaxis="srpm_table3", yaxis="smap_table3",
                          name="Zündwinkel (MSQ 3)"),
    "veTable1": dict(type="ve_efficiency", unit="%",
                     xaxis="frpm_table1", yaxis="fmap_table1",
                     name="Füllgrad VE (MSQ 1)"),
    "veTable2": dict(type="ve_efficiency", unit="%",
                     xaxis="frpm_table2", yaxis="fmap_table2",
                     name="Füllgrad VE (MSQ 2)"),
    "veTable3": dict(type="ve_efficiency", unit="%",
                     xaxis="frpm_table3", yaxis="fmap_table3",
                     name="Füllgrad VE (MSQ 3)"),
    "afrTable1": dict(type="afr_target", unit="AFR",
                      xaxis="arpm_table1", yaxis="amap_table1",
                      name="Lambda-Soll AFR (MSQ 1)"),
}

_CONST_RE = re.compile(
    r'<constant([^>]*?)name="([^"]+)"([^>]*?)>(.*?)</constant>', re.S)
_NUM_RE = re.compile(r"-?\d+\.?\d*")


def _parse_constants(xml_text: str) -> Dict[str, dict]:
    """Extrahiert alle <constant>-Elemente: Name -> {rows, cols, values}."""
    out: Dict[str, dict] = {}
    for m in _CONST_RE.finditer(xml_text):
        attrs = m.group(1) + m.group(3)
        name = m.group(2)
        rows = re.search(r'rows="(\d+)"', attrs)
        cols = re.search(r'cols="(\d+)"', attrs)
        if not rows or not cols:
            continue
        vals = [float(v) for v in _NUM_RE.findall(m.group(4))]
        out[name] = dict(rows=int(rows.group(1)), cols=int(cols.group(1)),
                         values=vals)
    return out


def import_msq(path: str, prefer: Optional[str] = None) -> List[Kennfeld]:
    """Liest eine .msq-Datei und liefert alle erkannten Kennfelder.

    ``prefer``: mit "1"/"2"/"3" nur die Tabellen-Nummer laden
    (z. B. prefer="1" -> advanceTable1/veTable1/afrTable1).
    """
    raw = open(path, "r", encoding="ISO-8859-1", errors="replace").read()
    consts = _parse_constants(raw)
    out: List[Kennfeld] = []

    for tname, meta in MSQ_TABLES.items():
        if prefer and not tname.endswith(prefer):
            continue
        tab = consts.get(tname)
        xax = consts.get(meta["xaxis"])
        yax = consts.get(meta["yaxis"])
        if not tab or not xax or not yax:
            continue
        nx, ny = tab["cols"], tab["rows"]
        if nx < 2 or ny < 2 or len(tab["values"]) < nx * ny:
            continue
        vals = tab["values"][:nx * ny]
        z = [[round(vals[ny_i * nx + nx_i], 1) for nx_i in range(nx)]
             for ny_i in range(ny)]
        kf = Kennfeld(
            name=meta["name"], did=0xF000, type=meta["type"],
            unit=meta["unit"],
            x_label="Drehzahl", x_unit="rpm",
            y_label="MAP-Last", y_unit="kPa",
            x_axis=[round(v) for v in xax["values"][:nx]],
            y_axis=[round(v) for v in yax["values"][:ny]],
            z=z)
        out.append(kf)
    return out


def msq_report(kfs: List[Kennfeld]) -> str:
    lines = [f"{len(kfs)} Kennfeld(er) aus MSQ importiert:", ""]
    for kf in kfs:
        lines.append(f"  {kf.name}  [{kf.type}]  "
                     f"{len(kf.x_axis)}×{len(kf.y_axis)}  "
                     f"{kf.zmin():g}…{kf.zmax():g} {kf.unit}")
    return "\n".join(lines)
