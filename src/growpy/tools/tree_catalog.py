"""Library manifest (XRFF-678): a generated record of every tree library asset.

    growpy-tree-catalog build --plan <unreal_scripts dir> [--plan ...]
                              [--bones bones.json]
                              [--scores target_score.csv ...]
    growpy-tree-catalog status    # re-apply tree_status.toml, no rebuild
    growpy-tree-catalog check
    growpy-tree-catalog graphs <dump.json>   # rewrite each tree from its library graph
    growpy-tree-catalog plan <plan dir> <species.tree_id> ...   # re-export: twigs + leaf area

(Called the tree catalog manifest until 2026-11-27; the tree library is the set of
finished trees, the catalogs are the part inventories it is built from.)

``build`` reads the PVE plan manifests (``pve_export_manifest.json``) and writes one
entry per tree asset: structure (generator, growth JSON, stand radius, height, DBH),
twig set, bark material, variant, the exported meshes, twig count and leaf area, bones
(from an editor dump, ``{"SK_<Species>_<tree>": 2307}``) and the target-sheet result
(``tree-structure-target-sheet score`` CSVs). A later plan of the same tree replaces the
earlier one, so pass the plans oldest first.

Each entry also names its trunk and branch bark as material catalog ids and its
structure settings (the species' ``config/preset_patches.json`` entry, since when it
holds, and when the growth JSON was written).

Every tree carries ``status`` (candidate / accepted / retired) and ``origin`` (the
register row ``E###``, ``pack:<path>``, or ``legacy-r46`` for trees shipped in XRFFTwin
r46) from ``data/input/tree_status.toml`` (XRFF-704, decision 2026-11-28). A tree is
accepted after the owner look and the release gate; a tree with a release hold is a
candidate whatever the file says. The port carries accepted trees only
(:func:`accepted_meshes`).

``build`` also writes ``catalog_index.toml`` beside the manifest: one row per catalog
component (structure, twig, spray, compound, material, tree) with source, licence,
path, cost fields where known, status and origin. A part is accepted while an
accepted tree uses it, retired when its twig entry says so, else a candidate.

``check`` lists every asset with a missing entry or a pass/fail trait outside the real
p25-p75 of its height row, and every tree grown before its structure settings last
changed (STALE). It exits 1 when anything is missing, not for traits: an
out-of-target tree is a finding, not a broken catalog.

Owner scope (2026-11-12): the manifest is a record; the export reads it only once bark
stages by DBH exist. It lives in data/input/, not config/, because growpy merges every
config/*.toml into its settings.
"""

import argparse
import csv
import json
import logging
import re
import subprocess
import sys
import tomllib
from datetime import datetime
from pathlib import Path

from growpy.io.unreal.pve_graph_builder import static_twin_name
from growpy.io.unreal.pve_graph_plan import intake_dbh, young_bark
from growpy.io.unreal.stem_width import STEM_WIDTHS, MissingStemWidth, StemWidths
from growpy.tools.material_intake import CATALOG as MATERIAL_CATALOG
from growpy.tools.material_intake import _toml_value
from growpy.tools.twig_catalog import ASSETS as TWIG_ASSETS
from growpy.tools.twig_catalog import ROOT as TWIG_ROOT

logger = logging.getLogger(__name__)

MANIFEST = Path("data/input/tree_catalog.toml")
PRESET_PATCHES = Path("config/preset_patches.json")
FOREST = Path("data/output/forest")
# species (or "species.tree_id") = "<release>: why"
HOLDS = Path("data/input/release_holds.toml")
# species (or "species.tree_id") = { status = ..., origin = ... }
STATUS = Path("data/input/tree_status.toml")
STATUSES = ("candidate", "accepted", "retired")
# leaf-off (winter) variants, written by growpy-leafoff (XRFF-682)
LEAFOFF_VARIANTS = Path("data/input/leafoff_variants.toml")
# a part from before 2026-11-28 whose experiment row was not recorded
LEGACY_ORIGIN = "legacy"
PASS_FAIL = (
    "dbh_m",
    "crown_base_m",
    "crown_radius_m",
)  # owner Q57: height only picks the row
REQUIRED = ("growth_json", "twig_set", "material", "mesh", "origin")


def plan_rows(plan_dir: Path) -> list[dict]:
    """Per-mesh rows of one plan, each with its graph's bark material."""
    manifest = json.loads(
        (plan_dir / "pve_export_manifest.json").read_text(encoding="utf-8")
    )
    rows = []
    for graph in manifest.get("graphs", []):
        for mesh in graph.get("meshes", []):
            rows.append(
                {
                    **mesh,
                    "bark_material": graph.get("bark_material"),
                    "plan": plan_dir.name,
                }
            )
    return rows


def material_ids(catalog: Path = MATERIAL_CATALOG) -> dict[str, str]:
    """Material instance path -> material catalog id (intake entries only)."""
    if not catalog.is_file():
        return {}
    with catalog.open("rb") as fh:
        materials = tomllib.load(fh).get("materials", {})
    return {m["instance"]: mid for mid, m in materials.items() if m.get("instance")}


def read_scores(paths) -> dict[str, dict[str, dict]]:
    """Growth JSON name -> trait -> {value, p25, p75, inside}, from score CSVs."""
    scores: dict[str, dict[str, dict]] = {}
    for path in paths:
        with open(path, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row["trait"] not in PASS_FAIL:
                    continue
                scores.setdefault(row["tree"], {})[row["trait"]] = {
                    "value": round(float(row["value"]), 3),
                    "p25": round(float(row["p25"]), 3),
                    "p75": round(float(row["p75"]), 3),
                    "inside": row["inside"] == "True",
                    "n": int(row["n"]),
                }
    return scores


def _patches(text: str) -> dict[str, dict]:
    def strip(d):
        return {k: v for k, v in d.items() if not k.startswith("_")}

    return {sp: strip(p) for sp, p in strip(json.loads(text)).items()}


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="seconds")


def structure_settings(path: Path = PRESET_PATCHES) -> dict[str, tuple[dict, str]]:
    """Species -> (its preset patch now, since when it has been that patch).

    The catalog trees are grown from the Grove seed presets plus these tracked patches,
    so a tree grown before its species' patch last changed is stale. "Since" is the
    oldest commit in the unbroken run of commits that carry today's entry, or the
    file's own time for an uncommitted edit or a file outside git.
    shortcut: walks the committed history of this one file (a rename loses it);
    upgrade if settings ever move out of preset_patches.json.
    """
    current = _patches(path.read_text(encoding="utf-8"))
    since: dict[str, str] = {sp: _iso(path.stat().st_mtime) for sp in current}
    log = subprocess.run(
        ["git", "log", "--format=%H %cI", "--", path.name],
        capture_output=True, text=True, cwd=path.parent,
    )  # fmt: skip
    if log.returncode != 0:  # not in git: only the file's own time is known
        return {sp: (p, since[sp]) for sp, p in current.items()}
    open_ = set(current)
    for line in log.stdout.splitlines():
        sha, date = line.split()
        old = subprocess.run(
            ["git", "show", f"{sha}:./{path.name}"],
            capture_output=True, text=True, cwd=path.parent,
        )  # fmt: skip
        if old.returncode != 0:
            break
        old_patches = _patches(old.stdout)
        for sp in list(open_):
            if old_patches.get(sp) == current[sp]:
                since[sp] = date
            else:
                open_.discard(sp)
        if not open_:
            break
    return {sp: (current[sp], since[sp]) for sp in current}


def bark_sources(species: str, materials: dict[str, str]):
    """(trunk, branch, calibration) of a species: material catalog ids, "grove" for
    the Grove map, or a UE path when the source is not an intake entry."""
    from growpy.config.paths import get_species_growth_habit
    from growpy.config.pve_calibration import BarkAtlasStrip, load_pve_calibration

    try:
        cal = load_pve_calibration().for_species(
            species, get_species_growth_habit(species)
        )
    except (KeyError, FileNotFoundError, ValueError):
        return None
    if cal.bark_trunk_source is not None:
        trunk = cal.bark_trunk_source
        if isinstance(trunk, BarkAtlasStrip):
            trunk = materials.get(trunk.material, trunk.material)
        return str(trunk), str(cal.bark_branch_source), cal
    source = cal.bark_material_source
    textured = source and cal.bark_source_textures
    bark = materials.get(source, source) if textured else "grove"
    return bark, bark, cal


def twig_entries_for(species: str, palette: str | None) -> list[str]:
    """Twig catalog ids (XRFF-684) this tree wears with its PVE palette."""
    from growpy.tools.twig_catalog import entries_for

    return entries_for(species, palette) if palette else []


def planned_fields(row: dict) -> dict:
    """The twig set, twig count and leaf area a plan row predicts for its tree."""
    return {
        "twig_set": row.get("palette"),
        "twig_entries": twig_entries_for(row["species"], row.get("palette")) or None,
        "twigs": row.get("predicted_instances"),
        "leaf_area_m2": round(float(row.get("predicted_m2", 0.0)), 1),
        "leaf_area_target_m2": round(float(row.get("target_m2", 0.0)), 1),
    }


def entry(
    row: dict,
    materials: dict[str, str],
    bones: dict,
    scores: dict,
    settings: dict | None = None,
    barks: dict | None = None,
) -> dict:
    """One manifest entry from a plan row."""
    growth = Path(row["growth_json"])
    bark = row.get("bark_material")
    patch, since = (settings or {}).get(row["species"], (None, None))
    trunk, branch, cal = (barks or {}).get(row["species"]) or (None, None, None)
    if cal is not None and young_bark(cal, float(row["dbh_cm"]), intake_dbh()):
        trunk = cal.bark_young_source
    out = {
        "species": row["species"],
        "tree_id": row["tree_id"],
        "radius": int(row["tree_id"][1:3]),
        "height_m": round(float(row["height_m"]), 2),
        "dbh_cm": round(float(row["dbh_cm"]), 1),
        "generator": "grove",
        "growth_json": growth.as_posix(),
        "twig_set": None,  # placeholders keep the key order; planned_fields fills them
        "twig_entries": None,
        "material": materials.get(bark, bark),
        "bark_trunk": trunk,
        "bark_branch": branch,
        "structure_settings": patch,
        "settings_since": since,
        "grown": grown_at(growth),
        "variant": "summer",
        "mesh": row.get("asset"),
        "static_mesh": row.get("static_asset"),
        **planned_fields(row),
        "plan": row["plan"],
    }
    name = row.get("mesh_name") or Path(row.get("asset", "")).name
    if name in bones:
        out["bones"] = int(bones[name])
    if growth.name in scores:
        out["target"] = scores[growth.name]
    return {k: v for k, v in out.items() if v is not None}


def read_status(path: Path) -> dict[str, dict]:
    """The status file; refuses an unknown status value."""
    table = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    for key, value in table.items():
        if value.get("status", "candidate") not in STATUSES:
            raise ValueError(f"{path}: {key}: status must be one of {STATUSES}")
    return table


def add_winter(trees: dict[str, dict], path: Path = LEAFOFF_VARIANTS) -> None:
    """Rebuild the ``variant = "winter"`` entries: one per summer tree in ``path``.

    A winter entry copies its summer entry (same structure, skeleton and gate result)
    with the leaf-off meshes and no leaf area; its key is ``<tree_id>_leafoff``.
    """
    for key in [k for k, t in trees.items() if t.get("variant", "summer") != "summer"]:
        del trees[key]
    table = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    for species, rows in table.items():
        for tid, row in rows.items():
            summer = trees.get(f"{species}.{tid}")
            if summer is None:
                continue
            drop = ("static_mesh", "status", "origin")
            winter = {k: v for k, v in summer.items() if k not in drop}
            winter.update(
                variant="winter",
                tree_id=f"{tid}_leafoff",
                summer=summer.get("mesh"),
                mesh=row["mesh"],
                leaf_area_m2=0.0,
            )
            winter.pop("leaf_area_target_m2", None)
            if row.get("static_mesh"):
                winter["static_mesh"] = row["static_mesh"]
            if row.get("bones") is not None:
                winter["bones"] = int(row["bones"])
            trees[f"{species}.{tid}_leafoff"] = winter


def apply_status(trees: dict[str, dict], table: dict[str, dict]) -> None:
    """Stamp status and origin on ``{"species.tree_id": entry}`` in place.

    A tree key wins over its species key; a variant entry (``winter``) takes the
    ``<species>.<variant>`` key before the species key; a held tree is a candidate.
    """
    for key, tree in trees.items():
        variant = tree.get("variant", "summer")
        st = table.get(key) or (
            table.get(f"{tree['species']}.{variant}") if variant != "summer" else None
        )
        st = st or table.get(tree["species"], {})
        tree["status"] = st.get("status", "candidate")
        if tree.get("release_hold") and tree["status"] == "accepted":
            tree["status"] = "candidate"
        tree.pop("origin", None)
        if st.get("origin"):
            tree["origin"] = st["origin"]


def accepted_meshes(manifest: Path = MANIFEST) -> list[str]:
    """Port filter: the meshes (skeletal and static) of the accepted trees."""
    with manifest.open("rb") as fh:
        species = tomllib.load(fh).get("trees", {})
    return sorted(
        mesh
        for trees in species.values()
        for t in trees.values()
        if t.get("status") == "accepted"
        for mesh in (t.get("mesh"), t.get("static_mesh"))
        if mesh
    )


def build(
    plans,
    bones_path=None,
    score_paths=(),
    out: Path = MANIFEST,
    patches: Path = PRESET_PATCHES,
    holds: Path = HOLDS,
    twigs: Path = TWIG_ROOT,
    forest: Path = FOREST,
    status: Path = STATUS,
) -> dict:
    """Write the manifest; a later plan of the same tree replaces an earlier one.

    Also writes ``catalog_index.toml`` beside ``out`` (see :func:`index_rows`).
    """
    materials = material_ids()
    bones = (
        json.loads(Path(bones_path).read_text(encoding="utf-8")) if bones_path else {}
    )
    scores = read_scores(score_paths)
    settings = structure_settings(patches) if patches.is_file() else {}
    held = tomllib.loads(holds.read_text(encoding="utf-8")) if holds.is_file() else {}
    barks: dict[str, tuple | None] = {}
    trees: dict[str, dict] = {}
    for plan in plans:
        for row in plan_rows(Path(plan)):
            if row["species"] not in barks:
                barks[row["species"]] = bark_sources(row["species"], materials)
            trees[f"{row['species']}.{row['tree_id']}"] = entry(
                row, materials, bones, scores, settings, barks
            )
            # a "<species>.<tree_id>" key holds one tree, a species key all of them
            key = f"{row['species']}.{row['tree_id']}"
            hold = held.get(key, held.get(row["species"]))
            if hold:
                trees[key]["release_hold"] = hold
    if bones:
        # the bones dump lists every mesh the UE catalog holds: a planned tree
        # without one was never exported or was dropped (e.g. r00), so it is
        # not a catalog asset
        dropped = sorted(k for k, t in trees.items() if "bones" not in t)
        for key in dropped:
            del trees[key]
        if dropped:
            print(f"{len(dropped)} planned trees not in the UE catalog: {dropped}")
    add_winter(trees)
    apply_status(trees, read_status(status))
    write_manifest(trees, out, twigs, forest)
    return trees


def restamp(
    out: Path = MANIFEST,
    status: Path = STATUS,
    twigs: Path = TWIG_ROOT,
    forest: Path = FOREST,
) -> dict:
    """Re-apply the status file to an existing manifest (an owner acceptance needs
    no re-plan); rewrites the manifest and the index."""
    with out.open("rb") as fh:
        species = tomllib.load(fh).get("trees", {})
    trees = {f"{sp}.{tid}": t for sp, ts in species.items() for tid, t in ts.items()}
    add_winter(trees)
    apply_status(trees, read_status(status))
    write_manifest(trees, out, twigs, forest)
    return trees


def from_plan(
    plan: Path,
    keys: list[str],
    out: Path = MANIFEST,
    status: Path = STATUS,
    twigs: Path = TWIG_ROOT,
    forest: Path = FOREST,
) -> dict:
    """Rewrite the planned fields of the named trees (``<species>.<tree_id>``) from one plan.

    For a re-export of library trees with a new twig recipe (E279, 2026-12-19): the
    structure, graph, meshes and bones stay; twig count and leaf area follow the plan.
    Refuses a key the plan or the manifest lacks, and a tree the plan grew from another
    growth file (that is a new tree: ``build`` or ``graphs``).
    """
    rows = {f"{r['species']}.{r['tree_id']}": r for r in plan_rows(Path(plan))}
    with out.open("rb") as fh:
        species = tomllib.load(fh).get("trees", {})
    trees = {f"{sp}.{tid}": t for sp, ts in species.items() for tid, t in ts.items()}
    errors = [f"{k}: not in the plan" for k in keys if k not in rows]
    errors += [f"{k}: not in the manifest" for k in keys if k not in trees]
    errors += [
        f"{k}: plan grows {Path(rows[k]['growth_json']).name}, "
        f"manifest {Path(trees[k].get('growth_json', '')).name}"
        for k in keys
        if k in rows and k in trees
        and Path(rows[k]["growth_json"]).name != Path(trees[k].get("growth_json", "")).name
    ]
    if errors:
        raise ValueError("; ".join(errors))
    for k in keys:
        merged = {**trees[k], **planned_fields(rows[k])}
        trees[k] = {f: v for f, v in merged.items() if v is not None}
    add_winter(trees)
    apply_status(trees, read_status(status))
    write_manifest(trees, out, twigs, forest)
    return trees


def write_manifest(trees: dict[str, dict], out: Path, twigs: Path, forest: Path):
    lines = [
        "# GENERATED by growpy-tree-catalog build -- do not edit; re-plan, export,",
        "# then rebuild. Library manifest, one entry per tree asset (XRFF-678):",
        "# structure, twig set, bark material, variant, exported meshes, twigs,",
        "# bones and the target-sheet result. bark_trunk/bark_branch: material",
        "# catalog ids (or grove) from pve_calibration.toml at build time -- a",
        "# species exported before its bark source changed shows the new source",
        "# until re-export.",
        "# structure_settings: the species' preset_patches.json entry; check flags",
        "# a tree grown before that entry last changed (STALE).",
        "# release_hold: the species is held out of that release",
        "# (data/input/release_holds.toml); the asset is not shipped from it.",
        "# status/origin: data/input/tree_status.toml (XRFF-704); the port takes",
        "# accepted trees only. growpy-tree-catalog status re-applies that file.",
        "",
    ]
    for key in sorted(trees):
        tree = dict(trees[key])
        target = tree.pop("target", None)
        lines.append(f"[trees.{key}]")
        lines += [f"{k} = {_toml_value(v)}" for k, v in tree.items()]
        for trait, result in (target or {}).items():
            lines.append(f"target.{trait} = {_toml_value(result)}")
        lines.append("")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    rows = index_rows(trees, twigs, MATERIAL_CATALOG, forest)
    write_index(rows, out.with_name("catalog_index.toml"))


UNREAL_TOML = Path("config/unreal.toml")
# fields a plan wrote about the tree it planned; wrong once the graph holds another tree
PLANNED = (
    "twigs", "leaf_area_m2", "leaf_area_target_m2", "target", "twig_set", "twig_entries"
)  # fmt: skip
# fields only a Grove plan writes (bark ids come from its pve_calibration species)
GROVE_ONLY = ("growth_json", "grown", "dbh_cm", "structure_settings", "settings_since",
              "bark_trunk", "bark_branch")  # fmt: skip


def _mesh(export: dict) -> str | None:
    """``folder/MeshName`` of one dumped export node."""
    name = re.search(r'MeshName="([^"]+)"', export.get("settings", ""))
    return f"{export['folder']}/{name.group(1)}" if name else None


def from_graphs(
    dump: Path,
    out: Path = MANIFEST,
    status: Path = STATUS,
    twigs: Path = TWIG_ROOT,
    forest: Path = FOREST,
    unreal_toml: Path = UNREAL_TOML,
) -> tuple[dict, list[str]]:
    """Rewrite the graph-derived fields of every tree a library graph exports.

    ``dump`` is ``ue_scripts/dump_library_graphs.py``'s JSON. Since XRFF-707 the
    library trees come from their source graphs, not from plans, so per tree the graph
    says what it is: ``generator`` grove (the growth JSON its importer reads; height and
    DBH from that skeleton) or pve (PVE's own grower: ``grower`` seed and cycles, height
    from the static twin's bounds, no DBH), ``twig_parts`` (the part meshes it depends
    on), ``materials`` (the mesh's saved slot materials; ``material`` = the bark among
    them), ``bones`` and ``triangles`` (both tell an export from the one before it). When the structure differs from the entry's, the planned fields
    (twig count, leaf area, target result, twig set) belonged to the replaced tree and
    are dropped. A graph that exports several trees (a plan graph: one importer chain
    per tree, the dump keeps one file) keeps the plan's structure fields. Trees no graph
    exports keep their entry. Returns (trees, changed keys).
    """
    data = json.loads(Path(dump).read_text(encoding="utf-8"))
    meshes = data.get("meshes", {})
    profile_mean = None
    if unreal_toml.is_file():
        u = tomllib.loads(unreal_toml.read_text(encoding="utf-8"))
        gdj = u.get("unreal", {}).get("growth_data_json", {})
        profile_mean = gdj.get("profile_mean")
    by_mesh = {}
    for gp, g in data["graphs"].items():
        paths = [_mesh(e) for e in g["exports"]]
        statics = {p.rsplit("/", 1)[1]: p for p in paths if p and "/SM_" in p}
        sks = [p for p in paths if p and "/SK_" in p]
        if len(sks) > 1:
            # a plan graph of several trees has one importer chain per tree, and the
            # dump keeps one importer file per graph; the plan's fields stand
            g = {**g, "growth_json": False}
        for p in sks:
            by_mesh[p] = (gp, g, statics.get(static_twin_name(p.rsplit("/", 1)[1])))
    with out.open("rb") as fh:
        species = tomllib.load(fh).get("trees", {})
    trees = {f"{sp}.{tid}": t for sp, ts in species.items() for tid, t in ts.items()}
    materials = material_ids()
    changed = []
    for key, t in trees.items():
        hit = by_mesh.get(t.get("mesh"))
        if hit is None:
            continue
        gp, g, static = hit
        growth = g.get("growth_json")
        if growth is False:  # several trees per graph: keep the plan's structure
            growth = t.get("growth_json")
        old = t.get("growth_json")
        # a flared or moved copy keeps its file name: same tree, plan fields stand
        same_file = bool(growth and old) and Path(growth).name == Path(old).name
        replaced = growth != old and not same_file
        new = dict(t)
        new.pop("plan", None)
        new["graph"] = gp
        if static:  # the static twin the same graph exports
            new["static_mesh"] = static
        if replaced:
            for k in PLANNED:
                new.pop(k, None)
        if growth:
            new["generator"] = "grove"
            new["growth_json"] = growth
            new.pop("grower", None)
            if Path(growth).is_file() and (replaced or "grown" not in new):
                new["grown"] = grown_at(Path(growth))
                if profile_mean and replaced:
                    from growpy.io.unreal.pve_offline_solve import tree_stats

                    stats = tree_stats(growth, float(profile_mean))
                    new["height_m"] = round(stats.height_m, 2)
                    new["dbh_cm"] = round(stats.dbh_cm, 1)
        else:
            new["generator"] = "pve"
            new["grower"] = g.get("grower")
            for k in GROVE_ONLY:
                new.pop(k, None)
            size = meshes.get(static or "", {}).get("ApproxSize")
            if size:
                new["height_m"] = round(float(size.split("x")[2]) / 100.0, 2)
            else:
                new.pop("height_m", None)
        new["twig_parts"] = sorted(
            d.rsplit("/", 1)[1] for d in g.get("deps", []) if "/Twigs/" in d
        )
        mesh = meshes.get(t["mesh"], {})
        slots = mesh.get("materials") or []
        if slots:
            new["materials"] = slots
            barks = [m for m in slots if "bark" in m.rsplit("/", 1)[1].lower()]
            bark = barks[0] if barks else None
            if bark:
                new["material"] = materials.get(bark, bark)
        for tag in ("Bones", "Triangles"):
            if mesh.get(tag):
                new[tag.lower()] = int(mesh[tag])
        new = {k: v for k, v in new.items() if v is not None}
        if new != t:
            trees[key] = new
            changed.append(key)
    add_winter(trees)
    apply_status(trees, read_status(status))
    write_manifest(trees, out, twigs, forest)
    return trees, changed


def _disk_mb(path: Path) -> float | None:
    return round(path.stat().st_size / 1e6, 3) if path.is_file() else None


def index_rows(
    trees: dict[str, dict],
    twigs: Path = TWIG_ROOT,
    materials_catalog: Path = MATERIAL_CATALOG,
    forest: Path = FOREST,
    assets: Path = TWIG_ASSETS,
) -> list[dict]:
    """One row per catalog component: structures, twig parts, materials, trees."""
    used = set()  # ids of the parts accepted trees use (structure, twig, bark)
    for t in trees.values():
        if t.get("status") == "accepted":
            used.add(Path(t.get("growth_json", "")).name)
            used.update(t.get("twig_entries", []))
            used.update(filter(None, (t.get("bark_trunk"), t.get("bark_branch"))))

    def status(part_id, own=None):
        if str(own or "").startswith("retired"):
            return "retired"
        return "accepted" if part_id in used else "candidate"

    rows = []
    for growth in sorted(forest.glob("*/r??/*_full_growth_data.json")):
        rows.append({
            "kind": "structure",
            "id": growth.name.removesuffix("_full_growth_data.json"),
            "species": growth.parent.parent.name, "source": "grove",
            "licence": "own (Grove growth)", "path": growth.as_posix(),
            "disk_mb": _disk_mb(growth),
            "status": status(growth.name), "origin": LEGACY_ORIGIN,
        })  # fmt: skip
    for entry_toml in sorted(twigs.glob("*/twig.toml")):
        e = tomllib.loads(entry_toml.read_text(encoding="utf-8"))
        kind = e.get("part_kind")
        tid = e.get("id", entry_toml.parent.name)
        ref = str(e.get("source_ref", ""))
        on_disk = not ref.startswith(("/Game/", "pack:"))
        rows.append({
            "kind": kind if kind in ("spray", "compound") else "twig",
            "id": tid, "species": e.get("species"),
            "source": e.get("source"), "licence": e.get("licence"), "path": ref,
            "source_faces": e.get("faces"),
            "nanite_triangles": e.get("nanite_triangles"),
            "textures": e.get("textures"),
            "disk_mb": _disk_mb(assets / ref) if on_disk and ref else None,
            "status": status(tid, e.get("status")),
            # an intake copy (XRFF-705) keeps its pack path in vendor_source
            "origin": e.get("vendor_source")
            or (ref if ref.startswith("pack:") else LEGACY_ORIGIN),
        })  # fmt: skip
    if materials_catalog.is_file():
        materials = tomllib.loads(materials_catalog.read_text(encoding="utf-8"))
        for mid, m in sorted(materials.get("materials", {}).items()):
            rows.append({
                "kind": "material", "id": mid, "species": m.get("species"),
                "source": m.get("source"), "licence": m.get("licence"),
                "path": m.get("instance"),
                "status": status(mid), "origin": LEGACY_ORIGIN,
            })  # fmt: skip
    for key, t in sorted(trees.items()):
        rows.append({
            "kind": "tree", "id": key, "species": t.get("species"), "source": "own",
            "licence": "own (parts and bark: see their rows)", "path": t.get("mesh"),
            "bones": t.get("bones"),
            "status": t.get("status"), "origin": t.get("origin"),
        })  # fmt: skip
    return [{k: v for k, v in r.items() if v is not None} for r in rows]


def write_index(rows: list[dict], out: Path) -> Path:
    lines = [
        "# GENERATED by growpy-tree-catalog build -- never edit. One row per catalog",
        "# component (kind: structure | twig | spray | compound | material | tree)",
        "# from the twig entries, the material intake catalog, the tree manifest and",
        "# a scan of data/output/forest/<species>/r??/ (owner 2026-11-18).",
        "",
    ]
    for row in rows:
        lines.append("[[components]]")
        lines += [f"{k} = {_toml_value(v)}" for k, v in row.items()]
        lines.append("")
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def grown_at(growth: Path) -> str | None:
    """When the tree was grown: the ``.tamf.json`` Grove writes beside the growth JSON at growth time. Post-passes
    (DBH rescale, re-cuts) rewrite the growth JSON itself, so its own time says nothing about the growth: on
    2026-11-17 it hid that the whole spruce and Douglas ladders predate their preset tunes."""
    tamf = growth.with_name(growth.name.replace("_growth_data.json", ".tamf.json"))
    for f in (tamf, growth):
        if f.is_file():
            return _iso(f.stat().st_mtime)
    return None


def grown_before(grown: str, since: str) -> bool:
    return datetime.fromisoformat(grown) < datetime.fromisoformat(since)


def stale_stems(
    manifest: Path = MANIFEST, stem_widths: Path = STEM_WIDTHS
) -> list[str]:
    """Accepted summer trees whose stem was not measured since their last export.

    Their ``DT_TreeLibrary`` DBH, and so the stem the plot shows, is the old mesh's
    (24 rows went stale this way between 2026-12-15 and 2026-12-22).
    """
    widths = StemWidths.load(stem_widths)
    with manifest.open("rb") as fh:
        species = tomllib.load(fh).get("trees", {})
    stale = []
    for sp, trees in sorted(species.items()):
        for tree_id, tree in sorted(trees.items()):
            if tree["status"] != "accepted" or tree.get("variant", "summer") != "summer":
                continue
            try:
                widths.row(
                    tree["mesh"].rsplit("/", 1)[1], (tree.get("triangles"), tree.get("bones"))
                )
            except MissingStemWidth as exc:
                stale.append(f"{sp}.{tree_id}: {exc.args[0]}")
    return stale


def check(manifest: Path = MANIFEST) -> tuple[list[str], list[str]]:
    """(missing entries, out-of-target traits), one line each."""
    with manifest.open("rb") as fh:
        species = tomllib.load(fh).get("trees", {})
    missing, out_of_target = [], []
    for sp, trees in sorted(species.items()):
        for tree_id, tree in sorted(trees.items()):
            key = f"{sp}.{tree_id}"
            # a graph-built entry (``graphs``): a PVE-grown tree has no growth JSON,
            # and its parts are the graph's twig_parts, not a plan's twig set
            required = [
                k
                for k in REQUIRED
                if not (k == "growth_json" and tree.get("generator") == "pve")
                and not (k == "twig_set" and tree.get("twig_parts"))
            ]
            gaps = [k for k in required if not tree.get(k)]
            if tree.get("growth_json") and not Path(tree["growth_json"]).is_file():
                gaps.append("growth_json file")
            if "bones" not in tree:
                gaps.append("bones")
            if gaps:
                missing.append(f"{key}: no {', '.join(gaps)}")
            grown, since = tree.get("grown"), tree.get("settings_since")
            if grown and since and grown_before(grown, since):
                out_of_target.append(
                    f"{key}: STALE, grown {grown[:10]} before its structure "
                    f"settings changed {since[:10]}"
                )
            target = tree.get("target")
            if not target:
                out_of_target.append(f"{key}: no target-sheet result")
                continue
            for trait in PASS_FAIL:
                r = target.get(trait)
                if r and not r["inside"]:
                    out_of_target.append(
                        f"{key}: {trait} {r['value']} outside [{r['p25']}, {r['p75']}]"
                    )
    return missing, out_of_target


def update_widths(dump: Path, source: str, out: Path = STEM_WIDTHS) -> None:
    """Rows of ``out`` for every tree mesh in a ``measure_stem_sections.py`` dump."""
    today = datetime.now().date().isoformat()
    widths = StemWidths.load(out).updated(dump, today, source)
    widths.save(out)
    logger.info("%d stem widths -> %s", len(widths.rows), out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="write the manifest from plan folders")
    b.add_argument(
        "--plan",
        action="append",
        required=True,
        type=Path,
        help="a plan folder; oldest first",
    )
    b.add_argument("--bones", type=Path, help="editor dump {mesh name: bones}")
    b.add_argument(
        "--scores",
        action="append",
        default=[],
        type=Path,
        help="target-sheet score CSV",
    )
    b.add_argument("--out", type=Path, default=MANIFEST)
    s = sub.add_parser("status", help=f"re-apply {STATUS} to the manifest")
    s.add_argument("--manifest", type=Path, default=MANIFEST)
    c = sub.add_parser("check", help="list missing entries and out-of-target traits")
    c.add_argument("--manifest", type=Path, default=MANIFEST)
    c.add_argument("--stem-widths", type=Path, default=STEM_WIDTHS)
    gr = sub.add_parser("graphs", help="rewrite each tree from the graph exporting it")
    gr.add_argument("dump", type=Path, help="ue_scripts/dump_library_graphs.py JSON")
    gr.add_argument("--manifest", type=Path, default=MANIFEST)
    wi = sub.add_parser("widths", help="stem widths from measured stem sections")
    wi.add_argument("dump", type=Path, help="ue_scripts/measure_stem_sections.py JSON")
    wi.add_argument("--source", required=True, help="what measured it, for the rows")
    wi.add_argument("--out", type=Path, default=STEM_WIDTHS)
    pl = sub.add_parser("plan", help="rewrite twig count and leaf area of named trees")
    pl.add_argument("plan", type=Path, help="the plan folder of a re-export")
    pl.add_argument("keys", nargs="+", help="<species>.<tree_id> of each re-exported tree")
    pl.add_argument("--manifest", type=Path, default=MANIFEST)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.command == "plan":
        from_plan(args.plan, args.keys, args.manifest)
        logger.info("%d trees take twig count and leaf area from %s", len(args.keys), args.plan)
        return 0
    if args.command == "widths":
        update_widths(args.dump, args.source, args.out)
        return 0
    if args.command == "graphs":
        trees, changed = from_graphs(args.dump, args.manifest)
        gens = [t.get("generator") for t in trees.values()]
        kinds = {g: gens.count(g) for g in ("grove", "pve")}
        logger.info("%d of %d trees rewritten from their graphs %s -> %s",
                    len(changed), len(trees), kinds, args.manifest)  # fmt: skip
        stale = stale_stems(args.manifest)
        for line in stale:
            logger.error("STEM %s", line)
        return 1 if stale else 0
    if args.command in ("build", "status"):
        if args.command == "build":
            out, trees = args.out, build(args.plan, args.bones, args.scores, args.out)
        else:
            out, trees = args.manifest, restamp(args.manifest)
        counts = {s: sum(t["status"] == s for t in trees.values()) for s in STATUSES}
        logger.info("%d tree assets %s -> %s", len(trees), counts, out)
        return 0
    missing, out_of_target = check(args.manifest)
    missing += stale_stems(args.manifest, args.stem_widths)
    for line in missing:
        logger.info("MISSING %s", line)
    for line in out_of_target:
        logger.info("TARGET  %s", line)
    logger.info(
        "%d with missing entries, %d out-of-target findings",
        len(missing),
        len(out_of_target),
    )
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
