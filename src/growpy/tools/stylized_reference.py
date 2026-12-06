"""Extract a silhouette reference (width bands, palette) from a UE light-backdrop `_tree.png` render (E219).

Foliage rule: green-dominant pixel, g - max(r, b) >= GREEN_MARGIN. Trunk/dead twigs = other masked pixels.
Mask rule: pixel differs from the backdrop (per-row median of the left/right image border) by > MASK_DIST (RGB max-abs).
"""

import argparse
import datetime as dt
import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

MASK_DIST = 22
GREEN_MARGIN = 4
NB = 20


def _srgb2lab(rgb):
    c = rgb / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    m = np.array(
        [[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]]
    )
    xyz = lin @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 216 / 24389, np.cbrt(xyz), (24389 / 27 * xyz + 16) / 116)
    return np.stack(
        [116 * f[:, 1] - 16, 500 * (f[:, 0] - f[:, 1]), 200 * (f[:, 1] - f[:, 2])], 1
    )


def _lab2srgb(lab):
    fy = (lab[:, 0] + 16) / 116
    f = np.stack([fy + lab[:, 1] / 500, fy, fy - lab[:, 2] / 200], 1)
    xyz = np.where(f**3 > 216 / 24389, f**3, (116 * f - 16) * 27 / 24389) * np.array(
        [0.95047, 1.0, 1.08883]
    )
    m = np.linalg.inv(
        np.array(
            [
                [0.4124, 0.3576, 0.1805],
                [0.2126, 0.7152, 0.0722],
                [0.0193, 0.1192, 0.9505],
            ]
        )
    )
    lin = np.clip(xyz @ m.T, 0, 1)
    c = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * lin ** (1 / 2.4) - 0.055)
    return np.round(np.clip(c, 0, 1) * 255).astype(int)


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(int(v) for v in rgb)


def _kmeans(x, k, iters=30):
    rng = np.random.default_rng(0)
    c = x[rng.choice(len(x), k, replace=False)]
    for _ in range(iters):
        lab = np.argmin(((x[:, None] - c[None]) ** 2).sum(2), 1)
        c = np.array(
            [x[lab == i].mean(0) if (lab == i).any() else c[i] for i in range(k)]
        )
    return c


def _extent(m):
    """Per-row (left, right) extent of a bool mask; width 0 for empty rows."""
    any_ = m.any(1)
    left = np.where(any_, m.argmax(1), 0)
    right = np.where(any_, m.shape[1] - 1 - m[:, ::-1].argmax(1), -1)
    return np.where(any_, right - left + 1, 0), left


def mask_of(im):
    """Tree mask of an (h, w, 3) int RGB image: differs from the per-row backdrop median by > MASK_DIST."""
    border = np.concatenate([im[:, :8], im[:, -8:]], 1)
    bg = np.median(border, 1)[:, None, :]
    return ndimage.binary_opening(np.abs(im - bg).max(2) > MASK_DIST, np.ones((2, 2)))


def extract(png_path):
    p = Path(png_path)
    im = np.asarray(Image.open(p).convert("RGB")).astype(int)
    mask = mask_of(im)
    rows = np.where(mask.any(1))[0]
    top, bot = rows[0], rows[-1]
    h = int(bot - top + 1)
    r, g, b = im[..., 0], im[..., 1], im[..., 2]
    fol = mask & (g - np.maximum(r, b) >= GREEN_MARGIN)
    fol_c = ndimage.binary_opening(fol, np.ones((3, 3)))  # drop specks
    width, _ = _extent(fol_c)
    bands = []
    for k in range(NB):
        y1 = bot + 1 - int(round(k * h / NB))  # exclusive, ground = bot
        y0 = bot + 1 - int(round((k + 1) * h / NB))
        bands.append(round(float(width[y0:y1].max(initial=0)) / h, 4))
    fr = np.where(width > 0.02 * h)[0]
    crown_base = (bot - fr[-1]) / h if len(fr) else 0.0
    top_frac = (bot - fr[0] + 1) / h if len(fr) else 1.0
    # trunk: non-foliage run nearest the crown axis, rows 5-10 % height
    axis = np.median(np.where(fol_c)[1]) if fol_c.any() else im.shape[1] / 2
    nonfol = mask & ~fol
    tw, tpix = [], []
    for y in range(bot + 1 - int(0.10 * h), bot + 1 - int(0.05 * h)):
        lab, n = ndimage.label(nonfol[y])
        if n == 0:
            continue
        runs = [
            (np.abs(np.where(lab == i)[0].mean() - axis), i) for i in range(1, n + 1)
        ]
        i = min(runs)[1]
        xs = np.where(lab == i)[0]
        tw.append(len(xs))
        tpix.append(im[y, xs])
    trunk_w = float(np.median(tw)) / h if tw else 0.0
    bark = (
        np.median(np.concatenate(tpix), 0)
        if tpix
        else np.median(im[nonfol], 0)
        if nonfol.any()
        else np.zeros(3)
    )
    px = im[fol_c].astype(float)
    if len(px) > 20000:
        px = px[np.random.default_rng(0).choice(len(px), 20000, replace=False)]
    cen = _kmeans(_srgb2lab(px), 4)
    cen = cen[np.argsort(cen[:, 0])]
    return {
        "source": str(p),
        "mtime": dt.datetime.fromtimestamp(p.stat().st_mtime).isoformat(
            timespec="seconds"
        ),
        "height_px": h,
        "bands": bands,
        "crown_base_frac": round(float(crown_base), 4),
        "top_frac": round(float(top_frac), 4),
        "trunk_width_frac": round(trunk_w, 4),
        "palette": {"foliage": [_hex(c) for c in _lab2srgb(cen)], "bark": _hex(bark)},
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("png")
    ap.add_argument("-o", "--out", help="write JSON here instead of stdout")
    a = ap.parse_args(argv)
    s = json.dumps(extract(a.png), indent=1)
    if a.out:
        Path(a.out).write_text(s)
    else:
        print(s)


if __name__ == "__main__":
    main()
