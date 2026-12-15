"""Consolidate PVE exports into ``DT_TreeLibrary`` and audit coverage (XRFF-420).

After the graphs have been exported, three things have to be true before the
twin can spawn a tree: the skeletal mesh the manifest expected actually
exists (``FPVEditor::OnExport`` silently skips a chain whose input pin carries
no mesh, B8), the catalog names it with the columns ``PCG_Trees`` joins on,
and the PCG graph reads THAT catalog. This tool does all three from the
coverage manifest ``plan_pve_graphs`` wrote, in the running editor:

1. every expected mesh is loaded; a missing one is reported, never invented,
   and the bounds height is read back beside the stage it was grown to;
2. ``DT_TreeLibrary`` is (re)built under the PVE content root by duplicating
   the schema template in ``[unreal] db_path`` (default ``SCHEMA_ROOT``) and
   filling it from CSV, one row per exported mesh;
3. ``PCG_Trees``' ``TreeCatalogDataTable`` graph parameter is pointed at it
   (the parameter is a property bag, written through ``import_text`` and read
   back), so the join is live without a manual edit.

THE JOIN (``PCG_Trees``, XRFF-482, 2026-09-20): the catalog side builds
``JoinKey = Species + Height + Radius``; the tree side builds
``species_name + clamp(round(height_m / HeightIncrement) * HeightIncrement) +
radius class of nn_distance_cm`` (<= DenseMaxCM -> 7, <= OpenMinCM -> 10,
else 0). So ``Species`` must spell the twin database's display name exactly
(``European Beech``, ``Small-leaved Linden``), ``Height`` is the STAGE height
(5, 10, ... 25), and ``Radius`` is the integer neighbour distance of the stand
ladder in metres (0 = open-grown, 7, 10 -- ``[surround] radii``), read off the
``r<NN>`` tag of the tree id. The boolean ``Competition`` column it replaces
collapsed r00 and r07 onto one key and called the open-grown tree competed.

THE DBH COLUMN (E206, owner 2026-12-15) is the trunk-DBH shader's A: the mesh's own
stem width at 1.3 m, from the measured widths in ``data/input/stem_width_1p3m.csv``
(:mod:`growpy.io.unreal.stem_width`), never the growth's DBH label. A mesh without a
measured width stops the build. Per-tree foot materials (``<bark MI>_f_<tree id>``,
E213) carry ``TrunkFootR`` = base radius / (A / 2); when A changes the editor step
rescales them by A_old / A_new so the base radius in cm stays.

Usage::

    growpy-pve-catalog data/output/forest/unreal_scripts/pve_export_manifest.json
    growpy-pve-catalog <manifest> --catalog <TREES_ROOT>/DT_TreeLibrary --no-pcg
    growpy-pve-catalog --library --out DIR --no-pcg --no-load --script-only
        (every accepted summer tree of data/input/tree_catalog.toml)
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import re
import sys
import tomllib
from pathlib import Path

from growpy.config.ue_layout import PCG_TREES_GRAPH, SCHEMA_ROOT, TREES_ROOT
from growpy.io.unreal.pve_graph_builder import static_twin_name
from growpy.io.unreal.stem_width import STEM_WIDTHS, StemWidths
from growpy.tools.tree_catalog import MANIFEST as LIBRARY_MANIFEST

logger = logging.getLogger("growpy.pve_catalog")

# Names inside the schema folder; the folder itself is [unreal] db_path.
TEMPLATE_STRUCT_NAME = "ST_TreeCatalogEntry"
TEMPLATE_TABLE_NAME = "DT_TreeCatalogTemplate"
CATALOG_NAME = "DT_TreeLibrary"
DEFAULT_CATALOG = f"{TREES_ROOT}/{CATALOG_NAME}"
DEFAULT_PCG_GRAPH = PCG_TREES_GRAPH
PCG_PARAMETER = "TreeCatalogDataTable"

# Species column = the twin database's display name (data/lookups/species.csv
# in digital-twin-db), which is what DT_Trees.species_name carries and what the
# PCG join compares against. Title-casing the standardized name gives every
# name but the hyphenated one.
SPECIES_DISPLAY_OVERRIDES = {"small_leaved_linden": "Small-leaved Linden"}

_TREE_ID = re.compile(r"^r(\d+)_h(\d+)m$")


def species_display_name(species: str) -> str:
    """``european_beech`` -> ``European Beech``; see SPECIES_DISPLAY_OVERRIDES."""
    if species in SPECIES_DISPLAY_OVERRIDES:
        return SPECIES_DISPLAY_OVERRIDES[species]
    return " ".join(part.capitalize() for part in species.split("_") if part)


def parse_tree_id(tree_id: str) -> tuple[float, float]:
    """``r08_h15m`` -> (radius m, stage height m)."""
    match = _TREE_ID.match(tree_id)
    if not match:
        raise ValueError(f"tree id {tree_id!r} is not r<NN>_h<NN>m")
    return float(match.group(1)), float(match.group(2))


def _row(
    mesh_name: str, asset: str, species: str, tree_id: str, widths: StemWidths, **extra
) -> dict:
    """One catalog row; DBH = the measured stem width of the mesh (the shader's A)."""
    radius_m, height_m = parse_tree_id(tree_id)
    return {
        "Name": mesh_name,
        "SkeletalMesh": f"{asset}.{mesh_name}",
        "Species": species_display_name(species),
        "Height": height_m,
        "DBH": widths.width_cm(mesh_name),
        "Radius": int(radius_m),
        # Not catalog columns; kept in the inventory beside it.
        "species": species,
        "tree_id": tree_id,
        "radius_m": radius_m,
        "asset": asset,
        **extra,
    }


def catalog_rows(manifest: dict, widths: StemWidths) -> list[dict]:
    """One catalog row per expected mesh of a plan manifest."""
    rows = []
    for graph in manifest["graphs"]:
        for mesh in graph["meshes"]:
            species = mesh.get("species")
            tree_id = mesh.get("tree_id")
            if not species or not tree_id:
                raise ValueError(
                    f"manifest mesh {mesh.get('mesh_name')!r} carries no species / "
                    f"tree_id -- re-run the plan; the catalog cannot guess them"
                )
            rows.append(
                _row(
                    mesh["mesh_name"],
                    mesh["asset"],
                    species,
                    tree_id,
                    widths,
                    static=None,
                    graph=graph["graph_asset"],
                    density_source=mesh.get("density_source"),
                    layout=mesh.get("layout"),
                    predicted_instances=mesh.get("predicted_instances"),
                    predicted_m2=mesh.get("predicted_m2"),
                    target_m2=mesh.get("target_m2"),
                )
            )
    return rows


def library_rows(library: Path, widths: StemWidths) -> list[dict]:
    """One catalog row per accepted summer tree of the library manifest."""
    with Path(library).open("rb") as fh:
        species_trees = tomllib.load(fh).get("trees", {})
    rows = []
    for trees in species_trees.values():
        for tree in trees.values():
            if (
                tree.get("status") != "accepted"
                or tree.get("variant", "summer") != "summer"
            ):
                continue
            asset = tree["mesh"]
            name = asset.rsplit("/", 1)[1]
            static = tree.get("static_mesh")
            if static and static.rsplit("/", 1)[1] != static_twin_name(name):
                raise ValueError(
                    f"{name}: static twin {static} does not follow the SK_ -> SM_ rule"
                )
            rows.append(
                _row(
                    name,
                    asset,
                    tree["species"],
                    tree["tree_id"],
                    widths,
                    static=static,
                    graph=tree.get("graph"),
                )
            )
    if not rows:
        raise ValueError(f"{library}: no accepted summer tree")
    return sorted(rows, key=lambda r: r["Name"])


def rows_to_csv(rows: list[dict]) -> str:
    """UE DataTable CSV: ``---`` row-name header, the five struct columns."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["---", "SkeletalMesh", "Species", "Height", "DBH", "Radius"])
    for row in rows:
        writer.writerow(
            [
                row["Name"],
                row["SkeletalMesh"],
                row["Species"],
                f"{row['Height']:g}",
                f"{row['DBH']:g}",
                str(row["Radius"]),
            ]
        )
    return out.getvalue()


UE_SCRIPT = '''\
"""GrowPy PVE catalog -- auto-generated, do not edit."""
import json
import unreal

ROWS = {rows!r}
CSV = {csv!r}
CATALOG = {catalog!r}
TEMPLATE_TABLE = {template_table!r}
TEMPLATE_STRUCT = {template_struct!r}
PCG_GRAPH = {pcg_graph!r}
PCG_PARAMETER = {pcg_parameter!r}
SET_PCG = {set_pcg!r}
LOAD_MESHES = {load_meshes!r}

eal = unreal.EditorAssetLibrary
report = {{"meshes": [], "missing": [], "catalog": CATALOG, "rows": 0, "pcg": None}}

# 1. every expected mesh exists; read its height off the bounds
for row in ROWS:
    path = row["asset"]
    entry = {{"mesh_name": row["Name"], "asset": path, "tree_id": row["tree_id"]}}
    if not eal.does_asset_exist(path):
        report["missing"].append(path)
        entry["exists"] = False
        report["meshes"].append(entry)
        continue
    if not LOAD_MESHES:
        # Existence only. Loading a mesh whose Nanite cache is cold BUILDS it
        # (~5 min each, one at a time on the game thread: 144 meshes blocked the
        # editor for hours, 2026-10-05), and the bounds read below is a report
        # field, not something the catalog rows need.
        entry["exists"] = True
        report["meshes"].append(entry)
        continue
    mesh = eal.load_asset(path)
    entry["exists"] = mesh is not None
    if mesh is not None:
        try:
            bounds = mesh.get_bounds()
            extent = bounds.box_extent
            entry["height_m"] = round(float(extent.z) * 2.0 / 100.0, 2)
            entry["width_m"] = round(float(max(extent.x, extent.y)) * 2.0 / 100.0, 2)
        except Exception as exc:
            entry["bounds_error"] = repr(exc)
        try:
            nanite = mesh.get_editor_property("nanite_settings")
            entry["nanite"] = bool(nanite.get_editor_property("enabled"))
        except Exception:
            pass
    report["meshes"].append(entry)

present = [r for r in ROWS if r["asset"] not in set(report["missing"])]
unreal.log("PVECATALOG %d of %d expected meshes present" % (len(present), len(ROWS)))

# 2. the catalog: duplicate the schema template, fill from CSV
if not eal.does_asset_exist(TEMPLATE_STRUCT):
    raise RuntimeError("struct template missing: %s" % TEMPLATE_STRUCT)
folder = CATALOG.rsplit("/", 1)[0]
if not eal.does_directory_exist(folder):
    eal.make_directory(folder)
table = None
dfl = unreal.DataTableFunctionLibrary
old_a = {{}}
if eal.does_asset_exist(CATALOG):
    # Reuse a catalog that already exists: once PCG_Trees points at it the
    # delete fails (it is referenced) and the duplicate then finds the path
    # taken (2026-09-16). fill_data_table_from_csv_string replaces the rows.
    table = eal.load_asset(CATALOG)
    if table is not None:
        unreal.get_editor_subsystem(unreal.AssetEditorSubsystem).close_all_editors_for_asset(table)
        old_names = [str(n) for n in dfl.get_data_table_row_names(table)]
        old_col = dfl.get_data_table_column_as_string(table, "DBH")
        old_a = {{n: float(v) for n, v in zip(old_names, old_col)}}
if table is None and eal.does_asset_exist(TEMPLATE_TABLE):
    table = eal.duplicate_asset(TEMPLATE_TABLE, CATALOG)
if table is None:
    factory = unreal.DataTableFactory()
    factory.set_editor_property("struct", eal.load_asset(TEMPLATE_STRUCT))
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    table = tools.create_asset(
        CATALOG.rsplit("/", 1)[1], folder, unreal.DataTable, factory
    )
if table is None:
    raise RuntimeError("could not create %s" % CATALOG)

# Only rows whose mesh exists: a row naming an absent mesh spawns nothing and
# hides the gap. The missing list above is the audit.
present_names = set(r["Name"] for r in present)
lines = CSV.splitlines()
kept = [lines[0]] + [ln for ln in lines[1:] if ln.split(",", 1)[0] in present_names]
ok = dfl.fill_data_table_from_csv_string(table, "\\n".join(kept))
if not ok:
    raise RuntimeError("fill_data_table_from_csv_string failed for %s" % CATALOG)
names = [str(n) for n in dfl.get_data_table_row_names(table)]
report["rows"] = len(names)
if len(names) != len(present):
    raise RuntimeError(
        "catalog holds %d rows, expected %d" % (len(names), len(present))
    )
dbh_back = dfl.get_data_table_column_as_string(table, "DBH")
back = dict(zip(names, (float(v) for v in dbh_back)))
wrong = [r["Name"] for r in present if abs(back.get(r["Name"], -1) - r["DBH"]) > 0.006]
if wrong:
    raise RuntimeError("DBH read back wrong for %s" % wrong[:10])
if not eal.save_asset(CATALOG, only_if_is_dirty=False):
    raise RuntimeError("save failed: %s (file ACL?)" % CATALOG)
report["dbh"] = {{r["Name"]: [old_a.get(r["Name"]), r["DBH"]] for r in present}}
unreal.log("PVECATALOG %s: %d rows" % (CATALOG, len(names)))

# 2b. per-tree foot MIs (E213: TrunkFootR = base radius / (A / 2)) keep their base
# radius in cm when A changes: TrunkFootR *= A_old / A_new, once per MI.
MASTERS = ("MA_Foliage_Trees_TrunkDBH", "MA_Foliage_Trees_TwoBarkBlend_TrunkDBH")
mel = unreal.MaterialEditingLibrary
foot = {{}}
for row in present:
    suffix = "_f_" + row["tree_id"]
    for path in (row["asset"], row.get("static")):
        if not path:
            continue
        mesh = eal.load_asset(path)
        is_sk = isinstance(mesh, unreal.SkeletalMesh)
        prop = "materials" if is_sk else "static_materials"
        for slot in mesh.get_editor_property(prop):
            mi = slot.get_editor_property("material_interface")
            if mi is None or not mi.get_name().endswith(suffix):
                continue
            mi_path = mi.get_path_name().split(".")[0]
            if mi_path in foot:
                continue
            cur = mi
            while isinstance(cur, unreal.MaterialInstance):
                cur = cur.get_editor_property("parent")
            if cur is None or cur.get_name() not in MASTERS:
                raise RuntimeError("%s: foot MI not on a TrunkDBH master" % mi_path)
            a_old = old_a.get(row["Name"])
            if not a_old:
                raise RuntimeError("%s: no old A for %s" % (mi_path, row["Name"]))
            get_scalar = mel.get_material_instance_scalar_parameter_value
            f_old = float(get_scalar(mi, "TrunkFootR"))
            f_new = f_old * a_old / row["DBH"]
            mel.set_material_instance_scalar_parameter_value(mi, "TrunkFootR", f_new)
            mel.update_material_instance(mi)
            if not eal.save_asset(mi_path, only_if_is_dirty=False):
                raise RuntimeError("save failed: %s (file ACL?)" % mi_path)
            f_back = float(get_scalar(eal.load_asset(mi_path), "TrunkFootR"))
            if abs(f_back - f_new) > 1e-4:
                raise RuntimeError(
                    "%s: TrunkFootR read back %.5f, set %.5f" % (mi_path, f_back, f_new)
                )
            foot[mi_path] = [round(f_old, 5), round(f_new, 5), row["Name"]]
report["foot"] = foot
unreal.log("PVECATALOG foot MIs rescaled: %d" % len(foot))

# 3. point PCG_Trees at it
if SET_PCG:
    pcg = eal.load_asset(PCG_GRAPH)
    if pcg is None:
        report["pcg"] = "graph not found: %s" % PCG_GRAPH
    else:
        bag = pcg.get_editor_property("user_parameters")
        text = bag.export_text()
        wanted = '%s="%s.%s"' % (PCG_PARAMETER, CATALOG, CATALOG.rsplit("/", 1)[1])
        import re as _re
        replacement = wanted.replace("\\\\", "\\\\\\\\")
        new_text, n = _re.subn(PCG_PARAMETER + r'="[^"]*"', replacement, text)
        if n == 0:
            report["pcg"] = "parameter %s not in %s" % (PCG_PARAMETER, text[:200])
        else:
            bag.import_text(new_text)
            pcg.set_editor_property("user_parameters", bag)
            back = pcg.get_editor_property("user_parameters").export_text()
            if wanted in back:
                eal.save_asset(PCG_GRAPH)
                report["pcg"] = "ok"
            else:
                report["pcg"] = "write did not take: %s" % back[:300]
    unreal.log("PVECATALOG pcg: %s" % report["pcg"])

unreal.log("PVECATALOG_REPORT " + json.dumps(report))
'''


def write_ue_script(
    out_dir: Path,
    rows: list[dict],
    *,
    catalog: str,
    set_pcg: bool,
    pcg_graph: str = DEFAULT_PCG_GRAPH,
    load_meshes: bool = True,
    schema_root: str = SCHEMA_ROOT,
) -> Path:
    script = out_dir / "growpy_pve_catalog.py"
    script.write_text(
        UE_SCRIPT.format(
            rows=rows,
            csv=rows_to_csv(rows),
            catalog=catalog,
            template_table=f"{schema_root}/{TEMPLATE_TABLE_NAME}",
            template_struct=f"{schema_root}/{TEMPLATE_STRUCT_NAME}",
            pcg_graph=pcg_graph,
            pcg_parameter=PCG_PARAMETER,
            set_pcg=set_pcg,
            load_meshes=load_meshes,
        ),
        encoding="utf-8",
    )
    return script


def write_inventory(out_dir: Path, rows: list[dict]) -> tuple[Path, Path]:
    json_path = out_dir / "tree_inventory.json"
    csv_path = out_dir / "tree_inventory.csv"
    json_path.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return json_path, csv_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument(
        "manifest", type=Path, nargs="?", help="pve_export_manifest.json of the run"
    )
    src.add_argument(
        "--library",
        type=Path,
        nargs="?",
        const=LIBRARY_MANIFEST,
        help="build from every accepted summer tree of the library manifest"
        f" (default {LIBRARY_MANIFEST})",
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="output folder (default: the manifest's folder; required with --library)",
    )
    parser.add_argument(
        "--stem-widths",
        type=Path,
        default=STEM_WIDTHS,
        help=f"measured stem widths at 1.3 m, the DBH column (default {STEM_WIDTHS})",
    )
    parser.add_argument(
        "--catalog",
        help="catalog DataTable (default: <[unreal] pve_content_root>/DT_TreeLibrary)",
    )
    parser.add_argument(
        "--pcg-graph", help="spawn graph to repoint (default: [unreal] pcg_trees_graph)"
    )
    parser.add_argument(
        "--no-pcg", action="store_true", help="do not repoint PCG_Trees at the catalog"
    )
    parser.add_argument(
        "--no-load",
        action="store_true",
        help="check that each mesh exists but do not load it to read its bounds: "
        "a mesh with a cold Nanite cache builds on load (~5 min each)",
    )
    parser.add_argument(
        "--script-only", action="store_true", help="write the UE script, do not run it"
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s"
    )

    widths = StemWidths.load(args.stem_widths)
    if args.library:
        if not args.out:
            parser.error("--library needs --out")
        rows = library_rows(args.library, widths)
    else:
        rows = catalog_rows(
            json.loads(args.manifest.read_text(encoding="utf-8")), widths
        )
        if not rows:
            logger.error("manifest lists no meshes")
            return 1
    out = args.out or args.manifest.parent
    out.mkdir(parents=True, exist_ok=True)
    json_path, csv_path = write_inventory(out, rows)
    logger.info("inventory: %s, %s (%d trees)", json_path, csv_path, len(rows))
    from growpy.config.core import get_config

    # The project's layout ([unreal] in config/unreal.toml), not ue_layout's
    # defaults: the schema and the spawn graph sit elsewhere in XRFF_Twin.
    config = get_config()
    script = write_ue_script(
        out,
        rows,
        catalog=args.catalog or f"{config.unreal_pve_content_root}/{CATALOG_NAME}",
        set_pcg=not args.no_pcg,
        pcg_graph=args.pcg_graph or config.unreal_pcg_trees_graph,
        load_meshes=not args.no_load,
        schema_root=config.unreal_db_path,
    )
    logger.info("UE script: %s", script)
    if args.script_only:
        return 0

    from growpy.io.unreal import ue_remote

    result = ue_remote.run_file(str(script), timeout=1800)
    report = None
    for line in result.get("output", []):
        text = line.get("output", "") if isinstance(line, dict) else str(line)
        if "PVECATALOG_REPORT " in text:
            report = json.loads(text.split("PVECATALOG_REPORT ", 1)[1])
        elif "PVECATALOG" in text:
            logger.info("  %s", text.split("LogPython:")[-1].strip())
    if not result.get("success"):
        logger.error("editor script failed: %s", result.get("result"))
        return 1
    if report is None:
        logger.error("no report from the editor")
        return 1
    report_path = out / "pve_catalog_report.json"
    report_path.write_text(json.dumps(report, indent=1), encoding="utf-8")
    logger.info(
        "catalog %s: %d rows, %d missing mesh(es), pcg=%s -> %s",
        report["catalog"],
        report["rows"],
        len(report["missing"]),
        report["pcg"],
        report_path,
    )
    for path in report["missing"]:
        logger.warning("  missing: %s", path)
    return 1 if report["missing"] else 0


if __name__ == "__main__":
    sys.exit(main())
