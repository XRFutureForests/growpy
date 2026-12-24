"""growpy-pve-catalog: the generated editor script and its ``--no-load`` switch."""

from __future__ import annotations

import ast

import pytest

from growpy.config.ue_layout import STRUCTURES_PATH, TREES_PATH
from growpy.io.unreal.stem_width import MissingStemWidth, StemWidth, StemWidths
from growpy.tools.pve_catalog import (
    DEFAULT_CATALOG,
    catalog_rows,
    library_rows,
    main,
    parse_tree_id,
    rows_to_csv,
    write_ue_script,
)

MANIFEST = {
    "graphs": [
        {
            "graph_asset": f"{STRUCTURES_PATH}/PVG_EuropeanBeech_1",
            "meshes": [
                {
                    "mesh_name": "SK_EuropeanBeech_r07_h05m",
                    "asset": f"{TREES_PATH}/european_beech/SK_EuropeanBeech_r07_h05m",
                    "species": "european_beech",
                    "tree_id": "r07_h05m",
                    "dbh_cm": 7.04,
                },
                {
                    "mesh_name": "SK_EuropeanBeech_r10_h10m",
                    "asset": f"{TREES_PATH}/european_beech/SK_EuropeanBeech_r10_h10m",
                    "species": "european_beech",
                    "tree_id": "r10_h10m",
                    "dbh_cm": 17.2,
                },
            ],
        }
    ]
}


SK_PATH = (
    "/Game/T/Trees/european_beech/SK_EuropeanBeech_r07_h05m.SK_EuropeanBeech_r07_h05m"
)
# Widths of the two manifest meshes (made-up meshes, made-up widths; the tracked
# file is tested in test_stem_width).
WIDTHS = StemWidths(
    {
        name: StemWidth(
            name, width, width - 0.5, width + 0.5, 0.8, 900, 40, "2026-12-23", "test"
        )
        for name, width in (
            ("SK_EuropeanBeech_r07_h05m", 5.0),
            ("SK_EuropeanBeech_r10_h10m", 12.2),
        )
    }
)


def _script(tmp_path, **kwargs) -> str:
    path = write_ue_script(
        tmp_path,
        catalog_rows(MANIFEST, WIDTHS),
        catalog=DEFAULT_CATALOG,
        set_pcg=False,
        **kwargs,
    )
    return path.read_text(encoding="utf-8")


class TestCatalogRows:
    def test_one_row_per_mesh_with_radius_and_height_from_the_tree_id(self):
        rows = catalog_rows(MANIFEST, WIDTHS)
        assert [(r["Radius"], r["Height"]) for r in rows] == [(7, 5.0), (10, 10.0)]
        assert rows[0]["Species"] == "European Beech"

    def test_no_r00_row_unless_the_manifest_has_one(self):
        # the stand ladder is r07/r10 since 2026-10-05 (XRFF-522)
        assert all(r["Radius"] != 0 for r in catalog_rows(MANIFEST, WIDTHS))

    def test_dbh_is_the_measured_stem_width_not_the_growth_label(self):
        # manifest dbh_cm 7.04 / 17.2 are the growth's labels; A is the mesh's own width
        assert [r["DBH"] for r in catalog_rows(MANIFEST, WIDTHS)] == [5.0, 12.2]

    def test_a_mesh_without_a_measured_width_stops_the_build(self):
        widths = StemWidths(
            {"SK_EuropeanBeech_r07_h05m": WIDTHS.rows["SK_EuropeanBeech_r07_h05m"]}
        )
        with pytest.raises(MissingStemWidth, match="SK_EuropeanBeech_r10_h10m"):
            catalog_rows(MANIFEST, widths)

    def test_parse_tree_id(self):
        assert parse_tree_id("r07_h25m") == (7.0, 25.0)

    def test_csv_header_and_row_names(self):
        lines = rows_to_csv(catalog_rows(MANIFEST, WIDTHS)).splitlines()
        assert lines[0] == "---,SkeletalMesh,Species,Height,DBH,Radius"
        assert lines[1].startswith("SK_EuropeanBeech_r07_h05m,")


class TestEditorScript:
    def test_loads_meshes_by_default(self, tmp_path):
        text = _script(tmp_path)
        assert "LOAD_MESHES = True" in text
        assert "'foot_r': 1.25" in text  # 1 / UV2.y, what the foot MIs are set to
        ast.parse(text)  # the template renders to valid python

    def test_no_load_switches_the_bounds_read_off(self, tmp_path):
        text = _script(tmp_path, load_meshes=False)
        assert "LOAD_MESHES = False" in text
        ast.parse(text)

    def test_schema_root_names_the_templates(self, tmp_path):
        """The templates follow [unreal] db_path, e.g. XRFF_Twin's schema folder."""
        schema = "/Game/00_XRFF/20_DigitalTwinDatabase"
        text = _script(tmp_path, schema_root=schema)
        assert f"TEMPLATE_STRUCT = '{schema}/ST_TreeCatalogEntry'" in text
        assert f"TEMPLATE_TABLE = '{schema}/DT_TreeCatalogTemplate'" in text

    def test_main_takes_the_layout_from_config(self, tmp_path, monkeypatch):
        import json

        from growpy.config.core import GrowPyConfig

        config = GrowPyConfig(
            unreal_db_path="/Game/Schema",
            unreal_pcg_trees_graph="/Game/Forest/PCG_Trees",
            unreal_pve_content_root="/Game/Trees",
        )
        monkeypatch.setattr("growpy.config.core.get_config", lambda: config)
        manifest_path = tmp_path / "pve_export_manifest.json"
        manifest_path.write_text(json.dumps(MANIFEST), encoding="utf-8")
        widths_path = tmp_path / "w.csv"
        WIDTHS.save(widths_path)
        assert (
            main(
                [str(manifest_path), "--stem-widths", str(widths_path), "--script-only"]
            )
            == 0
        )
        text = (tmp_path / "growpy_pve_catalog.py").read_text(encoding="utf-8")
        assert "TEMPLATE_STRUCT = '/Game/Schema/ST_TreeCatalogEntry'" in text
        assert "CATALOG = '/Game/Trees/DT_TreeLibrary'" in text
        assert "PCG_GRAPH = '/Game/Forest/PCG_Trees'" in text

    def test_load_asset_sits_behind_the_switch(self, tmp_path):
        """A cold-cache mesh BUILDS on load (~5 min); the switch must guard it."""
        text = _script(tmp_path, load_meshes=False)
        guard = text.index("if not LOAD_MESHES:")
        first_mesh_load = text.index("mesh = eal.load_asset(path)")
        assert guard < first_mesh_load


class TestLibraryRows:
    LIBRARY = """
[trees.european_beech.r07_h05m]
species = "european_beech"
tree_id = "r07_h05m"
variant = "summer"
status = "accepted"
dbh_cm = 7.04
bones = 40
triangles = 900
mesh = "/Game/T/Trees/european_beech/SK_EuropeanBeech_r07_h05m"
static_mesh = "/Game/T/TreesStatic/european_beech/SM_EuropeanBeech_r07_h05m"

[trees.european_beech.r07_h05m_leafoff]
species = "european_beech"
tree_id = "r07_h05m_leafoff"
variant = "winter"
status = "accepted"
mesh = "/Game/T/Trees/european_beech/SK_EuropeanBeech_r07_h05m_LeafOff"

[trees.european_beech.r10_h10m]
species = "european_beech"
tree_id = "r10_h10m"
variant = "summer"
status = "candidate"
mesh = "/Game/T/Trees/european_beech/SK_EuropeanBeech_r10_h10m"
"""

    def test_accepted_summer_trees_only_with_their_static_twin(self, tmp_path):
        lib = tmp_path / "tree_catalog.toml"
        lib.write_text(self.LIBRARY, encoding="utf-8")
        rows = library_rows(lib, WIDTHS)
        assert [(r["Name"], r["DBH"], r["Radius"], r["Height"]) for r in rows] == [
            ("SK_EuropeanBeech_r07_h05m", 5.0, 7, 5.0)
        ]
        assert rows[0]["SkeletalMesh"] == SK_PATH
        assert (
            rows[0]["static"]
            == "/Game/T/TreesStatic/european_beech/SM_EuropeanBeech_r07_h05m"
        )

    def test_a_tree_re_exported_since_its_measurement_stops_the_build(self, tmp_path):
        lib = tmp_path / "tree_catalog.toml"
        lib.write_text(self.LIBRARY.replace("= 900", "= 901"), encoding="utf-8")
        with pytest.raises(MissingStemWidth, match="re-exported"):
            library_rows(lib, WIDTHS)

    def test_main_library_mode_writes_script_and_inventory(self, tmp_path):
        lib = tmp_path / "tree_catalog.toml"
        lib.write_text(self.LIBRARY, encoding="utf-8")
        widths_path = tmp_path / "w.csv"
        WIDTHS.save(widths_path)
        out = tmp_path / "out"
        args = [
            "--library",
            str(lib),
            "--stem-widths",
            str(widths_path),
            "--out",
            str(out),
            "--no-pcg",
            "--script-only",
        ]
        assert main(args) == 0
        text = (out / "growpy_pve_catalog.py").read_text(encoding="utf-8")
        ast.parse(text)
        assert f"SK_EuropeanBeech_r07_h05m,{SK_PATH},European Beech,5,5,7" in text
        assert (out / "tree_inventory.csv").is_file()
