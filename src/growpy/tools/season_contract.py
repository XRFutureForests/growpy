"""Season name contract (lab book E282, OD-034): one writer of the season state.

    growpy-season-contract --project D:/Unreal/XRFFTwinSandbox [--project ...]

Desk check over the package name tables of a project, no editor (design D1):

1. ``MPC_XRFF_Season`` holds the slots "Day Of Year", "Snow Amount", "Snow Color";
2. every leaf-off graph (``PCG_Trees``, ``PCG_ForestStatic``, ``PCGSub_XRFF_LeafOff``)
   names the parameter ``SeasonDay``;
3. ``BP_XRFF_SeasonDriver`` is the only package under ``/Game/00_XRFF`` that names
   ``MPC_XRFF_Season`` and a collection parameter write.

Names show what a package references or declares, not how its graph is wired: a pass
says no second writer is named, not that the driver's nodes are linked. Exit 1 on any
problem.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from growpy.tools.library_check import content_dir, packages, pkg_file

SEASON = "/Game/00_XRFF/30_Forest/TreeLibrary/Materials/Season"
MPC = SEASON + "/MPC_XRFF_Season"
DRIVER = SEASON + "/BP_XRFF_SeasonDriver"
SLOTS = ("Day Of Year", "Snow Amount", "Snow Color")
LEAFOFF_GRAPHS = ("PCG_Trees", "PCG_ForestStatic", "PCGSub_XRFF_LeafOff")
PARAM = "SeasonDay"
WRITES = ("SetScalarParameterValue", "SetVectorParameterValue")
SCAN_ROOT = "/Game/00_XRFF"
# shortcut: Blueprints are far below this; meshes and textures above are skipped
# unread. Raise it if a writer Blueprint ever grows past 5 MB.
MAX_BYTES = 5 * 1024 * 1024
NAME_RE = re.compile(rb"[\x20-\x7e]{4,}")


def names(f: Path) -> set[str]:
    """Printable ASCII strings (4+ characters) of a package: its name table and more."""
    return {m.decode("ascii") for m in NAME_RE.findall(f.read_bytes())}


def find_package(content: Path, name: str) -> list[str]:
    """Every package called ``name`` anywhere under ``Content``."""
    return [
        "/Game/" + f.relative_to(content).with_suffix("").as_posix()
        for f in content.rglob(name + ".uasset")
    ]


def writers(content: Path) -> list[str]:
    """Packages under SCAN_ROOT naming the season collection and a parameter write."""
    out = []
    for p in packages(content, SCAN_ROOT):
        f = pkg_file(content, p)
        if f is None or f.stat().st_size > MAX_BYTES:
            continue
        n = names(f)
        if "MPC_XRFF_Season" in n and any(w in n for w in WRITES):
            out.append(p)
    return out


def check(content: Path) -> list[str]:
    """Problems of one project's Content folder (empty = the contract holds)."""
    problems = []
    mpc = pkg_file(content, MPC)
    if mpc is None:
        problems.append(f"missing {MPC}")
    else:
        have = names(mpc)
        problems += [
            f"MPC_XRFF_Season lacks slot '{s}'" for s in SLOTS if s not in have
        ]
    for g in LEAFOFF_GRAPHS:
        found = find_package(content, g)
        if not found:
            problems.append(f"no package {g}")
        for p in found:
            if PARAM not in names(pkg_file(content, p)):
                problems.append(f"{p} does not name {PARAM}")
    w = writers(content)
    if DRIVER not in w:
        problems.append(f"{DRIVER} writes no season slot (or is missing)")
    problems += [f"second season writer: {p}" for p in w if p != DRIVER]
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--project",
        action="append",
        required=True,
        help="a .uproject or project folder; repeatable",
    )
    args = parser.parse_args(argv)
    bad = 0
    for project in args.project:
        problems = check(content_dir(project))
        print(f"{project}: {'PASS' if not problems else 'FAIL'}")
        for p in problems:
            print(f"  {p}")
        bad += bool(problems)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
