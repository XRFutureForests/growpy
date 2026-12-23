# ruff: noqa: E501
"""Foot re-export of Grove library trees with a per-tree bark material (E213, XRFF-744).

``growpy-ue-session`` cannot be told to flare, and the library bark materials are shared per
species, so a foot needs three things this module plans and drives:

1. foot copies of the unflared growth JSONs (``base_flare_profile = "foot"`` rows, the same
   ``_apply_base_flare`` the export runs), written under ``--out/output/forest``;
2. per graph chunk: repoint every growth-data importer at its foot copy (by file name, so a graph
   built on another host repoints too), export the graph, save the job's own packages (stops when any other is dirty);
3. per tree a bark material copy ``<bark MI>_f_<tree id>`` on the SK and SM slots that run on the
   TrunkDBH master, carrying ``TrunkFootR`` = trunk base radius / (A / 2) (A = the
   ``DT_TreeLibrary`` DBH column, the shader's A) and ``TrunkNormalOffset`` 0 or 1.

Run: ``python -m growpy.tools.foot_library <species...> --out DIR [--import-dir DIR_AS_THE_EDITOR_SEES_IT]
[--mode 0|1] [--dry-run] [--only N|mi]``. Chunks already marked ``chunk_<i>.done`` are skipped (resume).
Leaf-off twins are not touched: rebuild them with ``growpy-leafoff`` afterwards.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import time
from pathlib import Path

from growpy.config.ue_layout import TREES_ROOT
from growpy.tools.tree_catalog import MANIFEST
from growpy.tools.ue_compare import write_stub

CHUNK_NODES = 12  # export nodes (SK + SM per tree) per editor slot: beech took about 1 min per node, a slot is 30 min
CHUNK_TIMEOUT = 1800
FLARE_DIR = "library_flare"  # E147 copies: map back to the unflared original


def original_of(path: str) -> Path:
    """The unflared growth JSON behind a catalog path (a ``library_flare`` copy maps back)."""
    p = path.replace("\\", "/")
    return (
        Path(p.replace(f"/{FLARE_DIR}/output/", "/"))
        if f"/{FLARE_DIR}/" in p
        else Path(p)
    )


def base_radius_cm(data: dict, profile_mean: float) -> float:
    """Mesh radius at the trunk base: skeleton radius x profile_mean (PVE meshes one radius per point)."""
    pos = data["points"]["positions"]
    trunk = data["primitives"]["points"][0]
    base = min(trunk, key=lambda i: pos[i][1])
    return (
        float(data["points"]["attributes"]["budLateralMeristem"]["values"][base][0])
        * profile_mean
        * 100.0
    )


def foot_data(data: dict, species: str, settings: dict) -> dict:
    """A foot copy of an unflared growth JSON."""
    from growpy.io.unreal.pve_growth_data_exporter import _apply_base_flare
    from growpy.pipelines.forest_stages import _base_flare_for

    rows = _base_flare_for(
        {**settings, "base_flare_species": [species], "base_flare_profile": "foot"},
        species,
    )
    return _apply_base_flare(copy.deepcopy(data), rows, float(settings["profile_mean"]))


def library_trees(species: str, manifest: Path = MANIFEST) -> list[dict]:
    """Summer Grove trees of the species that sit in the library, with their graph."""
    import tomllib

    with manifest.open("rb") as fh:
        trees = tomllib.load(fh).get("trees", {}).get(species, {})
    return [
        {
            "tree_id": tid,
            "graph": t["graph"],
            "sk": t["mesh"],
            "sm": t.get("static_mesh"),
            "src": t["growth_json"],
        }
        for tid, t in sorted(trees.items())
        if t.get("generator") == "grove"
        and t.get("variant", "summer") == "summer"
        and t.get("mesh", "").startswith(TREES_ROOT + "/")
    ]


def write_foot_copies(
    species: str,
    out: Path,
    import_dir: str | None,
    settings: dict,
    manifest: Path = MANIFEST,
) -> list[dict]:
    """Write the foot JSONs of one species; return its job rows (``import_path`` = where the editor reads it)."""
    rows = []
    for t in library_trees(species, manifest):
        src = original_of(t["src"])
        rel = Path(species) / src.parent.name / src.name
        dst = out / "output" / "forest" / rel
        data = json.loads(src.read_text(encoding="utf-8"))
        dst.parent.mkdir(parents=True, exist_ok=True)
        flared = foot_data(data, species, settings)
        dst.write_text(json.dumps(flared), encoding="utf-8")
        shown = Path(import_dir) / "output" / "forest" / rel if import_dir else dst
        rows.append(
            {
                **t,
                "species": species,
                "file": src.name,
                "import_path": str(shown).replace("\\", "/"),
                "rho0_cm": round(
                    base_radius_cm(flared, float(settings["profile_mean"])), 3
                ),
            }
        )
    return rows


def chunks(weights: dict[str, int], cap: int = CHUNK_NODES) -> list[list[str]]:
    """Graphs (sorted) packed into slots of at most ``cap`` export nodes (one graph may exceed it)."""
    out: list[list[str]] = []
    used = cap
    for graph, n in sorted(weights.items()):
        if out and used + n <= cap:
            out[-1].append(graph)
            used += n
        else:
            out.append([graph])
            used = n
    return out


def session_steps(job_path: Path, job: dict, i: int | None, mi: bool) -> list[str]:
    """Chunk ``i``: repoint, export each graph, save; or (``mi``) the bark material step and a save."""
    stubs = job_path.parent / "steps"
    argv: list[str] = []
    if i is not None:
        stub = write_stub(
            stubs / f"repoint_{i}.py", "foot_library.py", job_path, f"repoint:{i}"
        )
        argv += ["--run", str(stub), str(CHUNK_TIMEOUT)]
        for graph in job["chunks"][i]:
            argv += ["--export", graph]
    if mi:
        stub = write_stub(stubs / "mi.py", "foot_library.py", job_path, "mi")
        argv += ["--run", str(stub), str(CHUNK_TIMEOUT)]
    save = write_stub(stubs / "save.py", "foot_library.py", job_path, "save")
    return argv + ["--run", str(save), str(CHUNK_TIMEOUT)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="foot_library", description=__doc__.split("\n\n")[0]
    )
    parser.add_argument("species", nargs="*")
    parser.add_argument(
        "--use-job",
        action="store_true",
        help="run the existing OUT/job.json, plan nothing",
    )
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--import-dir", help="the same folder as the editor host sees it"
    )
    parser.add_argument(
        "--mode",
        type=int,
        choices=(0, 1),
        default=0,
        help="TrunkNormalOffset on the tree MIs",
    )
    parser.add_argument(
        "--mode-species",
        help="comma list: only these species get --mode, the others stay at 0",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="write copies, job and steps; start no editor",
    )
    parser.add_argument(
        "--only", help="run only this step: a chunk index or 'mi' (one editor slot)"
    )
    for opt in (
        "--project",
        "--engine",
        "--lock-dir",
        "--lock",
        "--purpose",
        "--map",
        "--commit-limit",
    ):
        parser.add_argument(opt, help="passed to growpy-ue-session")
    args = parser.parse_args(argv)
    from growpy.pipelines.forest_stages import _growth_data_json_settings
    from growpy.tools import ue_session

    job_path = args.out / "job.json"
    if (
        args.use_job
    ):  # the job and foot copies were planned on another host and copied here
        job = json.loads(job_path.read_text(encoding="utf-8"))
        trees, graphs = job["trees"], sorted({g for c in job["chunks"] for g in c})
    else:
        settings = _growth_data_json_settings()
        args.out.mkdir(parents=True, exist_ok=True)
        trees = [
            r
            for sp in args.species
            for r in write_foot_copies(
                sp, args.out, args.import_dir, settings, args.manifest
            )
        ]
        if not trees:
            print("no library trees for", args.species, file=sys.stderr)
            return 1
        graphs = sorted({t["graph"] for t in trees})
        weights = {g: 2 * sum(t["graph"] == g for t in trees) for g in graphs}
        job = {"trees": trees, "chunks": chunks(weights)}
    stamp = (
        args.out / "started.txt"
    )  # first run on this host: every exported mesh must be newer
    if not stamp.exists():
        stamp.write_text(str(time.time()), encoding="utf-8")
    job["mode_species"] = args.mode_species.split(",") if args.mode_species else None
    job.update(
        mode=args.mode,
        out=str(args.out),
        started=float(stamp.read_text(encoding="utf-8")),
    )
    job_path.write_text(json.dumps(job, indent=1), encoding="utf-8")
    print(
        f"{len(trees)} trees, {len(graphs)} graphs in {len(job['chunks'])} sessions, job {job_path}"
    )
    session = [
        a
        for opt in (
            "project",
            "engine",
            "lock_dir",
            "lock",
            "purpose",
            "map",
            "commit_limit",
        )
        if getattr(args, opt)
        for a in ("--" + opt.replace("_", "-"), getattr(args, opt))
    ]
    plan = [(i, False) for i in range(len(job["chunks"]))] + [(None, True)]
    if args.only:
        plan = [p for p in plan if ("mi" if p[1] else str(p[0])) == args.only]
    rc = 0
    for i, mi in plan:
        marker = args.out / f"chunk_{f'mi{args.mode}' if mi else i}.done"
        steps = session_steps(job_path, job, i, mi)
        if args.dry_run:
            print("growpy-ue-session " + " ".join(steps))
            continue
        if marker.exists():
            continue
        code = ue_session.main(session + steps)
        if code:
            print(f"session {'mi' if mi else i} exited {code}", file=sys.stderr)
            return code
        marker.write_text("done", encoding="utf-8")
    return rc


if __name__ == "__main__":
    sys.exit(main())
