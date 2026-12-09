# ruff: noqa: E501
"""Limb pose post-process (E205): rigid limb rotation to the target insertion angle."""

from dataclasses import replace
from pathlib import Path

import numpy as np

from growpy.tools.limb_pose import (
    _limb_noise,
    jitter_spread,
    limb_pose,
    maguire_eq6c_cm,
)
from growpy.utils.limb_rule import load_limb_rules

RULES = load_limb_rules(Path(__file__).parents[3] / "config" / "limb_rules.toml")
DFIR = RULES["douglas_fir"]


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
    posed, rows = limb_pose(data, DFIR, turn_share=1.0)
    before = np.array(data["points"]["positions"])
    after = np.array(posed["points"]["positions"])
    assert len(rows) == 8
    for r in rows:
        assert abs(r["after_deg"] - r["target_deg"]) < 0.5
        assert abs(r["before_deg"] - 90.0) < 1e-6
        assert min(DFIR.angle_deg) - 1e-9 <= r["target_deg"] <= max(DFIR.angle_deg) + 1e-9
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
    posed, rows = limb_pose(data, DFIR, thickness=True, dbh_cm=30.0)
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


def test_turn_share_and_length_scale():
    data = _skeleton()
    posed, rows = limb_pose(data, DFIR, turn_share=0.6, length_scale=0.88)
    for r in rows:
        want = r["before_deg"] - 0.6 * (r["before_deg"] - r["target_deg"])
        assert abs(r["after_deg"] - want) < 0.5
        assert abs(r["length_m"] - 0.88 * 2.0) < 1e-6  # the 2 m limbs, radii untouched
    rad = posed["points"]["attributes"]["budLateralMeristem"]["values"]
    assert rad == data["points"]["attributes"]["budLateralMeristem"]["values"]


def test_jitter_is_per_limb_stable_and_grows_with_height():
    a = jitter_spread(5.0)
    b = jitter_spread(40.0)
    assert all(x < y for x, y in zip(a, b, strict=True)) and jitter_spread(90.0) == jitter_spread(
        45.0
    )
    head = np.array([1.0, 0.0, 0.2])
    # the same limb (attach height, azimuth) draws the same noise at every stage
    assert np.allclose(_limb_noise(12.03, head, 0), _limb_noise(12.01, 2 * head, 0))
    assert not np.allclose(_limb_noise(12.0, head, 0), _limb_noise(14.0, head, 0))
    data = _skeleton()
    _, r1 = limb_pose(data, DFIR, jitter=True)
    _, r2 = limb_pose(data, DFIR, jitter=True)
    assert r1 == r2  # deterministic
    assert np.std([r["angle_jitter_deg"] for r in r1]) > 0.5
    assert np.std([r["azimuth_jitter_deg"] for r in r1]) > 0.5
    assert len({r["length_scale"] for r in r1}) > 1


def test_rule_turn_share_is_the_owner_adopted_value():
    # E205/E209 verdict (owner 2026-12-03): 80 % of the turn to Hein 2008
    _, rows = limb_pose(_skeleton(), DFIR)
    for r in rows:
        want = r["before_deg"] - 0.8 * (r["before_deg"] - r["target_deg"])
        assert abs(r["after_deg"] - want) < 0.5


def test_cap_length_scales_only_limbs_over_the_cap():
    data = _skeleton()  # 10 m tree, 2 m limbs; caps 0.5 m at the apex .. 4 m at the base
    rule = replace(DFIR, length_coef=(0.05, 0.1, 0.2, 0.3, 0.4), length_exponent=1.0)
    posed, rows = limb_pose(data, rule, cap_length=True)
    for r in rows:
        assert r["length_before_m"] == 2.0
        if r["cap_m"] < 2.0:
            assert r["capped"] and abs(r["length_m"] - r["cap_m"]) < 1e-6
        else:
            assert not r["capped"] and abs(r["length_m"] - 2.0) < 1e-6
    assert any(r["capped"] for r in rows) and any(not r["capped"] for r in rows)
    rad = posed["points"]["attributes"]["budLateralMeristem"]["values"]
    assert rad == data["points"]["attributes"]["budLateralMeristem"]["values"]


def test_pve_dump_layout_branch_order_without_bud_direction():
    data = _skeleton()
    attrs = data["primitives"]["attributes"]
    attrs["branchOrder"] = {"values": [h - 1 for h in attrs.pop("branchHierarchyNumber")["values"]]}
    del data["points"]["attributes"]["budDirection"]
    _, rows = limb_pose(data, DFIR, turn_share=1.0, cap_length=True)
    assert len(rows) == 8
    assert all(abs(r["after_deg"] - r["target_deg"]) < 0.5 for r in rows)


def test_library_pose_is_the_e209_pose_without_cap_and_poses_once():
    import pytest

    from growpy.tools.limb_pose import library_pose

    data = _skeleton()
    posed, rows = library_pose(data, DFIR)
    want, _ = limb_pose(data, DFIR, turn_share=0.8, jitter=True, length_scale=0.88)
    assert posed["points"]["positions"] == want["points"]["positions"]
    assert not any(r["capped"] for r in rows)
    assert posed["metadata"]["limb_pose"]["cap_length"] is False
    with pytest.raises(ValueError, match="already posed"):
        library_pose(posed, DFIR)
    with pytest.raises(ValueError, match="no library pose"):
        library_pose(data, RULES["european_beech"])
