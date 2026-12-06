"""Score a stylized tree (``growpy-stylized-export`` PLYs) against the library render it was fitted to (E219).

    growpy-stylized-score <dir>/<stem> --reference ref.json --out <dir> [--csv scores.csv] [--blender blender.exe]

``<dir>/<stem>_LOD{0,1,2}.ply`` and ``<stem>_clumps.json`` come from the export. Each PLY is rendered in Blender as a
flat silhouette (foliage green, bark brown, white backdrop, no ground) in the UE library framing: 1024 px square,
35 degree perspective, camera 0.6 h / tan(17.5 deg) away at 0.5 h looking horizontally. The silhouette goes through
``stylized_reference.extract`` (same bands, crown base, mask rule as the reference) and is compared with the reference
render named in the reference json (``source``):

* ``iou``: silhouette IoU against the reference mask closed over gaps up to 4 % of height and hole-filled (a stylized
  crown is solid; the raw mask of an open crown is mostly holes), after both masks are cut to their bounding rows, scaled to one height and bottom-aligned,
  columns aligned on the trunk (rows in the lowest 5 % of height); the better of the mask and its mirror image
  (the lean azimuth of a stand-in tree is arbitrary). ``iou_centred`` aligns columns on the mask centroid instead.
* ``crown_base_err``: |crown base - reference| in shares of tree height.
* ``band_err_mean`` / ``band_err_max``: |crown width - reference| per 5 % height band, in shares of the reference's
  widest band, over the bands where the reference crown is at least 10 % of that widest band.

Gate (E219): iou >= 0.75, crown_base_err <= 0.05, band_err_max <= 0.10. Without ``--reference`` only the triangle
counts are reported. The Blender step runs this file inside Blender (``-P``); the maths needs numpy only.
"""

from __future__ import annotations

import argparse
import os
import csv
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np

GATE = dict(iou=0.75, crown_base_err=0.05, band_err_max=0.10)
BLENDER = os.environ.get("GROWPY_BLENDER", "blender")  # Blender 5.x executable
RES, FOV_DEG = 1024, 35.0
FOLIAGE_RGB, BARK_RGB = (
    (40, 160, 40),
    (110, 70, 40),
)  # silhouette colours (sRGB): green passes extract's foliage rule
SILHOUETTE_BAND_MIN = (
    0.1  # bands with crown: reference width >= this share of its widest band
)


# ---------------------------------------------------------------- maths (numpy only)
def norm_mask(
    m: np.ndarray, align: str = "trunk", rows: int = 256, cols: int = 512
) -> np.ndarray:
    """Mask cut to its bounding rows, scaled to ``rows`` high, bottom-aligned; columns centred on the trunk or centroid."""
    ys, xs = np.nonzero(m)
    top, bot = ys.min(), ys.max()
    h = bot - top + 1
    ax = xs[ys >= bot - max(int(0.05 * h), 1)].mean() if align == "trunk" else xs.mean()
    f = rows / h
    sy = np.clip(
        np.floor(top + (np.arange(rows) + 0.5) / f).astype(int), 0, m.shape[0] - 1
    )
    sx = np.floor(ax + (np.arange(cols) - cols / 2 + 0.5) / f).astype(int)
    inside = (sx >= 0) & (sx < m.shape[1])
    return m[sy][:, np.clip(sx, 0, m.shape[1] - 1)] & inside[None, :]


def fill_mask(m: np.ndarray, gap: float = 0.04) -> np.ndarray:
    """Solid silhouette of a sparse render: close gaps up to ``gap`` * tree height, fill holes (a stylized crown is solid)."""
    from scipy import ndimage

    ys = np.nonzero(m.any(1))[0]
    k = max(int(gap * (ys[-1] - ys[0] + 1)), 1) | 1
    return ndimage.binary_fill_holes(
        ndimage.binary_closing(np.pad(m, k), np.ones((k, k)))
    )[k:-k, k:-k]


def iou(a: np.ndarray, b: np.ndarray) -> float:
    return float((a & b).sum() / max((a | b).sum(), 1))


def mask_iou(a: np.ndarray, b: np.ndarray, align: str = "trunk") -> float:
    """IoU of two masks of any size, height-normalised and bottom-aligned; best of b and its mirror image."""
    na, nb = norm_mask(a, align), norm_mask(b, align)
    return max(iou(na, nb), iou(na, nb[:, ::-1]))


def band_errors(ref_bands, bands) -> dict:
    """Per-band |width error| in shares of the reference's widest band, over the bands where the reference has crown."""
    r, s = np.asarray(ref_bands, float), np.asarray(bands, float)
    use = r >= SILHOUETTE_BAND_MIN * r.max()
    e = np.abs(s - r)[use] / r.max()
    return dict(
        band_err_mean=float(e.mean()),
        band_err_max=float(e.max()),
        bands_used=int(use.sum()),
    )


def score(sil: dict, ref: dict, sil_mask: np.ndarray, ref_mask: np.ndarray) -> dict:
    """``sil`` / ``ref``: extract()-style dicts (bands, crown_base_frac); masks from the two renders."""
    out = dict(
        iou=mask_iou(sil_mask, ref_mask),
        iou_centred=mask_iou(sil_mask, ref_mask, "centroid"),
        crown_base_err=abs(sil["crown_base_frac"] - ref["crown_base_frac"]),
        **band_errors(ref["bands"], sil["bands"]),
    )
    out["pass"] = bool(
        out["iou"] >= GATE["iou"]
        and out["crown_base_err"] <= GATE["crown_base_err"]
        and out["band_err_max"] <= GATE["band_err_max"]
    )
    return out


def read_ply(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Unwelded ascii PLY from ``growpy-stylized-export``: triangles (n, 3, 3) and 8-bit colours (n, 3) per face."""
    lines = Path(path).read_text(encoding="ascii").splitlines()
    nv = int(next(x for x in lines if x.startswith("element vertex")).split()[2])
    start = lines.index("end_header") + 1
    v = np.array([ln.split() for ln in lines[start : start + nv]], float)
    return v[:, :3].reshape(-1, 3, 3), v[::3, 3:6].astype(int)


# ---------------------------------------------------------------- Blender step
def _blender_main(out_dir: str, bark_csv: str, plys: list[str]) -> None:
    import bpy

    bark = {
        tuple(int(h[i : i + 2], 16) for i in (1, 3, 5))
        for h in bark_csv.split(",")
        if h
    }
    lin = lambda rgb: (
        tuple(
            (
                (c / 255) / 12.92
                if c / 255 <= 0.04045
                else ((c / 255 + 0.055) / 1.055) ** 2.4
            )
            for c in rgb
        )
        + (1.0,)
    )
    for o in list(bpy.data.objects):  # factory startup brings a cube, light and camera
        bpy.data.objects.remove(o)
    sc = bpy.context.scene
    for eng in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        try:
            sc.render.engine = eng
            break
        except TypeError:
            continue
    sc.render.resolution_x = sc.render.resolution_y = RES
    sc.view_settings.view_transform, sc.view_settings.look = "Standard", "None"
    w = bpy.data.worlds.new("w")
    w.use_nodes = True
    w.node_tree.nodes["Background"].inputs["Color"].default_value = (1, 1, 1, 1)
    sc.world = w
    mats = []
    for rgb in (FOLIAGE_RGB, BARK_RGB):
        m = bpy.data.materials.new("m")
        m.use_nodes = True
        nt = m.node_tree
        nt.nodes.clear()
        emi, out = (
            nt.nodes.new("ShaderNodeEmission"),
            nt.nodes.new("ShaderNodeOutputMaterial"),
        )
        emi.inputs["Color"].default_value = lin(rgb)
        nt.links.new(emi.outputs[0], out.inputs["Surface"])
        mats.append(m)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    cam.data.angle = math.radians(FOV_DEG)
    cam.data.clip_end = 1000
    sc.camera = cam
    for ply in plys:
        tri, col = read_ply(Path(ply))
        v = tri.reshape(-1, 3)
        me = bpy.data.meshes.new("t")
        me.from_pydata(v.tolist(), [], np.arange(len(v)).reshape(-1, 3).tolist())
        me.materials.append(mats[0])
        me.materials.append(mats[1])
        me.polygons.foreach_set(
            "material_index", np.array([int(tuple(c) in bark) for c in col])
        )
        ob = bpy.data.objects.new("t", me)
        sc.collection.objects.link(ob)
        z0, z1 = v[:, 2].min(), v[:, 2].max()
        h = z1 - z0
        base = v[v[:, 2] < z0 + 0.02 * h, :2].mean(0)
        cam.location = (
            base[0],
            -0.6 * h / math.tan(math.radians(FOV_DEG / 2)),
            z0 + 0.5 * h,
        )
        cam.rotation_euler = (math.pi / 2, 0, 0)
        sc.render.filepath = str(Path(out_dir) / (Path(ply).stem + "_sil.png"))
        bpy.ops.render.render(write_still=True)
        bpy.data.objects.remove(ob)


# ---------------------------------------------------------------- driver
def score_tree(
    stem: Path, ref_path: Path | None, out_dir: Path, blender: str = BLENDER
) -> list[dict]:
    """Score the three LODs of ``stem`` (path without ``_LOD<n>.ply``); rows with triangle counts only when ``ref_path`` is None."""
    info = json.loads(
        (stem.parent / (stem.name + "_clumps.json")).read_text(encoding="utf-8")
    )
    rows = [
        dict(
            tree=stem.name,
            species=info["species"],
            lod=i,
            tris=info["triangles"][f"LOD{i}"],
        )
        for i in range(3)
    ]
    if ref_path is None:
        return rows
    from PIL import Image

    from growpy.tools.stylized_reference import extract, mask_of

    ref = json.loads(Path(ref_path).read_text(encoding="utf-8"))
    ref_mask = fill_mask(
        mask_of(np.asarray(Image.open(ref["source"]).convert("RGB")).astype(int))
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    plys = [str(stem.parent / f"{stem.name}_LOD{i}.ply") for i in range(3)]
    subprocess.run(
        [
            blender,
            "-b",
            "--factory-startup",
            "-P",
            __file__,
            "--",
            "render",
            str(out_dir),
            ",".join(info["bark"]),
            *plys,
        ],
        check=True,
        capture_output=True,
    )
    for i, r in enumerate(rows):
        png = out_dir / f"{stem.name}_LOD{i}_sil.png"
        sil = extract(png)
        sil_mask = mask_of(np.asarray(Image.open(png).convert("RGB")).astype(int))
        r.update(
            score(sil, ref, sil_mask, ref_mask),
            reference=str(ref_path),
            silhouette=str(png),
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "stem", type=Path, help="<dir>/<name> of <name>_LOD0.ply (no suffix)"
    )
    ap.add_argument(
        "--reference",
        type=Path,
        help="reference json from growpy.tools.stylized_reference (its 'source' is the render)",
    )
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--csv", type=Path, help="append one row per LOD here")
    ap.add_argument("--blender", default=BLENDER)
    a = ap.parse_args(argv)
    rows = score_tree(a.stem, a.reference, a.out, a.blender)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / f"{a.stem.name}_score.json").write_text(
        json.dumps(rows, indent=1), encoding="utf-8"
    )
    if a.csv:
        new = not a.csv.exists()
        keys = [
            "tree",
            "species",
            "lod",
            "tris",
            "iou",
            "iou_centred",
            "crown_base_err",
            "band_err_mean",
            "band_err_max",
            "bands_used",
            "pass",
        ]
        with a.csv.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, keys, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerows(rows)
    for r in rows:
        print(
            {
                k: (round(v, 3) if isinstance(v, float) else v)
                for k, v in r.items()
                if k not in ("reference", "silhouette")
            }
        )
    return 0


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    if args[:1] == ["render"]:
        _blender_main(args[1], args[2], args[3:])
    else:
        raise SystemExit(main())
