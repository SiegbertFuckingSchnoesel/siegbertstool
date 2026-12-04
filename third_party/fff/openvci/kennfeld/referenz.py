"""Referenzkorridor: Vergleich geladener Kennfelder gegen öffentliche
Basiskarten (siehe referenz_karten.json – abgeleitet aus der offenen
Tune-Datenbank ClassicMiniDIY/MiniECUMaps).

Der Advisor nutzt das für die Zeile 'Referenzabgleich' im Kennfeld-Bericht.
"""

from __future__ import annotations

import json
import os
from typing import Dict, List, Optional

from .maps import Kennfeld

_CACHE: Optional[List[Kennfeld]] = None


def lade_referenzen() -> List[Kennfeld]:
    global _CACHE
    if _CACHE is None:
        path = os.path.join(os.path.dirname(__file__), "referenz_karten.json")
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        _CACHE = [Kennfeld.from_json_dict(k) for k in data.get("karten", [])]
    return _CACHE


def referenz_fuer(typ: str) -> Optional[Kennfeld]:
    for kf in lade_referenzen():
        if kf.type == typ:
            return kf
    return None


def vergleichs_zeile(kf: Kennfeld) -> Optional[str]:
    """Vergleich eines Kennfelds mit dem Referenzkorridor desselben Typs."""
    ref = referenz_fuer(kf.type)
    if ref is None:
        return None
    diff_mean = (kf.zmax() + kf.zmin()) / 2 - (ref.zmax() + ref.zmin()) / 2
    span_kf = kf.zmax() - kf.zmin()
    span_ref = ref.zmax() - ref.zmin()

    if abs(diff_mean) < 0.08 * max(1.0, ref.zmax() - ref.zmin()):
        lage = "im Korridor typischer Basiskarten"
    elif diff_mean > 0:
        lage = ("früher/höher als Basiskarten – seriennah prüfen, "
                "Klopfgrenze!")
    else:
        lage = ("später/niedriger als Basiskarten – Wirkungsgrad-Luft "
                "nach oben möglich")
    return (f"  Referenz       Basiskarte {ref.zmin():g}…{ref.zmax():g} "
            f"{ref.unit}: deine Werte sind {lage} "
            f"(Ø-Abweichung {diff_mean:+.1f} {kf.unit})")


def referenz_namen() -> List[Dict[str, str]]:
    return [{"name": k.name, "typ": k.type,
             "bereich": f"{k.zmin():g}…{k.zmax():g} {k.unit}"}
            for k in lade_referenzen()]
