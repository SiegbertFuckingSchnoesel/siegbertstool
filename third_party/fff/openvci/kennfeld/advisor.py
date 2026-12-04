"""Der KI-Kennfeld-Berater: Metriken, Bewertung, Frisur-Vorschläge.

Zwei Ebenen:

1. **Lokale Analyse** (immer verfügbar, reproduzierbar): Statistik,
   Gradienten, Sättigung, Regressions-Trends je Achse, Glättemaß,
   Plausibilitätsprüfung gegen Typ-Grenzwerte.
2. **Optionale LLM-Erklärung**: läuft ein lokales Ollama (Standard
   localhost:11434), wird daraus eine natürlichsprachliche Einschätzung
   generiert. Ohne Ollama wird das sauber übersprungen – die Zahlenbasis
   kommt immer aus Ebene 1.
"""

from __future__ import annotations

import json
import math
import urllib.request
from typing import Callable, Dict, List, Optional, Tuple

from .maps import RISK_LEVEL, Kennfeld, clamp_z


# ---------------------------------------------------------------- helpers


def _linreg(xs, ys) -> Tuple[float, float]:
    """Kleinste-Quadrate-Gerade y = m*x + b."""
    n = len(xs)
    if n == 0:
        return 0.0, 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = sum((x - mx) ** 2 for x in xs) or 1.0
    m = num / den
    return m, my - m * mx


def _rows(kf: Kennfeld) -> List[List[float]]:
    return kf.z if kf.is_2d else [kf.z[0]]


# ---------------------------------------------------------------- analysis


class Analyzer:
    """Erzeugt die Kennzahl-Tabelle eines Kennfelds."""

    def metrics(self, kf: Kennfeld) -> Dict[str, object]:
        rows = _rows(kf)
        flat = kf.z_flat
        n = len(flat) or 1
        mean = sum(flat) / n
        var = sum((v - mean) ** 2 for v in flat) / n
        grad = self._gradients(kf)
        smoothness = self._smoothness(kf)
        sat = self._saturation_rows(kf)
        return {
            "name": kf.name,
            "typ": kf.type,
            "punkte": n,
            "bereich": (kf.zmin(), kf.zmax()),
            "mittelwert": round(mean, 2),
            "stdabw": round(math.sqrt(var), 2),
            "max_gradient": round(max(grad) if grad else 0.0, 3),
            "glattheit": round(smoothness, 3),      # 0=rau … 1=spiegelglatt
            "gesaettigte_zeilen": sat,
            "peak_position": self._peak_pos(kf),
            "plausibel": self._plausible(kf),
            "risiko": RISK_LEVEL.get(kf.type, RISK_LEVEL["generic"]),
        }

    def _gradients(self, kf: Kennfeld) -> List[float]:
        out = []
        for row in _rows(kf):
            for a, b in zip(row, row[1:]):
                out.append(abs(b - a))
        return out

    def _smoothness(self, kf: Kennfeld) -> float:
        """Krümmungsbasierte Glätte: 1.0 = linear/wie mit dem Lineal,
        gegen 0 bei Sprüngen und Zacken (2. Differenz)."""
        d2 = []
        for row in _rows(kf):
            for a, b, c in zip(row, row[1:], row[2:]):
                d2.append(abs(c - 2 * b + a))
        if not d2:
            return 1.0
        span = max(1.0, kf.zmax() - kf.zmin())
        mean_d2 = sum(d2) / len(d2)
        return 1.0 / (1.0 + mean_d2 / (0.05 * span))

    def _saturation_rows(self, kf: Kennfeld) -> List[Tuple[float, float]]:
        """Y-Zeilen, die über 60 % konstant bleiben (klassische Begrenzer)."""
        out = []
        span = max(1.0, kf.zmax() - kf.zmin())
        labels = kf.y_axis or [kf.x_axis[0] if kf.x_axis else 0]
        for y, row in zip(labels, _rows(kf)):
            flat_runs = sum(1 for a, b in zip(row, row[1:])
                            if abs(b - a) < span * 0.01)
            if flat_runs >= len(row) * 0.6:
                out.append((y, kf.zmax()))
        return [(round(y, 1), v) for y, v in out]

    def _peak_pos(self, kf: Kennfeld) -> Tuple[float, float]:
        best = None
        labels_y = kf.y_axis or [0]
        for iy, (y, row) in enumerate(zip(labels_y, _rows(kf))):
            for ix, v in enumerate(row):
                if best is None or v > best[2]:
                    best = (kf.x_axis[ix], y, v)
        if not best:
            return (0, 0)
        return (round(best[0], 1), round(best[1], 1))

    def _plausible(self, kf: Kennfeld) -> bool:
        lo, hi = PLausibility_lo_hi(kf.type)
        return all(lo <= v <= hi for v in kf.z_flat)

    def narrative(self, kf: Kennfeld) -> str:
        m = self.metrics(kf)
        lines = [
            f"Kennfeld {m['name']} – Analyse",
            f"  Typ           {m['typ']}  (Risiko: {m['risiko']})",
            f"  Wertebereich  {m['bereich'][0]:g} … {m['bereich'][1]:g}"
            f" (Mittel {m['mittelwert']:g}, σ {m['stdabw']:g})",
            f"  Peak bei      X={m['peak_position'][0]:g}"
            + (f", Y={m['peak_position'][1]:g}" if kf.is_2d else ""),
            f"  Glattheit     {m['glattheit'] * 100:.0f} % "
            + ("(ordentlich)" if m['glattheit'] > 0.7 else "(holprig → glätten!)"),
            f"  Steilster Sprung {m['max_gradient']:g} je Achsschritt",
        ]
        if m["gesaettigte_zeilen"]:
            lines.append(f"  Sättigung     {len(m['gesaettigte_zeilen'])} Zeile(n) "
                         "auf Begrenzer-Niveau "
                         f"({', '.join(f'Y={y}' for y, _ in m['gesaettigte_zeilen'])})")
        lines.append(f"  Plausibel     {'ja' if m['plausibel'] else
                                  'NEIN – Werte außerhalb der Typ-Grenzen!'}")
        from .referenz import vergleichs_zeile
        ref = vergleichs_zeile(kf)
        if ref:
            lines.append(ref)
        return "\n".join(lines)


def PLausibility_lo_hi(z_type: str) -> Tuple[float, float]:
    from .maps import PLAUSIBILITY
    lo, hi = PLAUSIBILITY.get(z_type, PLAUSIBILITY["generic"])
    return lo, hi


# ---------------------------------------------------------------- suggestions


GOALS = ("smooth", "power", "economy", "shift_peak")


class Frisur:
    """Eine konkrete Änderung mit Begründung."""

    def __init__(self, original: Kennfeld, tuned: Kennfeld, kurzel: str,
                 beschreibung: str, risiko_pct: float) -> None:
        self.original = original
        self.kf = tuned
        self.kurzel = kurzel
        self.beschreibung = beschreibung
        self.risiko_pct = risiko_pct
        self.changed_cells = 0

    def finish(self) -> "Frisur":
        self.changed_cells = sum(
            1 for r0, r1 in zip(self.original.z, self.kf.z)
            for a, b in zip(r0, r1) if abs(a - b) > 1e-9)
        return self


class Advisor:
    """Erzeugt Frisur-Vorschläge. Lokal, deterministisch, geklemmt."""

    #: strength 0..1 skaliert die Änderungen; harter Deckel je Typ
    HARD_CAP_PCT = {
        "ignition_advance": 10,
        "boost_target": 12,
        "injection_quantity": 15,
        "generic": 10,
    }

    def suggest(self, kf: Kennfeld, goal: str, strength: float = 0.5
                ) -> Frisur:
        if goal not in GOALS:
            raise ValueError(f"Unbekanntes Ziel {goal!r} ({GOALS})")
        strength = max(0.0, min(1.0, strength))
        cap_pct = self.HARD_CAP_PCT.get(kf.type, 10)
        cap = 1.0 + (cap_pct / 100.0) * strength

        if goal == "smooth":
            out = kf.copy().smooth(passes=1)
            return Frisur(kf, out, "smooth",
                          "3×3-Glättung gegen holprige Sprünge "
                          "(Laufeigenschaften, Klopfsauberkeit)", 2).finish()

        if goal == "power":
            out = kf.copy()
            hi_y = (out.y_axis[-1] if out.is_2d and out.y_axis
                    else (out.y_axis[0] if out.y_axis else 0))
            # obere Last-/Drehzahlregion anheben, untere unangetastet
            def rich(x, y, v):
                if out.is_2d:
                    return y >= hi_y * 0.6
                return x >= out.x_axis[-1] * 0.5
            for iy, y in enumerate(out.y_axis or [0]):
                for ix, x in enumerate(out.x_axis):
                    if rich(x, y, out.z[iy][ix]):
                        out.z[iy][ix] = clamp_z(out.type, out.z[iy][ix] * cap)
            return Frisur(kf, out, "power",
                         f"Obere Lastregion um bis zu {cap_pct * strength:.0f} % "
                         "angehoben (Risiko: Wärme, Klopfgrenze) – "
                         "Klopfsensorik & AFR beobachten!",
                         40 + 40 * strength).finish()

        if goal == "economy":
            out = kf.copy()
            for iy, y in enumerate(out.y_axis or [0]):
                for ix, x in enumerate(out.x_axis):
                    # Anfettungs-/Leistungsbereich absenken
                    if out.z[iy][ix] >= out.zmax() * 0.8:
                        out.z[iy][ix] = clamp_z(
                            out.type, out.z[iy][ix] / (1.0 + 0.08 * strength))
            return Frisur(kf, out, "economy",
                          "Spitzenlast-Werte um bis zu 8 % gesenkt "
                          "(Verbrauch/Abgas) – Leistungseinbruch möglich",
                          15 + 15 * strength).finish()

        if goal == "shift_peak":
            out = kf.copy()
            orig = kf.copy()
            peak_x, _ = Analyzer()._peak_pos(out)
            x_span = out.x_axis[-1] - out.x_axis[0] if out.x_axis else 0.0
            for iy in range(len(out.z)):
                for ix in range(len(out.x_axis) - 1):
                    x = out.x_axis[ix]
                    if abs(x - peak_x) <= x_span * 0.15:
                        # Werte in Peak-Nähe Richtung Nachbarpunkt ziehen
                        out.z[iy][ix] = clamp_z(
                            out.type, (orig.z[iy][ix] + orig.z[iy][ix + 1]) / 2.0)
            return Frisur(kf, out, "shift_peak",
                          f"Peak (X={peak_x:g}) verbreitert Richtung "
                          "höhere Drehzahl – Drehmomentband glätten",
                          20).finish()

        raise AssertionError


# ---------------------------------------------------------------- LLM hook


def llm_explain(kf: Kennfeld, frisur: Optional[Frisur] = None,
                model: str = "qwen2.5:7b", url: str = "http://127.0.0.1:11434"
                ) -> Optional[str]:
    """Optional: Erklärung über ein lokales Ollama-Modell.

    Läuft kein Ollama, wird None zurückgegeben – offline fällt nichts aus.
    """
    base = Analyzer().metrics(kf)
    prompt = (
        "Du bist ECU-Kalibrierer. Erkläre kurz (max 5 Sätze, Deutsch), "
        "was diese Kennfeld-Metriken für die Motorarbeit bedeuten und "
        "welche Vorsicht beim Tuning nötig ist:\n"
        + json.dumps(base, default=str)
        + ("\nGeplante Änderung: " + frisur.beschreibung if frisur else "")
    )
    body = json.dumps({
        "model": model, "prompt": prompt, "stream": False,
        "options": {"temperature": 0.3},
    }).encode()
    try:
        req = urllib.request.Request(url + "/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode())
            return (data.get("response") or "").strip() or None
    except Exception:
        return None
