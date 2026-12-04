"""AutoTune: erstellt automatisch ein ausgewogenes Kennfeldprofil.

Multi-Objective-Optimierer über ALLE Kalibrier-Kennfelder:

  Ziele   : mehr Leistung (Ladedruck-Band), weniger Verbrauch (Teillast-
            Zündwinkel + Topspeed-Einspritzung), ruhiger Lauf (Glättung)
  Randbed.: minimales Risiko – harte Typ-Kappen, Risiko-Budget,
            Schutz-Kennfelder (Drehmomentbegrenzer, Lambda) bleiben unberührt

Ablauf: Kandidaten-Grid (Stärke × Ladedruck-Deckel × Zündwinkel-Hub)
→ je Kandidat: Kennfelder anpassen, Indizes bewerten
→ zusammengesetzter Score – Risiko-Aversion
→ bester Kandidat im Risiko-Budget gewinnt.

WICHTIG: Die Indizes sind Heuristik-Proxys auf Kennfeld-Ebene, keine
Motor-Simulation. Reale Effekte nur am Prüfstand mit AFR/Klopfsensorik
verifizieren.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .maps import Kennfeld, clamp_z

# ----------------------------------------------------------------- profiles

PROFILES: Dict[str, Dict[str, float]] = {
    # Gewichte: power / economy / smooth / risk  (+ harte Risiko-Aversion)
    "balanced": dict(power=0.35, economy=0.35, smooth=0.20, risk=0.9),
    "eco":      dict(power=0.12, economy=0.63, smooth=0.15, risk=1.2),
    "power":    dict(power=0.63, economy=0.12, smooth=0.15, risk=0.7),
}

#: Kennfeld-Typen, die AutoTune NIE anfasst (Schutz/Emission)
PROTECTED_TYPES = {"torque_limit", "lambda_target"}

#: harte Obergrenzen je Typ
CAPS = {
    "ignition_advance": 2.0,    # +°KW Teillast
    "boost_target": 8.0,        # % Ladedruck
    "injection_quantity": 4.0,  # % Einspritzmenge
}

RISK_BUDGET = 35.0  # % – AutoTune akzeptiert per Voreinstellung nie mehr


@dataclass
class MapTune:
    did: int
    name: str
    typ: str
    original: Kennfeld
    tuned: Kennfeld
    changed_cells: int = 0
    risk: float = 0.0
    ops: List[str] = field(default_factory=list)

    def finish(self) -> "MapTune":
        self.changed_cells = sum(
            1 for r0, r1 in zip(self.original.z, self.tuned.z)
            for a, b in zip(r0, r1) if abs(a - b) > 1e-9)
        return self


@dataclass
class AutoTuneResult:
    profile: str
    strength: float
    maps: List[MapTune] = field(default_factory=list)
    power_pct: float = 0.0
    economy_pct: float = 0.0
    smooth_gain: float = 0.0
    risk_pct: float = 0.0
    score: float = 0.0
    risk_budget: float = RISK_BUDGET

    def summary(self) -> str:
        lines = [
            f"AutoTune-Profil '{self.profile}' (Stärke {self.strength:.2f})",
            f"  Score           {self.score:5.1f}  (Risiko-Budget "
            f"{self.risk_budget:.0f} %)",
            f"  Leistung-Index   +{self.power_pct:.1f} %",
            f"  Verbrauch-Index  −{self.economy_pct:.1f} %",
            f"  Laufruhe-Index   +{self.smooth_gain * 100:.0f} % Punkte Glattheit",
            f"  Risiko           {self.risk_pct:.1f} %",
            "",
        ]
        for m in self.maps:
            ops = "; ".join(m.ops) if m.ops else "unverändert"
            state = (f"{m.changed_cells:3d} Zellen, Risiko {m.risk:4.1f} %"
                     if m.changed_cells else "Schutz-Kennfeld, unberührt")
            lines.append(f"  {m.name:<20} [{m.typ:<18}] {state}")
            lines.append(f"      → {ops}")
        return "\n".join(lines)


# ----------------------------------------------------------------- strategies


def _ymax(kf: Kennfeld) -> float:
    return max(kf.y_axis) if kf.y_axis else 0.0


def _xmid_band(kf: Kennfeld) -> Tuple[float, float]:
    """Mittleres Drehzahlband 35 % … 85 % (Turbo-Bereich)."""
    x0, x1 = kf.x_axis[0], kf.x_axis[-1]
    return x0 + 0.35 * (x1 - x0), x0 + 0.85 * (x1 - x0)


def _mean_pct_delta(a: Kennfeld, b: Kennfeld) -> float:
    """Mittlere relative Änderung über geänderte Zellen (in %)."""
    num, den, n = 0.0, 0.0, 0
    for r0, r1 in zip(a.z, b.z):
        for v0, v1 in zip(r0, r1):
            if abs(v1 - v0) > 1e-9 and abs(v0) > 1e-9:
                num += (v1 - v0) / abs(v0)
                n += 1
    return (num / n * 100.0) if n else 0.0


def _smooth_zone(kf: Kennfeld, zone, floor: bool = False) -> None:
    """Glättet nur Zellen innerhalb der Zone (Promise: der Rest bleibt
    bit-identisch – wichtig für Schutz- und Klopfzonen).

    ``floor=True`` garantiert zusätzlich: keine Zelle fällt unter ihren
    Wert vor der Glättung (Peak-Ecken werden sonst durch die tiefere
    Nachbarschaft nach unten gezogen).
    """
    pre = [row[:] for row in kf.z]
    smoothed = kf.copy().smooth(passes=1)
    for iy, y in enumerate(kf.y_axis or [0]):
        for ix, x in enumerate(kf.x_axis):
            if zone(x, y, kf.z[iy][ix]):
                v = smoothed.z[iy][ix]
                if floor:
                    v = max(v, pre[iy][ix])
                kf.z[iy][ix] = v


def tune_map(kf: Kennfeld, strength: float, boost_cap_pct: float,
             advance_deg: float, smooth: bool = True) -> MapTune:
    """Passpt EIN Kennfeld gemäß Typ-Strategie an. Ggf. unangetastet."""
    mt = MapTune(kf.did, kf.name, kf.type, kf, kf.copy())
    t = mt.tuned
    s = max(0.0, min(1.0, strength))

    if kf.type in PROTECTED_TYPES:
        mt.ops.append("Schutz-Kennfeld – kein AutoTune-Eingriff")
        return mt

    if kf.type == "ignition_advance":
        ymax = _ymax(kf)
        # Teillast: früher zünden = besserer Wirkungsgrad, kaum Klopf-Risiko
        deg = min(advance_deg * s, CAPS["ignition_advance"])
        if ymax:
            part = sum(1 for y in kf.y_axis if y <= ymax * 0.6)
            for iy in range(part):
                for ix in range(len(t.x_axis)):
                    t.z[iy][ix] = clamp_z(t.type, t.z[iy][ix] + deg)
            if part:
                mt.ops.append(f"Teillast (Y ≤ {ymax * 0.6:.0f}) +{deg:.1f}°"
                              " Zündwinkel (Wirkungsgrad)")
                mt.risk = 4.0 + 3.0 * s
        # Volllast bewusst NICHT angehoben (Klopfgefahr)
        mt.ops.append("Volllast-Zündwinkel unverändert (Kloppschonung)")

    elif kf.type == "boost_target":
        cap = min(boost_cap_pct * s, CAPS["boost_target"])
        x_lo, x_hi = _xmid_band(kf)
        ymax = _ymax(kf)
        if ymax:
            def band(x, y, v):
                return x_lo <= x <= x_hi and y >= ymax * 0.5
            hits = 0
            for iy, y in enumerate(t.y_axis):
                for ix, x in enumerate(t.x_axis):
                    if band(x, y, t.z[iy][ix]):
                        t.z[iy][ix] = clamp_z(t.type, t.z[iy][ix] * (1 + cap / 100))
                        hits += 1
            if hits:
                mt.ops.append(f"Mittleres Drehzahlband ({x_lo:.0f}–{x_hi:.0f}), "
                              f"Last ≥ 50 %: Ladedruck +{cap:.1f} % (geklemmt)")
                mt.risk = 18.0 + 14.0 * s

    elif kf.type == "injection_quantity":
        cut = min(3.0 * s, CAPS["injection_quantity"])
        x_hi = t.x_axis[-1] - 0.12 * (t.x_axis[-1] - t.x_axis[0])
        for ix, x in enumerate(t.x_axis):
            if x >= x_hi:
                for iy in range(len(t.z)):
                    t.z[iy][ix] = clamp_z(t.type, t.z[iy][ix] * (1 - cut / 100))
        if cut:
            mt.ops.append(f"Oberes Drehzahlende −{cut:.1f} % Einspritzmenge "
                          "(Verbrauch)")
            mt.risk = 5.0 + 4.0 * s

    else:
        mt.ops.append("kein AutoTune-Strategie für diesen Typ")
        return mt

    if smooth:
        from .advisor import Analyzer
        if kf.type == "ignition_advance" and _ymax(kf):
            # nur Teillast-Zeilen glätten – Volllast bleibt bit-identisch;
            # Boden am Vorwert: Teillast-Zündung darf nie später als Serie sein
            ymax2 = _ymax(kf)
            _smooth_zone(t, lambda x, y, v: y <= ymax2 * 0.6, floor=True)
            mt.ops.append("Glättung der Teillast-Zeilen (ruhiger Lauf)")
        elif kf.type == "boost_target" and _ymax(kf):
            # nur innerhalb des Ladedruckbands glätten, nie unter Serie
            x_lo2, x_hi2 = _xmid_band(kf)
            ymax2 = _ymax(kf)
            _smooth_zone(t, lambda x, y, v: x_lo2 <= x <= x_hi2
                         and y >= ymax2 * 0.5, floor=True)
            mt.ops.append("Glättung innerhalb des Ladedruckbands")
        else:
            before = Analyzer().metrics(t)["glattheit"]
            t.smooth(passes=1)
            if Analyzer().metrics(t)["glattheit"] > before + 0.02:
                mt.ops.append("3×3-Glättung (ruhiger Motorlauf)")
        mt.risk = max(mt.risk, 2.0)
    return mt.finish()


# ----------------------------------------------------------------- optimizer


def _score_candidate(tunes: List[MapTune], profile: str) -> Tuple[float, Dict]:
    """Bewertet ein Kandidaten-Profil → (composite Score, Indizes).

    Nutzen mit ABNEHMENDEN Grenzerträgen (Wurzel): die erste Portion Tuning
    bringt am meisten – draufgeschichtetes Mehr wird immer weniger wert.
    Risiko progressiv (^(3/2)): je näher am Budget, desto härter die Strafe.
    """
    import math
    w = PROFILES[profile]
    power = 0.0
    economy = 0.0
    smooth_sum = 0.0
    smooth_n = 0
    risk_items: List[Tuple[float, float]] = []

    for mt in tunes:
        if mt.changed_cells == 0:
            continue
        if mt.typ == "boost_target":
            power = max(power, _mean_pct_delta(mt.original, mt.tuned))
        if mt.typ == "injection_quantity":
            economy += abs(min(0.0, _mean_pct_delta(mt.original, mt.tuned)))
        if mt.typ == "ignition_advance":
            # Teillast-Frühzündung ≈ Wirkungsgrad-Gewinn (Proxy)
            part = _mean_pct_delta(mt.original, mt.tuned)
            economy += max(0.0, part) * 0.9
        from .advisor import Analyzer
        smooth_sum += (Analyzer().metrics(mt.tuned)["glattheit"]
                       - Analyzer().metrics(mt.original)["glattheit"])
        smooth_n += 1
        risk_items.append((mt.risk, mt.changed_cells))

    smooth_gain = smooth_sum / smooth_n if smooth_n else 0.0
    risk = (sum(r * (1 + min(c, 60) / 60) for r, c in risk_items)
            / max(1, len(risk_items))) if risk_items else 0.0

    # --- Nutzen (0..100 je Gewicht, Wurzel-Dämpfung) --------------------
    def benefit(pct: float, cap: float, weight: float) -> float:
        return weight * 100.0 * math.sqrt(max(0.0, min(1.0, pct / cap)))

    score = (benefit(power, 8.0, w["power"])
             + benefit(economy, 6.0, w["economy"])
             + benefit(smooth_gain * 100.0, 10.0, w["smooth"])
             - w["risk"] * 100.0 * (risk / max(1.0, RISK_BUDGET)) ** 1.5)
    return score, dict(power=power, economy=economy,
                       smooth=smooth_gain, risk=risk)


def autotune(maps: List[Kennfeld], profile: str = "balanced",
             strength: Optional[float] = None,
             risk_budget: float = RISK_BUDGET) -> AutoTuneResult:
    """Optimiert alle Kennfelder gemeinsam. `strength=None` -> Grid-Suche."""
    if profile not in PROFILES:
        raise ValueError(f"Unbekanntes Profil {profile!r}")
    s_levels = [strength] if strength is not None \
        else [0.2, 0.35, 0.5, 0.65, 0.8]
    boost_caps = [3.0, 5.0, 7.0]
    advances = [1.0, 1.5, 2.0]

    best: Optional[AutoTuneResult] = None
    best_feasible: Optional[AutoTuneResult] = None
    for s in s_levels:
        for cap in boost_caps:
            for adv in advances:
                tunes = [tune_map(kf, s, cap, adv) for kf in maps]
                score, idx = _score_candidate(tunes, profile)
                res = AutoTuneResult(profile, float(s), tunes,
                                     idx["power"], idx["economy"],
                                     idx["smooth"], idx["risk"],
                                     score, risk_budget)
                if best is None or score > best.score:
                    best = res
                if idx["risk"] <= risk_budget and (
                        best_feasible is None or score > best_feasible.score):
                    best_feasible = res

    chosen = best_feasible or best
    assert chosen is not None
    return chosen
