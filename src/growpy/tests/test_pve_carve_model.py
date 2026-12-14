"""PVE Carve (radius basis) model and its wiring (owner, 2026-11-12)."""

import copy
import hashlib
import json
from pathlib import Path

import pytest

from growpy.io.unreal.pve_carve_model import (
    DEAD_GENERATION,
    carve_for_trim,
    carve_skeleton,
    dead_branches,
    lateral_length,
)
from growpy.io.unreal.pve_graph_builder import (
    DistributorSpec,
    TreeChainSpec,
    generate_pve_graph_builder_script,
)
from growpy.tests.test_pve_calibration import _species
from growpy.tests.test_pve_graph_builder import _graph


def _tree():
    """A trunk of 5 points (radius 10 -> 2 cm) and two laterals of 5 points
    (radius 1.0 -> 0.2 cm), the second with a child at its third point."""
    positions, meristem = [], []

    def point(xyz, r_cm, lfr):
        positions.append(list(xyz))
        meristem.append([r_cm / 100.0, 1.0, 0.0, 0.0, 1.0, lfr, 0.0])
        return len(positions) - 1

    trunk = [
        point((0, y, 0), r, y) for y, r in zip(range(5), (10, 8, 6, 4, 2), strict=True)
    ]
    lat1 = [trunk[1]] + [
        point((x, 1, 0), r, 1 + x)
        for x, r in zip(range(1, 5), (0.8, 0.6, 0.4, 0.2), strict=True)
    ]
    lat2 = [trunk[2]] + [
        point((x, 2, 0), r, 2 + x)
        for x, r in zip(range(1, 5), (0.8, 0.6, 0.4, 0.2), strict=True)
    ]
    child = [lat2[3]] + [
        point((3, 2, z), r, 5 + z) for z, r in zip(range(1, 3), (0.3, 0.2), strict=True)
    ]
    return {
        "points": {
            "positions": positions,
            "attributes": {"budLateralMeristem": {"values": meristem}},
        },
        "primitives": {
            "points": [trunk, lat1, lat2, child],
            "attributes": {
                "branchNumber": {"values": [1, 2, 3, 4]},
                "branchParentNumber": {"values": [None, 1, 1, 3]},
            },
        },
    }


def _with_dead_lateral(tree):
    """``_tree()`` plus a bare dead lateral: two unit segments off the trunk's fourth
    point, radius 0.3 cm (inside the tree's 0.2-10 cm range), every point but the
    attach point marked generation 9."""
    out = copy.deepcopy(tree)
    attach = out["primitives"]["points"][0][3]
    pos, meristem = (
        out["points"]["positions"],
        out["points"]["attributes"]["budLateralMeristem"]["values"],
    )
    new = []
    for x in (1, 2):
        pos.append([x, 3, 0])
        meristem.append([0.003, 1.0, 0.0, 0.0, 1.0, 3 + x, 0.0])
        new.append(len(pos) - 1)
    out["points"]["attributes"]["budDevelopment"] = {
        "values": [[DEAD_GENERATION if i in new else 1] for i in range(len(pos))]
    }
    out["primitives"]["points"].append([attach, *new])
    out["primitives"]["attributes"]["branchNumber"]["values"].append(5)
    out["primitives"]["attributes"]["branchParentNumber"]["values"].append(1)
    return out


def test_dead_wood_is_not_lateral_length_nor_part_of_the_trim():
    tree, dead = _tree(), _with_dead_lateral(_tree())
    assert dead_branches(dead, DEAD_GENERATION) == {4}
    assert lateral_length(tree) == 10.0  # hand value: 4 + 4 + 2
    assert (
        lateral_length(dead, DEAD_GENERATION) == 10.0
    )  # the dead lateral (2) is left out
    assert carve_for_trim(tree, 0.3) == 0.015137  # pinned before the change
    assert carve_for_trim(dead, 0.3, dead_generation=DEAD_GENERATION) == 0.015137


def test_a_json_that_declares_no_dead_wood_counts_every_branch():
    dead = _with_dead_lateral(_tree())
    assert dead_branches(dead) == frozenset()
    assert lateral_length(dead) == 12.0  # 10 live + the generation-9 lateral (2)
    assert lateral_length(_tree()) == 10.0
    assert carve_for_trim(_tree(), 0.3) == 0.015137  # pinned before the change


# 24 branches cut from a Grove oak JSON, live generations 1-12; both values taken from
# the carve model before the dead-wood argument existed.
GROVE_JSON = Path(__file__).parent / "data" / "grove_live_generation_9_12.json"
GROVE_LATERAL_LENGTH = 59.60778126448124
GROVE_CARVE = 0.001221


def test_a_grove_json_with_live_generation_9_to_12_is_untouched_by_default():
    data = json.loads(GROVE_JSON.read_text(encoding="utf-8"))
    gens = {v[0] for v in data["points"]["attributes"]["budDevelopment"]["values"]}
    assert {9, 10, 11, 12} <= gens  # live Grove branches carry the marker value
    assert dead_branches(data) == frozenset()
    assert lateral_length(data) == pytest.approx(GROVE_LATERAL_LENGTH)
    assert carve_for_trim(data, 0.15) == GROVE_CARVE
    # the marker value would have cut live wood here, which is why it is passed in
    assert len(dead_branches(data, DEAD_GENERATION)) == 3


# The growth-JSON dead-wood marker is a format fact shared with the repo that writes
# it: both repos carry this fixture and pin its hash, so a change on one side fails
# the other's test until the fixture is updated there too.
MARKER_FIXTURE = Path(__file__).parent / "data" / "dead_wood_marker.json"
MARKER_FIXTURE_SHA256 = (
    "9c0e30d7c6236599509f50d454decd5b8edfd840cac9109eb83464b9067f4e0d"
)


def test_the_dead_wood_marker_fixture_is_read_as_dead():
    data = json.loads(MARKER_FIXTURE.read_text(encoding="utf-8"))
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(canonical).hexdigest() == MARKER_FIXTURE_SHA256
    assert DEAD_GENERATION == 9
    assert dead_branches(data, DEAD_GENERATION) == {
        2
    }  # branch 1 is live, 2 is the dead limb
    assert lateral_length(data, DEAD_GENERATION) == 1.0  # the live lateral only


def test_zero_carve_keeps_everything_and_never_edits_the_input():
    tree = _tree()
    assert carve_skeleton(tree, 0.0) == tree
    carve_skeleton(tree, 0.05)
    assert tree == _tree()


def test_a_branch_is_cut_where_it_gets_thinner_than_the_line():
    # r_min 0.2, r_max 10: carve 0.03 puts the line at r = 0.2 + 0.03 * 9.8 = 0.494 cm
    out = carve_skeleton(_tree(), 0.03)
    trunk, lat1, lat2, child = out["primitives"]["points"]
    assert len(trunk) == 5  # the trunk never gets that thin
    assert len(lat1) == 4  # 0.8, 0.6 kept, the 0.4 point pulled back to the crossing
    end = out["points"]["positions"][lat1[-1]]
    assert 2.0 < end[0] < 3.0  # between the last kept point (x=2) and x=3
    assert child == []  # rooted at x=3 on lat2, beyond the cut


def test_the_trim_search_hits_the_asked_share_of_lateral_length():
    tree = _tree()
    carve = carve_for_trim(tree, 0.3, tolerance=0.02)
    removed = 1.0 - lateral_length(carve_skeleton(tree, carve)) / lateral_length(tree)
    assert removed == pytest.approx(0.3, abs=0.02)
    assert carve_for_trim(tree, 0.0) == 0.0


def test_the_calibration_refuses_a_trim_of_one_or_more():
    with pytest.raises(ValueError, match="carve_trim"):
        _species(carve_trim=1.0)


def test_a_trimmed_chain_wires_a_carve_node_before_the_mesher(tmp_path):
    chain = TreeChainSpec(
        Path("data/tmp/tree.json"),
        "SK_Test",
        DistributorSpec(branch_density=17),
        carve=0.0035,
    )
    body = generate_pve_graph_builder_script(tmp_path, [_graph(chains=(chain,))])
    body = body.read_text(encoding="utf-8")
    assert "'carve': 0.0035" in body
    assert "unreal.PVCarveSettings" in body and "unreal.CarveBasis.RADIUS" in body
    assert '(skeleton, "Out", mesh_node, "In")' in body
    assert 'c["carve"] > 0.0' in body  # the extra edge is counted
    with pytest.raises(ValueError, match="carve"):
        TreeChainSpec(
            Path("t.json"), "SK_T", DistributorSpec(branch_density=1), carve=1.5
        )


def test_a_sagging_chain_wires_a_gravity_node_after_the_carve(tmp_path):
    chain = TreeChainSpec(
        Path("data/tmp/tree.json"),
        "SK_Test",
        DistributorSpec(branch_density=17),
        carve=0.0035,
        gravity=0.3,
    )
    body = generate_pve_graph_builder_script(tmp_path, [_graph(chains=(chain,))])
    body = body.read_text(encoding="utf-8")
    assert "'gravity': 0.3" in body
    assert "unreal.PVGravitySettings" in body and '"PHOTOTROPIC"' in body
    assert 'c.get("gravity", 0.0) > 0.0' in body  # the extra edge is counted
    assert _species(gravity=0.3).gravity == 0.3
    with pytest.raises(ValueError, match="gravity"):
        _species(gravity=1.5)
    with pytest.raises(ValueError, match="gravity"):
        TreeChainSpec(
            Path("t.json"), "SK_T", DistributorSpec(branch_density=1), gravity=-0.1
        )
