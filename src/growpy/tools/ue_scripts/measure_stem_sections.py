"""Cut the stem of every tree library mesh around 1.3 m, for ``growpy-tree-catalog widths``.

Per skeletal and static mesh under ``TreeLibrary/Trees`` and ``TreesStatic``: the source
model is cut into 1 cm slabs at the foot (30 cm) and from 80 to 170 cm; per slab the
section points (cm) and the median UV2.y of every roundish piece, with the mesh's registry
tags (Triangles, Bones) and the stem slot's TrunkFootR. No width is computed here:
``growpy.io.unreal.stem_width`` does that. Read-only; about 1.5 s per mesh once the
derived data is warm.

Env ``GROWPY_STEM_ONLY``: comma-separated mesh names (default: all).
Output: <project>/Saved/growpy_stem_sections.json
"""

import json
import os

import unreal

# Runs in the editor, where growpy is not importable: ue_layout.TREES_ROOT.
LIB = "/Game/00_XRFF/30_Forest/TreeLibrary"
HEIGHTS = (30, *range(80, 171, 5))
UV2_HEIGHTS = range(120, 141)
ARRAY = (list, unreal.Array)
ROUND = 1.4  # x / y extent ratio above which a piece is a leaf or a branch, not a stem

ar = unreal.AssetRegistryHelpers.get_asset_registry()
classes = [getattr(unreal, n) for n in dir(unreal) if n.startswith("GeometryScript")]


def gs(method):
    """A GeometryScript function by name (its library class differs between versions)."""
    return next(getattr(c, method) for c in classes if hasattr(c, method))


def pick(ret, cls):
    """The ``cls`` item of a GeometryScript return value (an object or a tuple)."""
    candidates = ret if isinstance(ret, tuple) else (ret,)
    return next(r for r in candidates if isinstance(r, cls))


def items(ret):
    """The list of a GeometryScript return value, which may come alone or in a tuple."""
    return list(ret if isinstance(ret, ARRAY) else pick(ret, ARRAY))


def source_mesh(asset):
    dm = unreal.DynamicMesh()
    lod = unreal.GeometryScriptMeshReadLOD()
    lod.set_editor_property("lod_type", unreal.GeometryScriptLODType.SOURCE_MODEL)
    skeletal = isinstance(asset, unreal.SkeletalMesh)
    copy = gs(f"copy_mesh_from_{'skeletal' if skeletal else 'static'}_mesh")
    copy(asset, dm, unreal.GeometryScriptCopyMeshFromAssetOptions(), lod)
    return dm


def slab(mesh, lo, hi):
    """A copy of ``mesh`` cut to lo <= z <= hi."""
    dm = unreal.DynamicMesh()
    gs("append_mesh")(dm, mesh, unreal.Transform())
    for z, above in ((lo, True), (hi, False)):
        opts = unreal.GeometryScriptMeshPlaneCutOptions(
            fill_holes=False, flip_cut_side=above
        )
        at = unreal.Transform(location=unreal.Vector(0.0, 0.0, z))
        gs("apply_mesh_plane_cut")(dm, at, opts)
    box = pick(gs("get_mesh_bounding_box")(dm), unreal.Box)
    empty = not gs("get_vertex_count")(dm)
    if not empty and (box.min.z < lo - 0.05 or box.max.z > hi + 0.05):
        raise RuntimeError(f"cut {lo}-{hi} left z {box.min.z:.2f}..{box.max.z:.2f}")
    return dm


def pieces(dm):
    gs("weld_mesh_edges")(dm, unreal.GeometryScriptWeldEdgesOptions())
    ret = gs("split_mesh_by_components")(dm, unreal.DynamicMeshPool())
    return [p for p in items(ret) if gs("get_vertex_count")(p)]


def points(dm):
    # True = skip gaps: a deleted vertex id otherwise reads (0, 0, 0)
    ret = gs("get_all_vertex_positions")(dm, True)
    vectors = pick(ret, unreal.GeometryScriptVectorList)
    array = gs("convert_vector_list_to_array")(vectors)
    return [(round(v.x, 3), round(v.y, 3)) for v in items(array)]


def uv2_y(dm):
    """Median UV2.y over the triangle corners."""
    ids = pick(gs("get_all_triangle_i_ds")(dm), unreal.GeometryScriptIndexList)
    vs = sorted(
        uv.y
        for t in items(gs("convert_index_list_to_array")(ids))
        for uv in gs("get_triangle_u_vs")(dm, 2, t)
        if isinstance(uv, unreal.Vector2D)
    )
    return round(vs[len(vs) // 2], 5) if vs else None


def sections(asset):
    whole = slab(source_mesh(asset), HEIGHTS[0] - 2.0, HEIGHTS[-1] + 2.0)
    out = {}
    for h in HEIGHTS:
        rows = []
        for piece in pieces(slab(whole, h - 0.5, h + 0.5)):
            pts = points(piece)
            wx = max(x for x, _ in pts) - min(x for x, _ in pts)
            wy = max(y for _, y in pts) - min(y for _, y in pts)
            if len(pts) >= 6 and min(wx, wy) > 0.5 and max(wx, wy) <= ROUND * min(wx, wy):
                uv = uv2_y(piece) if h in UV2_HEIGHTS else None
                rows.append({"points": pts, "uv2_y": uv})
        out[h] = rows
    return out


def stem_slot(asset):
    """The first material slot: its instance, TrunkFootR and TrunkNormalOffset."""
    skeletal = isinstance(asset, unreal.SkeletalMesh)
    slot = asset.get_editor_property("materials" if skeletal else "static_materials")[0]
    mi = slot.get_editor_property("material_interface")
    if not isinstance(mi, unreal.MaterialInstanceConstant):
        return None
    read = unreal.MaterialEditingLibrary.get_material_instance_scalar_parameter_value
    names = ("TrunkFootR", "TrunkNormalOffset")
    return {"mi": mi.get_path_name().split(".")[0], **{n: read(mi, n) for n in names}}


only = set(filter(None, os.environ.get("GROWPY_STEM_ONLY", "").split(",")))
found = unreal.ARFilter(
    package_paths=[LIB + "/Trees", LIB + "/TreesStatic"], recursive_paths=True
)
meshes, failed = {}, {}
for data in ar.get_assets(found):
    name = str(data.asset_name)
    kind = str(data.asset_class_path.asset_name)
    if kind not in ("SkeletalMesh", "StaticMesh") or (only and name not in only):
        continue
    try:
        mesh = data.get_asset()
        meshes[str(data.package_name)] = {
            "tags": {
                k: int(data.get_tag_value(k))
                for k in ("Triangles", "Bones")
                if data.get_tag_value(k)
            },
            "stem_slot": stem_slot(mesh),
            "sections": sections(mesh),
        }
    except Exception as exc:  # noqa: BLE001 - reported below, the other meshes go on
        failed[str(data.package_name)] = repr(exc)[:400]
    unreal.log(f"STEM_SECTIONS {len(meshes)} done, {len(failed)} failed, {name}")
    if len(meshes) % 6 == 0:
        unreal.SystemLibrary.collect_garbage()

out_path = os.path.join(unreal.Paths.project_saved_dir(), "growpy_stem_sections.json")
with open(out_path, "w", encoding="utf-8") as fh:
    json.dump({"meshes": meshes, "failed": failed}, fh)
print(f"STEM_SECTIONS {len(meshes)} meshes, {len(failed)} failed -> {out_path}")
