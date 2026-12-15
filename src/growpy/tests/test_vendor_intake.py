"""Vendor intake rows: a wood MI that tree meshes or their parts wear sits on the
library trunk-DBH master (XRFF-788, decisions 2026-12-14 and 2026-12-15)."""

import pytest

from growpy.config import vendor_intake

CONVERTED = "/Game/00_XRFF/30_Forest/TreeLibrary/Materials/Bark/mp_converted/"

# The decided targets (E206 items 12, 18, 20): the MIs the converted library
# meshes and Twigs parts wear.
WOOD_ROWS = {
    "MI_NorwaySpruce_Bark01": "MI_xrff_mp_norway_spruce_branch_bark",
    "MI_NorwaySpruce_Decorations01": "MI_xrff_mp_norway_spruce_decorations",
    "MI_ScotsPine_BarkNubs01": "MI_xrff_mp_scots_pine_bark_nubs",
    "MI_ScotsPine_SaplingBark01": "MI_xrff_mp_scots_pine_sapling_bark",
    "MI_SilverBirch_Bark01": "MI_xrff_mp_silver_birch_branch_bark",
    "MI_NorwayMaple_Bark01": "MI_xrff_mp_sycamore_maple_branch_bark",
    "MI_WildCherry_Bark01": "MI_xrff_mp_wild_cherry_branch_bark",
}


@pytest.mark.parametrize("row_id, name", sorted(WOOD_ROWS.items()))
def test_wood_rows_target_the_trunk_master_mi(row_id, name):
    row = vendor_intake.load()[row_id]
    assert row.route == "convert-trunk"
    assert row.target == CONVERTED + name


def test_convert_trunk_target_outside_mp_converted_is_refused(tmp_path):
    bad = tmp_path / "intake.toml"
    bad.write_text(
        '[[vendor]]\nid = "MI_X"\nkind = "material_instance"\nsource = "pack:X"\n'
        'licence = "x"\nroute = "convert-trunk"\nstatus = "imported"\n'
        'target = "/Game/00_XRFF/30_Forest/TreeLibrary/Materials/_shared/MI_X"\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="convert-trunk"):
        vendor_intake.load(bad)
