# ruff: noqa: E501
"""Limb pose post-process (E205): rigid limb rotation to the target insertion angle."""

import numpy as np

from growpy.tools.limb_pose import DEPTH_KNOTS, HEIN2008_DEG, limb_pose, maguire_eq6c_cm


def _skeleton():
    """Vertical trunk 0-10 m (Y-up), a horizontal 2 m limb every metre from 2 to 9 m,
    each with a 0.5 m side shoot; radius 0.2 on the trunk, 0.05 on the limbs."""
    pos = [[0.0, float(z), 0.0] for z in range(11)]
    prims, parent = [list(range(11))], [0]
    for z in range(2, 10):
        a = len(pos)
        az = 0.7 * z
        d = np.array([np.cos(az), 0.0, np.sin(az)])
        pos += [list(np.array([0.0, z, 0.0]) + d * s) for s in (0.5, 1.0, 1.5, 2.0)]
        limb_number = len(prims) + 1  # branchNumber = index + 1
        prims.append([z, a, a + 1, a + 2, a + 3])
        parent.append(1)
        side = np.array([-d[2], 0.0, d[0]])
        pos.append(list(np.array(pos[a + 1]) + 0.5 * side))
        prims.append([a + 1, len(pos) - 1])
        parent.append(limb_number)
    n = len(prims)
    hier = [1] + [2 if parent[i] == 1 else 3 for i in range(1, n)]
    rad = [[0.2 if i < 11 else 0.05] + [0.0] * 6 for i in range(len(pos))]
    bud = [[0.0, 1.0, 0.0] for _ in pos]
    data = {
        "points": {
            "positions": pos,
            "attributes": {
                "budLateralMeristem": {
                    "isArray": True,
                    "size": 1,
                    "type": "float",
                    "values": rad,
                },
                "budDirection": {
                    "isArray": True,
                    "size": 3,
                    "type": "float",
                    "values": bud,
                },
            },
        },
        "primitives": {
            "points": prims,
            "attributes": {
                "branchNumber": {"values": list(range(1, n + 1))},
                "branchParentNumber": {"values": parent},
                "branchHierarchyNumber": {"values": hier},
            },
        },
    }
    return data


def test_limbs_reach_target_angle_rigidly():
    data = _skeleton()
    posed, rows = limb_pose(data)
    before = np.array(data["points"]["positions"])
    after = np.array(posed["points"]["positions"])
    assert len(rows) == 8
    for r in rows:
        assert abs(r["after_deg"] - r["target_deg"]) < 0.5
        assert abs(r["before_deg"] - 90.0) < 1e-6
        assert min(HEIN2008_DEG) - 1e-9 <= r["target_deg"] <= max(HEIN2008_DEG) + 1e-9
    assert np.allclose(after[:11], before[:11])  # trunk untouched
    # rigid: every limb sub-tree keeps its point-to-point distances
    prims = data["primitives"]["points"]
    for i in range(1, len(prims), 2):
        pts = sorted(set(prims[i] + prims[i + 1]))
        db = np.linalg.norm(before[pts][:, None] - before[pts][None], axis=2)
        da = np.linalg.norm(after[pts][:, None] - after[pts][None], axis=2)
        assert np.allclose(da, db)
    # an upturned limb rises, and its bud directions turn with it
    assert after[prims[1][-1], 1] > before[prims[1][-1], 1]
    assert posed["points"]["attributes"]["budDirection"]["values"][prims[1][1]] != [
        0.0,
        1.0,
        0.0,
    ]
    # the input is not modified
    assert np.allclose(np.array(data["points"]["positions"]), before)


def test_thickness_caps_only_limbs_above_eq6c():
    data = _skeleton()
    posed, rows = limb_pose(data, thickness=True, dbh_cm=30.0)
    rad = posed["points"]["attributes"]["budLateralMeristem"]["values"]
    assert all(v[0] == 0.2 for v in rad[:11])
    for r in rows:
        assert r["diam_scale"] <= 1.0
    # limb own diameter 0.1 m * profile mean = 82 mm, above eq 6c everywhere for this tree
    assert all(r["diam_scale"] < 1.0 for r in rows)


def test_eq6c_reproduces_tree_structure_curve():
    # tree-structure conifer_branch_curves.csv, H35/DBH45/CR0.45: 1.15 cm at 0.1, 4.00 at 1.0
    cl = 0.45 * 35
    assert abs(float(maguire_eq6c_cm(0.1, 45.0, 35.0, cl)) - 1.15) < 0.01
    assert abs(float(maguire_eq6c_cm(1.0, 45.0, 35.0, cl)) - 4.00) < 0.01
    assert DEPTH_KNOTS[0] < DEPTH_KNOTS[1] < DEPTH_KNOTS[2]
