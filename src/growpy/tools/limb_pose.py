# ruff: noqa: E501
"""Limb pose post-process on a growth JSON (E205, owner-directed for Douglas fir, 2026-12-02).

Grove's Douglas fir limbs leave the stem at 92-103 deg in every crown third; the literature
says 58 / 76 / 79 deg (top / mid / bottom, Hein 2008), and no Grove knob reaches it (E197).
This rotates each first-order limb on the trunk, with its whole sub-tree, rigidly about its
attach point to the target insertion angle of its crown depth. The limb keeps its shape (no
added bend) and its azimuth; ``budDirection`` turns with it. The trunk is not touched, so
DBH, base flare and the export path stay Grove-native.

Second, separately reported lever (``--thickness``): every limb sub-tree is scaled down so the
limb's own base diameter (its second point; the first is the shared trunk point) stays at or
below Maguire et al. 1999 eq 6c, the max branch diameter per whorl at that crown depth.

Crown depth follows tree-structure's ``trunk_branches_of``: crown base = p10 of the attach
heights of first-order limbs >= 0.5 m, relative depth = (height - attach) / crown length,
head = the point 0.3 m along the limb. Files are Y-up (json[1] = height).

    python -m growpy.tools.limb_pose <growth JSON>... --out-dir DIR [--thickness]
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path

import numpy as np

# Hein 2008 insertion angle per crown third (tree-structure conifer_branch_curves.csv medians),
# placed at the third centres and interpolated, so no step appears at a third boundary
DEPTH_KNOTS = (1 / 6, 1 / 2, 5 / 6)
HEIN2008_DEG = (57.8, 75.6, 79.2)
HEAD_M = 0.3
MIN_BRANCH_M = 0.5
PROFILE_MEAN = (
    0.8215  # stored radius = mesh radius / profile mean (forest_stages profile_mean)
)


def maguire_eq6c_cm(rel_depth, dbh_cm: float, height_m: float, crown_len_m: float):
    """Max branch diameter per whorl (cm), Maguire et al. 1999 eq 6c, Table 7; MCW with DBH
    in inches (the unit that reproduces the paper's Fig. 1, tree-structure literature notes)."""
    dbh_in = dbh_cm / 2.54
    cr = min(max(crown_len_m / height_m, 0.05), 1.0)
    mcw = 1.4081 + 0.5616 * dbh_in - 0.003448 * dbh_in**2
    cw = mcw * cr ** (0.01431509 * crown_len_m + 0.07224024 * dbh_cm / height_m)
    z = np.clip(
        1.0 - np.asarray(rel_depth, dtype=float), 0.0, 1.0
    )  # height above crown base / CL
    return 0.3676 * cw**1.1501 * (1.0 - np.sqrt(z)) ** (0.5569 * z**2.7096)


def _rotation(axis: np.ndarray, angle: float) -> np.ndarray:
    k = axis / np.linalg.norm(axis)
    kx = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(angle) * kx + (1 - np.cos(angle)) * kx @ kx


def _at_arc(pts: np.ndarray, s: float) -> np.ndarray:
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    arc = np.concatenate([[0.0], np.cumsum(seg)])
    return np.array([np.interp(min(s, arc[-1]), arc, pts[:, i]) for i in range(3)])


def _angle_deg(a: np.ndarray, b: np.ndarray) -> float:
    c = a @ b / (np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.degrees(np.arccos(np.clip(c, -1.0, 1.0))))


def limb_pose(
    data: dict,
    target_deg=HEIN2008_DEG,
    thickness: bool = False,
    dbh_cm: float | None = None,
) -> tuple[dict, list[dict]]:
    """Return a posed copy of ``data`` and one stats row per first-order limb on the trunk."""
    out = copy.deepcopy(data)
    pos = np.asarray(out["points"]["positions"], dtype=float)
    prims = out["primitives"]["points"]
    attrs = out["primitives"]["attributes"]
    hier = attrs["branchHierarchyNumber"]["values"]
    index_of = {n: i for i, n in enumerate(attrs["branchNumber"]["values"])}
    children: dict[int, list[int]] = {}
    for i, pn in enumerate(attrs["branchParentNumber"]["values"]):
        if pn in index_of and index_of[pn] != i:
            children.setdefault(index_of[pn], []).append(i)
    trunk = [i for i, h in enumerate(hier) if h == 1]
    trunk_pts = {p: (t, k) for t in trunk for k, p in enumerate(prims[t])}
    limbs = [i for t in trunk for i in children.get(t, []) if len(prims[i]) >= 2]

    def length(i):
        return float(np.linalg.norm(np.diff(pos[prims[i]], axis=0), axis=1).sum())

    height = float(pos[:, 1].max())
    z_attach = [pos[prims[i][0], 1] for i in limbs if length(i) >= MIN_BRANCH_M]
    if not z_attach:
        return out, []
    base = float(np.quantile(z_attach, 0.1))
    crown_len = height - base
    radius = out["points"]["attributes"]["budLateralMeristem"]["values"]
    bud_dir = out["points"]["attributes"]["budDirection"]["values"]
    rows = []
    for i in limbs:
        pivot_idx = prims[i][0]
        if pivot_idx not in trunk_pts:
            continue
        sub, stack = [], [i]
        while stack:
            j = stack.pop()
            sub.append(j)
            stack.extend(children.get(j, []))
        moving = sorted({p for j in sub for p in prims[j]} - set(trunk_pts))
        pivot = pos[pivot_idx].copy()
        t, k = trunk_pts[pivot_idx]
        tp = prims[t]
        stem = pos[tp[min(k + 1, len(tp) - 1)]] - pos[tp[max(k - 1, 0)]]
        head = _at_arc(pos[prims[i]], HEAD_M) - pivot
        rel = (height - pivot[1]) / crown_len if crown_len > 0 else 1.0
        before = _angle_deg(head, stem)
        target = float(np.interp(rel, DEPTH_KNOTS, target_deg))
        axis = np.cross(head, stem)
        turned = 0.0
        if np.linalg.norm(axis) > 1e-9 and moving:
            turned = before - target  # positive turns the head toward the stem
            rot = _rotation(axis, np.radians(turned))
            pos[moving] = (pos[moving] - pivot) @ rot.T + pivot
            for p in moving:
                v = np.asarray(bud_dir[p], dtype=float).reshape(-1, 3) @ rot.T
                bud_dir[p] = v.ravel().tolist()
        r_own = radius[prims[i][1]][0]
        scale = 1.0
        if thickness and dbh_cm:
            cap_cm = float(maguire_eq6c_cm(rel, dbh_cm, height, crown_len))
            own_cm = 200.0 * r_own * PROFILE_MEAN
            if own_cm > cap_cm > 0:
                scale = cap_cm / own_cm
                for p in moving:
                    radius[p][0] *= scale
        rows.append(
            {
                "branch": i,
                "rel_depth": round(rel, 3),
                "length_m": round(length(i), 3),
                "before_deg": round(before, 2),
                "target_deg": round(target, 2),
                "turned_deg": round(turned, 2),
                "after_deg": round(
                    _angle_deg(_at_arc(pos[prims[i]], HEAD_M) - pivot, stem), 2
                ),
                "own_diam_mm": round(2000.0 * r_own * PROFILE_MEAN, 1),
                "diam_scale": round(scale, 3),
            }
        )
    out["points"]["positions"] = pos.tolist()
    return out, rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument(
        "--thickness", action="store_true", help="also cap limb diameters at eq 6c"
    )
    args = ap.parse_args(argv)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    import csv

    with open(args.out_dir / "limb_pose.csv", "w", newline="", encoding="utf-8") as fh:
        w = None
        for f in args.files:
            m = re.search(r"_d(\d+)cm_", f.name)
            posed, rows = limb_pose(
                json.loads(f.read_text(encoding="utf-8")),
                thickness=args.thickness,
                dbh_cm=float(m[1]) if m else None,
            )
            (args.out_dir / f.name).write_text(json.dumps(posed), encoding="utf-8")
            for r in rows:
                r = {"file": f.name, **r}
                if w is None:
                    w = csv.DictWriter(fh, fieldnames=list(r))
                    w.writeheader()
                w.writerow(r)
            turned = [r["turned_deg"] for r in rows]
            print(
                f"{f.name}: {len(rows)} limbs, turned median {np.median(turned):.1f} deg, "
                f"scaled {sum(r['diam_scale'] < 1 for r in rows)}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
