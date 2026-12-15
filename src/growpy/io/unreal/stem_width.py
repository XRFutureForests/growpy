"""Measured stem width at 1.3 m of every tree library mesh: the trunk-DBH shader's A.

The trunk-DBH master narrows a stem by k = D / (A x scale), so the shown stem is the
mesh's own stem width x D / A. A must therefore be the mesh's stem width at 1.3 m, read
off the mesh geometry, not a DBH label of the growth that made it (E206 item 16-19:
``DT_TreeLibrary.DBH`` had been copied from the r46 table and was off by up to 50 %).

``data/input/stem_width_1p3m.csv`` holds one row per skeletal mesh: the mean of the two
axis calipers (x and y extent) of the stem's cross-section 1.3 m above the mesh origin
(the stem foot on the ground), measured in the editor from the source model. A mesh
without a row is an error, never a default: the table build stops.
"""

import csv
import math
from dataclasses import dataclass
from pathlib import Path

STEM_WIDTHS = Path("data/input/stem_width_1p3m.csv")
COLUMNS = ("mesh", "width_cm", "wx_cm", "wy_cm", "measured_on", "source")
MIN_CM, MAX_CM = 0.5, 300.0


class MissingStemWidth(KeyError):
    """A library mesh has no measured stem width."""


@dataclass(frozen=True)
class StemWidth:
    """One mesh's stem width at 1.3 m (cm): mean of the x and y calipers."""

    mesh: str
    wx_cm: float
    wy_cm: float
    measured_on: str
    source: str

    def __post_init__(self) -> None:
        if not self.mesh.startswith("SK_"):
            raise ValueError(
                f"stem width row names a skeletal mesh (SK_...), got {self.mesh!r}"
            )
        for name in ("wx_cm", "wy_cm"):
            v = getattr(self, name)
            if not (
                isinstance(v, float) and math.isfinite(v) and MIN_CM <= v <= MAX_CM
            ):
                raise ValueError(
                    f"{self.mesh}: {name} {v!r} outside {MIN_CM}-{MAX_CM} cm"
                )
        if not self.measured_on or not self.source:
            raise ValueError(f"{self.mesh}: measured_on and source are required")

    @property
    def width_cm(self) -> float:
        return round(0.5 * (self.wx_cm + self.wy_cm), 2)


@dataclass(frozen=True)
class StemWidths:
    """All measured stem widths, by skeletal mesh name."""

    rows: dict[str, StemWidth]

    @classmethod
    def load(cls, path: Path = STEM_WIDTHS) -> "StemWidths":
        with Path(path).open(encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            if tuple(reader.fieldnames or ()) != COLUMNS:
                raise ValueError(
                    f"{path}: columns {reader.fieldnames}, expected {list(COLUMNS)}"
                )
            rows: dict[str, StemWidth] = {}
            for r in reader:
                w = StemWidth(
                    r["mesh"],
                    float(r["wx_cm"]),
                    float(r["wy_cm"]),
                    r["measured_on"],
                    r["source"],
                )
                if abs(w.width_cm - float(r["width_cm"])) > 0.011:
                    raise ValueError(
                        f"{path}: {w.mesh} width_cm {r['width_cm']} is not the mean"
                        f" of wx and wy ({w.width_cm})"
                    )
                if w.mesh in rows:
                    raise ValueError(f"{path}: {w.mesh} listed twice")
                rows[w.mesh] = w
        return cls(rows)

    def save(self, path: Path = STEM_WIDTHS) -> None:
        with Path(path).open("w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(COLUMNS)
            for name in sorted(self.rows):
                r = self.rows[name]
                w.writerow(
                    [
                        r.mesh,
                        f"{r.width_cm:.2f}",
                        f"{r.wx_cm:.2f}",
                        f"{r.wy_cm:.2f}",
                        r.measured_on,
                        r.source,
                    ]
                )

    def width_cm(self, mesh: str) -> float:
        """The trunk-DBH shader's A for a skeletal mesh; a mesh without a row raises."""
        try:
            return self.rows[mesh].width_cm
        except KeyError:
            raise MissingStemWidth(
                f"no measured stem width for {mesh}: measure it (E206 m1_measure)"
                f" and add it to {STEM_WIDTHS}"
            ) from None
