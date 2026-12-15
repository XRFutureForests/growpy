"""import_batch_98_materials: the parent-material lookup.

XRFF_Twin keeps no MA_Foliage_Trees copy at db_path; the batch must fall back
to the PVE plugin's own master rather than abort.
"""

import ast

from growpy.config.ue_layout import TREES_ROOT
from growpy.io.unreal.pve_asset_script import DEFAULT_MASTER_MATERIAL
from growpy.io.unreal.unreal_material_script import _build_material_script


def test_falls_back_to_the_plugin_master():
    text = _build_material_script(
        TREES_ROOT,
        {},
        parent_material_path="/Game/00_XRFF/20_DigitalTwinDatabase/MA_Foliage_Trees",
    )
    ast.parse(text)  # the template renders to valid python
    assert (
        'PARENT_MATERIAL_PATH = "/Game/00_XRFF/20_DigitalTwinDatabase/MA_Foliage_Trees"'
        in text
    )
    assert f'PLUGIN_MATERIAL_PATH = "{DEFAULT_MASTER_MATERIAL}"' in text
    # the configured copy is tried first, the plugin only when it is absent
    assert text.index("does_asset_exist(PARENT_MATERIAL_PATH)") < text.index(
        "does_asset_exist(PLUGIN_MATERIAL_PATH)"
    )


def test_trunk_instances_clone_the_trunk_master_spruce_bark():
    """XRFF-788 (decision 2026-12-15): a re-export clones its trunk MI from the
    spruce bark on the library trunk-DBH master (the intake table's target), never
    from the old plugin-master copy."""
    text = _build_material_script(TREES_ROOT, {})
    ns = {}
    exec(text[text.index("_REFERENCE_MIC = {") : text.index("# Package paths")], ns)
    assert ns["_REFERENCE_MIC"]["trunk"] == (
        "/Game/00_XRFF/30_Forest/TreeLibrary/Materials/Bark/mp_converted/"
        "MI_xrff_mp_norway_spruce_branch_bark"
    )
    assert "_shared/MI_NorwaySpruce_Bark01" not in text
