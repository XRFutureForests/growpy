"""Turned copies of twig parts, and their needle surface (editor; import it, no main).

``copy_mesh_from_static_mesh`` numbers the materials of a mesh by SECTION, while
``static_materials`` is the SLOT list. In parts whose sections were remapped after the
vendor import (BranchHanging01, BranchHanging02, Branch02 of the MegaPlants spruce) the
two orders differ: copies made with the slot list carry bark on their needles (E296,
E297, 2026-12-22). Everything here takes the materials from the section list.
"""

import math

import unreal

eal = unreal.EditorAssetLibrary
au = unreal.GeometryScript_AssetUtils
mq = unreal.GeometryScript_MeshQueries
READ = unreal.GeometryScriptMeshReadLOD(
    lod_type=unreal.GeometryScriptLODType.MAX_AVAILABLE, lod_index=0
)
OK = unreal.GeometryScriptOutcomePins.SUCCESS
LEAF = ("leaf", "foliage", "needle")


def full(sm):
    """The high-resolution source of a static mesh; material ids = section numbers."""
    dm, res = au.copy_mesh_from_static_mesh(
        sm, unreal.DynamicMesh(), unreal.GeometryScriptCopyMeshFromAssetOptions(), READ
    )
    if res != OK or not dm.get_triangle_count():
        raise RuntimeError("no source mesh in " + sm.get_path_name())
    return dm


def sections(sm):
    """(materials, slot names), one entry per material id of ``full(sm)``."""
    mats, _, names, res = au.get_section_material_list_from_static_mesh(sm, READ)
    if res != OK or not mats or any(m is None for m in mats):
        raise RuntimeError("no section materials in " + sm.get_path_name())
    return list(mats), [str(n) for n in names]


def keep(sm, wanted):
    """``full(sm)`` with only the sections whose material name passes ``wanted``."""
    dm = full(sm)
    for i, m in enumerate(sections(sm)[0]):
        if not wanted(m.get_name()):
            dm, _ = unreal.GeometryScript_Materials.delete_triangles_by_material_id(
                dm, i
            )
    return dm


def is_leaf(name):
    return any(k in name.lower() for k in LEAF)


def per_material(sm):
    """{material name: triangles}; the same in a part and in its copy."""
    return {
        n: keep(sm, lambda x, n=n: x == n).get_triangle_count()
        for n in sorted({m.get_name() for m in sections(sm)[0]})
    }


def leaf_facts(sm):
    """Triangles and one-sided surface (cm2) of the needles or leaves of a part."""
    dm = keep(sm, is_leaf)
    n = dm.get_triangle_count()
    area = mq.get_mesh_volume_area(dm)[0] if n else 0.0
    return {"leaf_tris": n, "leaf_surface_cm2": round(area, 1)}


def box(dm):
    b = mq.get_mesh_bounding_box(dm)
    return [getattr(c, k) for c in (b.min, b.max) for k in "xyz"]


def make(path, src, deg):
    """Save ``path`` as a copy of the part ``src``, its tip turned up by ``deg``."""
    if eal.does_asset_exist(path):
        raise RuntimeError("exists already: " + path)
    ref = eal.load_asset(src)
    if not isinstance(ref, unreal.StaticMesh):
        raise RuntimeError("no static mesh " + src)
    a = math.radians(deg)
    tr = unreal.Transform()
    tr.set_editor_property(
        "rotation", unreal.Quat(-math.sin(a / 2), 0.0, 0.0, math.cos(a / 2))
    )
    z = tr.transform_location(unreal.Vector(0, 0, 1))
    if (
        abs(z.x) > 1e-3
        or abs(z.y - math.sin(a)) > 1e-3
        or abs(z.z - math.cos(a)) > 1e-3
    ):
        raise RuntimeError(f"wrong turn for {path}: Z goes to {z}")
    mats, names = sections(ref)
    dm = unreal.GeometryScript_MeshTransforms.transform_mesh(full(ref), tr, True)
    sm = eal.duplicate_asset(src, path)
    o = unreal.GeometryScriptCopyMeshToAssetOptions()
    o.set_editor_property("replace_materials", True)
    o.set_editor_property("new_materials", mats)
    o.set_editor_property("new_material_slot_names", names)
    want, n = box(dm), dm.get_triangle_count()

    def right():
        got = full(sm)
        return (
            abs(got.get_triangle_count() - n) <= 0.02 * n
            and max(abs(p - q) for p, q in zip(box(got), want, strict=True)) < 0.5
        )

    _, res = au.copy_mesh_to_static_mesh(dm, sm, o, unreal.GeometryScriptMeshWriteLOD())
    # a part with a separate high-resolution source stops here: the engine refuses to
    # write that source and new materials in one call
    if res != OK or not right():
        raise RuntimeError(
            f"write failed or not turned: {path}, box {box(full(sm))}, wanted {want}"
        )
    got, ref_tris = per_material(sm), per_material(ref)
    if got != ref_tris:
        raise RuntimeError(f"{path}: triangles per material {got}, part {ref_tris}")
    if not eal.save_loaded_asset(sm):
        raise RuntimeError("not saved: " + path)
    print("TWIG_COPY", path, deg, got, "box", [round(x, 1) for x in want])
