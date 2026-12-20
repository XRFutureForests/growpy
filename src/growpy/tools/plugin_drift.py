"""Plugin drift check (lab book E282): project copies of XRFFEditorScripting vs growpy.

    growpy-plugin-drift --project D:/Unreal/XRFFTwinSandbox --project D:/Unreal/XRFFTwin

``tools/ue_plugins/XRFFEditorScripting`` in this repo is the canonical source (owner
2026-11-19); the plugin folder inside a project is a deployed copy. Compares the
source files (``Source/``, ``Config/``, ``*.uplugin``; line ends ignored) and lists
every file that differs, is missing or is extra. Binaries, ``Intermediate/`` and the
README are not compared. Exit 1 on any difference.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

PLUGIN = "XRFFEditorScripting"
CANONICAL = Path(__file__).resolve().parents[3] / "tools" / "ue_plugins" / PLUGIN


def source_hashes(root: Path) -> dict[str, str]:
    """{relative path: sha256 with CRLF read as LF} of the plugin's source files."""
    files = [root / f"{PLUGIN}.uplugin"] + sorted(
        f for d in ("Source", "Config") for f in (root / d).rglob("*") if f.is_file()
    )
    return {
        f.relative_to(root).as_posix(): hashlib.sha256(
            f.read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for f in files
        if f.exists()
    }


def drift(canonical: Path, copy: Path) -> list[str]:
    """Lines naming each differing, missing or extra file of ``copy``."""
    a, b = source_hashes(canonical), source_hashes(copy)
    out = [f"differs: {k}" for k in sorted(a.keys() & b.keys()) if a[k] != b[k]]
    out += [f"missing: {k}" for k in sorted(a.keys() - b.keys())]
    out += [f"extra: {k}" for k in sorted(b.keys() - a.keys())]
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--project", action="append", required=True, help="project folder; repeatable"
    )
    parser.add_argument("--canonical", type=Path, default=CANONICAL)
    args = parser.parse_args(argv)
    bad = 0
    for project in args.project:
        copy = Path(project) / "Plugins" / PLUGIN
        lines = drift(args.canonical, copy) if copy.is_dir() else [f"no {copy}"]
        print(f"{project}: {'same as growpy' if not lines else 'DRIFT'}")
        for line in lines:
            print(f"  {line}")
        bad += bool(lines)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
