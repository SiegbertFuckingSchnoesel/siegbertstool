"""Kennfeld-Detektor: findet Achs- und Kartenkandidaten in Binär-Dumps.

Typischer Anwendungsfall: ein ECU-Speicherauszug (z. B. via UDS 0x23
ReadMemoryByAddress, Flashdump, ODX-Ablauf) liegt als Bytes vor – der
Detektor sucht:

* monoton steigende u16-Sequenzen (Kennzahlen-Achsen: Drehzahl, Last, ...)
* benachbarte Rasterblöcke (Z-Werte) mit plausibler Statistik

Das ist bewusst eine Heuristik ("KI light"): Monotonie + Stetigkeit +
Werteband, gewichtet. Für Produktionsnutzung gehört dahinter eine
Absicherung gegen False Positives durch menschliche Sichtung.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Sequence, Tuple


@dataclass
class AxisCandidate:
    offset: int          # Byte-Offset im Dump
    values: List[int]    # u16-Werte
    score: float         # 0..1
    step_mean: float
    kind: str            # "rpm" | "load" | "generic"


@dataclass
class MapCandidate:
    offset: int
    nx: int
    ny: int
    score: float
    z_range: Tuple[float, float]


RPM_BAND = (400, 8000)
LOAD_BAND = (0, 100)


def u16s(data: bytes) -> List[int]:
    return [int.from_bytes(data[i:i + 2], "big")
            for i in range(0, len(data) - 1, 2)]


def _is_monotone(seq: Sequence[int]) -> bool:
    return all(a <= b for a, b in zip(seq, seq[1:]))


def find_axes(data: bytes, min_len: int = 6) -> List[AxisCandidate]:
    """Suche monoton steigende u16-Läufe über dem Mindestabstand."""
    vals = u16s(data)
    out: List[AxisCandidate] = []
    i = 0
    n = len(vals)
    while i < n - min_len:
        # Lauf starten
        j = i
        while j + 1 < n and vals[j] < vals[j + 1] and vals[j + 1] - vals[j] < 2000:
            j += 1
        run = vals[i:j + 1]
        if len(run) >= min_len and _is_monotone(run):
            # Ränder trimmen: ein einzelner Ausreißer-Schritt (z. B.
            # 0 -> 800) gehört nicht zur Achse und verdirbt die Bewertung
            run, lead = _trim_edges(run)
            if len(run) >= min_len:
                score, kind = _score_axis(run)
                if score > 0.45:
                    out.append(AxisCandidate(
                        offset=2 * (i + lead), values=run, score=score,
                        step_mean=(run[-1] - run[0]) / (len(run) - 1),
                        kind=kind))
            i = j + 1
        else:
            i += 1
    return out


def _trim_edges(run: List[int]) -> Tuple[List[int], int]:
    """Entfernt Randwerte mit disproportionate großen Schritten.
    Gibt (getrimmter Lauf, Anzahl entferneter Führenden) zurück."""
    def med(xs):
        xs = sorted(xs)
        return xs[len(xs) // 2] if xs else 0
    out = list(run)
    lead = 0
    while len(out) >= 4:
        steps = [b - a for a, b in zip(out, out[1:])]
        m = max(med(steps), 1)
        if steps[0] >= 2.0 * m:
            out.pop(0)
            lead += 1
        elif steps[-1] >= 2.0 * m:
            out.pop()
        else:
            break
    return out, lead


def _score_axis(run: List[int]) -> Tuple[float, str]:
    """Bewerte einen Lauf: RPM-artig (500..8000) oder lastartig (0..100)."""
    kind = "generic"
    score = 0.0
    if RPM_BAND[0] <= run[0] <= RPM_BAND[1] and RPM_BAND[0] <= run[-1] <= RPM_BAND[1]:
        kind = "rpm"
        score += 0.6
    if run[-1] <= LOAD_BAND[1] and run[-1] - run[0] <= LOAD_BAND[1]:
        kind = "load"
        score += 0.5
    # Stufen-Gleichmäßigkeit
    steps = [b - a for a, b in zip(run, run[1:])]
    if steps:
        mean = sum(steps) / len(steps)
        var = sum((s - mean) ** 2 for s in steps) / len(steps)
        if mean > 0:
            cv = (var ** 0.5) / mean
            score += max(0.0, 0.4 - cv * 0.8)
    # Länge belohnen
    score += min(0.2, len(run) / 100.0)
    return min(score, 1.0), kind


def find_maps(data: bytes) -> List[MapCandidate]:
    """Suche 2D-Rasterblöcke: für jede Achse (X) prüfen, ob dahinter ein
    (Y × X)-Block 'rasterartiger' Zahlen liegt."""
    maps: List[MapCandidate] = []
    for ax in find_axes(data):
        nx = len(ax.values)
        after = ax.offset + 2 * nx
        # Ny-Werte: Block direkt nach der Achse (und ggf. 2. Achse) bewerten
        ny_guesses = [6, 8, 10, 12, 16]
        for ny in ny_guesses:
            start = after + 2 * ny
            block = [int.from_bytes(data[start + 2 * i:start + 2 * i + 2], "big")
                     for i in range(nx * ny)]
            if len(block) < nx * ny:
                continue
            zmin, zmax = min(block), max(block)
            span = zmax - zmin
            if span <= 0 or zmax > 65535:
                continue
            # Score: Werteband + keine Wildwechsel
            wild = sum(1 for a, b in zip(block, block[1:])
                       if abs(a - b) > span * 0.35)
            calm = 1.0 - wild / max(1, len(block) - 1)
            score = 0.5 * ax.score + 0.5 * calm
            if calm > 0.55:
                maps.append(MapCandidate(offset=start, nx=nx, ny=ny,
                                         score=round(score, 3),
                                         z_range=(zmin, zmax)))
        # nur der beste Ny-Versuch pro Achse behalten
    best: dict = {}
    for m in maps:
        k = m.offset
        if k not in best or m.score > best[k].score:
            best[k] = m
    return sorted(best.values(), key=lambda m: -m.score)


def scan_dump(data: bytes) -> str:
    """Menschlicher Bericht für `openvci kennfeld scan-dump`."""
    lines = [f"Dump: {len(data)} Bytes, {len(data)//2} u16-Wörter"]
    axes = find_axes(data)
    lines.append(f"\n{len(axes)} Achs-Kandidat(en):")
    for a in axes[:12]:
        head = ", ".join(f"{v}" for v in a.values[:6])
        lines.append(f"  @0x{a.offset:04X} {a.kind:<8} Score {a.score:.2f}"
                     f"  [{head} …]  ⌀{a.step_mean:g}")
    maps = find_maps(data)
    lines.append(f"\n{len(maps)} Karten-Kandidat(en):")
    for m in maps[:12]:
        lines.append(f"  @0x{m.offset:04X} {m.nx}×{m.ny}"
                     f"  Score {m.score:.2f}  Z {m.z_range[0]}…{m.z_range[1]}")
    if not axes and not maps:
        lines.append("  nichts Verdächtiges – eher kein Kalibrierauszug.")
    return "\n".join(lines)
