"""Dump what every tree library graph is built from, for ``growpy-tree-catalog graphs``.

Per PVE graph under ``TreeLibrary/Structures``: the growth data file of its Grove
importer node (none when PVE's own grower grows the tree; ``growth_files``: every
importer's, one per chain), the grower seed and cycles,
the ``/Game`` packages it depends on (twig palettes, materials) and its export nodes
(folder and settings). Per tree mesh in the export folders: its registry tags
(ApproxSize, Triangles, Bones) and the material packages it depends on. Read-only;
loads the graphs, never the meshes.

Output: <project>/Saved/growpy_library_graphs.json
"""

import json
import os
import re

import unreal

# Runs in the editor, where growpy is not importable: ue_layout.TREES_ROOT.
LIB = "/Game/00_XRFF/30_Forest/TreeLibrary"
eal = unreal.EditorAssetLibrary
ar = unreal.AssetRegistryHelpers.get_asset_registry()
opts = unreal.AssetRegistryDependencyOptions(True, True, False, False, False)
FILE_RE = re.compile(r'FilePath="([^"]+)"')
GROWER_RE = re.compile(r"GrowthCycles=(\d+),RandomSeed=(-?\d+)")


def props(obj):
    return re.findall(r"- ``(\w+)`` \(([^)]*)\)", type(obj).__doc__ or "")


def texts(s):
    """export_text of every struct (or struct array item) property of node settings"""
    out = []
    for name, _typ in props(s):
        try:
            v = s.get_editor_property(name)
        except Exception:  # noqa: BLE001
            continue
        for it in list(v) if isinstance(v, (list, unreal.Array)) else [v]:
            if isinstance(it, unreal.StructBase):
                out.append(it.export_text())
    return out


graphs = {}
flt = unreal.ARFilter(package_paths=[LIB + "/Structures"], recursive_paths=True)
for data in ar.get_assets(flt):
    gp = str(data.package_name)
    a = eal.load_asset(gp)
    g = unreal.find_object(a, "ProceduralVegetationGraph") if a else None
    if g is None:
        continue
    rec = {"growth_json": None, "growth_files": [], "grower": None}
    rec.update(exports=[], deps=[])
    for node in g.get_editor_property("nodes"):
        s = node.get_settings()
        kind = type(s).__name__
        for t in texts(s):
            if kind == "PVGrowthDataJsonImporterSettings":
                rec["growth_json"] = (FILE_RE.findall(t) or [rec["growth_json"]])[0]
                # one importer chain per tree in a multi-tree graph
                rec["growth_files"] += FILE_RE.findall(t)[:1]
            m = GROWER_RE.search(t)
            if m and rec["grower"] is None:
                rec["grower"] = {"cycles": int(m.group(1)), "seed": int(m.group(2))}
        if kind == "PVExportSettings":
            es = s.get_editor_property("export_settings")
            folder = str(
                es.get_editor_property("content_browser_folder").get_editor_property(
                    "path"
                )
            )
            rec["exports"].append(
                {
                    "node": node.get_name(),
                    "folder": folder,
                    "settings": es.export_text()[:600],
                }
            )
    rec["deps"] = sorted(
        str(d)
        for d in ar.get_dependencies(gp, opts) or []
        if str(d).startswith("/Game/")
    )
    graphs[gp] = rec
    unreal.SystemLibrary.collect_garbage()

# per exported tree mesh its registry tags (no load: loading 232 meshes in one session
# trips the commit guard, 2026-11-29); ApproxSize "XxYxZ" (cm) gives the height
meshes = {}
for folder in sorted({e["folder"] for r in graphs.values() for e in r["exports"]}):
    for data in ar.get_assets(unreal.ARFilter(package_paths=[folder])):
        name = str(data.asset_name)
        if name.startswith(("SK_", "SM_")) and not name.startswith(("SKM_", "SK_SM_")):
            p = str(data.package_name)
            meshes[p] = {
                k: data.get_tag_value(k)
                for k in ("ApproxSize", "Triangles", "Bones")
                if data.get_tag_value(k)
            }
            # the SK_ prefix also matches the USkeleton assets (SK_<tree>_Skeleton)
            meshes[p]["class"] = str(data.asset_class_path.asset_name)
            # the slot materials as saved (707 set them after export: not the graph's)
            meshes[p]["materials"] = sorted(
                str(d)
                for d in ar.get_dependencies(p, opts) or []
                if "/Materials/" in str(d)
            )

out = os.path.join(unreal.Paths.project_saved_dir(), "growpy_library_graphs.json")
with open(out, "w", encoding="utf-8") as fh:
    json.dump({"graphs": graphs, "meshes": meshes}, fh, indent=1)
grove = sum(1 for r in graphs.values() if r["growth_json"])
print(
    f"LIBRARY_GRAPHS {len(graphs)} graphs ({grove} Grove, {len(graphs) - grove} PVE"
    f" grower), {len(meshes)} meshes -> {out}"
)
