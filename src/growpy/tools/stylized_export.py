"""Stylized low-poly export profile: a growth JSON becomes a flat-shaded tree mesh (PLY, vertex colours).

    growpy-stylized-export <growth.json> --species european_beech --out <dir> [--seed 1]

Branches are thinned and simplified, tubes get 3-5 sides, and the foliage is rebuilt from reference
shapes instead of the Grove twigs: one opaque leaf polygon per broadleaf species, capsule-shaped
sprays along the branches for spruce and silver fir, rounded pads for Scots pine. Only the look is
stylized; height and DBH stay those of the growth file. Output is Z up in metres (Blender, glTF
convention), unwelded flat-shaded triangles with one colour per face, so a toon material reads
``Col`` directly. Hub: 05-PRESENTATION-TIER/stylized-lite-tier-plan-2026-12 (mobile tier).
"""

from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from growpy.tools import stylized_shapes as shapes


@dataclass(frozen=True)
class Profile:
    kind: str  # broadleaf | spray | pad
    max_order: int  # deepest branch hierarchy kept as tubes
    sides: int
    min_radius: float  # m, floor so thin twigs stay visible
    leaf_budget: int  # leaves, sprays or pads for a 15 m tree (scaled with height)
    foliage_size: float  # m at 15 m height
    inner_clear: float  # no foliage closer than this share of crown radius to the trunk axis
    crown_base: float  # share of tree height below which no foliage is placed
    spray_z: float = -0.45  # vertical share of a spray direction: negative droops (spruce), positive turns the tips up (fir)


PROFILES = {
    "european_beech": Profile("broadleaf", 3, 4, 0.02, 1400, 0.55, 0.30, 0.25),
    "european_oak": Profile("broadleaf", 3, 4, 0.02, 1100, 0.60, 0.25, 0.30),
    "sycamore_maple": Profile("broadleaf", 3, 4, 0.02, 1100, 0.62, 0.25, 0.30),
    "norway_spruce": Profile("spray", 2, 5, 0.02, 1500, 0.85, 0.0, 0.08),
    "silver_fir": Profile("spray", 2, 5, 0.02, 1500, 0.85, 0.0, 0.08, spray_z=0.5),
    "scots_pine": Profile("pad", 2, 5, 0.02, 120, 1.25, 0.0, 0.10),
}
FILE_SPECIES = {  # growth file prefix -> profile key
    "european_beech": "european_beech", "european_oak": "european_oak", "sycamore_maple": "sycamore_maple",
    "norway_spruce": "norway_spruce", "silver_fir": "silver_fir", "scots_pine": "scots_pine",
}


def srgb(h: str) -> np.ndarray:
    c = np.array([int(h.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)])
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


class Mesh:
    """Unwelded triangles with one linear RGB colour per face."""

    def __init__(self):
        self.tris: list[np.ndarray] = []
        self.cols: list[np.ndarray] = []

    def add(self, tri: np.ndarray, col: np.ndarray) -> None:
        self.tris.append(tri)
        self.cols.append(np.broadcast_to(col, (len(tri), 3)))

    def arrays(self) -> tuple[np.ndarray, np.ndarray]:
        return np.concatenate(self.tris), np.concatenate(self.cols)  # (n,3,3), (n,3)

    def write_ply(self, path: Path) -> None:
        tri, col = self.arrays()
        v = tri.reshape(-1, 3)
        c = np.repeat(np.clip(col, 0, 1), 3, axis=0)
        c8 = np.round((np.where(c <= 0.0031308, c * 12.92, 1.055 * np.maximum(c, 1e-9) ** (1 / 2.4) - 0.055)) * 255).astype(int)
        n = len(tri)
        with path.open("w", encoding="ascii") as f:
            f.write("ply\nformat ascii 1.0\n")
            f.write(f"element vertex {len(v)}\nproperty float x\nproperty float y\nproperty float z\n")
            f.write("property uchar red\nproperty uchar green\nproperty uchar blue\n")
            f.write(f"element face {n}\nproperty list uchar int vertex_indices\nend_header\n")
            for p, k in zip(v, c8, strict=True):
                f.write(f"{p[0]:.4f} {p[1]:.4f} {p[2]:.4f} {k[0]} {k[1]} {k[2]}\n")
            for i in range(n):
                f.write(f"3 {3 * i} {3 * i + 1} {3 * i + 2}\n")


# ---------------------------------------------------------------- growth file
def load_growth(path: Path) -> dict:
    d = json.loads(path.read_text(encoding="utf-8"))
    pos = np.asarray(d["points"]["positions"], float)
    pos = np.stack([pos[:, 0], -pos[:, 2], pos[:, 1]], 1)  # Y up -> Z up
    lines = [np.asarray(ln, int) for ln in d["primitives"]["points"]]
    at = d["primitives"]["attributes"]
    return dict(
        pos=pos, lines=lines,
        number=np.asarray(at["branchNumber"]["values"], int),
        parent=np.asarray(at["branchParentNumber"]["values"], int),
        order=np.asarray(at["branchHierarchyNumber"]["values"], int),
    )


def pipe_radii(g: dict, dbh_cm: float) -> np.ndarray:
    """Radius at the base of every branch from the pipe model: area proportional to the tips above."""
    number, parent = g["number"], g["parent"]
    idx = {int(n): i for i, n in enumerate(number)}
    tips = np.ones(len(number))
    has_child = np.zeros(len(number), bool)
    for i in range(len(number) - 1, -1, -1):
        p = idx.get(int(parent[i]))
        if p is not None and p != i:
            has_child[p] = True
    tips = np.where(has_child, 0.0, 1.0)
    for i in range(len(number) - 1, -1, -1):
        p = idx.get(int(parent[i]))
        if p is not None and p != i:
            tips[p] += tips[i]
    root = int(np.argmax(tips))
    k = (dbh_cm / 200.0 * 1.1) / math.sqrt(max(tips[root], 1.0))
    return k * np.sqrt(np.maximum(tips, 1.0))


def douglas_peucker(p: np.ndarray, tol: float) -> np.ndarray:
    keep = np.zeros(len(p), bool)
    keep[[0, -1]] = True
    stack = [(0, len(p) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        ab = p[b] - p[a]
        L2 = float(ab @ ab)
        seg = p[a + 1:b] - p[a]
        t = np.clip(seg @ ab / L2, 0, 1) if L2 > 1e-12 else np.zeros(len(seg))
        d = np.linalg.norm(seg - np.outer(t, ab), axis=1)
        i = int(np.argmax(d))
        if d[i] > tol:
            keep[a + 1 + i] = True
            stack += [(a, a + 1 + i), (a + 1 + i, b)]
    return np.flatnonzero(keep)


# ---------------------------------------------------------------- geometry
def tube(mesh: Mesh, pts: np.ndarray, radii: np.ndarray, sides: int, col: np.ndarray) -> None:
    prev = None
    for i, (p, r) in enumerate(zip(pts, radii, strict=True)):
        a = pts[min(i + 1, len(pts) - 1)] - pts[max(i - 1, 0)]
        a = a / (np.linalg.norm(a) or 1.0)
        u = np.cross(a, [0, 0, 1.0])
        if np.linalg.norm(u) < 1e-3:
            u = np.array([1.0, 0, 0])
        u /= np.linalg.norm(u)
        v = np.cross(a, u)
        ang = 2 * math.pi * np.arange(sides) / sides
        ring = p + r * (np.outer(np.cos(ang), u) + np.outer(np.sin(ang), v))
        if prev is not None:
            for k in range(sides):
                k2 = (k + 1) % sides
                mesh.add(np.array([[prev[k], prev[k2], ring[k2]], [prev[k], ring[k2], ring[k]]]), col)
        prev = ring


def polygon_tris(outline: np.ndarray, origin: np.ndarray, x_axis: np.ndarray, y_axis: np.ndarray, size: float) -> np.ndarray:
    """Fan around the centroid (the outlines are star-shaped); outline in leaf coordinates."""
    P = origin + size * (np.outer(outline[:, 0], x_axis) + np.outer(outline[:, 1], y_axis))
    c = P.mean(0)
    n = len(P)
    return np.array([[c, P[i], P[(i + 1) % n]] for i in range(n)])


def unit(v: np.ndarray) -> np.ndarray:
    return v / (np.linalg.norm(v) or 1.0)


# ---------------------------------------------------------------- tree
def reduce_closed(outline: np.ndarray, target: int) -> np.ndarray:
    """Douglas-Peucker on a closed outline (split at its lowest and highest point) down to about ``target`` vertices."""
    if len(outline) <= target:
        return outline
    k0, k1 = int(np.argmin(outline[:, 1])), int(np.argmax(outline[:, 1]))
    if k0 > k1:
        outline = np.roll(outline, -k0, axis=0)
        k1 = (k1 - k0) % len(outline)
        k0 = 0
    a = outline[k0:k1 + 1]
    b = np.vstack([outline[k1:], outline[:k0 + 1]]) if k0 else outline[k1:]
    b = np.vstack([b, outline[:1]]) if k0 == 0 else b
    lo, hi, best = 0.0, 0.5, outline
    for _ in range(25):
        mid = (lo + hi) / 2
        r = np.vstack([a[douglas_peucker(a, mid)][:-1], b[douglas_peucker(b, mid)][:-1]])
        if len(r) > target:
            lo = mid
        else:
            hi, best = mid, r
    return best


def build(g: dict, species: str, dbh_cm: float, seed: int = 1, tri_budget: int = 15000) -> tuple[Mesh, dict]:
    prof, pal = PROFILES[species], shapes.PALETTES[species]
    rng = np.random.default_rng(seed)
    pos, lines, order = g["pos"], g["lines"], g["order"]
    H = float(pos[:, 2].max() - pos[:, 2].min())
    scale = H / 15.0
    base_r = pipe_radii(g, dbh_cm)
    bark = srgb(pal["bark"])
    bark_up = srgb(pal.get("bark_upper", pal["bark"]))
    mesh = Mesh()
    anchors: list[tuple[np.ndarray, np.ndarray, int]] = []  # point, direction, branch order
    n_tubes = 0
    for bi, ln in enumerate(lines):
        o = int(order[bi])
        p = pos[ln]
        if o > prof.max_order or len(p) < 2:
            continue
        if o >= 2 and np.linalg.norm(p[-1] - p[0]) < 0.4 * scale:
            continue
        keep = douglas_peucker(p, 0.10 * scale if o == 1 else 0.14 * scale)
        q = p[keep]
        seglen = np.r_[0, np.cumsum(np.linalg.norm(np.diff(q, axis=0), axis=1))]
        s = seglen / (seglen[-1] or 1.0)
        r_end = prof.min_radius
        r = np.maximum(r_end + (max(base_r[bi], r_end) - r_end) * (1 - s) ** 1.3, prof.min_radius)
        if species == "scots_pine" and o == 1:
            half = len(q) // 2
            tube(mesh, q[: half + 1], r[: half + 1], prof.sides, bark)
            tube(mesh, q[half:], r[half:], prof.sides, bark_up)
        else:
            tube(mesh, q, r, prof.sides, bark)
        n_tubes += 1
        if o >= 2:
            for j in range(1, len(q)):
                d = unit(q[j] - q[j - 1])
                anchors.append((q[j], d, o))
            # dense anchors along the branch for conifers and twig-level broadleaves
            for t in np.linspace(0.15, 1.0, 8):
                k = int(np.searchsorted(s, t))
                k = min(max(k, 1), len(q) - 1)
                anchors.append((q[k - 1] + (q[k] - q[k - 1]) * 0.5, unit(q[k] - q[k - 1]), o))

    z0 = pos[:, 2].min()
    cb = z0 + prof.crown_base * H
    crown_r = float(np.percentile(np.hypot(pos[:, 0], pos[:, 1]), 98))
    cand = [a for a in anchors if a[0][2] >= cb and np.hypot(a[0][0], a[0][1]) >= prof.inner_clear * crown_r]
    tube_tris = len(mesh.arrays()[0])
    if prof.kind == "broadleaf":
        outline = reduce_closed(np.asarray(shapes.LEAF_OUTLINES[species]), 18)
        per_unit, per_anchor = len(outline), 3
    elif prof.kind == "spray":
        outline = reduce_closed(np.asarray(shapes.SPRAY_OUTLINE), 12)
        outline = outline * np.array([shapes.SPRAY_WIDTH_SCALE, 1.0])
        per_unit, per_anchor = len(outline), 2
    else:
        outline, per_unit, per_anchor = None, 16, 1
    units = max(30, (tri_budget - tube_tris) // per_unit)  # leaves, sprays or pads
    n_anchor = max(10, units // per_anchor)
    pick = rng.choice(len(cand), size=min(len(cand), n_anchor), replace=False) if cand else []
    foliage = [srgb(h) for h in pal["foliage"]]
    # fewer units than the reference density -> bigger units, so the crown stays closed
    size = prof.foliage_size * scale ** 0.5 * float(np.clip(math.sqrt(prof.leaf_budget * scale ** 2 / units), 0.8, 2.4))
    n_foliage = 0
    for k in pick:
        p, d, o = cand[int(k)]
        hfrac = float(np.clip((p[2] - z0) / H, 0, 1))
        out = unit(np.array([p[0], p[1], 0.0]) + 1e-6)
        if prof.kind == "broadleaf":
            for _ in range(3):
                ld = unit(0.55 * d + 0.5 * out + rng.normal(0, 0.35, 3) + np.array([0, 0, -0.5]))
                x = unit(np.cross(ld, [0, 0, 1.0]))
                if np.cross(x, ld) @ (out + [0, 0, 0.5]) < 0:
                    x = -x
                col = foliage[min(len(foliage) - 1, int(np.clip(hfrac + rng.normal(0, 0.2), 0, 0.999) * len(foliage)))]
                org = p + rng.normal(0, 0.12, 3)
                mesh.add(polygon_tris(outline, org, x, ld, size), col)
                n_foliage += 1
        elif prof.kind == "spray":
            side = unit(np.cross(d, [0, 0, 1.0]))
            for sgn in (-1, 1):
                a = math.radians(shapes.SPRAY_ANGLE_DEG)
                sd = unit(math.cos(a) * d + sgn * math.sin(a) * side + np.array([0, 0, prof.spray_z]))
                nrm = unit(np.cross(sd, side))
                if nrm[2] < 0:
                    nrm = -nrm
                x = unit(np.cross(nrm, sd))
                col = foliage[int(rng.integers(len(foliage)))]
                mesh.add(polygon_tris(outline, p, x, sd, size * shapes.SPRAY_LENGTH_SCALE), col)
                n_foliage += 1
        else:  # pad
            r0 = size * rng.uniform(0.8, 1.2)
            ring = [p + r0 * np.array([math.cos(t), math.sin(t), 0.0]) * rng.uniform(0.8, 1.1) for t in np.linspace(0, 2 * math.pi, 9)[:-1]]
            apex = p + np.array([0, 0, 0.18 * r0])
            col = foliage[int(rng.integers(len(foliage)))]
            for i in range(8):
                mesh.add(np.array([[ring[i], ring[(i + 1) % 8], apex]]), col)
            base = p - np.array([0, 0, 0.08 * r0])
            for i in range(8):
                mesh.add(np.array([[ring[(i + 1) % 8], ring[i], base]]), foliage[0])
            n_foliage += 1
    tri, _ = mesh.arrays()
    info = dict(species=species, height_m=round(H, 2), dbh_cm=dbh_cm, tubes=n_tubes, foliage_units=n_foliage,
                triangles=len(tri), tri_budget=tri_budget, seed=seed)
    return mesh, info


def species_from_name(name: str) -> str:
    low = name.lower()
    for k in FILE_SPECIES:
        if low.startswith(k):
            return FILE_SPECIES[k]
    raise SystemExit(f"cannot derive the species from {name!r}; pass --species ({', '.join(PROFILES)})")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("growth", type=Path, help="*_full_growth_data.json")
    ap.add_argument("--species", choices=sorted(PROFILES), help="default: from the file name")
    ap.add_argument("--dbh-cm", type=float, help="default: from the file name (_d13cm)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--tri-budget", type=int, default=15000, help="triangles per tree, tubes included")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    species = a.species or species_from_name(a.growth.name)
    m = re.search(r"_d(\d+)cm", a.growth.name)
    dbh = a.dbh_cm or (float(m.group(1)) if m else None)
    if dbh is None:
        raise SystemExit("DBH unknown: pass --dbh-cm")
    mesh, info = build(load_growth(a.growth), species, dbh, a.seed, a.tri_budget)
    a.out.mkdir(parents=True, exist_ok=True)
    stem = a.growth.name.replace("_full_growth_data.json", "")
    mesh.write_ply(a.out / f"{stem}_stylized.ply")
    (a.out / f"{stem}_stylized.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    print(json.dumps(info))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
