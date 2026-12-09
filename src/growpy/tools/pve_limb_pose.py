# ruff: noqa: E501
"""Library limb pose of PVE-grown library trees (E237; owner 2026-12-09, E236 verdict: Norway spruce).

A PVE-grown library tree has no growth JSON: its graph grows the skeleton (Grower -> ... -> Gravity), so the pose
cannot run on a file before the graph imports one. Instead each graph gets one Manual Edit node titled ``LimbPose``
right after the anchor node (the skeleton the mesher and the foliage read; ``ProceduralVegetationGravity_0`` in the
shipped spruce graphs, E208/E211/E236 dumps), and PVE's own Manual Edit moves every point by an offset per bud number
(``RelativeOffsets``; UE 5.8 PVManualEditSettings.cpp: position += offset[budNumber], a branch's attachment vertex
excepted). The tree keeps its grower, attributes, foliage chain and export nodes; only the limbs turn.

Steps, one job folder ``--out`` (markers ``<step>.ok`` make ``run`` resumable):

1. ``plan <species>``: the species' PVE trees in the library manifest -> ``job.json``; a species without a library
   pose in ``config/limb_rules.toml`` is refused.
2. editor ``prepare`` (``ue_scripts/pve_limb_pose.py``): insert the LimbPose node once, save the graph, run it and
   dump the anchor's skeleton with bud numbers -> ``dump/<tree>.json``.
3. ``pose``: ``limb_pose.library_pose`` on each dump -> ``posed/<tree>.json``, ``offsets/<tree>.json`` (per bud, PVE cm Z-up).
4. editor ``apply``: offsets into each LimbPose node, save, run, dump the LimbPose output (``check/``) and the skeleton the
   first mesh builder reads (``mesher/``).
5. ``verify``: both dumps equal the posed file within 1 mm, else nothing is exported.
6. editor ``export``: the graphs in chunks of at most 12 export nodes, then save dirty packages.

The offsets belong to one grown skeleton: a change to the grower (cycles, seed, settings) or to a node above the anchor
needs prepare + pose + apply again; ``verify`` catches a stale table.

    python -m growpy.tools.pve_limb_pose plan norway_spruce --out DIR
    python -m growpy.tools.pve_limb_pose run --out DIR [--only prepare|pose|apply|verify|export] [growpy-ue-session options]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from growpy.config.ue_layout import TREES_ROOT
from growpy.tools.foot_library import chunks
from growpy.tools.limb_pose import library_pose
from growpy.tools.tree_catalog import MANIFEST
from growpy.tools.ue_compare import write_stub
from growpy.utils.limb_rule import load_limb_rules

NODE_TITLE = "LimbPose"
ANCHOR = "ProceduralVegetationGravity_0"
TOL_M = 0.001
STEP_TIMEOUT = 3600
STEPS = ("prepare", "pose", "apply", "verify", "export")


def library_trees(species: str, manifest: Path = MANIFEST) -> list[dict]:
    """Summer PVE-grown trees of the species that sit in the library, with their graph."""
    import tomllib

    with manifest.open("rb") as fh:
        trees = tomllib.load(fh).get("trees", {}).get(species, {})
    return [
        {
            "tree_id": tid,
            "graph": t["graph"],
            "sk": t["mesh"],
            "sm": t.get("static_mesh"),
        }
        for tid, t in sorted(trees.items())
        if t.get("generator") == "pve"
        and t.get("variant", "summer") == "summer"
        and t.get("mesh", "").startswith(TREES_ROOT + "/")
    ]


def offsets_by_bud(dump: dict, posed: dict) -> list[list[float]]:
    """Manual Edit offsets: entry b = the move of the points with bud number b, PVE units (cm, Z-up).

    ``dump`` is the anchor's skeleton with ``budNumber`` (y-up metres, PVE point order), ``posed`` the same file after
    the pose. Points that share a bud number must move alike, else raises (one offset per bud)."""
    if "budNumber" not in dump["points"]["attributes"]:
        raise ValueError(
            "dump has no budNumber attribute (XRFFEditorScripting older than E237)"
        )
    a = np.asarray(dump["points"]["positions"], dtype=float)
    b = np.asarray(posed["points"]["positions"], dtype=float)
    if a.shape != b.shape:
        raise ValueError(f"dump and posed differ in points: {a.shape} vs {b.shape}")
    bud = np.asarray(
        dump["points"]["attributes"]["budNumber"]["values"], dtype=int
    ).ravel()
    if bud.size != len(a) or bud.min() < 0:
        raise ValueError("budNumber must hold one non-negative number per point")
    move = (b - a)[
        :, [0, 2, 1]
    ] * 100.0  # y-up m -> PVE Z-up cm (the dump's swap, inverted)
    table = np.zeros((int(bud.max()) + 1, 3))
    seen = np.zeros(len(table), dtype=bool)
    for p, k in enumerate(bud):
        if seen[k] and not np.allclose(table[k], move[p], atol=1e-3):
            raise ValueError(
                f"bud {k}: points move differently ({table[k]} vs {move[p]} cm)"
            )
        table[k], seen[k] = move[p], True
    return table.tolist()


def max_deviation_m(posed: dict, check: dict) -> float:
    """Largest point distance between the posed file and a dump of the graph after the offsets (metres)."""
    a = np.asarray(posed["points"]["positions"], dtype=float)
    b = np.asarray(check["points"]["positions"], dtype=float)
    if a.shape != b.shape:
        return float("inf")
    return float(np.linalg.norm(a - b, axis=1).max())


def plan(species: str, out: Path, manifest: Path = MANIFEST) -> dict:
    """Write ``job.json`` for one species; refuses a species without a library pose or without PVE library trees."""
    rule = load_limb_rules()[species]
    if rule.library is None:
        raise ValueError(f"{species} has no library pose in config/limb_rules.toml")
    trees = library_trees(species, manifest)
    if not trees:
        raise ValueError(f"no PVE-grown library trees of {species} in {manifest}")
    weights = {t["graph"]: 2 for t in trees}  # SK + static twin per graph
    job = {
        "species": species,
        "out": str(out.resolve()),
        "node": NODE_TITLE,
        "anchor": ANCHOR,
        "trees": trees,
        "chunks": chunks(weights),
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "job.json").write_text(json.dumps(job, indent=1), encoding="utf-8")
    return job


def pose(job: dict) -> list[dict]:
    """Posed files and offset tables of every dump; one row per tree."""
    out = Path(job["out"])
    rule = load_limb_rules()[job["species"]]
    rows = []
    for t in job["trees"]:
        dump = json.loads(
            (out / "dump" / f"{t['tree_id']}.json").read_text(encoding="utf-8")
        )
        posed, limbs = library_pose(dump, rule)
        for sub, data in (("posed", posed), ("offsets", offsets_by_bud(dump, posed))):
            (out / sub).mkdir(exist_ok=True)
            (out / sub / f"{t['tree_id']}.json").write_text(
                json.dumps(data), encoding="utf-8"
            )
        turned = [r["turned_deg"] for r in limbs]
        rows.append(
            {
                "tree_id": t["tree_id"],
                "limbs": len(limbs),
                "turned_median_deg": round(float(np.median(turned)), 2)
                if turned
                else None,
            }
        )
    (out / "pose_rows.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return rows


def verify(job: dict) -> list[str]:
    """Problems (empty = every LimbPose output and mesher input equals its posed file within ``TOL_M``)."""
    out = Path(job["out"])
    problems = []
    for t in job["trees"]:
        posed = json.loads(
            (out / "posed" / f"{t['tree_id']}.json").read_text(encoding="utf-8")
        )
        for sub in ("check", "mesher"):
            path = out / sub / f"{t['tree_id']}.json"
            if not path.is_file():
                problems.append(f"{t['tree_id']}: no {sub} dump")
                continue
            dev = max_deviation_m(posed, json.loads(path.read_text(encoding="utf-8")))
            if dev > TOL_M:
                problems.append(
                    f"{t['tree_id']}: {sub} deviates {dev:.4f} m from the posed skeleton"
                )
    return problems


def session_steps(
    job_path: Path, job: dict, step: str, chunk: int | None = None
) -> list[str]:
    """growpy-ue-session arguments of one editor step: prepare, apply, or export chunk ``chunk`` + save."""
    stubs = job_path.parent / "steps"
    if step in ("prepare", "apply"):
        stub = write_stub(stubs / f"{step}.py", "pve_limb_pose.py", job_path, step)
        return [
            "--run-until-done",
            str(stub),
            str(job_path.parent / f"{step}.done"),
            str(STEP_TIMEOUT),
        ]
    argv = [a for graph in job["chunks"][chunk] for a in ("--export", graph)]
    save = write_stub(stubs / "save.py", "foot_library.py", job_path, "save")
    return argv + ["--run", str(save), str(STEP_TIMEOUT)]


def _editor_done(out: Path, step: str) -> list[str]:
    """Errors the editor script recorded for ``step`` (it writes ``<step>.done`` even when a tree failed)."""
    done = json.loads((out / f"{step}.done").read_text(encoding="utf-8"))
    return [f"{r['tree_id']}: {r['error']}" for r in done["trees"] if r.get("error")]


def run(job_path: Path, session: list[str], only: str | None) -> int:
    from growpy.tools import ue_session

    job = json.loads(job_path.read_text(encoding="utf-8"))
    out = job_path.parent
    for step in STEPS:
        if only and step != only:
            continue
        marker = out / f"{step}.ok"
        if marker.exists() and not only:
            continue
        if step in ("prepare", "apply"):
            if ue_session.main(session + session_steps(job_path, job, step)):
                print(f"{step}: editor session failed", file=sys.stderr)
                return 1
            problems = _editor_done(out, step)
        elif step == "pose":
            pose(job)
            problems = []
        elif step == "verify":
            problems = verify(job)
        else:
            problems = []
            for i in range(len(job["chunks"])):
                done = out / f"export_{i}.ok"
                if done.exists():
                    continue
                if ue_session.main(session + session_steps(job_path, job, "export", i)):
                    problems.append(f"export chunk {i}: editor session failed")
                    break
                done.write_text("ok", encoding="utf-8")
        if problems:
            print(f"{step} FAILED:\n  " + "\n  ".join(problems), file=sys.stderr)
            return 1
        marker.write_text("ok", encoding="utf-8")
        print(f"{step} ok")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="pve_limb_pose", description=__doc__.split("\n\n")[0]
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("species")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--manifest", type=Path, default=MANIFEST)
    r = sub.add_parser("run")
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--only", choices=STEPS)
    for opt in (
        "--project",
        "--engine",
        "--lock-dir",
        "--lock",
        "--purpose",
        "--map",
        "--commit-limit",
    ):
        r.add_argument(opt, help="passed to growpy-ue-session")
    args = ap.parse_args(argv)
    if args.cmd == "plan":
        job = plan(args.species, args.out, args.manifest)
        print(
            f"{len(job['trees'])} trees in {len(job['chunks'])} export sessions, job {args.out / 'job.json'}"
        )
        return 0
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
    return run(args.out / "job.json", session, args.only)


if __name__ == "__main__":
    sys.exit(main())
