# ruff: noqa: E501
"""Foot re-export steps run inside the editor through ``growpy-foot-library`` stubs (E213, XRFF-744).

MODE ``repoint:<i>``: every growth-data importer of chunk i's graphs reads its foot copy (matched by
file name against job["trees"]), the graph is force-saved. MODE ``save``: save the
job's own packages (graphs, sk, sm, and what job["save"] names) and stop, before writing anything, when any
other package is dirty: an export under another root re-creates the shared twig parts in memory, and a blanket
save wrote 26 of them into the library (E293). A package that may stay unsaved is named in job["leave_dirty"].
MODE ``mi``: per tree a bark material copy
``<bark MI>_f_<tree id>`` with ``TrunkFootR`` and ``TrunkNormalOffset`` (job["mode"]) on the SK and SM slots
whose material runs on a TrunkDBH master; refuses a mesh older than job["started"] (not re-exported).
Writes ``<out>/results.json``; raises when any tree has a problem.
"""

import json
import os
import traceback

import unreal

if not globals().get("JOB"):
    raise RuntimeError("foot_library.py: no JOB; run it through growpy-foot-library")
with open(globals()["JOB"], encoding="utf-8") as _fh:
    job = json.load(_fh)
MODE = globals().get("MODE", "mi")
LIB = "/Game/00_XRFF/30_Forest/TreeLibrary"
MASTERS = (
    f"{LIB}/Materials/MA_Foliage_Trees_TrunkDBH",
    f"{LIB}/Materials/MA_Foliage_Trees_TwoBarkBlend_TrunkDBH",
)
P_FOOT, P_MODE = "TrunkFootR", "TrunkNormalOffset"
eal = unreal.EditorAssetLibrary
mel = unreal.MaterialEditingLibrary


def path_of(obj):
    return obj.get_path_name().split(".")[0] if obj else None


def on_master(mi):
    cur = mi
    while isinstance(cur, unreal.MaterialInstance):
        cur = cur.get_editor_property("parent")
        if path_of(cur) in MASTERS:
            return True
    return False


def repoint(i):
    by_name = {t["file"].lower(): t["import_path"] for t in job["trees"]}
    for graph in job["chunks"][i]:
        asset = eal.load_asset(graph)
        n = 0
        for node in unreal.find_object(
            asset, "ProceduralVegetationGraph"
        ).get_editor_property("nodes"):
            s = node.get_settings()
            if type(s).__name__ != "PVGrowthDataJsonImporterSettings":
                continue
            fp = s.get_editor_property("growth_data_file")
            name = (
                str(fp.get_editor_property("file_path"))
                .replace("\\", "/")
                .rsplit("/", 1)[-1]
                .lower()
            )
            if name not in by_name:
                raise RuntimeError(f"{graph}: importer file {name} is not in the job")
            fp.set_editor_property("file_path", by_name[name])
            s.set_editor_property("growth_data_file", fp)
            n += 1
        if not n or not eal.save_asset(graph, only_if_is_dirty=False):
            raise RuntimeError(f"{graph}: {n} importers repointed or save failed")
        print("REPOINT", graph, n)


def dt_dbh():
    dt = unreal.load_asset(f"{LIB}/DT_TreeLibrary")
    names = [
        str(n) for n in unreal.DataTableFunctionLibrary.get_data_table_row_names(dt)
    ]
    col = unreal.DataTableFunctionLibrary.get_data_table_column_as_string(dt, "DBH")
    return {n: float(v) for n, v in zip(names, col, strict=True)}


def fresh(asset_path):
    f = os.path.join(
        unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir()),
        asset_path[len("/Game/") :] + ".uasset",
    )
    return os.path.exists(f) and os.path.getmtime(f) > job["started"]


def tree_mi(src, tree_id, foot_r, mode):
    """The per-tree copy of bark MI ``src`` (``src`` itself when it already is one)."""
    dst = src if src.endswith("_f_" + tree_id) else f"{src}_f_{tree_id}"
    if not eal.does_asset_exist(dst) and eal.duplicate_asset(src, dst) is None:
        raise RuntimeError(f"duplicate failed {src} -> {dst}")
    mi = unreal.load_asset(dst)
    mel.set_material_instance_scalar_parameter_value(mi, P_FOOT, float(foot_r))
    mel.set_material_instance_scalar_parameter_value(mi, P_MODE, float(mode))
    mel.update_material_instance(mi)
    eal.save_asset(dst, only_if_is_dirty=False)
    return mi


def assign(mesh_path, tree_id, foot_r, mode):
    mesh = unreal.load_asset(mesh_path)
    prop = "materials" if isinstance(mesh, unreal.SkeletalMesh) else "static_materials"
    slots = list(mesh.get_editor_property(prop))
    done = []
    for i, slot in enumerate(slots):
        mi = slot.get_editor_property("material_interface")
        if mi is None or not on_master(mi):
            continue
        slot.set_editor_property(
            "material_interface", tree_mi(path_of(mi), tree_id, foot_r, mode)
        )
        slots[i] = slot  # struct arrays hand out copies: write back by index
        done.append(i)
    if not done:
        raise RuntimeError(f"{mesh_path}: no slot on a TrunkDBH master")
    mesh.set_editor_property(prop, slots)
    eal.save_loaded_asset(mesh)
    back = unreal.load_asset(mesh_path).get_editor_property(prop)
    got = [path_of(back[i].get_editor_property("material_interface")) for i in done]
    if not all(g.endswith("_f_" + tree_id) for g in got):
        raise RuntimeError(f"{mesh_path}: slots {done} read back {got}")
    return got


def build_mi():
    dbh = dt_dbh()
    results = {}
    for t in job["trees"]:
        tid, row = t["tree_id"], t["sk"].rsplit("/", 1)[1]
        r = results[f"{t['species']}/{tid}"] = {"problems": []}
        try:
            a = dbh.get(row, 0.0)
            if a <= 0:
                raise RuntimeError(f"no DT_TreeLibrary DBH for {row}")
            ms = job.get("mode_species")  # the species the normal offset is switched on for
            mode = job["mode"] if not ms or t["species"] in ms else 0
            foot_r = t["rho0_cm"] / (a / 2.0)
            r.update(A=a, foot_r=round(foot_r, 4), mode=mode)
            for key in ("sk", "sm"):
                if not t.get(key):
                    continue
                if not fresh(t[key]):
                    raise RuntimeError(f"{t[key]} was not re-exported in this run")
                r[key] = assign(t[key], tid, foot_r, mode)
        except Exception:  # noqa: BLE001
            r["problems"].append(traceback.format_exc().strip().splitlines()[-1][:300])
    with open(os.path.join(job["out"], "results.json"), "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=1)
    bad = {k: v["problems"] for k, v in results.items() if v["problems"]}
    print("FOOT_MI", len(results) - len(bad), "of", len(results), "ok")
    if bad:
        raise RuntimeError(f"foot_library mi: {bad}")


def save():
    own = {g for chunk in job["chunks"] for g in chunk} | set(job.get("save", []))
    own |= {t[k] for t in job["trees"] for k in ("sk", "sm") if t.get(k)}
    lib = unreal.EditorLoadingAndSavingUtils
    dirty = {
        str(p.get_name())
        for p in [*lib.get_dirty_content_packages(), *lib.get_dirty_map_packages()]
    }
    foreign = sorted(
        p
        for p in dirty - own - set(job.get("leave_dirty", []))
        if not p.startswith("/Temp/")
    )
    if foreign:
        raise RuntimeError(
            f"nothing saved: {len(foreign)} dirty packages are not this job's; name each in"
            f' job["save"] or job["leave_dirty"]: {foreign}'
        )
    failed = [
        p for p in sorted(dirty & own) if not eal.save_asset(p, only_if_is_dirty=True)
    ]
    if failed:
        raise RuntimeError(f"save failed: {failed}")
    print("SAVED", len(dirty & own))


if MODE.startswith("repoint:"):
    repoint(int(MODE.split(":")[1]))
elif MODE == "save":
    save()
elif MODE == "mi":
    build_mi()
else:
    raise RuntimeError(f"foot_library.py: unknown MODE {MODE!r}")
