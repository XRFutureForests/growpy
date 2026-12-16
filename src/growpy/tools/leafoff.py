"""Leaf-off (winter) variants of the broadleaf library trees (XRFF-682; method E201,
library step E210).

``growpy-leafoff <species>...`` builds, per summer tree in the library manifest,
``<SK>_LeafOff`` beside the summer ``SK_`` and ``<SM>_LeafOff`` beside its ``SM_``
static twin (where one exists): the same skeleton, physics, materials and Nanite
settings, with every foliage part swapped for a ``<part>_Bare`` copy whose leaf
triangles are deleted. One editor session per species (``growpy-ue-session``), one
``ue_scripts/leafoff_build.py`` call per batch, then a ``verify`` call. The verified
trees go into ``data/input/leafoff_variants.toml``, which ``growpy-tree-catalog`` turns
into ``variant = "winter"`` manifest entries (status key ``<species>.winter`` in
``tree_status.toml``).

Regenerable: a regrow that wipes ``Trees/``/``TreesStatic/`` takes the leaf-off trees
with it; run this again. The twin finds a tree's leaf-off mesh by the name rule
(:func:`leafoff_path`), as it finds the static twin."""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

from growpy.config.ue_layout import TREES_ROOT
from growpy.tools.tree_catalog import LEAFOFF_VARIANTS as VARIANTS
from growpy.tools.tree_catalog import MANIFEST
from growpy.tools.ue_compare import write_stub

SUFFIX = "_LeafOff"
BARE = "_Bare"
OUT = Path("data/output/leafoff")
# Advanced Copy staging, emptied after every batch (svn-ignored Experiments root)
STAGE_ROOT = "/Game/Experiments/leafoff_staging"
# oak builds 5-14 min per tree; 14 in one editor tick crashed the editor (E201)
BATCH = {"european_oak": 2}
DEFAULT_BATCH = 3
# Wood-slot regions that fall with the leaves, as image-space UV boxes on the part
# atlas: the ash rachis is drawn from the green strip of the Grove one_leaved_ash twig
# atlas (1088 faces per part; E210 audit). shortcut: one hand-measured box for this
# atlas; derive boxes from the atlas when another species needs one.
DROP_UV = {"common_ash": [(0.754, 0.670, 0.984, 0.696)]}
BATCH_TIMEOUT = 9000
VERIFY_TIMEOUT = 3600


def leafoff_path(mesh: str) -> str:
    """``.../SK_X`` -> ``.../SK_X_LeafOff`` (``SM_X`` likewise), same folder."""
    return mesh + SUFFIX


def library_trees(species: str, manifest: Path = MANIFEST) -> list[dict]:
    """The species' summer trees: tree id, ``SK_`` and (if any) ``SM_`` twin.

    Only trees whose mesh sits in the library: a row still pointing at an old catalog
    folder (maple r07_h30m, not ported) has nothing to copy.
    """
    with manifest.open("rb") as fh:
        trees = tomllib.load(fh).get("trees", {}).get(species, {})
    return [
        {"tree_id": tid, "sk": t["mesh"], "sm": t.get("static_mesh")}
        for tid, t in sorted(trees.items())
        if t.get("variant", "summer") == "summer"
        and t.get("mesh", "").startswith(TREES_ROOT + "/")
    ]


def batches(items: list, size: int) -> list[list]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def write_job(
    species: str,
    out: Path,
    manifest: Path = MANIFEST,
    rebuild: float | None = None,
    batch_size: int | None = None,
) -> tuple[Path, dict]:
    trees = library_trees(species, manifest)
    if not trees:
        raise ValueError(f"no summer trees of {species} in {manifest}")
    out = out.resolve()
    job = {
        "species": species,
        "lib": TREES_ROOT,
        "stage": f"{STAGE_ROOT}/{species}",
        "suffix": SUFFIX,
        "bare": BARE,
        "batches": batches(trees, batch_size or BATCH.get(species, DEFAULT_BATCH)),
        "drop_uv": DROP_UV.get(species, []),
        "rebuild": rebuild,
        "results": str(out / "results.json"),
    }
    out.mkdir(parents=True, exist_ok=True)
    path = out / "job.json"
    path.write_text(json.dumps(job, indent=1), encoding="utf-8")
    return path, job


def session_steps(
    job_path: Path, job: dict, only: int | None = None, build=True, verify=True
) -> list[str]:
    """Every batch (or just batch ``only``; none without ``build``), then verify."""
    stubs = job_path.parent / "steps"
    argv: list[str] = []
    indices = range(len(job["batches"])) if only is None else [only]
    for i in indices if build else []:
        stub = write_stub(stubs / f"b{i}.py", "leafoff_build.py", job_path, str(i))
        argv += ["--run", str(stub), str(BATCH_TIMEOUT)]
    if verify:
        stub = write_stub(stubs / "verify.py", "leafoff_build.py", job_path, "verify")
        argv += ["--run", str(stub), str(VERIFY_TIMEOUT)]
    return argv


def verified(results: dict) -> dict:
    """The trees whose leaf-off ``SK_`` (and ``SM_`` twin) passed every check."""
    return {
        tid: r
        for tid, r in results.items()
        if r["sk"]["ok"] and (not r.get("sm") or r["sm"]["ok"])
    }


def write_variants(species_results: dict[str, dict], path: Path = VARIANTS) -> Path:
    """Merge verified trees per species into the variants file (other species kept)."""
    table = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    for species, results in species_results.items():
        table[species] = {
            tid: {
                k: v
                for k, v in {
                    "mesh": r["mesh"],
                    "static_mesh": r.get("static_mesh"),
                    "bones": r["sk"].get("bones"),
                }.items()
                if v is not None
            }
            for tid, r in sorted(verified(results).items())
        }
    lines = [
        "# GENERATED by growpy-leafoff -- do not edit; rerun it. Leaf-off (winter)",
        "# variants that passed verify (XRFF-682): <species>.<tree_id> = meshes.",
        '# growpy-tree-catalog turns them into variant = "winter" entries.',
        "",
    ]
    for species in sorted(table):
        for tid, row in sorted(table[species].items()):
            lines.append(f"[{species}.{tid}]")
            lines += [f"{k} = {json.dumps(v)}" for k, v in row.items()]
            lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="growpy-leafoff", description=__doc__.split("\n\n")[0]
    )
    parser.add_argument("species", nargs="+")
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument(
        "--out", type=Path, default=OUT, help="job and results root (per species)"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="write jobs and steps, start no editor"
    )
    parser.add_argument(
        "--only", type=int, help="build only this batch index (no verify step)"
    )
    parser.add_argument(
        "--rebuild",
        type=float,
        metavar="SINCE",
        help="epoch seconds: rebuild the leaf-off trees whose SK or SM is missing "
        "or older than this (summer meshes re-exported); newer ones stay, so a "
        "rerun resumes",
    )
    parser.add_argument("--batch-size", type=int, help="trees per editor batch")
    parser.add_argument(
        "--verify", action="store_true", help="run only the verify step (no batch)"
    )
    parser.add_argument(
        "--variants-only",
        action="store_true",
        help="no editor: rewrite the variants file from existing results.json",
    )
    for opt in (
        "--project", "--engine", "--lock-dir", "--lock", "--purpose", "--map",
        "--commit-limit",
    ):  # fmt: skip
        parser.add_argument(opt, help="passed to growpy-ue-session")
    args = parser.parse_args(argv)
    from growpy.tools import ue_session

    # only a run that verifies (or rereads with --variants-only) may judge results.json;
    # after a build-only batch it is the previous run's verdict
    judge = args.variants_only or args.verify or args.only is None
    results, rc = {}, 0
    for species in args.species:
        out = args.out / species
        if not args.variants_only:
            job_path, job = write_job(
                species, out, args.manifest, args.rebuild, args.batch_size
            )
            steps = session_steps(
                job_path,
                job,
                args.only,
                build=not args.verify,
                verify=judge,
            )
            n = sum(len(b) for b in job["batches"])
            print(
                f"{species}: {n} trees in {len(job['batches'])} batches, job {job_path}"
            )
            if args.dry_run:
                print("growpy-ue-session " + " ".join(steps))
                continue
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
                )  # fmt: skip
                if getattr(args, opt)
                for a in ("--" + opt.replace("_", "-"), getattr(args, opt))
            ]
            rc = ue_session.main(session + steps) or rc
        res = out / "results.json"
        if judge and res.is_file():
            results[species] = json.loads(res.read_text(encoding="utf-8"))
            ok = verified(results[species])
            print(f"{species}: {len(ok)} of {len(results[species])} verified")
            for tid, r in sorted(results[species].items()):
                if tid not in ok:
                    print(
                        f"  {tid}: {r['sk'].get('problems')} "
                        f"{r.get('sm', {}).get('problems', '')}"
                    )
    if results:
        print(f"variants -> {write_variants(results)}")
    # a session that exits 0 after building nothing is a failure too (maple, E210)
    unverified = [
        sp for sp, r in results.items() if len(verified(r)) != len(r) or not r
    ]
    if unverified:
        print(f"FAILED: trees not verified in {unverified}", file=sys.stderr)
        rc = rc or 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
