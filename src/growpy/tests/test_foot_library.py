# ruff: noqa: E501
"""Foot re-export planning (E213): the foot copy, the base radius the bark MI carries, the session steps."""

import json
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from growpy.io.unreal.pve_growth_data_exporter import build_growth_data_json
from growpy.tests.test_pve_growth_data_exporter import _make_skeleton
from growpy.tools import foot_library as fl
from growpy.tools.ue_compare import UE_SCRIPTS

SETTINGS = {
    "profile_mean": 0.8,
    "base_flare_foot_ratio": 1.6,
    "base_flare_foot_height": 0.35,
}


def _tree():
    skel = _make_skeleton(
        points=[(0.0, 0.0, h) for h in (0.0, 1.0, 1.3, 2.0)], poly_lines=[[0, 1, 2, 3]]
    )
    skel.point_attribute_radius = [0.25] * 4
    return build_growth_data_json(skel)


def test_original_of_maps_a_library_flare_copy_back():
    flared = "D:/g/data/output/library_flare/output/forest/european_beech/r07/a.json"
    assert (
        fl.original_of(flared).as_posix()
        == "D:/g/data/output/forest/european_beech/r07/a.json"
    )
    plain = "D:/g/data/output/forest/european_beech/r07/a.json"
    assert fl.original_of(plain).as_posix() == plain


def test_foot_copy_widens_the_base_only_and_leaves_the_source_alone():
    data = _tree()
    before = json.dumps(data)
    out = fl.foot_data(data, "european_beech", SETTINGS)
    assert json.dumps(data) == before
    r = [m[0] for m in out["points"]["attributes"]["budLateralMeristem"]["values"]]
    assert r[0] == pytest.approx(0.25 * 1.6)  # the ground
    assert r[-1] == pytest.approx(0.25) and r[-2] == pytest.approx(
        0.25
    )  # 1.3 m and above untouched
    assert fl.base_radius_cm(out, 0.8) == pytest.approx(0.25 * 1.6 * 0.8 * 100.0)


def test_chunks_and_steps(tmp_path):
    assert fl.chunks({"a": 6, "b": 4, "c": 4, "d": 16, "e": 2}, cap=12) == [["a", "b"], ["c"], ["d"], ["e"]]
    job = {"chunks": [["/Game/G1", "/Game/G2"]]}
    steps = fl.session_steps(tmp_path / "job.json", job, 0, mi=True)
    assert (
        steps.count("--export") == 2 and steps.count("--run") == 3
    )  # repoint, mi, save
    assert [
        (tmp_path / "steps" / f"{n}.py").is_file() for n in ("repoint_0", "mi", "save")
    ] == [True] * 3
    assert "repoint:0" in (tmp_path / "steps" / "repoint_0.py").read_text()
    assert (
        fl.session_steps(tmp_path / "job.json", job, None, mi=True).count("--export")
        == 0
    )


GRAPH, MESH = "/Game/Experiments/E/PVG_1", "/Game/Experiments/E/SK_1"
TWIG = "/Game/00_XRFF/30_Forest/TreeLibrary/Twigs/_shared/SKM_twig"


@pytest.mark.parametrize(
    ("dirty", "extra", "saved"),
    [
        ([GRAPH, MESH, "/Temp/Untitled_1"], {}, [GRAPH, MESH]),
        ([MESH, TWIG], {}, None),  # the E293 case: a shared twig part the export touched
        ([MESH, TWIG], {"leave_dirty": [TWIG]}, [MESH]),
        ([MESH, TWIG], {"save": [TWIG]}, [TWIG, MESH]),
    ],
)
def test_save_step_writes_only_the_jobs_packages(tmp_path, monkeypatch, dirty, extra, saved):
    job = {"chunks": [[GRAPH]], "trees": [{"tree_id": "1", "sk": MESH, "sm": None}], **extra}
    (tmp_path / "job.json").write_text(json.dumps(job))
    ue = MagicMock()
    utils = ue.EditorLoadingAndSavingUtils
    utils.get_dirty_content_packages.return_value = [SimpleNamespace(get_name=lambda p=p: p) for p in dirty]
    utils.get_dirty_map_packages.return_value = []
    monkeypatch.setitem(sys.modules, "unreal", ue)

    def run():
        runpy.run_path(str(UE_SCRIPTS / "foot_library.py"), init_globals={"JOB": str(tmp_path / "job.json"), "MODE": "save"})

    if saved is None:
        with pytest.raises(RuntimeError, match="SKM_twig"):
            run()
    else:
        run()
    assert [c.args[0] for c in ue.EditorAssetLibrary.save_asset.call_args_list] == (saved or [])
    utils.save_dirty_packages.assert_not_called()
