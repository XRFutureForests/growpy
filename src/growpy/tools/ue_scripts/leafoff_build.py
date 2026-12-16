"""Leaf-off (winter) variants of library trees, one batch per call (``growpy-leafoff``,
XRFF-682).

Runs in the editor through a ``growpy-leafoff`` stub that sets JOB (the job JSON) and
MODE (a batch index, or ``verify``). Per batch of summer trees (``SK_`` and, where one
exists, its ``SM_`` static twin):

1. Advanced Copy into a staging folder. The copy rewrites the references inside the
   copied set, so the copied
   tree's Nanite assembly points at the copied parts (the part bindings cannot be read
   or rewritten from Python).
2. Strip the leaf slot (slot or material name holds ``leaf``/``foliage``) from every
   copied part: skeletal
   ``SKM_`` for the ``SK_``, static ``SM_`` for the ``SM_`` twin. The bark slot and the
   woody stem stay.
3. Move the trees to ``<name>_LeafOff`` beside the summer mesh and each bare part to
   ``<part>_Bare`` beside its
   summer part. A bare part that already exists (an earlier batch) takes the staged one
   by consolidation.
4. Consolidate every other staged copy (MIs, textures, skeletons, physics, graphs) onto
   its library original, so
   the leaf-off trees share the summer skeleton, physics and materials and nothing is
   duplicated.
5. Rebuild the moved trees (writing the same LOD build settings back rebuilds the
   assembly from the bare parts;
   re-setting ``nanite_settings`` does not), save, delete the staging folder.

``verify``: per planned tree, the facts the library standard needs (same skeleton
object, slots, LODs, Nanite settings as summer; every assembly part a ``_Bare`` part; no
reference outside the library), written to job["results"]."""

import json
import os

import unreal

if not globals().get("JOB"):
    raise RuntimeError("leafoff_build.py: no JOB; run it through growpy-leafoff")
with open(globals()["JOB"], encoding="utf-8") as _fh:
    job = json.load(_fh)
MODE = globals().get("MODE", "verify")
LIB, SUFFIX, BARE = job["lib"], job["suffix"], job["bare"]
eal = unreal.EditorAssetLibrary
at = unreal.AssetToolsHelpers.get_asset_tools()
gs = unreal.GeometryScript_AssetUtils
ar = unreal.AssetRegistryHelpers.get_asset_registry()
sms = unreal.get_editor_subsystem(unreal.SkeletalMeshEditorSubsystem)
stms = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
READ = unreal.GeometryScriptMeshReadLOD(
    lod_type=unreal.GeometryScriptLODType.SOURCE_MODEL, lod_index=0
)
# Staged copies left to the staging delete, never consolidated. Material and
# MaterialFunction: consolidating re-saves the library original (E210:
# MA_Foliage_Trees_TrunkDBH and two functions). MaterialParameterCollection: the staged
# MIs' shaders hold the staged MPC's GUID; consolidating it away while they still
# draw is an editor fatal (ShaderBaseClasses.cpp:251, oak lo_b0 2026-12-16).
LEFT_IN_STAGE = ("Material", "MaterialFunction", "MaterialParameterCollection")
DEPS = unreal.AssetRegistryDependencyOptions(True, True, False, False, False)
NANITE = (
    "enabled",
    "shape_preservation",
    "voxel_level",
    "voxel_ndf",
    "voxel_opacity",
    "keep_percent_triangles",
    "fallback_target",
    "position_precision",
)


def packages(folder):
    return sorted({p.split(".")[0] for p in eal.list_assets(folder, recursive=True)})


def is_redirector(a):
    return a is None or a.get_class().get_name() == "ObjectRedirector"


def leaf_slot(slots):
    """The one slot whose slot or material name says leaf/foliage.

    Static part slots are unnamed, so the material name counts too.
    """
    names = [
        "{} {}".format(
            s.get_editor_property("material_slot_name"),
            (s.get_editor_property("material_interface") or unreal.Object()).get_name(),
        )
        for s in slots
    ]
    idx = [
        i for i, n in enumerate(names) if "leaf" in n.lower() or "foliage" in n.lower()
    ]
    if len(idx) != 1:
        raise RuntimeError(f"leafoff: no single leaf slot in {names}")
    return idx[0]


def drop_regions(dm):
    """Delete the triangles whose UV centroid lies in one of job["drop_uv"]'s boxes.

    Image-space boxes (u0, v0, u1, v1) on the part's atlas: wood-slot geometry that
    falls with the leaves (the ash rachis on its atlas strip, E210). Returns the count.
    """
    boxes = job.get("drop_uv") or []
    if not boxes:
        return 0
    q, lst = unreal.GeometryScript_MeshQueries, unreal.GeometryScript_List
    ids = lst.convert_index_list_to_array(q.get_all_triangle_i_ds(dm)[1])
    drop = []
    for t in ids:
        a, b, c, ok = q.get_triangle_u_vs(dm, 0, t)
        u, v = (a.x + b.x + c.x) / 3.0, (a.y + b.y + c.y) / 3.0
        if ok and any(u0 <= u <= u1 and v0 <= v <= v1 for u0, v0, u1, v1 in boxes):
            drop.append(t)
    if drop:
        unreal.GeometryScript_MeshEdits.delete_triangles_from_mesh(
            dm, lst.convert_array_to_index_list(drop)
        )
    return len(drop)


def strip(asset):
    """Delete the leaf slot and the drop_uv regions; (before, after, dropped)."""
    skeletal = isinstance(asset, unreal.SkeletalMesh)
    copy_from = (
        gs.copy_mesh_from_skeletal_mesh if skeletal else gs.copy_mesh_from_static_mesh
    )
    copy_to = gs.copy_mesh_to_skeletal_mesh if skeletal else gs.copy_mesh_to_static_mesh
    slots = (
        asset.materials if skeletal else asset.get_editor_property("static_materials")
    )
    dm, _ = copy_from(
        asset,
        unreal.DynamicMesh(),
        unreal.GeometryScriptCopyMeshFromAssetOptions(),
        READ,
    )
    before = dm.get_triangle_count()
    dm, _ = unreal.GeometryScript_Materials.delete_triangles_by_material_id(
        dm, leaf_slot(slots)
    )
    dropped = drop_regions(dm)
    copy_to(
        dm,
        asset,
        unreal.GeometryScriptCopyMeshToAssetOptions(),
        unreal.GeometryScriptMeshWriteLOD(),
    )
    after = dm.get_triangle_count()
    if not 0 < after < before:
        raise RuntimeError(
            f"leafoff: strip of {asset.get_path_name()} left {after} of {before} tris"
        )
    return before, after, dropped


def rebuild(path):
    a = unreal.load_asset(path)
    if isinstance(a, unreal.SkeletalMesh):
        sms.set_lod_build_settings(a, 0, sms.get_lod_build_settings(a, 0))
    else:
        stms.set_lod_build_settings(a, 0, stms.get_lod_build_settings(a, 0))
    eal.save_asset(path, only_if_is_dirty=False)


def purge(path):
    """Delete a stale leaf-off mesh. delete_asset answers True and leaves a broken
    mesh (no skeleton) behind (E213): then unload it, remove the file, rescan."""
    eal.delete_asset(path)
    if not eal.does_asset_exist(path):
        return
    a = eal.load_asset(path)
    if a is not None:
        eal.delete_loaded_asset(a)
    unreal.SystemLibrary.collect_garbage()
    if eal.does_asset_exist(path):
        f = os.path.join(
            unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir()),
            path[len("/Game/") :] + ".uasset",
        )
        if os.path.exists(f):
            os.remove(f)
        ar.scan_paths_synchronous([path.rsplit("/", 1)[0]], True)
    if eal.does_asset_exist(path):
        raise RuntimeError(f"leafoff: cannot delete {path}")


def into_stage(path):
    """True when a library asset still points into the staging folder: a crashed batch
    moved it out before it consolidated the staged copies (oak lo_b0, 2026-12-16)."""
    deps = ar.get_dependencies(path, DEPS) or []
    return any(str(d).startswith(job["stage"] + "/") for d in deps)


def run_batch(items):
    # A crashed batch's half-made trees are rebuilt, not taken as built.
    # shortcut: new _Bare parts a crashed batch made are not checked (the oak ones
    # predate it); check them too if a species' first batch crashes after the moves.
    for t in items:
        for p in (t["sk"], t.get("sm")):
            if p and eal.does_asset_exist(p + SUFFIX) and into_stage(p + SUFFIX):
                purge(p + SUFFIX)
    since = job.get("rebuild")  # epoch s: leaf-off trees older than this are stale
    if since:
        content = unreal.Paths.convert_relative_path_to_full(
            unreal.Paths.project_content_dir()
        )

        def fresh(p):
            f = os.path.join(content, (p + SUFFIX)[len("/Game/") :] + ".uasset")
            return os.path.exists(f) and os.path.getmtime(f) > since

        items = [
            t for t in items if not all(fresh(p) for p in (t["sk"], t.get("sm")) if p)
        ]
        for t in items:
            for p in (t["sk"], t.get("sm")):
                if p and eal.does_asset_exist(p + SUFFIX):
                    purge(p + SUFFIX)
    todo = [
        t
        for t in items
        if not eal.does_asset_exist(t["sk"] + SUFFIX)
        or (t.get("sm") and not eal.does_asset_exist(t["sm"] + SUFFIX))
    ]
    if not todo:
        print(f"leafoff: batch {MODE} already built")
        return
    stage = "{}/b{}".format(job["stage"], MODE)
    if eal.does_directory_exist(stage):
        eal.delete_directory(
            stage
        )  # left by a crashed run; its library trees were purged above
    src = [t["sk"] for t in todo] + [t["sm"] for t in todo if t.get("sm")]
    gone = [p for p in src if not eal.does_asset_exist(p)]
    if gone:  # Advanced Copy of a missing asset "succeeds" with nothing (maple, E210)
        raise RuntimeError(f"leafoff: summer mesh missing: {gone}")
    home = {}  # staged top-level name -> its library folder
    for p in src:
        folder, name = p.rsplit("/", 1)
        home[name] = folder
        if name.startswith("SK_"):  # its skeleton and physics are copied beside it
            home[name + "_Physics"] = home[name + "_Skeleton"] = folder
    done = {}
    ev = unreal.AdvancedCopyCompletedEvent()
    ev.bind_callable(lambda ok, pairs: done.update(ok=ok))
    at.begin_advanced_copy_packages(src, stage, ev)
    if not done.get("ok"):
        raise RuntimeError(f"leafoff: advanced copy failed for {src}")
    staged = packages(stage)

    def original(p):
        rel = p[len(stage) + 1 :]
        return home[rel] + "/" + rel if "/" not in rel else LIB + "/" + rel

    parts = {}
    for p in staged:
        name = p.rsplit("/", 1)[1]
        if "/Twigs/" in p and (name.startswith("SKM_") or name.startswith("SM_")):
            a = unreal.load_asset(p)
            if isinstance(a, (unreal.SkeletalMesh, unreal.StaticMesh)):
                parts[p] = strip(a)
    if not parts:
        raise RuntimeError(f"leafoff: no foliage part found in the copy of {src}")
    moves, onto = [], []
    for p in staged:
        name = p.rsplit("/", 1)[1]
        if name in home and not name.endswith(("_Physics", "_Skeleton")):
            target = home[name] + "/" + name + SUFFIX
        elif p in parts:
            target = original(p) + BARE
        else:
            continue
        (onto if eal.does_asset_exist(target) else moves).append((p, target))
    if moves:
        at.rename_assets(
            [
                unreal.AssetRenameData(
                    asset=unreal.load_asset(p),
                    new_package_path=t.rsplit("/", 1)[0],
                    new_name=t.rsplit("/", 1)[1],
                )
                for p, t in moves
            ]
        )
    handled = {p for p, _ in moves}
    for (
        p,
        t,
    ) in (
        onto
    ):  # a bare part from an earlier batch (same strip), or a tree rebuilt in place
        if not eal.consolidate_assets(unreal.load_asset(t), [unreal.load_asset(p)]):
            raise RuntimeError(f"leafoff: consolidate {p} onto {t} failed")
        handled.add(p)
    for p in staged:
        if p in handled:
            continue
        copy = unreal.load_asset(p)
        if is_redirector(copy):
            continue
        if copy.get_class().get_name() in LEFT_IN_STAGE:
            continue  # unreferenced after the MI consolidation; goes with the stage
        target = unreal.load_asset(original(p))
        if target is None or type(target) is not type(copy):
            raise RuntimeError(f"leafoff: no library original for {p} ({original(p)})")
        if not eal.consolidate_assets(target, [copy]):
            raise RuntimeError(f"leafoff: consolidate {p} onto {original(p)} failed")
    for _, t in moves:
        if t.endswith(SUFFIX):
            rebuild(t)
        else:
            eal.save_asset(t, only_if_is_dirty=False)
    eal.delete_directory(stage)
    unreal.SystemLibrary.collect_garbage()
    print(
        f"leafoff: batch {MODE} built {len(todo)} trees, {len(parts)} parts stripped "
        f"({sum(1 for _, t in moves if t.endswith(BARE))} new bare parts)"
    )


def facts(summer_path, leafoff_path):
    s, w = unreal.load_asset(summer_path), unreal.load_asset(leafoff_path)
    if w is None:
        return {"ok": False, "problems": ["missing"]}
    problems = []
    if isinstance(s, unreal.SkeletalMesh):
        if s.skeleton != w.skeleton:
            problems.append("skeleton differs")
        if len(s.materials) != len(w.materials):
            problems.append("slots differ")
        if sms.get_lod_count(s) != sms.get_lod_count(w):
            problems.append("LODs differ")
        if w.skeleton is None:  # verify names the tree instead of crashing the run
            problems.append("no skeleton")
            bones = 0
        else:
            bones = len(w.skeleton.get_editor_property("bone_tree"))
    else:
        if len(s.static_materials) != len(w.static_materials):
            problems.append("slots differ")
        bones = None
    ns, nw = (
        s.get_editor_property("nanite_settings"),
        w.get_editor_property("nanite_settings"),
    )
    if any(
        str(ns.get_editor_property(k)) != str(nw.get_editor_property(k)) for k in NANITE
    ):
        problems.append("Nanite settings differ")
    deps = [str(d) for d in ar.get_dependencies(leafoff_path, DEPS) or []]
    if any(
        not d.startswith(("/Engine", "/Script", LIB)) and d.startswith("/Game")
        for d in deps
    ):
        problems.append("reference outside the library")
    parts = [
        d
        for d in deps
        if d.rsplit("/", 1)[1].startswith(("SKM_", "SM_")) and "/Twigs/" in d
    ]
    if not parts or any(not d.endswith(BARE) for d in parts):
        problems.append("summer part in the assembly")
    out = {"ok": not problems, "problems": problems, "parts": len(parts)}
    if bones is not None:
        out["bones"] = bones
    return out


if MODE == "verify":
    res = {}
    for t in [t for b in job["batches"] for t in b]:
        row = {
            "tree_id": t["tree_id"],
            "mesh": t["sk"] + SUFFIX,
            "sk": facts(t["sk"], t["sk"] + SUFFIX),
        }
        if t.get("sm"):
            row["static_mesh"] = t["sm"] + SUFFIX
            row["sm"] = facts(t["sm"], t["sm"] + SUFFIX)
        res[t["tree_id"]] = row
    os.makedirs(os.path.dirname(job["results"]), exist_ok=True)
    with open(job["results"], "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=1)
    bad = [
        k
        for k, r in res.items()
        if not r["sk"]["ok"] or (r.get("sm") and not r["sm"]["ok"])
    ]
    print(
        f"leafoff: verify {len(res)} trees, {len(bad)} with problems {bad} "
        f"-> {job['results']}"
    )
else:
    run_batch(job["batches"][int(MODE)])
