"""Measured stem at 1.3 m of every tree library mesh: the trunk-DBH shader's A and foot radius.

The trunk-DBH master narrows a stem by k = D / (A x scale), so the shown stem is the
mesh's own stem width x D / A. A must therefore be the mesh's stem width at 1.3 m, read
off the mesh geometry, not a DBH label of the growth that made it (E206 item 16-19:
``DT_TreeLibrary.DBH`` had been copied from the r46 table and was off by up to 50 %).

The width is the one the database holds, a tape's: girth of the section's convex hull / pi
(both inventories were taped, E206 item 29). The Grove bark profile is not round: x / y
calipers, used until 2026-12-23, read 3.5 % more than the tape; an equal-area circle reads
6.3 % less.

``data/input/stem_width_1p3m.csv`` holds one row per skeletal mesh, written by
``growpy-tree-catalog widths`` from ``ue_scripts/measure_stem_sections.py``'s dump:

- ``width_cm``: the tape width; ``min_cm`` / ``max_cm``: narrowest and widest view.
- ``uv2_y``: the stem's UV2.y there (PVE's PointScale / MaxPointScale). A stem in normal
  offset mode moves by (k - 1) x UV2.y x TrunkFootR x A / 2, so it follows the database
  width exactly at 1.3 m only with TrunkFootR = 1 / UV2.y (:attr:`StemWidth.foot_r`).
- ``triangles`` / ``bones``: the measured mesh's registry tags. A re-export changes them,
  a new material does not, so a row of an older export is told apart.

A mesh without a row, or with a row of an older export, is an error, never a default: the
table build stops.
"""

import csv
import json
import math
import re
import statistics
from dataclasses import dataclass
from pathlib import Path

import numpy as np

STEM_WIDTHS = Path("data/input/stem_width_1p3m.csv")
COLUMNS = (
    "mesh",
    "width_cm",
    "min_cm",
    "max_cm",
    "uv2_y",
    "triangles",
    "bones",
    "measured_on",
    "source",
)
MIN_CM, MAX_CM = 0.5, 300.0
TREE_MESH = re.compile(r"SK_\w+_r\d+_h\d+m")  # not a leaf-off or dead copy


BAND_CM = (120, 140)  # sections whose median is the width at 1.3 m
WHORL = 1.32  # widest / narrowest view above which branches are joined to the stem


class MissingStemWidth(KeyError):
    """A library mesh has no measured stem width, or one of an older export."""


def section_widths(points) -> tuple[float, float, float]:
    """(tape width, narrowest view, widest view) of a stem section's (x, y) points."""
    from scipy.spatial import ConvexHull

    hull = ConvexHull(np.asarray(points, dtype=float))
    corners = hull.points[hull.vertices]
    bearings = np.radians(np.arange(180.0))
    across = corners @ np.stack([np.cos(bearings), np.sin(bearings)])
    views = np.ptp(across, axis=0)
    # in 2-D scipy's "area" is the perimeter
    return float(hull.area / math.pi), float(views.min()), float(views.max())


def follow_stem(sections: dict[str, list[dict]]) -> dict[int, dict]:
    """The stem's piece per height, followed upward from the widest piece at the foot.

    A piece counts when it is about as wide as the one below and lies near it; whorls
    (branches joined round the stem) are skipped.
    """
    heights = sorted(int(h) for h in sections)

    def measured(piece):
        width, narrow, wide = section_widths(piece["points"])
        centre = np.mean(piece["points"], axis=0)
        return {**piece, "width": width, "min": narrow, "max": wide, "centre": centre}

    foot = [measured(p) for p in sections[str(heights[0])]]
    if not foot:
        return {}
    centre, width = max(foot, key=lambda p: p["min"])["centre"], None
    below = heights[0]
    stem = {}
    for h in heights[1:]:
        near = []
        lean = max(5.0, 0.5 * (h - below))  # birch stems lean 23 cm over 50 cm
        for piece in map(measured, sections[str(h)]):
            off = float(np.hypot(*(piece["centre"] - centre)))
            fits = width is None or 0.8 * width <= piece["width"] <= 1.12 * width
            round_enough = piece["max"] <= WHORL * piece["min"]
            if fits and round_enough and off <= 0.5 * piece["width"] + lean:
                near.append((off, piece))
        if near:
            stem[h] = min(near, key=lambda n: n[0])[1]
            centre, width, below = stem[h]["centre"], stem[h]["width"], h
    return stem


@dataclass(frozen=True)
class StemWidth:
    """One mesh's stem at 1.3 m: tape width, narrowest and widest view (cm), UV2.y."""

    mesh: str
    width_cm: float
    min_cm: float
    max_cm: float
    uv2_y: float
    triangles: int
    bones: int
    measured_on: str
    source: str

    def __post_init__(self) -> None:
        if not self.mesh.startswith("SK_"):
            raise ValueError(
                f"stem width row names a skeletal mesh (SK_...), got {self.mesh!r}"
            )
        for name in ("width_cm", "min_cm", "max_cm"):
            v = getattr(self, name)
            if not (
                isinstance(v, float) and math.isfinite(v) and MIN_CM <= v <= MAX_CM
            ):
                raise ValueError(
                    f"{self.mesh}: {name} {v!r} outside {MIN_CM}-{MAX_CM} cm"
                )
        if not self.min_cm <= self.width_cm <= self.max_cm:
            raise ValueError(
                f"{self.mesh}: width_cm {self.width_cm} is not between min_cm"
                f" {self.min_cm} and max_cm {self.max_cm}"
            )
        if not 0.0 < self.uv2_y <= 1.0:
            raise ValueError(f"{self.mesh}: uv2_y {self.uv2_y!r} outside (0, 1]")
        if self.triangles <= 0 or self.bones <= 0:
            raise ValueError(f"{self.mesh}: triangles and bones must be positive")
        if not self.measured_on or not self.source:
            raise ValueError(f"{self.mesh}: measured_on and source are required")

    @classmethod
    def from_sections(
        cls, mesh: str, record: dict, measured_on: str, source: str
    ) -> "StemWidth":
        """The row of one mesh of ``measure_stem_sections.py``'s dump."""
        low, high = BAND_CM
        stem = follow_stem(record["sections"])
        band = [p for h, p in stem.items() if low <= h <= high]
        if not band:
            raise ValueError(f"{mesh}: no stem section between {low} and {high} cm")

        def median(key, digits):
            return round(statistics.median(float(p[key]) for p in band), digits)

        return cls(
            mesh,
            median("width", 2),
            median("min", 2),
            median("max", 2),
            median("uv2_y", 4),
            record["tags"]["Triangles"],
            record["tags"]["Bones"],
            measured_on,
            source,
        )

    @property
    def foot_r(self) -> float:
        """The bark instance's TrunkFootR in normal offset mode (A = width_cm)."""
        return 1.0 / self.uv2_y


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
                    float(r["width_cm"]),
                    float(r["min_cm"]),
                    float(r["max_cm"]),
                    float(r["uv2_y"]),
                    int(r["triangles"]),
                    int(r["bones"]),
                    r["measured_on"],
                    r["source"],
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
                        f"{r.min_cm:.2f}",
                        f"{r.max_cm:.2f}",
                        f"{r.uv2_y:.4f}",
                        r.triangles,
                        r.bones,
                        r.measured_on,
                        r.source,
                    ]
                )

    def row(self, mesh: str, tags: tuple[int, int] | None = None) -> StemWidth:
        """The measured stem of a skeletal mesh; a missing or outdated row raises.

        ``tags``: the mesh's (triangles, bones) now; None when it is not exported yet.
        """
        row = self.rows.get(mesh)
        if row is None:
            why = f"no measured stem width for {mesh}"
        elif tags is not None and tags != (row.triangles, row.bones):
            why = (
                f"{mesh} was re-exported after its stem was measured on"
                f" {row.measured_on}: (triangles, bones) {tags}, measured"
                f" {(row.triangles, row.bones)}"
            )
        else:
            return row
        raise MissingStemWidth(
            f"{why}; run ue_scripts/measure_stem_sections.py in the editor, then"
            " growpy-tree-catalog widths <dump>"
        )

    def updated(self, dump: Path, measured_on: str, source: str) -> "StemWidths":
        """These rows with every summer tree of a section dump measured anew."""
        data = json.loads(Path(dump).read_text(encoding="utf-8"))
        if data["failed"]:
            raise ValueError(f"{dump}: failed meshes {sorted(data['failed'])}")
        rows = dict(self.rows)
        for path, record in data["meshes"].items():
            name = path.rsplit("/", 1)[1]
            if TREE_MESH.fullmatch(name):
                rows[name] = StemWidth.from_sections(name, record, measured_on, source)
        return StemWidths(rows)
