"""Stylized low-poly export profile: a growth JSON becomes faceted-clump tree meshes with an LOD chain (PLY, face colours).

    growpy-stylized-export <growth.json> --species european_beech --out <dir> [--seed 1] [--reference ref.json]

The crown is a handful of large faceted clumps (one low-poly hull per cluster of foliage anchor points,
flat colour per clump, the look of the Quaternius Stylized Nature MegaKit and Firewatch trees) on thinned
tubes for trunk and main branches. Writes ``<stem>_LOD0.ply`` (<= 3000 triangles: clumps, trunk, main
branches and, on broadleaves, a sparse sprinkle of leaf polygons on the clump surfaces; spruce and fir get flat
tier plates that taper to a cone), ``_LOD1.ply`` (<= 600: more clumps, plates, 4-sided trunk with a radius floor)
and ``_LOD2.ply`` (<= 50: three crossed silhouette cards in three colour bands, plus trunk), plus ``<stem>_clumps.json`` with the real counts. Only the look is stylized; height and DBH stay
those of the growth file. Output is Z up in metres (Blender, glTF convention), unwelded flat-shaded
triangles with one colour per face. ``--reference`` takes the crown envelope (shape only; colours come from PALETTES) of a library
render (schema in ``load_reference``). Hub: 05-PRESENTATION-TIER/stylized-lite-tier-plan-2026-12.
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

LOD_BUDGETS = (3000, 600, 50)  # triangles per LOD0, LOD1, LOD2
ENV_TOLERANCE = 1.10  # reference envelope: half band width * this
FAR_TRUNK = (
    0.006,
    0.008,
)  # LOD1 / LOD2 trunk radius floor as a share of tree height, so the stem shows at 80 m
CARD_SHADE = (
    0.78,
    1.0,
    1.22,
)  # LOD2 card colour by height third (dark base, light top)


@dataclass(frozen=True)
class Profile:
    kind: (
        str  # broadleaf (LOD0 leaf sprinkle) | spray (tier plates) | pad (clumps only)
    )
    max_order: int  # deepest branch hierarchy kept as tubes
    sides: int
    min_radius: float  # m, floor so thin twigs stay visible
    foliage_size: float  # m at 15 m height, sprinkle polygon size
    inner_clear: float  # no foliage anchors closer than this share of crown radius to the trunk axis
    crown_base: float  # share of tree height below which no foliage is placed
    clumps_per_m: float  # LOD0 clumps per metre of crown depth
    flatten: float  # clump vertical semi-axis at most this share of its horizontal one (1 = round)
    tilt: float  # degrees: outer end of a clump goes up (+) or down (-)
    rough: float  # radial vertex jitter of a clump (0 smooth, 0.3 lumpy)
    inflate: float = 1.2  # clump size vs the extent of its points (overlap closes the crown, <1 leaves gaps)
    droop: float = 0.0  # tier plates: rim height vs centre as a share of plate radius (spruce < 0 hangs, fir > 0 lifts)
    tier_gap: float = 0.0  # tier plates: vertical spacing in m at 15 m tree height
    tip: float = 0.5  # LOD2 card: width of the top ring as a share of the measured width (cone tip < dome)
    taper: float = 0.0  # without a reference: crown radius falls linearly to (1 - taper) * its base value at the top (1 = cone)


PROFILES = {
    "european_beech": Profile(
        "broadleaf", 3, 4, 0.02, 0.55, 0.0, 0.25, 1.7, 0.85, 0, 0.05, 1.45
    ),
    "european_oak": Profile(
        "broadleaf", 3, 4, 0.02, 0.60, 0.0, 0.30, 1.4, 0.8, 0, 0.28, 1.15
    ),
    "sycamore_maple": Profile(
        "broadleaf", 3, 4, 0.02, 0.62, 0.0, 0.30, 1.5, 0.85, 0, 0.12, 1.15
    ),
    "norway_spruce": Profile(
        "spray",
        2,
        5,
        0.02,
        0.85,
        0.0,
        0.08,
        0.9,
        0.4,
        -28,
        0.10,
        1.2,
        -0.32,
        0.8,
        0.3,
        1.0,
    ),
    "silver_fir": Profile(
        "spray",
        2,
        5,
        0.02,
        0.85,
        0.0,
        0.08,
        0.8,
        0.25,
        22,
        0.08,
        1.2,
        0.28,
        0.8,
        0.3,
        1.0,
    ),
    "scots_pine": Profile("pad", 2, 5, 0.02, 1.25, 0.0, 0.45, 1.5, 0.55, 0, 0.12, 1.2),
}
FILE_SPECIES = {  # growth file prefix -> profile key
    "european_beech": "european_beech",
    "european_oak": "european_oak",
    "sycamore_maple": "sycamore_maple",
    "norway_spruce": "norway_spruce",
    "silver_fir": "silver_fir",
    "scots_pine": "scots_pine",
}


def srgb(h: str) -> np.ndarray:
    c = np.array([int(h.lstrip("#")[i : i + 2], 16) / 255 for i in (0, 2, 4)])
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

    def count(self) -> int:
        return sum(len(t) for t in self.tris)

    def write_ply(self, path: Path) -> None:
        tri, col = self.arrays()
        v = tri.reshape(-1, 3)
        c = np.repeat(np.clip(col, 0, 1), 3, axis=0)
        c8 = np.round(
            (
                np.where(
                    c <= 0.0031308,
                    c * 12.92,
                    1.055 * np.maximum(c, 1e-9) ** (1 / 2.4) - 0.055,
                )
            )
            * 255
        ).astype(int)
        n = len(tri)
        with path.open("w", encoding="ascii") as f:
            f.write("ply\nformat ascii 1.0\n")
            f.write(
                f"element vertex {len(v)}\nproperty float x\nproperty float y\nproperty float z\n"
            )
            f.write("property uchar red\nproperty uchar green\nproperty uchar blue\n")
            f.write(
                f"element face {n}\nproperty list uchar int vertex_indices\nend_header\n"
            )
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
        pos=pos,
        lines=lines,
        number=np.asarray(at["branchNumber"]["values"], int),
        parent=np.asarray(at["branchParentNumber"]["values"], int),
        order=np.asarray(at["branchHierarchyNumber"]["values"], int),
    )


def load_reference(path: Path) -> dict:
    """``{"bands":[20 floats], "crown_base_frac", "top_frac", "trunk_width_frac", "palette":{"foliage":[hex..],"bark":hex}}``.

    bands = full crown width per 5 % height band (ground to top) divided by tree height.
    ``trunk_width_frac`` is read but unused: trunk radii come from the DBH.
    """
    r = json.loads(path.read_text(encoding="utf-8"))
    if len(r["bands"]) != 20:
        raise SystemExit("reference: 'bands' needs 20 values")
    return r


def pipe_radii(g: dict, dbh_cm: float) -> np.ndarray:
    """Radius at the base of every branch from the pipe model: area proportional to the tips above."""
    number, parent = g["number"], g["parent"]
    idx = {int(n): i for i, n in enumerate(number)}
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
        seg = p[a + 1 : b] - p[a]
        t = np.clip(seg @ ab / L2, 0, 1) if L2 > 1e-12 else np.zeros(len(seg))
        d = np.linalg.norm(seg - np.outer(t, ab), axis=1)
        i = int(np.argmax(d))
        if d[i] > tol:
            keep[a + 1 + i] = True
            stack += [(a, a + 1 + i), (a + 1 + i, b)]
    return np.flatnonzero(keep)


# ---------------------------------------------------------------- geometry
def tube(
    mesh: Mesh, pts: np.ndarray, radii: np.ndarray, sides: int, col: np.ndarray
) -> None:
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
                mesh.add(
                    np.array(
                        [[prev[k], prev[k2], ring[k2]], [prev[k], ring[k2], ring[k]]]
                    ),
                    col,
                )
        prev = ring


def polygon_tris(
    outline: np.ndarray,
    origin: np.ndarray,
    x_axis: np.ndarray,
    y_axis: np.ndarray,
    size: float,
) -> np.ndarray:
    """Fan around the centroid (the outlines are star-shaped); outline in leaf coordinates."""
    P = origin + size * (
        np.outer(outline[:, 0], x_axis) + np.outer(outline[:, 1], y_axis)
    )
    c = P.mean(0)
    n = len(P)
    return np.array([[c, P[i], P[(i + 1) % n]] for i in range(n)])


def unit(v: np.ndarray) -> np.ndarray:
    return v / (np.linalg.norm(v) or 1.0)


def reduce_closed(outline: np.ndarray, target: int) -> np.ndarray:
    """Douglas-Peucker on a closed outline (split at its lowest and highest point) down to about ``target`` vertices."""
    if len(outline) <= target:
        return outline
    k0, k1 = int(np.argmin(outline[:, 1])), int(np.argmax(outline[:, 1]))
    if k0 > k1:
        outline = np.roll(outline, -k0, axis=0)
        k1 = (k1 - k0) % len(outline)
        k0 = 0
    a = outline[k0 : k1 + 1]
    b = np.vstack([outline[k1:], outline[: k0 + 1]]) if k0 else outline[k1:]
    b = np.vstack([b, outline[:1]]) if k0 == 0 else b
    lo, hi, best = 0.0, 0.5, outline
    for _ in range(25):
        mid = (lo + hi) / 2
        r = np.vstack(
            [a[douglas_peucker(a, mid)][:-1], b[douglas_peucker(b, mid)][:-1]]
        )
        if len(r) > target:
            lo = mid
        else:
            hi, best = mid, r
    return best


# ---------------------------------------------------------------- clumps
def icosphere(level: int) -> tuple[np.ndarray, np.ndarray]:
    t = (1 + 5**0.5) / 2
    v = [
        (-1, t, 0),
        (1, t, 0),
        (-1, -t, 0),
        (1, -t, 0),
        (0, -1, t),
        (0, 1, t),
        (0, -1, -t),
        (0, 1, -t),
        (t, 0, -1),
        (t, 0, 1),
        (-t, 0, -1),
        (-t, 0, 1),
    ]
    f = [
        (0, 11, 5),
        (0, 5, 1),
        (0, 1, 7),
        (0, 7, 10),
        (0, 10, 11),
        (1, 5, 9),
        (5, 11, 4),
        (11, 10, 2),
        (10, 7, 6),
        (7, 1, 8),
        (3, 9, 4),
        (3, 4, 2),
        (3, 2, 6),
        (3, 6, 8),
        (3, 8, 9),
        (4, 9, 5),
        (2, 4, 11),
        (6, 2, 10),
        (8, 6, 7),
        (9, 8, 1),
    ]
    verts = [np.array(x, float) / np.linalg.norm(x) for x in v]
    for _ in range(level):
        cache, nf = {}, []

        def mid(a, b):
            k = (min(a, b), max(a, b))
            if k not in cache:
                verts.append(unit(verts[a] + verts[b]))
                cache[k] = len(verts) - 1
            return cache[k]

        for a, b, c in f:
            ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
            nf += [(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)]
        f = nf
    return np.array(verts), np.array(f)


def kmeans(
    x: np.ndarray, k: int, rng: np.random.Generator, iters: int = 20
) -> np.ndarray:
    k = min(k, len(x))
    c = [x[rng.integers(len(x))]]
    for _ in range(k - 1):  # k-means++
        d = np.min([((x - q) ** 2).sum(1) for q in c], axis=0)
        c.append(
            x[rng.choice(len(x), p=d / d.sum())]
            if d.sum() > 0
            else x[rng.integers(len(x))]
        )
    c = np.array(c)
    for _ in range(iters):
        lab = np.argmin(((x[:, None, :] - c[None]) ** 2).sum(2), axis=1)
        for j in range(k):
            m = lab == j
            if m.any():
                c[j] = x[m].mean(0)
    return np.argmin(((x[:, None, :] - c[None]) ** 2).sum(2), axis=1)


def band_limit(ref: dict, z: np.ndarray, z0: float, H: float) -> np.ndarray:
    """Allowed horizontal distance from the trunk axis at height z (half band width plus tolerance)."""
    i = np.clip(((np.asarray(z) - z0) / H * 20).astype(int), 0, 19)
    return np.asarray(ref["bands"])[i] * H / 2 * ENV_TOLERANCE


def clamp_envelope(
    v: np.ndarray, ref: dict, axis: np.ndarray, z0: float, H: float
) -> np.ndarray:
    """Pull vertices into the reference envelope: above crown base and top, inside the band width."""
    v = v.copy()
    v[:, 2] = np.clip(
        v[:, 2], z0 + ref["crown_base_frac"] * H, z0 + ref.get("top_frac", 1.0) * H
    )
    d = v[:, :2] - axis
    r = np.hypot(d[:, 0], d[:, 1])
    w = band_limit(ref, v[:, 2], z0, H)
    s = np.where(r > w, w / np.maximum(r, 1e-9), 1.0)
    v[:, :2] = axis + d * s[:, None]
    return v


def cone_envelope(prof: Profile, crown_base: float, crown_r: float, H: float) -> dict:
    """Stand-in for a reference: crown width falling linearly from the crown base to the top (``prof.taper``)."""
    f = (np.arange(20) + 0.5) / 20
    t = np.clip((f - crown_base) / max(1 - crown_base, 1e-6), 0, 1)
    w = np.where(f >= crown_base, 2 * crown_r * (1 - prof.taper * t), 0.0) / H
    return dict(
        bands=[round(float(x), 4) for x in w], crown_base_frac=crown_base, top_frac=1.0
    )


def crown_clumps(
    pts: np.ndarray,
    k: int,
    prof: Profile,
    z0: float,
    H: float,
    axis: np.ndarray,
    crown_r: float,
    rng: np.random.Generator,
    ref: dict | None = None,
) -> list[dict]:
    """Cluster foliage anchors into ``k`` clumps: centre, radial/tangent/vertical semi-axes, height share."""
    if len(pts) == 0:
        return []
    zs = 1.0 / max(prof.flatten, 0.3)  # tiers: stretch z so clusters become layers
    lab = kmeans(np.c_[pts[:, :2], pts[:, 2] * zs], k, rng)
    out = []
    for j in np.unique(lab):
        p = pts[lab == j]
        if len(p) < 2:
            continue
        rad = unit(np.r_[p[:, :2].mean(0) - axis, 0.0] + [1e-6, 0, 0])
        tan = np.array([-rad[1], rad[0], 0.0])
        loc = np.c_[
            (p - p.mean(0)) @ rad, (p - p.mean(0)) @ tan, p[:, 2] - p[:, 2].mean()
        ]
        lo, hi = loc.min(0), loc.max(0)
        centre = (
            p.mean(0)
            + rad * (lo[0] + hi[0]) / 2
            + tan * (lo[1] + hi[1]) / 2
            + [0, 0, (lo[2] + hi[2]) / 2]
        )
        a = np.maximum((hi - lo) / 2 * prof.inflate, 0.06 * H)
        a[2] = min(a[2], prof.flatten * max(a[0], a[1]))
        a[2] = max(a[2], 0.03 * H)
        c = dict(
            centre=centre,
            rad=rad,
            tan=tan,
            a=a,
            hfrac=float(np.clip((centre[2] - z0) / H, 0, 1)),
            rfrac=float(
                np.clip(np.hypot(*(centre[:2] - axis)) / max(crown_r, 1e-6), 0, 1)
            ),
        )
        if ref is not None:
            lim = float(band_limit(ref, np.array([centre[2]]), z0, H)[0])
            if (
                centre[2] < z0 + ref["crown_base_frac"] * H
                or np.hypot(*(centre[:2] - axis)) > 1.5 * lim
            ):
                continue
        out.append(c)
    return _drop_isolated(out, ref is not None) if prof.kind == "broadleaf" else out


def _drop_isolated(cl: list[dict], with_ref: bool = False) -> list[dict]:
    """Drop low blobs. With a reference every clump above its crown base stays unless isolated (nearest centre further
    than 2.5 x the median nearest-centre spacing). Without: clumps in the lowest 35 % of the crown that are small against
    the median clump go, then clumps whose surface gap to every other clump exceeds 0.15 of their own radius."""
    if with_ref:
        while len(cl) > 3:
            c = np.array([k["centre"] for k in cl])
            d = np.linalg.norm(c[:, None] - c[None], axis=2) + np.eye(len(c)) * 1e9
            nn = d.min(1)
            w = int(np.argmax(nn))
            if nn[w] <= 2.5 * np.median(nn):
                break
            cl = cl[:w] + cl[w + 1 :]
        return cl
    if len(cl) > 6:
        vol = np.array([float(np.prod(c["a"])) for c in cl])
        z = np.array([c["centre"][2] for c in cl])
        low = z < z.min() + 0.35 * np.ptp(z)
        cl = [
            c
            for c, d in zip(cl, low & (vol < 0.8 * np.median(vol)), strict=True)
            if not d
        ]
    while len(cl) > 3:
        r = [float(np.prod(c["a"])) ** (1 / 3) for c in cl]
        gap = [
            min(
                float(np.linalg.norm(a["centre"] - b["centre"])) - r[i] - r[j]
                for j, b in enumerate(cl)
                if j != i
            )
            for i, a in enumerate(cl)
        ]
        worst = max(range(len(cl)), key=lambda i: gap[i] / r[i])
        if gap[worst] <= 0.15 * r[worst]:
            break
        cl = cl[:worst] + cl[worst + 1 :]
    return cl


def clump_tris(
    c: dict,
    level: int,
    prof: Profile,
    rng: np.random.Generator,
    z0: float,
    H: float,
    axis: np.ndarray,
    ref: dict | None = None,
) -> np.ndarray:
    """Faceted hull of one clump: jittered icosphere scaled, tilted and (with a reference) clamped to the envelope."""
    u, f = icosphere(level)
    u = u * (1 + np.clip(rng.normal(0, prof.rough, len(u)), -0.4, 0.5))[:, None]
    loc = u * c["a"]
    phi = math.radians(prof.tilt)
    r2 = loc[:, 0] * math.cos(phi) - loc[:, 2] * math.sin(phi)
    z2 = loc[:, 0] * math.sin(phi) + loc[:, 2] * math.cos(phi)
    v = (
        c["centre"]
        + np.outer(r2, c["rad"])
        + np.outer(loc[:, 1], c["tan"])
        + np.outer(z2, [0, 0, 1.0])
    )
    v[:, 2] = np.maximum(v[:, 2], z0 + prof.crown_base * H)  # flat crown base
    if ref is not None:
        v = clamp_envelope(v, ref, axis, z0, H)
    t = v[f]
    area = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1)
    return t[area > 1e-8]


def tier_plates(
    prof: Profile,
    z0: float,
    H: float,
    axis: np.ndarray,
    env: dict,
    rng: np.random.Generator,
    gap: float,
    sides: int,
    foliage: list[np.ndarray],
    cb: float,
) -> tuple[list[np.ndarray], list[np.ndarray]]:
    """Conifer tiers: one flat ``sides``-gon per ``gap`` m round the trunk axis, reaching the envelope; centre fixed, rim
    ``droop`` * radius above (+) or below (-) it. Triangle fan, 'sides' triangles each."""
    top = z0 + env.get("top_frac", 1.0) * H
    tris, cols = [], []
    for z in np.arange(cb + gap / 2, top - gap / 2, gap):
        R = float(band_limit(env, np.array([z]), z0, H)[0]) / ENV_TOLERANCE
        if R < 0.02 * H:
            continue
        ang = 2 * math.pi * (np.arange(sides) + rng.uniform(0, 1)) / sides
        rr = R * rng.uniform(0.9, 1.05, sides)
        rim = np.c_[
            axis[0] + rr * np.cos(ang), axis[1] + rr * np.sin(ang), z + prof.droop * rr
        ]
        ctr = np.array([*axis, z])
        t = clamp_envelope(
            np.array(
                [[ctr, rim[i], rim[(i + 1) % sides]] for i in range(sides)]
            ).reshape(-1, 3),
            env,
            axis,
            z0,
            H,
        )
        tris.append(t.reshape(-1, 3, 3))
        cols.append(clump_colour(dict(hfrac=(z - z0) / H, rfrac=1.0), foliage, rng))
    return tris, cols


def spire(z0, H, axis, env, sides, foliage, rng) -> tuple[np.ndarray, np.ndarray]:
    """Conifer leader tip: a narrow cone from 0.8 H to the full tree height (the reference top_frac stops the crown
    short of the leader)."""
    zb = z0 + 0.8 * H
    R = max(
        0.4 * float(band_limit(env, np.array([zb]), z0, H)[0]) / ENV_TOLERANCE, 0.02 * H
    )
    ang = 2 * math.pi * np.arange(sides) / sides
    ring = np.c_[
        axis[0] + R * np.cos(ang), axis[1] + R * np.sin(ang), np.full(sides, zb)
    ]
    apex = np.array([*axis, z0 + H])
    t = np.array([[ring[i], ring[(i + 1) % sides], apex] for i in range(sides)])
    return t, clump_colour(dict(hfrac=0.9, rfrac=0.5), foliage, rng)


def clump_colour(
    c: dict, foliage: list[np.ndarray], rng: np.random.Generator
) -> np.ndarray:
    """Palette entry by height with a little noise; lower and inner clumps darker."""
    k = int(np.clip(c["hfrac"] + rng.normal(0, 0.12), 0, 0.999) * len(foliage))
    return foliage[k] * (
        0.7 + 0.3 * float(np.clip(0.6 * c["hfrac"] + 0.4 * c["rfrac"], 0, 1))
    )


# ---------------------------------------------------------------- tree
def _trunk_and_branches(
    g: dict,
    species: str,
    prof: Profile,
    base_r,
    bark,
    bark_up,
    scale: float,
    sides: int,
    dp_scale: float,
    orders: range,
    min_r: float = 0.0,
    top: float | None = None,
    clip=None,
    zcut: float | None = None,
) -> list[tuple[int, Mesh]]:
    """Tubes of the given orders as (order, mesh) per branch; branches of order >= 2 are sorted by base radius, thickest first."""
    pos, lines, order = g["pos"], g["lines"], g["order"]
    out = []
    for bi, ln in enumerate(lines):
        o = int(order[bi])
        p = pos[ln]
        if o not in orders or len(p) < 2:
            continue
        if o >= 2 and np.linalg.norm(p[-1] - p[0]) < 0.4 * scale:
            continue
        q = p[douglas_peucker(p, dp_scale * (0.10 if o == 1 else 0.14) * scale)]
        if clip is not None and o >= 2:
            q = clip(q)  # --tips: end the branch inside the crown, or None to drop it
            if q is None:
                continue
        if zcut is not None and o == 1 and q[-1, 2] > zcut:  # --tips: stem ends inside the crown
            i = int(np.argmax(q[:, 2] > zcut))
            f = (zcut - q[i - 1, 2]) / (q[i, 2] - q[i - 1, 2])
            q = np.vstack([q[:i], q[i - 1] + f * (q[i] - q[i - 1])])
        if (
            top is not None and o == 1 and q[-1, 2] < top
        ):  # far LODs: the stem reaches the tree top (twigs above it are not drawn)
            q = np.vstack([q, [q[-1, 0], q[-1, 1], top]])
        seglen = np.r_[0, np.cumsum(np.linalg.norm(np.diff(q, axis=0), axis=1))]
        s = seglen / (seglen[-1] or 1.0)
        r = np.maximum(
            prof.min_radius
            + (max(base_r[bi], prof.min_radius) - prof.min_radius) * (1 - s) ** 1.3,
            prof.min_radius,
        )
        r = np.maximum(
            r, min_r * (1 - 0.8 * s)
        )  # far-LOD stem floor, thins towards the top
        m = Mesh()
        if species == "scots_pine" and o == 1:
            half = len(q) // 2
            tube(m, q[: half + 1], r[: half + 1], sides, bark)
            tube(m, q[half:], r[half:], sides, bark_up)
        else:
            tube(m, q, r, sides, bark)
        m.tip = (q[-1], q[-1] - q[-2])
        out.append((o, float(base_r[bi]), m))
    out.sort(key=lambda t: (t[0] >= 2, -t[1]))
    return [(o, m) for o, _, m in out]


def _card_lod(
    clumps_tris: list[np.ndarray],
    cols: list[np.ndarray],
    z0: float,
    H: float,
    axis: np.ndarray,
    bark: np.ndarray,
    trunk_r: float,
    tip: float,
) -> Mesh:
    """LOD2: three crossed silhouette strips (6 height bins in 3 colour bands, each card a shade darker, top ring ``tip`` of
    the measured width) plus two trunk quads up to the tree top."""
    allv = np.concatenate([t.reshape(-1, 3) for t in clumps_tris])
    ctr = np.concatenate(
        [
            np.repeat(c[None], len(t) * 3, 0)
            for t, c in zip(clumps_tris, cols, strict=True)
        ]
    )
    zlo, zhi = float(allv[:, 2].min()), float(allv[:, 2].max())
    lev = np.linspace(zlo, zhi, 7)
    m = Mesh()
    for ang, card_shade in ((0, 1.0), (60, 0.9), (120, 0.8)):
        d = np.array([math.cos(math.radians(ang)), math.sin(math.radians(ang)), 0.0])
        x = (allv - [*axis, 0]) @ d
        ring = []
        for z in lev:
            w = (zhi - zlo) / 16
            while (np.abs(allv[:, 2] - z) <= w).sum() < 3:
                w *= 1.5
            sel = np.abs(allv[:, 2] - z) <= w
            ring.append((x[sel].min(), x[sel].max()))
        ring[-1] = (ring[-1][0] * tip, ring[-1][1] * tip)
        for i in range(6):
            sel = (allv[:, 2] >= lev[i]) & (allv[:, 2] <= lev[i + 1])
            col = (
                (ctr[sel].mean(0) if sel.any() else cols[0])
                * CARD_SHADE[i // 2]
                * card_shade
            )
            a = [*(axis + d[:2] * ring[i][0]), lev[i]]
            b = [*(axis + d[:2] * ring[i][1]), lev[i]]
            c2 = [*(axis + d[:2] * ring[i + 1][1]), lev[i + 1]]
            d2 = [*(axis + d[:2] * ring[i + 1][0]), lev[i + 1]]
            m.add(np.array([[a, b, c2], [a, c2, d2]]), col)
    for ang in (0, 90):
        d = np.array([math.cos(math.radians(ang)), math.sin(math.radians(ang)), 0.0])
        a, b = [*(axis - d[:2] * trunk_r), z0], [*(axis + d[:2] * trunk_r), z0]
        top = z0 + H
        c2, d2 = (
            [*(axis + d[:2] * trunk_r * 0.35), top],
            [*(axis - d[:2] * trunk_r * 0.35), top],
        )
        m.add(np.array([[a, b, c2], [a, c2, d2]]), bark)
    return m


def _fit_clumps(
    pts, k_target, level, prof, z0, H, axis, crown_r, rng, ref, budget, foliage
):
    """Build clumps, shrinking k until the hull triangles fit ``budget``."""
    k = k_target
    while True:
        cl = crown_clumps(pts, k, prof, z0, H, axis, crown_r, rng, ref)
        tris = [clump_tris(c, level, prof, rng, z0, H, axis, ref) for c in cl]
        if sum(len(t) for t in tris) <= budget or k <= 3:
            break
        k -= 1
    cols = [clump_colour(c, foliage, rng) for c in cl]
    return tris, cols, cl


def _inside_clumps(p: np.ndarray, cl: list[dict], shrink: float = 0.8) -> bool:
    """Is point p inside any clump ellipsoid (semi-axes scaled by ``shrink``)?"""
    for c in cl:
        d = p - c["centre"]
        loc = np.array([d @ c["rad"], d @ c["tan"], d[2]]) / (c["a"] * shrink)
        if loc @ loc <= 1.0:
            return True
    return False


def _cushion(tip, dirn, r, prof, z0, H, axis, crown_r, env, foliage, rng):
    """Small clump (20 triangles) capping a branch or stem end; (triangles, colour)."""
    ax = unit(np.r_[dirn[:2], 0.0] + [1e-6, 0, 0])
    cc = dict(
        centre=tip,
        rad=ax,
        tan=np.array([-ax[1], ax[0], 0.0]),
        a=np.array([r, r, 0.8 * r]),
        hfrac=float(np.clip((tip[2] - z0) / H, 0, 1)),
        rfrac=float(np.clip(np.hypot(*(tip[:2] - axis)) / max(crown_r, 1e-6), 0, 1)),
    )
    return clump_tris(cc, 0, prof, rng, z0, H, axis, env), clump_colour(cc, foliage, rng)


def build(
    g: dict,
    species: str,
    dbh_cm: float,
    seed: int = 1,
    ref: dict | None = None,
    tips: str | None = None,
) -> tuple[list[Mesh], dict]:
    """``tips``: None keeps the branch tubes as grown; 'shorten' cuts each LOD0 branch at its last vertex inside a
    clump; 'cluster' clamps the branch into the envelope and caps its end with a small clump."""
    prof = PROFILES[species]
    pal = shapes.PALETTES[species]
    rng = np.random.default_rng(seed)
    pos, lines, order = g["pos"], g["lines"], g["order"]
    H = float(pos[:, 2].max() - pos[:, 2].min())
    z0 = float(pos[:, 2].min())
    scale = H / 15.0
    base_r = pipe_radii(g, dbh_cm)
    bark = srgb(
        pal["bark"]
    )  # colours always from PALETTES; the reference gives shape only
    bark_up = srgb(pal.get("bark_upper", pal["bark"]))
    foliage = [srgb(h) for h in pal["foliage"]]
    crown_base = (
        max(prof.crown_base, ref["crown_base_frac"]) if ref else prof.crown_base
    )
    axis = pos[np.argmin(pos[:, 2]), :2].copy()
    crown_r = float(
        np.percentile(np.hypot(pos[:, 0] - axis[0], pos[:, 1] - axis[1]), 98)
    )
    cb = z0 + crown_base * H
    env = ref or (
        cone_envelope(prof, crown_base, crown_r, H) if prof.taper else None
    )  # what the clumps are clamped to

    # foliage anchors: every point on branches of order >= 2 above the crown base
    pts = np.concatenate(
        [pos[ln] for bi, ln in enumerate(lines) if order[bi] >= 2 and len(ln) > 1]
        or [np.zeros((0, 3))]
    )
    pts = pts[
        (pts[:, 2] >= cb)
        & (
            np.hypot(pts[:, 0] - axis[0], pts[:, 1] - axis[1])
            >= prof.inner_clear * crown_r
        )
    ]
    if len(pts) > 8000:
        pts = pts[rng.choice(len(pts), 8000, replace=False)]
    depth = H * (1 - crown_base)
    n0 = max(4, round(prof.clumps_per_m * depth))

    b0, b1, b2 = LOD_BUDGETS
    sp_kind = prof.kind == "spray"
    # --tips on non-spire species: the stem would poke out of the crown top; cut it inside the envelope
    ztop = z0 + (env.get("top_frac", 1.0) if env else 0.95) * H
    zcut = (
        ztop - (0.015 if tips == "cluster" else 0.03) * H if tips and not sp_kind else None
    )
    # ---- LOD1: clumps, tier plates and spire, 4-sided trunk, no branches or leaves
    trunk1 = _trunk_and_branches(
        g,
        species,
        prof,
        base_r,
        bark,
        bark_up,
        scale,
        4,
        3.0,
        range(1, 2),
        FAR_TRUNK[0] * H,
        z0 + H if zcut is None else zcut,
        zcut=zcut,
    )
    t1n = sum(m.count() for _, m in trunk1)
    stem_cap = None  # cluster arm: cushion on the cut stem top (LOD0 and LOD1)
    if tips == "cluster" and zcut is not None and trunk1:
        stem_cap = _cushion(
            trunk1[0][1].tip[0], np.array([1.0, 0, 0]), 0.045 * H, prof, z0, H, axis,
            crown_r, env, foliage, rng,
        )
    cap_n = len(stem_cap[0]) if stem_cap else 0
    plates1, pcols1 = (
        tier_plates(
            prof, z0, H, axis, env, rng, prof.tier_gap * scale * 1.6, 6, foliage, cb
        )
        if sp_kind
        else ([], [])
    )
    if sp_kind:
        st, sc = spire(z0, H, axis, env, 6, foliage, rng)
        plates1, pcols1 = plates1 + [st], pcols1 + [sc]
    plate1_n = sum(len(t) for t in plates1)
    tris1, cols1, cl1 = _fit_clumps(
        pts,
        int(np.clip(round(1.6 * n0), 10, 40)),
        0,
        prof,
        z0,
        H,
        axis,
        crown_r,
        rng,
        env,
        b1 - t1n - plate1_n - cap_n - 6,
        foliage,
    )
    m1 = Mesh()
    for _, m in trunk1:
        [m1.add(t, c) for t, c in zip(m.tris, m.cols, strict=True)]
    for t, c in zip(tris1 + plates1, cols1 + pcols1, strict=True):
        m1.add(t, c)
    if stem_cap:
        m1.add(*stem_cap)

    # ---- LOD0: LOD1's clumps and plates (same size and silhouette), finer hulls, branches, near accents
    trunk = _trunk_and_branches(
        g, species, prof, base_r, bark, bark_up, scale, prof.sides, 1.0, range(1, 2),
        zcut=zcut,
    )
    trunk_n = sum(m.count() for _, m in trunk)
    plates0, pcols0 = plates1, pcols1
    plate_n = plate1_n
    fine = [clump_tris(c, 1, prof, rng, z0, H, axis, env) for c in cl1]
    room_c = int(0.66 * b0) - trunk_n - plate_n - cap_n
    tris0, cols0, cl0, acc = [], [], [], 0
    for i in sorted(range(len(cl1)), key=lambda i: -float(np.prod(cl1[i]["a"]))):
        if acc + len(fine[i]) <= room_c:  # over budget: the smallest clumps go
            tris0.append(fine[i])
            cols0.append(cols1[i])
            cl0.append(cl1[i])
            acc += len(fine[i])
    clump_n = acc
    m0 = Mesh()
    for _, m in trunk:
        for t, c in zip(m.tris, m.cols, strict=True):
            m0.add(t, c)
    for t, c in zip(tris0 + plates0, cols0 + pcols0, strict=True):
        m0.add(t, c)
    if stem_cap:
        m0.add(*stem_cap)
    def in_env(p):
        w = float(band_limit(env, p[2:3], z0, H)[0])
        return z0 + env["crown_base_frac"] * H <= p[2] <= ztop and np.hypot(*(p[:2] - axis)) <= w

    def clip(q):  # cluster: end at the last vertex inside the envelope; shorten: inside a clump
        ok = in_env if tips == "cluster" and env else lambda p: _inside_clumps(p, cl0)
        i = max((i for i in range(len(q)) if ok(q[i])), default=0)
        return q[: i + 1] if i >= 1 else None

    branches = _trunk_and_branches(
        g,
        species,
        prof,
        base_r,
        bark,
        bark_up,
        scale,
        prof.sides,
        1.0,
        range(2, 3),
        clip=clip if tips else None,
    )
    room = int(0.18 * b0)
    n_branch = 0
    used = 0
    for _, m in branches:
        cap = None
        if tips == "cluster":  # cushion (20 triangles) on the tip so no bare end shows
            cap = _cushion(*m.tip, 0.05 * H, prof, z0, H, axis, crown_r, env, foliage, rng)
        need = m.count() + (len(cap[0]) if cap else 0)
        if used + need > room or trunk_n + clump_n + plate_n + used + need > b0 - 200:
            continue
        for t, c in zip(m.tris, m.cols, strict=True):
            m0.add(t, c)
        if cap:
            m0.add(*cap)
        used += need
        n_branch += 1
    # accents: leaves (broadleaf) or spray polygons (conifers) on the clump surfaces, fill up to the budget
    n_spr = 0
    left = b0 - m0.count() - 10
    if tris0 and left > 20:
        broad = prof.kind == "broadleaf"
        out_ol = reduce_closed(
            np.asarray(
                shapes.LEAF_OUTLINES[species] if broad else shapes.SPRAY_OUTLINE
            ),
            10 if broad else 8,
        )
        per = len(out_ol)
        all_t = np.concatenate(tris0)
        all_c = np.concatenate(
            [np.repeat(c[None], len(t), 0) for t, c in zip(tris0, cols0, strict=True)]
        )
        nrm = np.cross(all_t[:, 1] - all_t[:, 0], all_t[:, 2] - all_t[:, 0])
        nrm = nrm / np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-9)
        cen = all_t.mean(1)
        ctr = np.concatenate(
            [
                np.repeat(c["centre"][None], len(t), 0)
                for c, t in zip(cl0, tris0, strict=True)
            ]
        )
        nrm = np.where(
            ((cen - ctr) * nrm).sum(1, keepdims=True) < 0, -nrm, nrm
        )  # outward
        ok = np.flatnonzero(nrm[:, 2] > -0.4)
        size = (
            prof.foliage_size * math.sqrt(scale) * 1.1
            if broad
            else shapes.SPRAY_LENGTH_M * shapes.SPRAY_LENGTH_SCALE * 2.2 * scale
        )
        sgn = 1.0 if broad or prof.droop >= 0 else -1.0  # spruce sprays hang
        for i in rng.permutation(ok)[: min(left // per, 150)]:
            n = nrm[i]
            y = unit(
                0.7 * sgn * (np.array([0, 0, 1.0]) - n * n[2])
                + 0.6 * n
                + rng.normal(0, 0.3, 3)
            )
            x = unit(np.cross(y, n) + rng.normal(0, 0.1, 3))
            tri = polygon_tris(out_ol, cen[i] + n * 0.03, x, y, size)
            tri = (
                clamp_envelope(tri.reshape(-1, 3), env, axis, z0, H).reshape(-1, 3, 3)
                if env
                else tri
            )
            m0.add(tri, all_c[i] * 1.12)
            n_spr += 1

    # ---- LOD2: crossed silhouette cards
    m2 = _card_lod(
        tris0 + plates0, cols0 + pcols0, z0, H if zcut is None else zcut - z0, axis, bark,
        FAR_TRUNK[1] * H, prof.tip,
    )

    meshes = [m0, m1, m2]
    counts = [m.count() for m in meshes]
    for n, b in zip(counts, LOD_BUDGETS, strict=True):
        if n > b:
            raise RuntimeError(
                f"LOD triangle budget exceeded: {counts} vs {LOD_BUDGETS}"
            )
    info = dict(
        species=species,
        height_m=round(H, 2),
        dbh_cm=dbh_cm,
        seed=seed,
        reference=bool(ref),
        clumps=[len(cl0), len(cl1)],
        branches_lod0=n_branch,
        sprinkle_lod0=n_spr,
        plates=[len(plates0), len(plates1)],
        bark=sorted({_hex(c) for c in (bark, bark_up)}),
        triangles={f"LOD{i}": n for i, n in enumerate(counts)},
        budgets=dict(zip(("LOD0", "LOD1", "LOD2"), LOD_BUDGETS, strict=True)),
    )
    return meshes, info


def _hex(lin: np.ndarray) -> str:
    """Linear RGB -> '#rrggbb' as written to the PLY (for telling bark faces from foliage faces when scoring)."""
    c = np.clip(lin, 0, 1)
    c8 = np.round(
        np.where(
            c <= 0.0031308, c * 12.92, 1.055 * np.maximum(c, 1e-9) ** (1 / 2.4) - 0.055
        )
        * 255
    ).astype(int)
    return "#%02x%02x%02x" % tuple(c8)


def species_from_name(name: str) -> str:
    low = name.lower()
    for k in FILE_SPECIES:
        if low.startswith(k):
            return FILE_SPECIES[k]
    raise SystemExit(
        f"cannot derive the species from {name!r}; pass --species ({', '.join(PROFILES)})"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("growth", type=Path, help="*_full_growth_data.json")
    ap.add_argument(
        "--species", choices=sorted(PROFILES), help="default: from the file name"
    )
    ap.add_argument("--dbh-cm", type=float, help="default: from the file name (_d13cm)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument(
        "--reference",
        type=Path,
        help="crown envelope json (bands, crown_base_frac, top_frac); shape only",
    )
    ap.add_argument(
        "--tips",
        choices=["cluster", "shorten"],
        help="LOD0 branch tips: cap with a small clump, or cut inside the crown (default: as grown)",
    )
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    species = a.species or species_from_name(a.growth.name)
    m = re.search(r"_d(\d+)cm", a.growth.name)
    dbh = a.dbh_cm or (float(m.group(1)) if m else None)
    if dbh is None:
        raise SystemExit("DBH unknown: pass --dbh-cm")
    ref = load_reference(a.reference) if a.reference else None
    meshes, info = build(load_growth(a.growth), species, dbh, a.seed, ref, a.tips)
    a.out.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"_full_growth_data.*\.json$", "", a.growth.name)
    for i, mesh in enumerate(meshes):
        mesh.write_ply(a.out / f"{stem}_LOD{i}.ply")
    (a.out / f"{stem}_clumps.json").write_text(
        json.dumps(info, indent=1), encoding="utf-8"
    )
    print(json.dumps(info))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
