"""Limb dressing (E231, E235): per-metre counts on a hand-worked skeleton, systems only
on long limbs, flat-lying orientation, budget thinning, spec validation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from growpy.config.pve_calibration import (
    CrownCut,
    LimbDressingSpec,
    _limb_dressing,
    load_pve_calibration,
)
from growpy.io.unreal.pve_graph_builder import DistributorSpec, _distributor_payload
from growpy.io.unreal.pve_growth_data_exporter import _attr
from growpy.io.unreal.pve_limb_dressing import (
    Part,
    crown_cut,
    drop_outlier_limb,
    density_for,
    limb_dressing_layout,
    pick_parts,
)


def _tree(tmp_path: Path) -> Path:
    """Y-up growth JSON: a 10 m trunk (1 m steps), one straight 2 m limb (0.1 m steps)
    at 5 m, one 0.2 m order-2 lateral at the limb's middle and a 1 m limb at 8 m."""
    positions = [[0.0, float(i), 0.0] for i in range(11)]
    trunk = list(range(11))
    limb = [5]
    for j in range(1, 21):
        positions.append([0.1 * j, 5.0, 0.0])
        limb.append(len(positions) - 1)
    lateral = [limb[10]]
    for j in (1, 2):
        positions.append([1.0, 5.0, 0.1 * j])
        lateral.append(len(positions) - 1)
    short = [8]
    for j in range(1, 11):
        positions.append([-0.1 * j, 8.0, 0.0])
        short.append(len(positions) - 1)
    radii = (
        [[0.1, 0.0]] * 11 + [[0.02, 0.0]] * 20 + [[0.005, 0.0]] * 2 + [[0.01, 0.0]] * 10
    )
    gens = [[1]] * 11 + [[2]] * 20 + [[3]] * 2 + [[2]] * 10
    path = tmp_path / "T_r08_h10m_growth_data.json"
    path.write_text(
        json.dumps(
            {
                "points": {
                    "positions": positions,
                    "attributes": {
                        "budLateralMeristem": {"values": radii},
                        "budDevelopment": {"values": gens},
                    },
                },
                "primitives": {
                    "points": [trunk, limb, lateral, short],
                    "attributes": {
                        "branchParentNumber": {"values": [-1, 0, 1, 0]},
                        "branchNumber": {"values": [0, 1, 2, 3]},
                    },
                },
            }
        )
    )
    return path


SPEC = {
    "spray_tiers": ("_a",),
    "spray_per_m": 5.0,
    "spray_relative_start": 0.2,
    "spray_base_scale": 2.0,
    "spray_generations": (2, 2),
    "system_tiers": ("S_p01",),
    "system_min_limb_m": 2.0,
    "system_relative_start": 0.5,
    "system_base_scale": 1.6,
    "random_scale": (1.0, 1.0),
    "max_triangles": 1e9,
    "max_upscale": 1.3,
    "flatten_up": 0.6,
    "face_up": 1.0,
    "roll_deg": 25.0,
    "tilt_jitter_deg": 7.5,
    "crown_cut": CrownCut(((0.0, 0.0),)),
}
SPRAY = Part("/Game/a", 0.0136, 8673)
SYSTEM = Part("/Game/S_p01", 0.0623, 60816)


def test_five_per_metre_sprays_and_systems_only_on_limbs_of_two_metres(tmp_path):
    # MegaPlants spruce A-C: 4.1-6.2 hanging parts per metre of limb (E231).
    # L_max = trunk 10 m, so spray density 50: the 2 m limb gets int(50 * 2 / 10) = 10
    # loops over [0.2, 1], the 1 m limb 5. The 0.2 m lateral would get one spray from
    # PVE's one-per-branch floor; limbs only: none.
    # Systems (E235): density 2 x 10 / 2.0 = 10 at relative start 0, so the 2 m limb
    # gets int(10 * 2 / 10) = 2 loops, the first on the root (dropped by PVE), the
    # second at the tip: one system. The 1 m limb gets 1 loop, on its root: none.
    assert density_for(5.0, 10.0) == 50
    lay = limb_dressing_layout(
        _tree(tmp_path),
        DistributorSpec(branch_density=1),
        LimbDressingSpec(**SPEC),
        10.0,
        [SPRAY],
        [SYSTEM],
    )
    assert lay.spray_instances == 10 + 5
    assert lay.system_instances == 1
    assert (
        lay.distributor.relative_start == 0.2 and lay.distributor.spacing_ramp is None
    )
    assert (
        lay.distributor.scale_ramp == (1.0, 1.0) and lay.distributor.conditions is None
    )
    system = lay.layers[0].distributor
    assert system.relative_start == 0.0 and system.branch_density == 10
    assert system.spacing_ramp == ((0.0, 0.0), (1e-3, 0.5), (1.0, 1.0))
    assert lay.triangles == 15 * 8673 + 1 * 60816
    # leaf area = n * area * base_scale^2 (random 1..1)
    assert lay.area_m2 == pytest.approx(15 * 0.0136 * 4.0 + 1 * 0.0623 * 1.6**2)


def test_parts_lie_flat_faces_up_with_a_small_roll(tmp_path):
    # E235: the species pose (droop + full roll) is replaced on both tiers by an aim
    # that flattens the growth axis, a face entry to world up, a +-25 deg roll and
    # a +-7.5 deg pitch (owner 2026-12-09: not all perfectly flat)
    lay = limb_dressing_layout(
        _tree(tmp_path),
        DistributorSpec(branch_density=1),
        LimbDressingSpec(**SPEC),
        10.0,
        [SPRAY],
        [SYSTEM],
    )
    for d in (lay.distributor, lay.layers[0].distributor):
        assert d.aim.vector2 == "AXIS_FLATTEN" and d.aim.strength == 0.6
        assert d.aim.axis == (0.0, 0.0, 1.0)
        assert d.face.vector2 == "AXIS_AIM" and d.face.axis == (0.0, 0.0, 1.0)
        assert d.face.strength == 1.0
        assert [(j.mode, j.degrees) for j in d.jitter] == [
            ("ROLL", 25.0),
            ("PITCH", 7.5),
        ]
    # the engine takes the half-range as a fraction of 180 deg: 7.5 / 180 = 1 / 24
    payload = _distributor_payload(lay.distributor)["jitter"]
    assert payload[1]["mode"] == "PITCH"
    assert payload[1]["strength"] == pytest.approx(1.0 / 24.0)
    no_flat = limb_dressing_layout(
        _tree(tmp_path),
        DistributorSpec(branch_density=1),
        LimbDressingSpec(**{**SPEC, "flatten_up": 0.0}),
        10.0,
        [SPRAY],
        [SYSTEM],
    )
    assert no_flat.distributor.aim is None


def test_over_the_cap_both_tiers_thin_and_parts_grow_at_most_max_upscale(tmp_path):
    lay = limb_dressing_layout(
        _tree(tmp_path),
        DistributorSpec(branch_density=1),
        LimbDressingSpec(**{**SPEC, "max_triangles": 100_000.0}),
        10.0,
        [SPRAY],
        [SYSTEM],
    )
    assert lay.thin < 1.0
    assert lay.upscale == pytest.approx(min(1 / lay.thin**0.5, 1.3))
    assert lay.distributor.base_scale == pytest.approx(2.0 * lay.upscale)
    assert lay.triangles <= 100_000.0 * 1.01
    # systems thin by mask entries (PVE's one-per-limb floor):
    # keep share 1 / (1 + k) for one system part
    masks = round(1.0 / lay.thin - 1.0)
    assert masks >= 1
    if lay.layers:
        assert sum(e.use_as_mask for e in lay.layers[0].palette) == masks


def test_spec_rejects_bad_windows_and_loader_rejects_unknown_keys():
    with pytest.raises(ValueError):
        LimbDressingSpec(**{**SPEC, "spray_relative_start": 1.0})
    with pytest.raises(ValueError):
        LimbDressingSpec(**{**SPEC, "max_upscale": 0.9})
    with pytest.raises(ValueError):
        LimbDressingSpec(**{**SPEC, "spray_generations": (1, 2)})
    with pytest.raises(ValueError):
        LimbDressingSpec(**{**SPEC, "system_min_limb_m": 0.0})
    with pytest.raises(ValueError):
        LimbDressingSpec(**{**SPEC, "face_up": 1.5})
    with pytest.raises(ValueError):
        LimbDressingSpec(**{**SPEC, "roll_deg": 0.0})
    with pytest.raises(ValueError):
        LimbDressingSpec(**{**SPEC, "tilt_jitter_deg": 90.0})
    for classes in (
        ((0.0, 1.0),),
        ((5.0, 0.5),),
        ((0.0, 0.1), (10.0, 0.2), (5.0, 0.3)),
    ):
        with pytest.raises(ValueError):
            CrownCut(classes)
    raw = {k: list(v) if isinstance(v, tuple) else v for k, v in SPEC.items()}
    raw["crown_cut"] = [[0.0, 0.0]]
    with pytest.raises(TypeError):
        _limb_dressing({**raw, "typo": 1})
    assert _limb_dressing(raw) == LimbDressingSpec(**SPEC)


def _skeleton(branches, parents, gens=None) -> dict:
    """A growth JSON from polylines (y = up) and 1-based parent numbers (0 = trunk)."""
    positions, branch_points, gen_of_point, chains = [], [], [], []
    for b, pts in enumerate(branches):
        branch_points.append(list(range(len(positions), len(positions) + len(pts))))
        positions.extend(pts)
        gen_of_point.extend([[gens[b] if gens else 1]] * len(pts))
        chains.append(chains[parents[b] - 1] + [parents[b]] if parents[b] else [0])
    n = len(branches)
    children = [[c + 1 for c, p in enumerate(parents) if p == b + 1] for b in range(n)]
    return {
        "points": {
            "positions": positions,
            "attributes": {"budDevelopment": _attr("int", 1, False, gen_of_point)},
        },
        "primitives": {
            "points": branch_points,
            "attributes": {
                "parents": _attr("int", 1, True, chains),
                "children": _attr("int", 1, True, children),
                "branchNumber": _attr("int", 1, False, list(range(1, n + 1))),
                "branchSourceBudNumber": _attr("int", 1, False, [0] * n),
                "branchParentNumber": _attr("int", 1, False, parents),
                "branchHierarchyNumber": _attr("int", 1, False, [len(c) for c in chains]),
                "plantNumber": _attr("int", 1, False, [1] * n),
            },
        },
    }


def _cut_tree() -> dict:
    """Hand-worked 20 m tree (dead = gen 9):
    0 trunk 0-20 m; 1 live limb at 4 m with 4 its lateral; 2 live limb at 12 m drooping
    to 9 m with 5 its lateral attached at 9.5 m; 3 dead limb at 14 m."""
    branches = [
        [[0, 0, 0], [0, 10, 0], [0, 20, 0]],
        [[0, 4, 0], [2, 3, 0]],
        [[0, 12, 0], [3, 9, 0]],
        [[0, 14, 0], [1, 13, 0]],
        [[1, 3.5, 0], [1, 3, 1]],
        [[2, 9.5, 0], [2, 9, 1]],
    ]
    return _skeleton(branches, [0, 1, 1, 1, 2, 3], [1, 2, 2, 9, 3, 3])


def test_drop_outlier_limb_takes_only_a_low_limb_ten_times_the_next():
    # 20 m trunk, line at 0.45 x 20 = 9 m. Low: a 10 m limb at 4 m with a 5 m lateral
    # (15 m in its subtree) and a 1 m limb at 6 m. The 20 m limb at 14 m is above the line.
    def tree(second_m):
        return _skeleton(
            [
                [[0, 0, 0], [0, 20, 0]],
                [[0, 4, 0], [10, 4, 0]],
                [[0, 6, 0], [second_m, 6, 0]],
                [[0, 14, 0], [20, 14, 0]],
                [[5, 4, 0], [5, 4, 5]],
            ],
            [0, 1, 1, 1, 2],
        )

    out = drop_outlier_limb(tree(1.0))  # 15 > 10 x 1
    assert [out["points"]["positions"][p[0]] for p in out["primitives"]["points"]] == [
        [0, 0, 0],
        [0, 6, 0],
        [0, 14, 0],
    ]
    data = tree(2.0)  # 15 <= 10 x 2: no outlier
    assert drop_outlier_limb(data) is data
    lone = _skeleton([[[0, 0, 0], [0, 20, 0]], [[0, 4, 0], [10, 4, 0]]], [0, 1])
    assert drop_outlier_limb(lone) is lone


def test_crown_cut_keeps_live_limbs_above_half_height_and_their_hanging_twigs():
    # E277 B3a_cut (owner 2026-12-19): cut line 0.5 x 20 m = 10 m. The limb at 4 m goes
    # with its lateral; the dead limb at 14 m goes; the limb at 12 m stays with its
    # lateral, although both hang below 10 m (higher orders follow their limb).
    halves = CrownCut(((0.0, 0.1), (17.5, 0.5)))  # the 20 m tree is in the 0.5 class
    out = crown_cut(_cut_tree(), halves, 9)
    prims = out["primitives"]
    assert prims["attributes"]["branchParentNumber"]["values"] == [0, 1, 2]
    assert [out["points"]["positions"][p[0]] for p in prims["points"]] == [
        [0, 0, 0],
        [0, 12, 0],
        [2, 9.5, 0],
    ]
    # without a dead generation the dead limb is an ordinary live limb above the line
    assert len(crown_cut(_cut_tree(), halves, None)["primitives"]["points"]) == 4
    # in a 0.1 class (line at 2 m) the limb at 4 m and its lateral stay; the dead limb goes
    low = crown_cut(_cut_tree(), CrownCut(((0.0, 0.1), (25.0, 0.5))), 9)
    assert len(low["primitives"]["points"]) == 5
    data = _cut_tree()
    assert crown_cut(data, CrownCut(((0.0, 0.0),)), 9) is data


def test_douglas_fir_dressing_is_b3a_cut():
    # lab book E277 verdict (owner 2026-12-19 "b3a cut go ahead as proposed"): sprays at
    # 2x the E231 base scale 2.0, same count rule, crown cut at 0.5 H from h25 up; young
    # firs lower (owner 12-19): Grove library crown base h10 0.05-0.08, h15 0.19-0.32,
    # h20 0.41-0.53
    spec = load_pve_calibration().for_species("douglas_fir").limb_dressing
    assert spec.spray_base_scale == 2 * 2.0
    assert spec.spray_per_m == 8.0 and spec.system_base_scale == 1.0
    # the grown trees: h10 10.0-10.4 m, h15 15.4 m, h20 20.0 m, h40 40.25 m (E277 plan)
    cut = spec.crown_cut
    heights = (10.0, 10.44, 15.4, 20.0, 25.1, 40.25)
    assert [cut.fraction_at(h) for h in heights] == [0.1, 0.1, 0.25, 0.4, 0.5, 0.5]


def test_pick_parts_needs_exactly_one_match():
    names = ["x_foliage_a", "x_foliage_b"]
    assert pick_parts(names, [SPRAY, SYSTEM], ["_a"]) == (SPRAY,)
    with pytest.raises(ValueError):
        pick_parts(names, [SPRAY, SYSTEM], ["_c"])
