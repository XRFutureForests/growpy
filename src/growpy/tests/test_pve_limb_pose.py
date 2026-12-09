# ruff: noqa: E501
"""Library limb pose of PVE-grown trees (E237): per-bud Manual Edit offsets from a dump and its posed copy."""

import copy

import pytest

from growpy.tools.pve_limb_pose import (
    library_trees,
    max_deviation_m,
    offsets_by_bud,
    plan,
)


def _dump():
    """Trunk 0-2 m (points 0-2) and one limb from point 1 (points 1, 3); bud numbers 5, 2, 0, 7."""
    return {
        "points": {
            "positions": [[0, 0, 0], [0, 1, 0], [0, 2, 0], [1, 1, 0]],
            "attributes": {"budNumber": {"values": [5, 2, 0, 7]}},
        },
        "primitives": {"points": [[0, 1, 2], [1, 3]]},
    }


def test_offsets_are_per_bud_in_pve_cm_z_up():
    dump = _dump()
    posed = copy.deepcopy(dump)
    posed["points"]["positions"][3] = [
        0.9,
        1.2,
        0.1,
    ]  # limb tip: dx -0.1, up +0.2, dz +0.1 (y-up m)
    table = offsets_by_bud(dump, posed)
    assert len(table) == 8  # max bud + 1
    assert table[7] == pytest.approx(
        [-10.0, 10.0, 20.0]
    )  # PVE (X, Y, Z) = (x, z, y) * 100
    assert all(v == [0.0, 0.0, 0.0] for k, v in enumerate(table) if k != 7)


def test_points_sharing_a_bud_must_move_alike():
    dump = _dump()
    dump["points"]["attributes"]["budNumber"]["values"] = [5, 2, 0, 2]
    posed = copy.deepcopy(dump)
    posed["points"]["positions"][3] = [1.0, 1.5, 0.0]
    with pytest.raises(ValueError, match="bud 2"):
        offsets_by_bud(dump, posed)


def test_dump_without_bud_numbers_is_refused():
    dump = _dump()
    del dump["points"]["attributes"]["budNumber"]
    with pytest.raises(ValueError, match="budNumber"):
        offsets_by_bud(dump, dump)


def test_max_deviation():
    a, b = _dump(), _dump()
    b["points"]["positions"][3] = [1.0, 1.0, 0.003]
    assert max_deviation_m(a, b) == pytest.approx(0.003)
    b["points"]["positions"].pop()
    assert max_deviation_m(a, b) == float("inf")


def test_plan_takes_pve_library_trees_of_posed_species_only(tmp_path):
    lib = "/Game/00_XRFF/30_Forest/TreeLibrary/Trees"
    manifest = tmp_path / "m.toml"
    manifest.write_text(
        f'[trees.norway_spruce.r07_h10m]\ngenerator = "pve"\ngraph = "/Game/G1"\nmesh = "{lib}/norway_spruce/SK_A"\nstatic_mesh = "{lib}/x/SM_A"\n'
        f'[trees.norway_spruce.r07_h20m]\ngenerator = "grove"\ngraph = "/Game/G2"\nmesh = "{lib}/norway_spruce/SK_B"\n'
        f'[trees.european_beech.r07_h10m]\ngenerator = "pve"\ngraph = "/Game/G3"\nmesh = "{lib}/european_beech/SK_C"\n',
        encoding="utf-8",
    )
    assert [t["tree_id"] for t in library_trees("norway_spruce", manifest)] == [
        "r07_h10m"
    ]
    job = plan("norway_spruce", tmp_path / "job", manifest)
    assert job["chunks"] == [["/Game/G1"]] and job["node"] == "LimbPose"
    with pytest.raises(ValueError, match="no library pose"):
        plan("european_beech", tmp_path / "job2", manifest)
