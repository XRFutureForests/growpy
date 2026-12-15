"""Vendor intake table (XRFF-705): the one typed reader of its TOML file.

``data/input/vendor_intake.toml``:

One row per vendor texture, mesh or material instance a library tree needs; the file
header holds the routes. ``target`` is our copy, the asset every consumer names.
(The UE-side ``tools/ue_scripts/vendor_section_check.py`` runs inside the editor and
reads the same file with ``tomllib``.)
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from growpy.config.paths import get_project_root
from growpy.config.ue_layout import MATERIALS_DIR, TREES_ROOT

KINDS = ("material_instance", "static_mesh", "texture")
ROUTES = ("convert", "convert-trunk", "export-reimport")
STATUSES = ("planned", "imported", "duplicated", "skipped")
# A convert-trunk MI sits on the library trunk-DBH master (XRFF-786/788).
CONVERTED_DIR = f"{TREES_ROOT}/{MATERIALS_DIR}/Bark/mp_converted/"


def intake_path() -> Path:
    return get_project_root() / "data" / "input" / "vendor_intake.toml"


@dataclass(frozen=True)
class VendorRow:
    id: str
    kind: str
    source: str
    licence: str
    target: str
    route: str
    status: str
    used_by: str = ""
    file: str = ""

    def __post_init__(self):
        for field, value, allowed in (
            ("kind", self.kind, KINDS),
            ("route", self.route, ROUTES),
            ("status", self.status, STATUSES),
        ):
            if value not in allowed:
                raise ValueError(f"{self.id}: {field} {value!r} not in {allowed}")
        if self.route == "convert-trunk" and not self.target.startswith(CONVERTED_DIR):
            raise ValueError(f"{self.id}: convert-trunk target outside {CONVERTED_DIR}")


def load(path: Path | None = None) -> dict[str, VendorRow]:
    """-> {row id: row}. Raises on a duplicate id or a row that breaks the rules."""
    rows: dict[str, VendorRow] = {}
    text = (path or intake_path()).read_text(encoding="utf-8")
    for raw in tomllib.loads(text)["vendor"]:
        row = VendorRow(**raw)
        if row.id in rows:
            raise ValueError(f"duplicate vendor row {row.id}")
        rows[row.id] = row
    return rows


def target(row_id: str, path: Path | None = None) -> str:
    """Our asset for a vendor row id; KeyError when the table has no such row."""
    return load(path)[row_id].target
