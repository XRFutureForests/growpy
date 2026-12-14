"""Library check (XRFF-703): fail on any tree library reference outside its boundary.

    growpy-library-check --project <path/to/Project.uproject>   # or GROWPY_UE_UPROJECT
    growpy-library-check --root /Game/00_XRFF/30_Forest/TreeLibrary

Byte scan of every package under each library root (the root folder holds
``DT_TreeLibrary`` too). The library may reference only itself, ``/Engine``, engine-
plugin content and ``/Game/00_XRFF/20_DigitalTwinDatabase`` (decision 2026-11-28). The
scan sees ``/Game/`` paths only, so ``/Engine`` and plugin mounts pass by construction;
every other ``/Game/`` reference outside the package's own root is a violation:
experiment folders, vendor packs, ``30_Forest/Materials``, ``/Game/Generated``. FName-
numbered references (``Branch_X_10`` is stored as ``Branch_X`` plus a number) are
resolved to the packages on disk.

Second rule (tree library standard, section 1; E206 item 12): every material a tree
mesh (``SK_``/``SM_`` under ``Trees``/``TreesStatic``) wears outside ``Twigs``, foliage
excepted, descends from a trunk-DBH master. A bark, branch or decoration slot on any
other master keeps the unnarrowed position while the stem is pulled in to the database
DBH, so its limbs float (spruce decorations, 2026-12-14). Every such slot fails, not
only the stem's.

Default root: ``ue_layout.TREES_ROOT``. Exit 1 on any violation, 2 when no root holds a
package. Run it after every export into the library and before
every port.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from growpy.config.ue_layout import TREES_ROOT

ALLOWED_OUTSIDE = ("/Game/00_XRFF/20_DigitalTwinDatabase/",)
REF_RE = re.compile(rb"/Game/[A-Za-z0-9_/\-\.]+")
EXTS = (".uasset", ".umap")
TRUNK_MASTERS = ("MA_Foliage_Trees_TrunkDBH", "MA_Foliage_Trees_TwoBarkBlend_TrunkDBH")
MATERIAL_RE = re.compile(r"^(MI|M|MA|MM)_")
FOLIAGE_RE = re.compile(r"foliage|leaf|needle", re.IGNORECASE)
MESH_RE = re.compile(r"/(Trees|TreesStatic)/.*/S[KM]_[^/]*$")


def pkg_file(content: Path, pkg: str) -> Path | None:
    """``/Game/A/B`` -> the existing ``Content/A/B.uasset`` / ``.umap``, or None."""
    for ext in EXTS:
        f = content / (pkg.removeprefix("/Game/") + ext)
        if f.exists():
            return f
    return None


def refs(f: Path) -> set[str]:
    """Package paths a package file names (``.Object`` suffix, trailing ``/`` cut)."""
    out = set()
    for m in REF_RE.findall(f.read_bytes()):
        p = m.decode("ascii", "ignore").split(".")[0].rstrip("/")
        if p.count("/") >= 2:
            out.add(p)
    return out


def numbered(content: Path, p: str) -> list[str]:
    """FName-numbered packages ``<p>_<n>`` on disk (n = 0 or no leading zero).

    The name table stores ``Branch_Norway_Spruce`` and the import map the number, so the
    byte scan sees only the base (2026-11-27: 8 Megaplant spruce parts missed the
    retarget). An over-approximation: an unreferenced sibling ``<p>_2`` is listed too.
    """
    d, name = p.rsplit("/", 1)
    base = content / d.removeprefix("/Game/")
    if not base.is_dir():
        return []
    rx = re.compile(re.escape(name) + r"_(0|[1-9][0-9]*)$")
    return sorted(
        d + "/" + f.stem
        for f in base.iterdir()
        if f.suffix in EXTS and rx.match(f.stem)
    )


def inside(p: str, root: str) -> bool:
    # UE package paths are case-insensitive
    p, root = p.lower(), root.lower().rstrip("/")
    return p == root or p.startswith(root + "/")


def packages(content: Path, root: str) -> list[str]:
    base = content / root.removeprefix("/Game/")
    files = sorted(f for ext in EXTS for f in base.rglob("*" + ext))
    return ["/Game/" + f.relative_to(content).with_suffix("").as_posix() for f in files]


def check(content: Path, roots: list[str]) -> tuple[dict[str, list[str]], int]:
    """-> ({referencing package: sorted outside packages}, packages scanned).

    An outside name with no package on disk is kept as named (e.g. a stale source path).
    """
    out, scanned = {}, 0
    for root in roots:
        for p in packages(content, root):
            scanned += 1
            bad = set()
            for r in refs(pkg_file(content, p)):
                if inside(r, root) or any(inside(r, a) for a in ALLOWED_OUTSIDE):
                    continue
                bad.update([r] if pkg_file(content, r) else numbered(content, r) or [r])
            if bad:
                out[p] = sorted(bad)
    return out, scanned


def root_material(content: Path, pkg: str) -> str:
    """Follow an MI's parent (its one material-named reference) up to the master.

    Returns the master's path, or ``<pkg> (missing)`` / ``<pkg> (parent unclear)``.
    """
    seen = []
    while pkg.rsplit("/", 1)[1].startswith("MI_"):
        f = pkg_file(content, pkg)
        if f is None:
            return pkg + " (missing)"
        seen.append(pkg)
        parents = [
            r
            for r in refs(f)
            if r not in seen and MATERIAL_RE.match(r.rsplit("/", 1)[1])
        ]
        if len(parents) != 1 or len(seen) > 8:
            return pkg + " (parent unclear)"
        pkg = parents[0]
    return pkg


def master_violations(content: Path, roots: list[str]) -> dict[str, list[str]]:
    """-> {tree mesh: sorted "MI > master"}, each non-foliage MI off the trunk masters.

    Foliage = an MI named foliage, leaf or needle; ``Twigs`` parts are not checked.
    """
    out = {}
    for root in roots:
        for p in packages(content, root):
            if not MESH_RE.search(p) or p.endswith(("_Skeleton", "_Physics")):
                continue
            bad = []
            for r in refs(pkg_file(content, p)):
                name = r.rsplit("/", 1)[1]
                if (
                    not name.startswith("MI_")
                    or "/Twigs/" in r
                    or FOLIAGE_RE.search(name)
                ):
                    continue
                top = root_material(content, r)
                if top.rsplit("/", 1)[1] not in TRUNK_MASTERS:
                    bad.append(f"{r} > {top}")
            if bad:
                out[p] = sorted(bad)
    return out


def content_dir(project: str) -> Path:
    """``.uproject`` file or project folder -> its ``Content`` folder."""
    path = Path(project)
    return (path.parent if path.suffix == ".uproject" else path) / "Content"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--project",
        default=os.environ.get("GROWPY_UE_UPROJECT"),
        help="the .uproject or project folder (default: GROWPY_UE_UPROJECT)",
    )
    parser.add_argument(
        "--root",
        action="append",
        help=f"library root, repeatable (default: {TREES_ROOT})",
    )
    args = parser.parse_args(argv)
    if not args.project:
        parser.error("--project or GROWPY_UE_UPROJECT is required")
    content = content_dir(args.project)
    roots = args.root or [TREES_ROOT]
    violations, scanned = check(content, roots)
    if not scanned:
        print(f"no package under {roots} in {content}", file=sys.stderr)
        return 2
    for p, bad in violations.items():
        print(p)
        for r in bad:
            print(f"  -> {r}" + ("" if pkg_file(content, r) else "  (no package)"))
    n = sum(map(len, violations.values()))
    print(f"{len(violations)} of {scanned} packages reference {n} outside the library")
    off_master = master_violations(content, roots)
    for p, bad in off_master.items():
        print(p)
        for r in bad:
            print(f"  off the trunk masters: {r}")
    n_off = len(off_master)
    print(f"{n_off} tree meshes wear a non-foliage material off the trunk masters")
    return 1 if violations or off_master else 0


if __name__ == "__main__":
    sys.exit(main())
