"""Vendor intake rows: a wood MI that tree meshes wear is converted onto the library trunk-DBH master (XRFF-788)."""

import tomllib
from pathlib import Path

INTAKE = Path(__file__).resolve().parents[3] / "data" / "input" / "vendor_intake.toml"
CONVERTED = "/Game/00_XRFF/30_Forest/TreeLibrary/Materials/Bark/mp_converted/"


def rows():
    return tomllib.loads(INTAKE.read_text(encoding="utf-8"))["vendor"]


def test_spruce_decorations_row_targets_the_trunk_master_mi():
    row = next(r for r in rows() if r["id"] == "MI_NorwaySpruce_Decorations01")
    assert row["route"] == "convert-trunk"
    assert row["target"] == CONVERTED + "MI_xrff_mp_norway_spruce_decorations"


def test_convert_trunk_targets_live_in_mp_converted():
    bad = [r["id"] for r in rows() if r["route"] == "convert-trunk" and not r["target"].startswith(CONVERTED)]
    assert bad == []
