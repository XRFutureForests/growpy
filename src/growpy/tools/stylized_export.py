"""Stylized low-poly export profile: a growth JSON becomes faceted-clump tree meshes with an LOD chain (PLY, face colours).

    growpy-stylized-export <growth.json> --species european_beech --out <dir> [--seed 1] [--reference ref.json]

The crown is a handful of large faceted clumps (one low-poly hull per cluster of foliage anchor points,
flat colour per clump, the look of the Quaternius Stylized Nature MegaKit and Firewatch trees) on thinned
tubes for trunk and main branches. Writes ``<stem>_LOD0.ply`` (<= 3000 triangles: clumps, trunk, main
branches and a sparse sprinkle of leaf or spray polygons on the clump surfaces), ``_LOD1.ply`` (<= 600:
fewer clumps, 4-sided trunk) and ``_LOD2.ply`` (<= 50: three crossed silhouette cards, coloured, no
texture), plus ``<stem>_clumps.json`` with the real counts. Only the look is stylized; height and DBH stay
those of the growth file. Output is Z up in metres (Blender, glTF convention), unwelded flat-shaded
triangles with one colour per face. ``--reference`` takes the crown envelope and palette of a library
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


@dataclass(frozen=True)
class Profile:
    kind: str  # broadleaf | spray | pad: what the LOD0 sprinkle is made of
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
    spray_z: float = -0.45  # vertical share of a sprinkle spray direction


PROFILES = {
    "european_beech": Profile("broadleaf", 3, 4, 0.02, 0.55, 0.0, 0.25, 1.7, 0.85, 0, 0.05, 1.45),
    "european_oak": Profile("broadleaf", 3, 4, 0.02, 0.60, 0.0, 0.30, 1.4, 0.8, 0, 0.28, 1.15),
    "sycamore_maple": Profile("broadleaf", 3, 4, 0.02, 0.62, 0.0, 0.30, 1.5, 0.85, 0, 0.12, 1.15),
    "norway_spruce": Profile("spray", 2, 5, 0.02, 0.85, 0.0, 0.08, 1.5, 0.4, -28, 0.10, 1.2, -0.6),
    "silver_fir": Profile("spray", 2, 5, 0.02, 0.85, 0.0, 0.08, 1.2, 0.25, 22, 0.08, 1.2, 0.5),
    "scots_pine": Profile("pad", 2, 5, 0.02, 1.25, 0.0, 0.45, 0.6, 0.3, 0, 0.12, 1.2),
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

    def count(self) -> int:
        return sum(len(t) for t in self.tris)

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


# ---------------------------------------------------------------- clumps
def icosphere(level: int) -> tuple[np.ndarray, np.ndarray]:
    t = (1 + 5 ** 0.5) / 2
    v = [(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t), (0, -1, -t), (0, 1, -t), (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)]
    f = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8),
         (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]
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


def kmeans(x: np.ndarray, k: int, rng: np.random.Generator, iters: int = 20) -> np.ndarray:
    k = min(k, len(x))
    c = [x[rng.integers(len(x))]]
    for _ in range(k - 1):  # k-means++
        d = np.min([((x - q) ** 2).sum(1) for q in c], axis=0)
        c.append(x[rng.choice(len(x), p=d / d.sum())] if d.sum() > 0 else x[rng.integers(len(x))])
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


def clamp_envelope(v: np.ndarray, ref: dict, axis: np.ndarray, z0: float, H: float) -> np.ndarray:
    """Pull vertices into the reference envelope: above crown base and top, inside the band width."""
    v = v.copy()
    v[:, 2] = np.clip(v[:, 2], z0 + ref["crown_base_frac"] * H, z0 + ref.get("top_frac", 1.0) * H)
    d = v[:, :2] - axis
    r = np.hypot(d[:, 0], d[:, 1])
    w = band_limit(ref, v[:, 2], z0, H)
    s = np.where(r > w, w / np.maximum(r, 1e-9), 1.0)
    v[:, :2] = axis + d * s[:, None]
    return v


def crown_clumps(pts: np.ndarray, k: int, prof: Profile, z0: float, H: float, axis: np.ndarray, crown_r: float,
                 rng: np.random.Generator, ref: dict | None = None) -> list[dict]:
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
        loc = np.c_[(p - p.mean(0)) @ rad, (p - p.mean(0)) @ tan, p[:, 2] - p[:, 2].mean()]
        lo, hi = loc.min(0), loc.max(0)
        centre = p.mean(0) + rad * (lo[0] + hi[0]) / 2 + tan * (lo[1] + hi[1]) / 2 + [0, 0, (lo[2] + hi[2]) / 2]
        a = np.maximum((hi - lo) / 2 * prof.inflate, 0.06 * H)
        a[2] = min(a[2], prof.flatten * max(a[0], a[1]))
        a[2] = max(a[2], 0.03 * H)
        c = dict(centre=centre, rad=rad, tan=tan, a=a, hfrac=float(np.clip((centre[2] - z0) / H, 0, 1)),
                 rfrac=float(np.clip(np.hypot(*(centre[:2] - axis)) / max(crown_r, 1e-6), 0, 1)))
        if ref is not None:
            lim = float(band_limit(ref, np.array([centre[2]]), z0, H)[0])
            if centre[2] < z0 + ref["crown_base_frac"] * H or np.hypot(*(centre[:2] - axis)) > 1.5 * lim:
                continue
        out.append(c)
    return out


def clump_tris(c: dict, level: int, prof: Profile, rng: np.random.Generator, z0: float, H: float, axis: np.ndarray,
               ref: dict | None = None) -> np.ndarray:
    """Faceted hull of one clump: jittered icosphere scaled, tilted and (with a reference) clamped to the envelope."""
    u, f = icosphere(level)
    u = u * (1 + np.clip(rng.normal(0, prof.rough, len(u)), -0.4, 0.5))[:, None]
    loc = u * c["a"]
    phi = math.radians(prof.tilt)
    r2 = loc[:, 0] * math.cos(phi) - loc[:, 2] * math.sin(phi)
    z2 = loc[:, 0] * math.sin(phi) + loc[:, 2] * math.cos(phi)
    v = c["centre"] + np.outer(r2, c["rad"]) + np.outer(loc[:, 1], c["tan"]) + np.outer(z2, [0, 0, 1.0])
    v[:, 2] = np.maximum(v[:, 2], z0 + prof.crown_base * H)  # flat crown base
    if ref is not None:
        v = clamp_envelope(v, ref, axis, z0, H)
    t = v[f]
    area = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1)
    return t[area > 1e-8]


def clump_colour(c: dict, foliage: list[np.ndarray], rng: np.random.Generator) -> np.ndarray:
    """Palette entry by height with a little noise; lower and inner clumps darker."""
    k = int(np.clip(c["hfrac"] + rng.normal(0, 0.12), 0, 0.999) * len(foliage))
    return foliage[k] * (0.7 + 0.3 * float(np.clip(0.6 * c["hfrac"] + 0.4 * c["rfrac"], 0, 1)))


# ---------------------------------------------------------------- tree
def _trunk_and_branches(g: dict, species: str, prof: Profile, base_r, bark, bark_up, scale: float, sides: int,
                        dp_scale: float, orders: range) -> list[tuple[int, Mesh]]:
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
        seglen = np.r_[0, np.cumsum(np.linalg.norm(np.diff(q, axis=0), axis=1))]
        s = seglen / (seglen[-1] or 1.0)
        r = np.maximum(prof.min_radius + (max(base_r[bi], prof.min_radius) - prof.min_radius) * (1 - s) ** 1.3, prof.min_radius)
        m = Mesh()
        if species == "scots_pine" and o == 1:
            half = len(q) // 2
            tube(m, q[: half + 1], r[: half + 1], sides, bark)
            tube(m, q[half:], r[half:], sides, bark_up)
        else:
            tube(m, q, r, sides, bark)
        out.append((o, float(base_r[bi]), m))
    out.sort(key=lambda t: (t[0] >= 2, -t[1]))
    return [(o, m) for o, _, m in out]


def _card_lod(clumps_tris: list[np.ndarray], cols: list[np.ndarray], z0: float, H: float, axis: np.ndarray, bark: np.ndarray,
              trunk_r: float, crown_base: float) -> Mesh:
    """LOD2: three crossed silhouette strips (6 height bins) plus two trunk quads, flat colours."""
    allv = np.concatenate([t.reshape(-1, 3) for t in clumps_tris])
    ctr = np.concatenate([np.repeat(c[None], len(t) * 3, 0) for t, c in zip(clumps_tris, cols, strict=True)])
    zlo, zhi = float(allv[:, 2].min()), float(allv[:, 2].max())
    lev = np.linspace(zlo, zhi, 7)
    m = Mesh()
    for ang in (0, 60, 120):
        d = np.array([math.cos(math.radians(ang)), math.sin(math.radians(ang)), 0.0])
        x = (allv - [*axis, 0]) @ d
        ring = []
        for z in lev:
            sel = np.abs(allv[:, 2] - z) <= (zhi - zlo) / 12
            ring.append((x[sel].min(), x[sel].max()) if sel.any() else (0.0, 0.0))
        for i in range(6):
            sel = (allv[:, 2] >= lev[i]) & (allv[:, 2] <= lev[i + 1])
            col = ctr[sel].mean(0) if sel.any() else cols[0]
            a = [*(axis + d[:2] * ring[i][0]), lev[i]]
            b = [*(axis + d[:2] * ring[i][1]), lev[i]]
            c2 = [*(axis + d[:2] * ring[i + 1][1]), lev[i + 1]]
            d2 = [*(axis + d[:2] * ring[i + 1][0]), lev[i + 1]]
            m.add(np.array([[a, b, c2], [a, c2, d2]]), col)
    for ang in (0, 90):
        d = np.array([math.cos(math.radians(ang)), math.sin(math.radians(ang)), 0.0])
        a, b = [*(axis - d[:2] * trunk_r), z0], [*(axis + d[:2] * trunk_r), z0]
        top = zlo + 0.25 * (zhi - zlo)
        c2, d2 = [*(axis + d[:2] * trunk_r * 0.7), top], [*(axis - d[:2] * trunk_r * 0.7), top]
        m.add(np.array([[a, b, c2], [a, c2, d2]]), bark)
    return m


def _fit_clumps(pts, k_target, level, prof, z0, H, axis, crown_r, rng, ref, budget, foliage):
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


def build(g: dict, species: str, dbh_cm: float, seed: int = 1, ref: dict | None = None) -> tuple[list[Mesh], dict]:
    prof = PROFILES[species]
    pal = shapes.PALETTES[species]
    rng = np.random.default_rng(seed)
    pos, lines, order = g["pos"], g["lines"], g["order"]
    H = float(pos[:, 2].max() - pos[:, 2].min())
    z0 = float(pos[:, 2].min())
    scale = H / 15.0
    base_r = pipe_radii(g, dbh_cm)
    bark = srgb(ref["palette"]["bark"] if ref and "bark" in ref.get("palette", {}) else pal["bark"])
    bark_up = srgb(pal.get("bark_upper", pal["bark"])) if not (ref and "bark" in ref.get("palette", {})) else bark
    foliage = [srgb(h) for h in (ref["palette"]["foliage"] if ref and ref.get("palette", {}).get("foliage") else pal["foliage"])]
    crown_base = max(prof.crown_base, ref["crown_base_frac"]) if ref else prof.crown_base
    axis = pos[np.argmin(pos[:, 2]), :2].copy()
    crown_r = float(np.percentile(np.hypot(pos[:, 0] - axis[0], pos[:, 1] - axis[1]), 98))
    cb = z0 + crown_base * H

    # foliage anchors: every point on branches of order >= 2 above the crown base
    pts = np.concatenate([pos[ln] for bi, ln in enumerate(lines) if order[bi] >= 2 and len(ln) > 1] or [np.zeros((0, 3))])
    pts = pts[(pts[:, 2] >= cb) & (np.hypot(pts[:, 0] - axis[0], pts[:, 1] - axis[1]) >= prof.inner_clear * crown_r)]
    if len(pts) > 8000:
        pts = pts[rng.choice(len(pts), 8000, replace=False)]
    depth = H * (1 - crown_base)
    n0 = max(4, round(prof.clumps_per_m * depth))

    b0, b1, b2 = LOD_BUDGETS
    # ---- LOD0
    trunk = _trunk_and_branches(g, species, prof, base_r, bark, bark_up, scale, prof.sides, 1.0, range(1, 2))
    trunk_n = sum(m.count() for _, m in trunk)
    level = 1 if n0 * 80 <= 0.5 * b0 else 0
    tris0, cols0, cl0 = _fit_clumps(pts, n0, level, prof, z0, H, axis, crown_r, rng, ref, int(0.62 * b0) - trunk_n, foliage)
    clump_n = sum(len(t) for t in tris0)
    m0 = Mesh()
    for _, m in trunk:
        for t, c in zip(m.tris, m.cols, strict=True):
            m0.add(t, c)
    for t, c in zip(tris0, cols0, strict=True):
        m0.add(t, c)
    branches = _trunk_and_branches(g, species, prof, base_r, bark, bark_up, scale, prof.sides, 1.0, range(2, 3))
    room = int(0.22 * b0)
    n_branch = 0
    used = 0
    for _, m in branches:
        if used + m.count() > room or trunk_n + clump_n + used + m.count() > b0 - 200:
            continue
        for t, c in zip(m.tris, m.cols, strict=True):
            m0.add(t, c)
        used += m.count()
        n_branch += 1
    # sprinkle: leaves or sprays on clump surfaces, fills up to the budget (pads: none)
    n_spr = 0
    left = b0 - m0.count() - 10
    if prof.kind != "pad" and tris0 and left > 20:
        out_ol = reduce_closed(np.asarray(shapes.LEAF_OUTLINES[species]), 10) if prof.kind == "broadleaf" else \
            reduce_closed(np.asarray(shapes.SPRAY_OUTLINE), 8) * np.array([shapes.SPRAY_WIDTH_SCALE, 1.0])
        per = len(out_ol)
        all_t = np.concatenate(tris0)
        all_c = np.concatenate([np.repeat(c[None], len(t), 0) for t, c in zip(tris0, cols0, strict=True)])
        nrm = np.cross(all_t[:, 1] - all_t[:, 0], all_t[:, 2] - all_t[:, 0])
        nrm = nrm / np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-9)
        cen = all_t.mean(1)
        ctr = np.concatenate([np.repeat(c["centre"][None], len(t), 0) for c, t in zip(cl0, tris0, strict=True)])
        nrm = np.where(((cen - ctr) * nrm).sum(1, keepdims=True) < 0, -nrm, nrm)  # outward
        ok = np.flatnonzero(nrm[:, 2] > -0.4)
        size = prof.foliage_size * math.sqrt(scale) * 1.1
        for i in rng.permutation(ok)[: min(left // per, 150)]:
            n = nrm[i]
            if prof.kind == "broadleaf":
                y = unit(0.7 * (np.array([0, 0, 1.0]) - n * n[2]) + 0.6 * n + rng.normal(0, 0.3, 3))
                x = unit(np.cross(y, n) + rng.normal(0, 0.1, 3))
                tri = polygon_tris(out_ol, cen[i] + n * 0.03, x, y, size)
            else:
                h = unit(np.array([n[0], n[1], 0.0]) + 1e-6)
                y = unit(h * 0.8 + np.array([0, 0, prof.spray_z]) + rng.normal(0, 0.1, 3))
                x = unit(np.cross(y, [0, 0, 1.0]))
                tri = polygon_tris(out_ol, cen[i], x, y, size * 1.2 * shapes.SPRAY_LENGTH_SCALE)
            if ref is not None:
                tri = clamp_envelope(tri.reshape(-1, 3), ref, axis, z0, H).reshape(-1, 3, 3)
            m0.add(tri, all_c[i] * 1.12)
            n_spr += 1

    # ---- LOD1: fewer clumps, 4-sided trunk, no branches or leaves
    trunk1 = _trunk_and_branches(g, species, prof, base_r, bark, bark_up, scale, 4, 3.0, range(1, 2))
    t1n = sum(m.count() for _, m in trunk1)
    tris1, cols1, cl1 = _fit_clumps(pts, int(np.clip(n0 // 2, 5, 24)), 0, prof, z0, H, axis, crown_r, rng, ref, b1 - t1n, foliage)
    m1 = Mesh()
    for _, m in trunk1:
        [m1.add(t, c) for t, c in zip(m.tris, m.cols, strict=True)]
    for t, c in zip(tris1, cols1, strict=True):
        m1.add(t, c)

    # ---- LOD2: crossed silhouette cards
    m2 = _card_lod(tris0, cols0, z0, H, axis, bark, max(float(base_r.max()), 0.04) * 0.5, crown_base)

    meshes = [m0, m1, m2]
    counts = [m.count() for m in meshes]
    for n, b in zip(counts, LOD_BUDGETS, strict=True):
        if n > b:
            raise RuntimeError(f"LOD triangle budget exceeded: {counts} vs {LOD_BUDGETS}")
    info = dict(species=species, height_m=round(H, 2), dbh_cm=dbh_cm, seed=seed, reference=bool(ref),
                clumps=[len(cl0), len(cl1)], branches_lod0=n_branch, sprinkle_lod0=n_spr,
                triangles={f"LOD{i}": n for i, n in enumerate(counts)}, budgets=dict(zip(("LOD0", "LOD1", "LOD2"), LOD_BUDGETS, strict=True)))
    return meshes, info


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
    ap.add_argument("--reference", type=Path, help="crown envelope + palette json (bands, crown_base_frac, top_frac, palette)")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    species = a.species or species_from_name(a.growth.name)
    m = re.search(r"_d(\d+)cm", a.growth.name)
    dbh = a.dbh_cm or (float(m.group(1)) if m else None)
    if dbh is None:
        raise SystemExit("DBH unknown: pass --dbh-cm")
    ref = load_reference(a.reference) if a.reference else None
    meshes, info = build(load_growth(a.growth), species, dbh, a.seed, ref)
    a.out.mkdir(parents=True, exist_ok=True)
    stem = a.growth.name.replace("_full_growth_data.json", "")
    for i, mesh in enumerate(meshes):
        mesh.write_ply(a.out / f"{stem}_LOD{i}.ply")
    (a.out / f"{stem}_clumps.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    print(json.dumps(info))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
