"""Deploy XRFFEditorScripting into a project (lab book E282 stage 2b).

    growpy-plugin-deploy --project D:/Unreal/XRFFTwinSandbox --staging D:/x/pkg
    growpy-plugin-deploy --project ... --staging ... --dry-run

Three steps, the build recipe of the plugin's README as one command:

1. sync: every source file of ``tools/ue_plugins/XRFFEditorScripting`` that differs
   from the project copy (``growpy-plugin-drift``) is copied over it. A file the
   project copy has and this repo lacks stops the run: it is never deleted here.
2. build: ``RunUAT BuildPlugin`` of the canonical source into the staging folder
   (removed first; keep its path short).
3. install: the built editor module and its ``.modules`` file go into the project
   copy's ``Binaries/Win64``. The ``.pdb`` is not copied (never committed).

A machine without the C++ toolchain takes the module from one that has it:
``--build-only`` there (step 2, no project touched), then ``--prebuilt`` here with
the copied staging folder (steps 1 and 3, no build).

Close the project's editor first. ``--dry-run`` prints the steps and changes
nothing. Exit 1 on any failure; the project copy is then left as far as it got, so
the caller restores it from version control.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from growpy.tools.plugin_drift import CANONICAL, PLUGIN, drift

ENGINE = Path("C:/Program Files/Epic Games/UE_5.8")
BINARIES = (f"UnrealEditor-{PLUGIN}.dll", "UnrealEditor.modules")


class DeployError(RuntimeError):
    """A deploy step could not be done."""


def sync_plan(canonical: Path, copy: Path) -> list[str]:
    """Relative paths to copy from ``canonical`` into ``copy`` (differing, missing)."""
    lines = drift(canonical, copy)
    extra = [x for x in lines if x.startswith("extra: ")]
    if extra:
        raise DeployError(f"{copy} has files growpy lacks: {'; '.join(extra)}")
    return [x.split(": ", 1)[1] for x in lines]


def sync(canonical: Path, copy: Path, dry_run: bool = False) -> list[str]:
    """Copy the planned files; returns their relative paths."""
    plan = sync_plan(canonical, copy)
    if not dry_run:
        for rel in plan:
            (copy / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(canonical / rel, copy / rel)
        left = drift(canonical, copy)
        if left:
            raise DeployError(f"still differs after the sync: {'; '.join(left)}")
    return plan


def build_command(engine: Path, canonical: Path, staging: Path) -> list[str]:
    """The README's build line: RunUAT BuildPlugin for Win64."""
    return [
        str(engine / "Engine" / "Build" / "BatchFiles" / "RunUAT.bat"),
        "BuildPlugin",
        f"-Plugin={canonical / (PLUGIN + '.uplugin')}",
        f"-Package={staging}",
        "-TargetPlatforms=Win64",
    ]


def built_binaries(staging: Path) -> list[Path]:
    """The staged files to install; raises when the build left one out."""
    files = [staging / "Binaries" / "Win64" / name for name in BINARIES]
    missing = [str(f) for f in files if not f.is_file()]
    if missing:
        raise DeployError(f"the build left no {', '.join(missing)}")
    return files


def build(command: list[str], staging: Path, log: Path) -> None:
    """Run the build into an empty staging folder; the output goes to ``log``."""
    if staging.exists():
        shutil.rmtree(staging)
    with open(log, "w", encoding="utf-8", errors="replace") as fh:
        rc = subprocess.run(command, stdout=fh, stderr=subprocess.STDOUT).returncode
    if rc != 0:
        raise DeployError(f"RunUAT BuildPlugin exit {rc}, log {log}")
    built_binaries(staging)


def install(staging: Path, copy: Path) -> list[Path]:
    """Copy the built binaries into the project copy; returns the written files."""
    target = copy / "Binaries" / "Win64"
    target.mkdir(parents=True, exist_ok=True)
    return [Path(shutil.copyfile(f, target / f.name)) for f in built_binaries(staging)]


def _build_step(args, command: list[str], log: Path) -> None:
    """--build-only: step 2, no project touched."""
    print("build: " + " ".join(command))
    if not args.dry_run:
        build(command, args.staging, log)


def _deploy(args, command: list[str], log: Path) -> None:
    """Sync, build (unless --prebuilt) and install into the project copy."""
    if not args.project:
        raise DeployError("--project is needed to sync and install")
    copy = args.project / "Plugins" / PLUGIN
    if not copy.is_dir():
        raise DeployError(f"no {copy}")
    if args.prebuilt:  # before the project copy is touched
        built_binaries(args.staging)
    for rel in sync(args.canonical, copy, args.dry_run):
        print(f"sync: {rel}")
    if not args.prebuilt:
        print("build: " + " ".join(command))
    if args.dry_run:
        for name in BINARIES:
            print(f"install: {name} -> {copy / 'Binaries' / 'Win64'}")
        return
    if not args.prebuilt:
        build(command, args.staging, log)
    for f in install(args.staging, copy):
        print(f"installed: {f}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--project", type=Path, help="project folder")
    parser.add_argument("--staging", type=Path, required=True, help="build folder")
    parser.add_argument("--engine", type=Path, default=ENGINE, help="engine root")
    parser.add_argument("--canonical", type=Path, default=CANONICAL)
    parser.add_argument("--log", type=Path, help="build log (default: beside staging)")
    parser.add_argument("--dry-run", action="store_true")
    part = parser.add_mutually_exclusive_group()
    part.add_argument("--build-only", action="store_true", help="step 2 alone")
    part.add_argument("--prebuilt", action="store_true", help="steps 1 and 3")
    args = parser.parse_args(argv)
    log = args.log or args.staging.with_suffix(".log")
    command = build_command(args.engine, args.canonical, args.staging)
    try:
        if not args.prebuilt and not Path(command[0]).is_file():
            raise DeployError(f"no {command[0]}")
        (_build_step if args.build_only else _deploy)(args, command, log)
    except DeployError as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
