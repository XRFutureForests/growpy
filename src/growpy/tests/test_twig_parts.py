"""Turned twig copies (ue_scripts/twig_parts.py) on a fake editor.

Spec: the MegaPlants part BranchHanging02 has 14,368 needle and 11,280 bark triangles,
and its section order is the reverse of its slot order (exported part, 2026-12-22). A
copy keeps both counts; a copy that swaps them stops the run."""

import runpy
import sys
from types import SimpleNamespace as NS
from unittest import mock

import pytest

from growpy.tools.ue_compare import UE_SCRIPTS

NEEDLE, BARK = "MI_Foliage01", "MI_branch_bark"


class Mat:
    def __init__(self, name):
        self.get_name = lambda: name


class Part:
    """Slots: needles, bark. ``by_section``: material per section, bark first."""

    def __init__(self, tris=(11280, 14368), by_section=(BARK, NEEDLE)):
        self.tris, self.by_section, self.box = list(tris), list(by_section), [0] * 6

    def get_path_name(self):
        return "/Game/part"


class Mesh:
    def __init__(self, tris=(), box=None):
        self.tris, self.box = list(tris), box or [0] * 6

    def get_triangle_count(self):
        return sum(self.tris)


def load(swap=False):
    assets = {"/Game/src": Part()}

    def write(dm, sm, options, lod):
        sm.tris, sm.box = list(dm.tris), dm.box
        sm.by_section = [m.get_name() for m in options.d["new_materials"]]
        if swap:
            sm.by_section.reverse()
        return dm, "ok"

    def drop(dm, i):
        n, dm.tris[i] = dm.tris[i], 0
        return dm, n

    def turned(dm, tr, fix):
        dm.box = [0, -1, 0, 0, 0, 1]
        return dm

    def duplicate(src, path):
        assets[path] = Part()
        return assets[path]

    class Options:
        def __init__(self):
            self.d = {}

        def set_editor_property(self, k, v):
            self.d[k] = v

    class Transform(Options):
        def transform_location(self, v):
            x, _, _, w = self.d["rotation"]
            return NS(x=0.0, y=-2 * x * w, z=1 - 2 * x * x)

    saved = []
    vec = lambda v: NS(x=v[0], y=v[1], z=v[2])  # noqa: E731
    fake = NS(
        StaticMesh=Part,
        DynamicMesh=Mesh,
        Transform=Transform,
        Quat=lambda *q: q,
        Vector=lambda *v: v,
        GeometryScriptMeshReadLOD=lambda **k: k,
        GeometryScriptMeshWriteLOD=lambda **k: k,
        GeometryScriptLODType=NS(MAX_AVAILABLE=0),
        GeometryScriptOutcomePins=NS(SUCCESS="ok"),
        GeometryScriptCopyMeshFromAssetOptions=Options,
        GeometryScriptCopyMeshToAssetOptions=Options,
        GeometryScript_AssetUtils=NS(
            copy_mesh_from_static_mesh=lambda sm, *_: (Mesh(sm.tris, sm.box), "ok"),
            get_section_material_list_from_static_mesh=lambda sm, _: (
                [Mat(n) for n in sm.by_section],
                [1, 0],
                ["Tileable", "TwoSided"],
                "ok",
            ),
            copy_mesh_to_static_mesh=write,
        ),
        GeometryScript_Materials=NS(delete_triangles_by_material_id=drop),
        GeometryScript_MeshTransforms=NS(transform_mesh=turned),
        GeometryScript_MeshQueries=NS(
            get_mesh_bounding_box=lambda dm: NS(
                min=vec(dm.box[:3]), max=vec(dm.box[3:])
            ),
            get_mesh_volume_area=lambda dm: (float(dm.get_triangle_count()), 0.0),
        ),
        EditorAssetLibrary=NS(
            does_asset_exist=lambda p: p in assets,
            load_asset=assets.get,
            duplicate_asset=duplicate,
            save_loaded_asset=lambda a: saved.append(a) or True,
        ),
    )
    with mock.patch.dict(sys.modules, {"unreal": fake}):
        return NS(**runpy.run_path(str(UE_SCRIPTS / "twig_parts.py"))), assets, saved


def test_needles_are_read_by_section_not_by_slot():
    tool, assets, _ = load()
    assert tool.leaf_facts(assets["/Game/src"])["leaf_tris"] == 14368


def test_copy_keeps_needles_and_bark():
    tool, assets, saved = load()
    tool.make("/Game/up", "/Game/src", 55)
    assert tool.per_material(assets["/Game/up"]) == {NEEDLE: 14368, BARK: 11280}
    assert saved == [assets["/Game/up"]]


def test_swapped_copy_stops_and_is_not_saved():
    tool, _, saved = load(swap=True)
    with pytest.raises(RuntimeError, match="triangles per material"):
        tool.make("/Game/up", "/Game/src", 55)
    assert not saved
