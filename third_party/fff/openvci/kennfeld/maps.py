"""Kennfeld-Datenmodell: Achsen, Raster, Binärcodec (UDS), CSV/ASCII-Export.

Ein Kennfeld (characteristic map) ist entweder 1D (nur X-Achse + Kurve) oder
2D (X × Y-Raster). Über UDS werden die Felder als kompakte Binärstruktur
übertragen (u16-Werte, Big-Endian).
"""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass, field
from typing import List, Optional

#: Plausibilitätsgrenzen je Kennfeldtyp – der "Rasiermulden-Schutz":
#: jede Frisur wird auf diese Grenzen geklemmt.
PLAUSIBILITY = {
    "ignition_advance": (0, 60),       # °KW v. OT
    "boost_target": (0, 2800),         # mbar absolut
    "injection_quantity": (0, 120),   # mm³/Hub
    "rail_pressure": (200, 2200),     # bar
    "lambda_target": (800, 1470),     # λ × 1000
    "afr_target": (9, 18),            # AFR (Benzin ~9-18)
    "ve_efficiency": (0, 130),        # Füllgrad in %
    "torque_limit": (0, 6000),       # Nm
    "generic": (0, 65535),
}

#: Kilometersteine für die Risikoabschätzung: wie kritisch ist der Typ?
RISK_LEVEL = {
    "ignition_advance": "hoch – Klopfgefahr, Klopfsensorik prüfen",
    "boost_target": "hoch – Ladedruck = mechanische Belastung, AGR/Abgas Lawine",
    "injection_quantity": "hoch – Emissions- und Temperaturschutz",
    "rail_pressure": "mittel",
    "lambda_target": "hoch – Abgastemperatur, Katalysator",
    "torque_limit": "mittel – Getriebe-/Kupplungslast",
    "generic": "unbekannt",
}


def clamp_z(z_type: str, value: float) -> float:
    lo, hi = PLAUSIBILITY.get(z_type, PLAUSIBILITY["generic"])
    return max(lo, min(hi, value))


@dataclass
class Kennfeld:
    name: str
    did: int
    type: str = "generic"
    unit: str = ""
    x_label: str = "X"
    x_unit: str = ""
    y_label: str = ""
    y_unit: str = ""
    x_axis: List[float] = field(default_factory=list)
    y_axis: List[float] = field(default_factory=list)   # [] -> 1D
    z: List[List[float]] = field(default_factory=list)  # [len(y)][len(x)]
    #: erlaubte Toleranz gegenüber dem Original beim Zurückschreiben, in %
    write_tolerance_pct: float = 25.0

    # ---------------------------------------------------------------- shape

    @property
    def is_2d(self) -> bool:
        return len(self.y_axis) > 1

    @property
    def z_flat(self) -> List[float]:
        return [v for row in self.z for v in row]

    def zmax(self) -> float:
        return max(self.z_flat) if self.z_flat else 0.0

    def zmin(self) -> float:
        return min(self.z_flat) if self.z_flat else 0.0

    # ---------------------------------------------------------------- codec

    def to_bytes(self) -> bytes:
        """Binärcodec: [ver][nx][ny] x̂*u16 ŷ*u16 ẑ*u16 (row-major über Y)."""
        nx, ny = len(self.x_axis), max(1, len(self.y_axis))
        out = bytearray([0x01, nx, ny])
        for v in self.x_axis:
            out += int(round(v)).to_bytes(2, "big")
        for v in (self.y_axis or [0]):
            out += int(round(v)).to_bytes(2, "big")
        for row in self.z:
            for v in row:
                out += int(round(v)).to_bytes(2, "big")
        return bytes(out)

    @classmethod
    def from_bytes(cls, did: int, name: str, data: bytes) -> "Kennfeld":
        if len(data) < 4 or data[0] != 0x01:
            raise ValueError("Unbekanntes Kennfeld-Format")
        nx, ny = data[1], data[2]
        need = 3 + 2 * (nx + ny + nx * ny)
        if len(data) < need:
            raise ValueError(f"Kennfeld zu kurz: {len(data)} < {need}")
        off = 3
        x_axis = [int.from_bytes(data[off + 2 * i:off + 2 * i + 2], "big")
                  for i in range(nx)]
        off += 2 * nx
        y_axis = [int.from_bytes(data[off + 2 * i:off + 2 * i + 2], "big")
                  for i in range(ny)]
        off += 2 * ny
        z = []
        for _r in range(ny):
            row = [int.from_bytes(data[off + 2 * i:off + 2 * i + 2], "big")
                   for i in range(nx)]
            off += 2 * nx
            z.append(row)
        if ny == 1:
            y_axis = []
        return cls(name=name, did=did, x_axis=x_axis, y_axis=y_axis, z=z)

    def to_json_dict(self) -> dict:
        return {
            "name": self.name, "did": f"0x{self.did:04X}", "type": self.type,
            "unit": self.unit, "x_label": self.x_label, "x_unit": self.x_unit,
            "y_label": self.y_label, "y_unit": self.y_unit,
            "x_axis": self.x_axis, "y_axis": self.y_axis, "z": self.z,
        }

    @classmethod
    def from_json_dict(cls, d: dict, base: Optional["Kennfeld"] = None
                       ) -> "Kennfeld":
        kf = cls(name=d.get("name") or (base.name if base else "?"),
                 did=int(str(d.get("did", "0x0")), 0) or (base.did if base else 0),
                 type=d.get("type") or (base.type if base else "generic"),
                 unit=d.get("unit") or (base.unit if base else ""),
                 x_label=d.get("x_label") or (base.x_label if base else "X"),
                 x_unit=d.get("x_unit") or (base.x_unit if base else ""),
                 y_label=d.get("y_label") or (base.y_label if base else ""),
                 y_unit=d.get("y_unit") or (base.y_unit if base else ""),
                 x_axis=d.get("x_axis") or (base.x_axis if base else []),
                 y_axis=d.get("y_axis") if d.get("y_axis") is not None
                        else (base.y_axis if base else []),
                 z=d.get("z") or (base.z if base else []),
                 write_tolerance_pct=d.get("write_tolerance_pct",
                                           base.write_tolerance_pct if base else 25.0))
        return kf

    # ---------------------------------------------------------------- apply

    def copy(self) -> "Kennfeld":
        import copy as _copy
        return _copy.deepcopy(self)

    def scale(self, factor: float, only_where=None) -> "Kennfeld":
        """Alle Werte × Faktor (klemmt auf Plausibilität). `only_where`
        (optional): callable(x, y, value) -> bool."""
        for iy, y in enumerate(self.y_axis or [0]):
            for ix, x in enumerate(self.x_axis):
                if only_where and not only_where(x, y, self.z[iy][ix]):
                    continue
                self.z[iy][ix] = clamp_z(self.type, self.z[iy][ix] * factor)
        return self

    def offset(self, delta: float, only_where=None) -> "Kennfeld":
        for iy, y in enumerate(self.y_axis or [0]):
            for ix, x in enumerate(self.x_axis):
                if only_where and not only_where(x, y, self.z[iy][ix]):
                    continue
                self.z[iy][ix] = clamp_z(self.type, self.z[iy][ix] + delta)
        return self

    def smooth(self, passes: int = 1) -> "Kennfeld":
        """3×3-Glättung (Separierbarkeit: erst Zeilen, dann Spalten)."""
        for _ in range(passes):
            z = [row[:] for row in self.z]
            ny = len(z)
            for iy in range(ny):
                nx = len(z[iy])
                for ix in range(nx):
                    lo_x = max(0, ix - 1)
                    hi_x = min(nx - 1, ix + 1)
                    lo_y = max(0, iy - 1)
                    hi_y = min(ny - 1, iy + 1)
                    s, n = 0.0, 0
                    for jy in range(lo_y, hi_y + 1):
                        for jx in range(lo_x, hi_x + 1):
                            s += self.z[jy][jx]
                            n += 1
                    z[iy][ix] = clamp_z(self.type, s / n)
            self.z = z
        return self

    def max_abs_diff(self, other: "Kennfeld") -> float:
        if len(self.z) != len(other.z):
            return math.inf
        diff = 0.0
        for r1, r2 in zip(self.z, other.z):
            for v1, v2 in zip(r1, r2):
                diff = max(diff, abs(v1 - v2))
        return diff

    def within_tolerance(self, other: "Kennfeld") -> bool:
        span = max(1.0, self.zmax() - self.zmin())
        return self.max_abs_diff(other) <= span * self.write_tolerance_pct / 100.0

    # ---------------------------------------------------------------- render

    HEAT = " ·░▒▓█"

    def _heat(self, v: float) -> str:
        if self.zmax() == self.zmin():
            return self.HEAT[2]
        t = (v - self.zmin()) / (self.zmax() - self.zmin())
        return self.HEAT[min(4, int(t * 4.999))]

    def ascii(self, show_values: bool = False) -> str:
        out = [f"{self.name}  (DID 0x{self.did:04X}, Typ {self.type},"
               f" [{self.zmin():g} … {self.zmax():g}] {self.unit})"]
        if self.is_2d:
            out.append(f"  Y: {self.y_label} [{self.y_unit}] \\ X: "
                       f"{self.x_label} [{self.x_unit}]")
        else:
            out.append(f"  {self.x_label} [{self.x_unit}] → Werte [{self.unit}]")
        head = "".join(f"{x:>7g}" for x in self.x_axis)
        out.append("        " + head + ("" if show_values else "   (Heat)"))
        rows = self.z if self.is_2d else [self.z[0]]
        ylabels = self.y_axis if self.is_2d else [self.y_axis[0] if self.y_axis else 0]
        for iy, (y, row) in enumerate(zip(ylabels, rows)):
            cells = "".join(f"{v:>7g}" for v in row)
            heat = "".join(self._heat(v) for v in row)
            line = f"{y:>7g} " + cells
            if not show_values:
                line += "  " + heat
            out.append(line)
        return "\n".join(out)

    def to_csv(self) -> str:
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        if self.is_2d:
            w.writerow([f"{self.y_label}/{self.x_label}"] +
                       [f"{x} {self.x_unit}" for x in self.x_axis])
            for y, row in zip(self.y_axis, self.z):
                w.writerow([f"{y} {self.y_unit}"] + row)
        else:
            w.writerow([f"{self.x_label} [{self.x_unit}]",
                        f"Wert [{self.unit}]"])
            for x, v in zip(self.x_axis, self.z[0]):
                w.writerow([x, v])
        return buf.getvalue()
