"""Section-to-material check of the vendor intake meshes (XRFF-707 follow-up).

For every ``static_mesh`` row of ``data/input/vendor_intake.toml`` (env
``GROWPY_VENDOR_INTAKE``), compare our re-imported mesh with its pack source, per LOD
and section: the material the section renders with (the pack's material mapped to our
copy through the intake rows) and its triangle count. The FBX re-import can bind a
section to the wrong slot while geometry, UVs and vertex colours match (2026-11-29:
3 MegaPlants spruce parts rendered their needle cards with bark). Read-only.
Run it after every intake, through remote Python in the sandbox (the packs must be
mounted): growpy-ue-session --run vendor_section_check.py 1800

Output: <project>/Saved/growpy_vendor_sections.json; prints VENDOR_SECTIONS PASS|FAIL.
"""

import json
import os
import tomllib

import unreal

INTAKE = os.environ.get(
    "GROWPY_VENDOR_INTAKE", "D:/Git/work/growpy/data/input/vendor_intake.toml"
)
eal = unreal.EditorAssetLibrary
sms = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
with open(INTAKE, "rb") as fh:
    rows = tomllib.load(fh)["vendor"]
ours = {"/Game/" + r["source"][len("pack:") :]: r["target"] for r in rows}


def sections(mesh, lod):
    """[(material, triangles)] per section of one LOD, pack paths mapped to ours."""
    out = []
    for i in range(mesh.get_num_sections(lod)):
        mat = mesh.get_material(sms.get_lod_material_slot(mesh, lod, i))
        p = mat.get_path_name().split(".")[0] if mat else None
        tris = unreal.ProceduralMeshLibrary.get_section_from_static_mesh(mesh, lod, i)[
            1
        ]
        out.append((ours.get(p, p), len(tris) // 3))
    return out


report = []
for r in rows:
    if r["kind"] != "static_mesh" or not r["source"].startswith("pack:"):
        continue
    src = "/Game/" + r["source"][len("pack:") :]
    a, b = eal.load_asset(src), eal.load_asset(r["target"])
    row = {"id": r["id"], "pack": src, "ours": r["target"], "wrong": []}
    if a is None or b is None:
        row["wrong"].append("missing " + (src if a is None else r["target"]))
    else:
        for lod in range(max(a.get_num_lods(), b.get_num_lods())):
            want = sections(a, lod) if lod < a.get_num_lods() else []
            have = sections(b, lod) if lod < b.get_num_lods() else []
            if len(want) != len(have):
                row["wrong"].append(f"LOD{lod}: {len(have)} sections, pack {len(want)}")
                continue
            for i, ((wm, wt), (hm, ht)) in enumerate(zip(want, have, strict=True)):
                if wm != hm:
                    row["wrong"].append(f"LOD{lod} section {i}: {hm}, pack {wm}")
                if wt != ht:
                    row["wrong"].append(f"LOD{lod} section {i}: {ht} tris, pack {wt}")
    report.append(row)
    unreal.SystemLibrary.collect_garbage()

bad = [r for r in report if r["wrong"]]
out = os.path.join(unreal.Paths.project_saved_dir(), "growpy_vendor_sections.json")
with open(out, "w", encoding="utf-8") as fh:
    json.dump(report, fh, indent=1)
print(
    f"VENDOR_SECTIONS {'FAIL' if bad else 'PASS'}: {len(report)} meshes,"
    f" {len(bad)} wrong -> {out}"
)
for r in bad:
    print("  " + r["id"] + ": " + "; ".join(r["wrong"][:4]))
