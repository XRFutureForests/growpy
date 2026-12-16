"""The editor-side leaf-off batch (ue_scripts/leafoff_build.py) on a fake asset world.

Spec: while a staged MI can still be drawn, the parameter collection its shaders were
compiled against exists (the oak lo_b0 fatal, ShaderBaseClasses.cpp:251, 2026-12-16);
at the end nothing in the library points into the staging folder."""

import json
import runpy
import sys
from types import SimpleNamespace
from unittest import mock

from growpy.tools.ue_compare import UE_SCRIPTS

LIB = "/Game/Lib"
STAGE = "/Game/Experiments/leafoff_staging/oak"
SK = LIB + "/Trees/oak/SK_Oak"
PART = LIB + "/Twigs/oak/leaves/SKM_Leaves"
MI_LEAF, MI_BARK = LIB + "/Twigs/oak/leaves/MI_leaf", LIB + "/Twigs/oak/leaves/MI_bark"
MA, MPC = LIB + "/Materials/Season/MA_Foliage", LIB + "/Materials/Season/MPC_Season"


class Asset:
    def __init__(self, cls, refs=(), compiled=()):
        self.cls, self.refs, self.compiled = cls, set(refs), set(compiled)
        self.materials = [_Slot("bark"), _Slot("leaf")]

    def get_class(self):
        return SimpleNamespace(get_name=lambda: self.cls)


class SkeletalMesh(Asset):
    pass


class _Slot:
    def __init__(self, name):
        self.name = name

    def get_editor_property(self, key):
        return self.name if key == "material_slot_name" else None


class _Dm:  # a mesh whose leaf slot strip halves it
    def __init__(self):
        self.tris = [10, 5]

    def get_triangle_count(self):
        return self.tris.pop(0)


class World:
    def __init__(self, assets):
        self.a = assets
        self.violations = []

    def check(self, when):
        # a live MI's shaders still name every collection they were compiled with
        for p, x in self.a.items():
            gone = [c for c in x.compiled if c not in self.a]
            if x.cls == "MaterialInstanceConstant" and gone:
                self.violations.append((when, p, gone))

    def redirect(self, old, new):
        for x in self.a.values():
            if old in x.refs:
                x.refs = (x.refs - {old}) | {new}

    def under(self, folder):
        return [p for p in self.a if p.startswith(folder + "/")]

    # EditorAssetLibrary
    def list_assets(self, folder, recursive=True):
        return [p + "." + p.rsplit("/", 1)[1] for p in self.under(folder)]

    def does_asset_exist(self, p):
        return p in self.a

    def does_directory_exist(self, d):
        return bool(self.under(d))

    def delete_directory(self, d):
        for p in self.under(d):
            del self.a[p]
        self.check("delete " + d)

    def load_asset(self, p):
        x = self.a.get(p)
        if x is not None:
            x.path = p
            x.get_path_name = lambda: p
        return x

    def delete_asset(self, p):
        self.a.pop(p, None)
        return True

    def consolidate_assets(self, target, copies):
        for c in copies:
            del self.a[c.path]
            self.redirect(c.path, target.path)
        self.check("consolidate onto " + target.path)
        return True

    def save_asset(self, p, only_if_is_dirty=True):
        self.check("save " + p)  # saving renders the thumbnail
        return True

    # AssetTools
    def begin_advanced_copy_packages(self, src, stage, ev):
        todo, seen = list(src), set()
        while todo:  # the dependency closure inside the library
            p = todo.pop()
            if p not in seen:
                seen.add(p)
                todo += [r for r in self.a[p].refs if r.startswith(LIB)]

        def dest(p):
            return stage + ("/" + p.rsplit("/", 1)[1] if p in src else p[len(LIB) :])

        for p in seen:
            x = self.a[p]
            self.a[dest(p)] = type(x)(
                x.cls,
                [dest(r) if r in seen else r for r in x.refs],
                [dest(c) if c in seen else c for c in x.compiled],
            )
        ev.cb(True, [])

    def rename_assets(self, data):
        for d in data:
            new = d.new_package_path + "/" + d.new_name
            self.a[new] = self.a.pop(d.asset.path)
            self.redirect(d.asset.path, new)

    # AssetRegistry
    def get_dependencies(self, p, opts):
        return sorted(self.a[p].refs)


def _unreal(world):
    u = mock.MagicMock()
    u.SkeletalMesh, u.StaticMesh = SkeletalMesh, type("StaticMesh", (), {})
    u.Object = lambda: SimpleNamespace(get_name=lambda: "")
    u.EditorAssetLibrary = world
    u.AssetToolsHelpers.get_asset_tools.return_value = world
    u.AssetRegistryHelpers.get_asset_registry.return_value = world
    u.load_asset = world.load_asset
    u.AssetRenameData = lambda **kw: SimpleNamespace(**kw)

    class Event:
        def bind_callable(self, cb):
            self.cb = cb

    u.AdvancedCopyCompletedEvent = Event
    u.GeometryScript_AssetUtils.copy_mesh_from_skeletal_mesh.side_effect = lambda *a: (
        _Dm(),
        None,
    )
    u.GeometryScript_Materials.delete_triangles_by_material_id.side_effect = (
        lambda dm, i: (dm, None)
    )
    return u


def _library():
    mi = {"refs": [MA], "compiled": [MPC]}
    return {
        SK: SkeletalMesh("SkeletalMesh", [PART]),
        PART: SkeletalMesh("SkeletalMesh", [MI_LEAF, MI_BARK]),
        MI_LEAF: Asset("MaterialInstanceConstant", **mi),
        MI_BARK: Asset("MaterialInstanceConstant", **mi),
        MA: Asset("Material", [MPC]),
        MPC: Asset("MaterialParameterCollection"),
    }


def _run(tmp_path, monkeypatch, world):
    job = {
        "lib": LIB,
        "stage": STAGE,
        "suffix": "_LeafOff",
        "bare": "_Bare",
        "drop_uv": [],
        "rebuild": None,
        "batches": [[{"tree_id": "r07_h05m", "sk": SK, "sm": None}]],
    }
    path = tmp_path / "job.json"
    path.write_text(json.dumps(job), encoding="utf-8")
    monkeypatch.setitem(sys.modules, "unreal", _unreal(world))
    runpy.run_path(
        str(UE_SCRIPTS / "leafoff_build.py"),
        init_globals={"JOB": str(path), "MODE": "0"},
        run_name="__main__",
    )


def _clean(world):
    return [p for p, x in world.a.items() if any(r.startswith(STAGE) for r in x.refs)]


def test_staged_mis_keep_their_collection_until_the_stage_goes(tmp_path, monkeypatch):
    world = World(_library())
    _run(tmp_path, monkeypatch, world)
    assert world.violations == []
    assert SK + "_LeafOff" in world.a and PART + "_Bare" in world.a
    assert world.a[PART + "_Bare"].refs == {MI_LEAF, MI_BARK}
    assert world.under(STAGE) == [] and _clean(world) == []
    assert set(world.a) >= set(_library())  # every library original stays


def test_a_tree_left_pointing_into_the_stage_by_a_crash_is_rebuilt(
    tmp_path, monkeypatch
):
    lib = _library()
    lib[SK + "_LeafOff"] = SkeletalMesh("SkeletalMesh", [STAGE + "/b0/Twigs/x/MI"])
    world = World(lib)
    _run(tmp_path, monkeypatch, world)
    assert world.a[SK + "_LeafOff"].refs == {PART + "_Bare"}
    assert _clean(world) == []
