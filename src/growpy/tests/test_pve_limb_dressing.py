"""Limb dressing (E231): per-metre counts on a hand-worked skeleton, budget thinning,
spec validation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from growpy.config.pve_calibration import LimbDressingSpec, _limb_dressing
from growpy.io.unreal.pve_graph_builder import DistributorSpec
from growpy.io.unreal.pve_limb_dressing import (
    Part,
    density_for,
    limb_dressing_layout,
    pick_parts,
)


def _tree(tmp_path: Path) -> Path:
    """Y-up growth JSON: a 10 m trunk (1 m steps), one straight 2 m limb (0.1 m steps)
    at 5 m and one 0.2 m order-2 lateral at the limb's middle."""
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
    radii = [[0.1, 0.0]] * 11 + [[0.02, 0.0]] * 20 + [[0.005, 0.0]] * 2
    gens = [[1]] * 11 + [[2]] * 20 + [[3]] * 2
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
                    "points": [trunk, limb, lateral],
                    "attributes": {
                        "branchParentNumber": {"values": [-1, 0, 1]},
                        "branchNumber": {"values": [0, 1, 2]},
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
    "system_per_m": 1.0,
    "system_relative_start": 0.5,
    "system_base_scale": 1.6,
    "random_scale": (1.0, 1.0),
    "max_triangles": 1e9,
    "max_upscale": 1.3,
}
SPRAY = Part("/Game/a", 0.0136, 8673)
SYSTEM = Part("/Game/S_p01", 0.0623, 60816)


def test_five_per_metre_on_a_two_metre_limb_is_ten_sprays_from_a_fifth_of_its_length(
    tmp_path,
):
    # MegaPlants spruce A-C: 4.1-6.2 hanging parts per metre of limb (E231).
    # L_max = trunk 10 m, so density 50 and the 2 m limb gets int(50 * 2 / 10) = 10
    # loops over [0.2, 1]; systems: density 10 -> 2 loops over [0.5, 1]. The 0.2 m
    # lateral would get one spray from PVE's one-per-branch floor; limbs only: none.
    assert density_for(5.0, 10.0) == 50
    lay = limb_dressing_layout(
        _tree(tmp_path),
        DistributorSpec(branch_density=1),
        LimbDressingSpec(**SPEC),
        10.0,
        [SPRAY],
        [SYSTEM],
    )
    assert lay.spray_instances == 10
    assert lay.system_instances == 2
    assert (
        lay.distributor.relative_start == 0.2 and lay.distributor.spacing_ramp is None
    )
    assert (
        lay.distributor.scale_ramp == (1.0, 1.0) and lay.distributor.conditions is None
    )
    assert lay.triangles == 10 * 8673 + 2 * 60816
    # leaf area = n * area * base_scale^2 (random 1..1)
    assert lay.area_m2 == pytest.approx(10 * 0.0136 * 4.0 + 2 * 0.0623 * 1.6**2)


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
    with pytest.raises(TypeError):
        _limb_dressing(
            {
                **{k: list(v) if isinstance(v, tuple) else v for k, v in SPEC.items()},
                "typo": 1,
            }
        )
    assert _limb_dressing(
        {k: list(v) if isinstance(v, tuple) else v for k, v in SPEC.items()}
    ) == LimbDressingSpec(**SPEC)


def test_pick_parts_needs_exactly_one_match():
    names = ["x_foliage_a", "x_foliage_b"]
    assert pick_parts(names, [SPRAY, SYSTEM], ["_a"]) == (SPRAY,)
    with pytest.raises(ValueError):
        pick_parts(names, [SPRAY, SYSTEM], ["_c"])
