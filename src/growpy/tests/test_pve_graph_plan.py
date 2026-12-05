"""Tests for the PVE graph planning path (XRFF-442).

Covers the join from a finished forest export to runnable graph scripts:
tree-id recovery, triangle-aware splitting, the coverage manifest, and the
retune-in-place script. The recurring theme is refusal -- a density is a
measurement, and a graph built at a guessed one looks entirely normal while
exporting a tree that carries the wrong leaf area.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import re
from pathlib import Path

import pytest

from growpy.config.pve_calibration import (
    LadderSpec,
    WindPresets,
    load_pve_calibration,
)
from growpy.io.unreal.pve_graph_builder import (
    DEFAULT_SAPLING_WIND_SETTINGS,
    DEFAULT_TREE_WIND_SETTINGS,
    DistributorSpec,
    PVEGraphSpec,
    TreeChainSpec,
    generate_pve_retune_script,
    mask_fraction_of,
    split_by_triangles,
    write_coverage_manifest,
)
from growpy.io.unreal.pve_graph_plan import (
    CROWN_FLOOR_SUFFIX,
    discover_growth_jsons,
    graded_palette,
    mask_entries_for,
    plan_pve_graphs,
    tree_id_for,
    wind_settings_for,
)

SPECIES_TITLES = {"european_beech": "European_Beech", "silver_fir": "Silver_Fir"}


def _chain(name: str, density: int = 10) -> TreeChainSpec:
    return TreeChainSpec(
        growth_json=Path(f"{name}.json"),
        mesh_name=name,
        distributor=DistributorSpec(branch_density=density),
    )


TRACKED_TOML = Path(__file__).resolve().parents[3] / "config" / "pve_calibration.toml"


@pytest.fixture(autouse=True)
def measured_calibration(tmp_path_factory, monkeypatch):
    """The tracked file with beech and fir building from their MEASURED rows.

    Production switched both to ``build_from = "offline"`` on 2026-09-15
    (every tree solved on the distributor model, rows kept as the record).
    These tests exercise the measured path on stub growth JSONs, which the
    offline solve cannot read, so they run against the measured variant.
    """
    global MEASURED_TOML
    text = TRACKED_TOML.read_text(encoding="utf-8")
    assert text.count('build_from = "offline"') >= 2  # beech, fir (+ a comment)
    measured = tmp_path_factory.mktemp("cal") / "pve_calibration.toml"
    text = text.replace('build_from = "offline"', 'build_from = "measured"')
    # The fir rows are the record of an 8-tier ladder; the palette on disk
    # grew to 9 on 2026-09-16 (the `_h` three-fingered tip spray, by area
    # between `a` and `g`). A measured row is graded against the palette it
    # was measured on, so the variant slots a seventh target between the
    # sixth and the old seventh rather than editing the record. Production
    # builds fir offline and never reads these targets.
    def _pad(match: re.Match) -> str:
        targets = [float(t) for t in match.group(1).split(",")]
        assert len(targets) == 8
        targets.insert(6, (targets[5] + targets[6]) / 2)
        return "scale_targets = [" + ", ".join(f"{t:.6f}" for t in targets) + "]"

    text = re.sub(r"^scale_targets = \[([^\]]+)\]", _pad, text, flags=re.MULTILINE)
    measured.write_text(text, encoding="utf-8")
    MEASURED_TOML = measured
    monkeypatch.setattr(
        "growpy.config.pve_calibration._default_path", lambda: measured
    )
    return measured


MEASURED_TOML = TRACKED_TOML


@pytest.fixture
def forest_root(tmp_path) -> Path:
    """A synthetic export laid out the way the pipeline lays one out."""
    calibration = load_pve_calibration()
    root = tmp_path / "forest"
    # a real (tiny) skeleton: a tile-pair bark (beech since release 1.1) reads the radii
    (tmp_path / "skeleton").mkdir()
    skeleton = _skeleton(tmp_path / "skeleton", 0.08).read_text(encoding="utf-8")
    for species, title in SPECIES_TITLES.items():
        for tree_id in sorted(calibration.for_species(species).trees):
            radius, height = tree_id.split("_")
            directory = root / species / radius
            directory.mkdir(parents=True, exist_ok=True)
            name = f"{title}_{radius}_{height}_d20cm_d100_growth_data.json"
            (directory / name).write_text(skeleton, encoding="utf-8")
    return root


class TestTreeIdRecovery:
    def test_it_reads_the_radius_from_the_directory_and_height_from_the_name(self):
        path = Path(
            "out/european_beech/r05"
            "/European_Beech_r05_h15m_d10cm_d100_growth_data.json"
        )
        assert tree_id_for(path) == "r05_h15m"

    def test_a_file_not_under_a_radius_directory_has_no_id(self):
        # Standalone runs write tree_0001/, which carries no radius.
        path = Path(
            "out/european_beech/tree_0001"
            "/european_beech_h15m_d10cm_growth_data.json"
        )
        assert tree_id_for(path) is None

    def test_a_name_with_no_height_token_has_no_id(self):
        path = Path("out/european_beech/r05/European_Beech_r05_growth_data.json")
        assert tree_id_for(path) is None

    def test_it_returns_none_rather_than_a_best_guess(self):
        # A tree matched to the wrong calibration row builds at the wrong
        # density and looks entirely normal, so there is no safe fallback.
        assert tree_id_for(Path("nonsense.json")) is None


class TestDiscovery:
    def test_it_finds_every_growth_json_keyed_by_species(self, forest_root):
        found = discover_growth_jsons(forest_root)
        assert set(found) == {"european_beech", "silver_fir"}
        assert len(found["european_beech"]) == 15
        assert len(found["silver_fir"]) == 12

    def test_an_absent_root_yields_nothing(self, tmp_path):
        assert discover_growth_jsons(tmp_path / "absent") == {}

    def test_unrelated_json_is_ignored(self, forest_root):
        (forest_root / "european_beech" / "r05" / "notes.json").write_text("{}")
        assert len(discover_growth_jsons(forest_root)["european_beech"]) == 15


class TestWindTier:
    def test_five_metres_and_under_is_a_sapling(self):
        assert wind_settings_for("r08_h05m") == DEFAULT_SAPLING_WIND_SETTINGS
        assert wind_settings_for("r20_h05m") == DEFAULT_SAPLING_WIND_SETTINGS
        assert wind_settings_for("r08_h10m") == DEFAULT_TREE_WIND_SETTINGS
        assert wind_settings_for("r05_h25m") == DEFAULT_TREE_WIND_SETTINGS

    def test_a_species_override_replaces_its_own_tier_only(self):
        # XRFF-235 will give species their own PVWindSettings; the tier split
        # stays, because a 15 m tree on the sapling preset sways from the root.
        presets = WindPresets(tree="/Game/PVE/Wind/WS_Fir")
        assert wind_settings_for("r08_h15m", presets) == "/Game/PVE/Wind/WS_Fir"
        assert wind_settings_for("r08_h05m", presets) == DEFAULT_SAPLING_WIND_SETTINGS

    def test_an_id_without_a_height_is_refused(self):
        # Never a guess: the tree preset on a sapling is the silent default
        # this whole rule exists to replace.
        with pytest.raises(ValueError, match="height token"):
            wind_settings_for("tree_0001")


class TestMaskEntries:
    def test_a_fraction_the_palette_can_spell_is_realised_exactly(self):
        # 8 fir sprays: 3 masks -> 3/11; 1/3 needs 4 masks; 1/9 is one mask.
        assert mask_entries_for(3 / 11, 8) == (1, 3)
        assert mask_entries_for(1 / 3, 8) == (1, 4)
        assert mask_entries_for(1 / 9, 8) == (1, 1)
        assert mask_entries_for(0.0, 8) == (1, 0)

    def test_repeats_unlock_finer_fractions(self):
        # 1/17 = one mask over 16 real entries: every mesh twice.
        assert mask_entries_for(1 / 17, 8) == (2, 1)

    def test_an_unspellable_fraction_is_refused_with_the_nearest_ones(self):
        # Building at the nearest ratio silently would land the count off.
        with pytest.raises(ValueError, match="nearest") as err:
            mask_entries_for(0.3, 8)
        assert "repeats" in str(err.value)
        with pytest.raises(ValueError, match="mask_fraction"):
            mask_entries_for(1.0, 8)

    def test_a_crown_floor_plans_on_a_compound_palette(self, tmp_path, forest_root):
        # 1.2 beech (2026-11-17): compounds sit on side branches only, so the
        # skeleton prune alone floors them; the chain reads the floored JSON.
        # The tracked (offline) file: floors and compounds are offline-path only.
        toml = TRACKED_TOML.read_text(encoding="utf-8")
        anchor = "[pve_calibration.species.european_beech.crown_floor]"
        assert toml.count(anchor) == 1
        override = tmp_path / "cal.toml"
        override.write_text(
            toml.replace(anchor, anchor + "\nr10_h15m = 0.3"), encoding="utf-8"
        )
        (tree,) = (forest_root / "european_beech" / "r10").glob("*_h15m_*.json")
        tree.write_text(json.dumps(_floor_tree()), encoding="utf-8")
        plan = plan_pve_graphs(
            tmp_path, forest_root, content_root="/Game/PVE_Test",
            calibration_path=override, species=["european_beech"],
        )  # fmt: skip
        assert not [s for s in plan.skipped if "r10_h15m" in s]
        chains = {c.mesh_name: c for g in plan.graphs for c in g.chains}
        floored = chains["SK_EuropeanBeech_r10_h15m"]
        assert str(floored.growth_json).endswith(CROWN_FLOOR_SUFFIX)
        kept = json.loads(floored.growth_json.read_text())["primitives"]["points"]
        assert len(kept) == 3  # trunk, high limb, its twig; the low limb is gone
        assert floored.layers  # the compound tip caps and apex

    def test_a_masked_tree_plans_a_palette_of_its_own(self, tmp_path, forest_root):
        # XRFF-462: the calibration's mask_fraction becomes a per-chain palette
        # of the shared meshes plus masks; every other flat chain keeps None
        # (the graded fir r08/r16 chains carry a palette of their own kind).
        toml = (
            MEASURED_TOML
        ).read_text(encoding="utf-8")
        anchor = "history = [[20, 281], [21, 329]]"  # fir r05_h05m's line
        assert toml.count(anchor) == 1
        override = tmp_path / "cal.toml"
        override.write_text(
            toml.replace(
                anchor,
                anchor + "\nbuild_density = 24\nmask_fraction = 0.25",
            ),
            encoding="utf-8",
        )
        plan = plan_pve_graphs(
            tmp_path,
            forest_root,
            content_root="/Game/PVE_Test",
            calibration_path=override,
        )
        chains = {c.mesh_name: c for g in plan.graphs for c in g.chains}
        masked = chains["SK_SilverFir_r05_h05m"]
        assert masked.distributor.branch_density == 24
        assert masked.palette is not None
        assert mask_fraction_of(masked.palette) == pytest.approx(0.25)
        # the fir ladder: full spray, a-f, g (4 shoots), h (3 shoots, 2026-09-16)
        assert len({e.mesh for e in masked.palette if e.mesh}) == 9
        graded = {
            f"SK_SilverFir_{r}_{h}"
            for r in ("r08", "r16")
            for h in ("h05m", "h10m", "h15m")
        }
        assert all(
            c.palette is None
            for n, c in chains.items()
            if n != "SK_SilverFir_r05_h05m" and n not in graded
        )


class TestLadder:
    """XRFF-412: the Scale-graded fir ladder and its apex layer."""

    def test_targets_are_assigned_by_prototype_area_rank(self):
        # The solver writes scale_targets in ascending prototype-area order;
        # the palette lists prototypes alphabetically, so the k-th smallest
        # prototype -- not the k-th listed -- gets the k-th target.
        meshes = ("/G/SM_a", "/G/SM_b", "/G/SM_c")
        areas = (0.03, 0.005, 0.01)
        entries = graded_palette(meshes, areas, (0.1, 0.2, 0.9))
        by_mesh = {e.mesh: e.attributes.scale for e in entries}
        assert by_mesh == {"/G/SM_b": 0.1, "/G/SM_c": 0.2, "/G/SM_a": 0.9}
        assert all(not e.use_as_mask for e in entries)

    def test_a_target_count_that_does_not_match_the_palette_is_refused(self):
        with pytest.raises(ValueError, match="scale_targets has 2"):
            graded_palette(("/G/a", "/G/b", "/G/c"), (1.0, 2.0, 3.0), (0.1, 0.2))
        with pytest.raises(ValueError, match="pair up"):
            graded_palette(("/G/a", "/G/b"), (1.0,), (0.1, 0.2))

    def test_the_shipped_fir_ladder_settings(self):
        cal = load_pve_calibration().for_species("silver_fir")
        assert cal.ladder == LadderSpec(
            scale_weight=1.0,
            minimum_candidates=1,
            cutoff_threshold=0.1,
            apex=True,
            main_generation_start=2,
            # owner C1 (2026-11-12): the spruce profile, no tip cap, no leader layer
            tip_tier=None,
            leader_spacing_m=0.0,
            leader_tier=("_h", "lateral_c"),
        )
        assert load_pve_calibration().for_species("european_beech").ladder is None

    def test_a_graded_tree_plans_a_scale_conditioned_palette_and_an_apex_layer(
        self, tmp_path, forest_root
    ):
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        assert plan.skipped == ()
        chains = {c.mesh_name: c for g in plan.graphs for c in g.chains}
        chain = chains["SK_SilverFir_r08_h05m"]
        cal = load_pve_calibration().for_species("silver_fir")
        tree = cal.tree("r08_h05m")
        # Main layer: every prototype carries its target, in area order.
        assert chain.palette is not None and len(chain.palette) == 9
        assert sorted(e.attributes.scale for e in chain.palette) == sorted(
            tree.scale_targets
        )
        big = max(chain.palette, key=lambda e: e.attributes.scale)
        assert big.mesh.endswith("SM_pacific_silver_fir_foliage_ZUP")
        active = chain.distributor.conditions.active()
        assert set(active) == {"scale"} and active["scale"].weight == 1.0
        assert chain.distributor.conditions.cutoff_threshold == 0.1
        assert chain.distributor.conditions.minimum_candidates == 1
        assert chain.distributor.generation_band == (2, None)
        assert chain.distributor.branch_density == tree.build_density
        # Apex layer: one largest spray on the leader, ungraded. No tip cap since
        # owner C1 (2026-11-12): the spruce profile drops it.
        assert len(chain.layers) == 1
        (apex,) = chain.layers
        assert apex.distributor.branch_density == 1
        assert apex.distributor.generation_band == (1, 1)
        assert apex.distributor.conditions is None
        assert apex.distributor.axil_angle == chain.distributor.axil_angle
        assert [e.mesh for e in apex.palette] == [big.mesh]

    def test_a_fir_tree_without_targets_stays_flat(self, tmp_path, forest_root):
        # The legacy radii were solved for a flat palette and still build
        # that way; a species-level ladder must not refuse them.
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        chains = {c.mesh_name: c for g in plan.graphs for c in g.chains}
        legacy = chains["SK_SilverFir_r05_h25m"]
        assert legacy.palette is None
        assert legacy.distributor.conditions is None
        assert legacy.distributor.generation_band is None
        assert legacy.layers == ()

    def test_a_masked_and_graded_tree_is_refused(self, tmp_path, forest_root):
        toml = (
            MEASURED_TOML
        ).read_text(encoding="utf-8")
        anchor = 'growth_json = "Silver_Fir_r08_h05m_d06cm_full_growth_data.json"'
        assert toml.count(anchor) == 1
        override = tmp_path / "cal.toml"
        override.write_text(
            toml.replace(anchor, anchor + "\nmask_fraction = 0.25"), encoding="utf-8"
        )
        plan = plan_pve_graphs(
            tmp_path,
            forest_root,
            content_root="/Game/PVE_Test",
            calibration_path=override,
        )
        assert plan.chain_count == 26
        assert any("r08_h05m" in s and "masked and a graded" in s for s in plan.skipped)


class TestSplitByTriangles:
    def test_it_packs_under_the_cap(self):
        chains = [_chain(f"SK_{i}") for i in range(4)]
        groups = split_by_triangles(chains, lambda _c: 10, 1.0, 25.0)
        assert sum(len(g) for g in groups) == 4
        assert all(len(g) <= 2 for g in groups)

    def test_it_splits_on_triangles_not_on_chain_count(self):
        # A fir instance averages 23,292 triangles against a beech one's
        # 13,456, so equal chain counts pack 1.7x the geometry.
        chains = [_chain("SK_big"), _chain("SK_small")]
        sizes = {"SK_big": 90, "SK_small": 10}
        groups = split_by_triangles(chains, lambda c: sizes[c.mesh_name], 1.0, 100.0)
        assert len(groups) == 1
        groups = split_by_triangles(chains, lambda c: sizes[c.mesh_name], 1.0, 95.0)
        assert len(groups) == 2

    def test_largest_first_so_a_big_tree_does_not_overflow_a_full_bin(self):
        chains = [_chain("SK_a"), _chain("SK_b"), _chain("SK_huge")]
        sizes = {"SK_a": 30, "SK_b": 30, "SK_huge": 60}
        groups = split_by_triangles(chains, lambda c: sizes[c.mesh_name], 1.0, 60.0)
        assert len(groups) == 2
        assert [c.mesh_name for c in groups[0]] == ["SK_huge"]

    def test_an_oversized_chain_gets_its_own_bin_and_a_warning(self, caplog):
        # A chain is one mesh and cannot be split further, so the cap cannot be
        # honoured -- but it must not take other meshes down with it, and the
        # overage must be visible rather than looking packed.
        chains = [_chain("SK_monster"), _chain("SK_ordinary")]
        sizes = {"SK_monster": 500, "SK_ordinary": 10}
        with caplog.at_level("WARNING"):
            groups = split_by_triangles(
                chains, lambda c: sizes[c.mesh_name], 1.0, 100.0
            )
        assert [c.mesh_name for c in groups[0]] == ["SK_monster"]
        assert any("SK_monster" in r.message for r in caplog.records)

    def test_a_nonpositive_cap_is_refused(self):
        with pytest.raises(ValueError, match="cap must be positive"):
            split_by_triangles([_chain("SK_a")], lambda _c: 1, 1.0, 0)

    def test_a_nonpositive_triangle_weight_is_refused(self):
        with pytest.raises(ValueError, match="triangles_per_instance"):
            split_by_triangles([_chain("SK_a")], lambda _c: 1, 0.0, 10.0)

    def test_no_chains_yields_no_graphs(self):
        assert split_by_triangles([], lambda _c: 1, 1.0, 10.0) == []


class TestCoverageManifest:
    def _graph(self) -> PVEGraphSpec:
        return PVEGraphSpec(
            graph_name="PVG_Test",
            chains=(_chain("SK_one", 8), _chain("SK_two", 17)),
            palette_meshes=("/Game/F/SM_a",),
            bark_material="/Game/B/MI_bark",
            export_folder="/Game/Exported",
        )

    def test_it_lists_every_expected_mesh(self, tmp_path):
        path = write_coverage_manifest(tmp_path, [self._graph()])
        data = json.loads(path.read_text())
        assert data["expected_mesh_count"] == 2
        names = [m["mesh_name"] for m in data["graphs"][0]["meshes"]]
        assert names == ["SK_one", "SK_two"]

    def test_it_records_the_density_each_mesh_was_asked_for(self, tmp_path):
        # A mesh that exists is not necessarily a mesh built at the intended
        # density, so consolidation needs both.
        path = write_coverage_manifest(tmp_path, [self._graph()])
        data = json.loads(path.read_text())
        densities = {
            m["mesh_name"]: m["branch_density"] for m in data["graphs"][0]["meshes"]
        }
        assert densities == {"SK_one": 8, "SK_two": 17}

    def test_it_records_where_each_mesh_will_land(self, tmp_path):
        path = write_coverage_manifest(tmp_path, [self._graph()])
        data = json.loads(path.read_text())
        assert data["graphs"][0]["meshes"][0]["asset"] == "/Game/Exported/SK_one"
        assert "static_asset" not in data["graphs"][0]["meshes"][0]

    def test_it_records_the_static_twin_when_there_is_one(self, tmp_path):
        graph = dataclasses.replace(self._graph(), static_export_folder="/Game/Static")
        data = json.loads(write_coverage_manifest(tmp_path, [graph]).read_text())
        assert data["graphs"][0]["static_export_folder"] == "/Game/Static"
        assert data["graphs"][0]["meshes"][1]["static_asset"] == "/Game/Static/SM_two"
        # The count stays the skinned meshes: the catalog rows are written from it.
        assert data["expected_mesh_count"] == 2


class TestRetuneScript:
    def _graph(self) -> PVEGraphSpec:
        return PVEGraphSpec(
            graph_name="PVG_Test",
            chains=(_chain("SK_one", 8),),
            palette_meshes=("/Game/F/SM_a",),
            bark_material="/Game/B/MI_bark",
            export_folder="/Game/Exported",
        )

    @pytest.fixture
    def script(self, tmp_path) -> str:
        path = generate_pve_retune_script(tmp_path, [self._graph()])
        return path.read_text(encoding="utf-8")

    def test_it_is_valid_python(self, script):
        ast.parse(script)

    def test_it_never_deletes_or_recreates_a_graph(self, script):
        # delete_asset + create_asset leaves the package pending-kill;
        # get_mutable_pcg_graph() then returns None and the builder's recovery
        # renames the asset under a _b suffix, leaving a superseded graph to be
        # clicked by mistake.
        # Call syntax, not bare names: the script's own docstring explains the
        # trap by naming the two functions.
        assert "delete_asset(" not in script
        assert "create_asset(" not in script
        assert "duplicate_asset(" not in script
        assert "save_asset(" in script

    def test_it_finds_the_export_node_by_mesh_name(self, script):
        assert "PVExportSettings" in script
        assert "SK_one" in script
        # asset_name is the property that does NOT exist -- it was the original
        # bug, and naming it here keeps it from creeping back.
        assert "asset_name" not in script

    def test_it_walks_back_to_the_distributor(self, script):
        assert "PVFoliageDistributorSettings" in script
        assert "input_pins" in script

    def test_it_reads_the_mesh_name_off_the_nested_struct(self, script):
        # PVExportSettings has no mesh_name; it lives on the nested
        # export_settings struct. Reading it off the node raises, which matches
        # zero export nodes and fails every retune. Found in a live editor.
        assert 'get_editor_property("export_settings")' in script
        assert 'get_editor_property("mesh_name")' in script

    def test_it_writes_the_struct_chain_back(self, script):
        # UE Python hands back structs BY VALUE, so setting a field mutates a
        # copy. Without these assignments the density change is silently
        # discarded -- and a read-back against the same copy still reports
        # success, which is the exact failure this project keeps hitting.
        assert 'parametric.set_editor_property("spacing_settings", spacing)' in script
        assert (
            'distributor.set_editor_property("parametric_settings", parametric)'
            in script
        )

    def test_it_verifies_by_rereading_from_the_node(self, script):
        # Not from the local copy that was just written to.
        assert "fresh = (distributor.get_editor_property" in script
        assert "did not take" in script

    def test_it_fails_loudly(self, script):
        assert "raise RuntimeError" in script


class TestPlanEndToEnd:
    def test_it_plans_every_shipped_tree(self, tmp_path, forest_root):
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        assert plan.chain_count == 27
        assert plan.skipped == ()
        assert plan.script is not None
        assert plan.manifest is not None
        assert plan.retune_script is not None

    def test_it_writes_a_gallery_script_per_species(self, tmp_path, forest_root):
        # The galleries come with every plan, not from a one-off command run.
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        names = [p.name for p in plan.gallery_scripts]
        assert names and all(p.is_file() for p in plan.gallery_scripts)
        graphs = json.loads(plan.manifest.read_text())["graphs"]
        species = {m["species"] for g in graphs for m in g["meshes"]}
        for sp in species:
            assert any(n.startswith(f"growpy_pve_gallery_{sp}") for n in names)

    def test_the_densities_are_the_calibrated_ones(self, tmp_path, forest_root):
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        built = {
            c.mesh_name: c.distributor.branch_density
            for g in plan.graphs
            for c in g.chains
        }
        assert built["SK_EuropeanBeech_r20_h15m"] == 95
        assert built["SK_SilverFir_r20_h25m"] == 86
        assert built["SK_SilverFir_r05_h25m"] == 158

    def test_each_species_relative_start_travels_with_its_densities(
        self, tmp_path, forest_root
    ):
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        starts = {
            c.mesh_name.split("_")[1]: c.distributor.relative_start
            for g in plan.graphs
            for c in g.chains
        }
        assert starts["EuropeanBeech"] == 0.4
        assert starts["SilverFir"] == 0.0

    def test_bark_y_scale_follows_the_texture_aspect(self, tmp_path, forest_root):
        # PVE maps the trunk square in world space, so a W x H bark keeps its
        # aspect only at YScale = W / H. Fir pins 0.5 (= its 1024 x 2048, and
        # the 2048 x 4096 Megascans tile it takes since 2026-11-12);
        # beech has no pin and takes 1024 / 4096 from beech_60_bark.jpg --
        # the owner saw it squashed at the native 1.0 (2026-09-16).
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        by_species = {g.graph_name.split("_")[1]: g.bark_y_scale for g in plan.graphs}
        assert by_species["SilverFir"] == 0.5
        assert by_species["EuropeanBeech"] == pytest.approx(0.25)

    def test_bark_aspect_is_width_over_height_and_tolerates_a_missing_file(
        self, tmp_path
    ):
        from PIL import Image

        from growpy.io.unreal.pve_graph_plan import bark_aspect_y_scale

        tall = tmp_path / "tall.png"
        Image.new("RGB", (16, 64)).save(tall)
        assert bark_aspect_y_scale(tall) == pytest.approx(0.25)
        assert bark_aspect_y_scale(tmp_path / "absent.png") is None

    def test_the_asset_script_names_each_species_bark_master(
        self, tmp_path, forest_root
    ):
        # 2026-11-19 (decision (a)): the plan wrote PVE's MA_Foliage_Trees as the
        # bark master of every species; each species now carries the calibration's.
        trunk_dbh = "/Game/00_XRFF/30_Forest/TreeLibrary/Materials/MA_Foliage_Trees_TrunkDBH"
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        script = plan.asset_script.read_text(encoding="utf-8")
        species = script.split("'species': [", 1)[1]
        assert species.count(f"'bark_master_material': '{trunk_dbh}'") == 2
        assert "'allow_bark_reparent': False" in script
        allowed = plan_pve_graphs(
            tmp_path / "allow",
            forest_root,
            content_root="/Game/PVE_Test",
            allow_bark_reparent=True,
        )
        text = allowed.asset_script.read_text(encoding="utf-8")
        assert "'allow_bark_reparent': True" in text

    def test_every_chain_carries_grove_bark_wraps(self, tmp_path, forest_root):
        # 2026-10-07: the fixture's stub skeletons cannot be read, so each
        # chain takes the fallback every real catalog tree measured.
        # A tile pair (beech since release 1.1, silver fir since 2026-12-04) carries bark setups
        # instead of wraps; no fixture species is left on the fallback, so it may be empty.
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        wraps = {c.bark_wraps for g in plan.graphs for c in g.chains if not c.bark_setups}
        assert wraps <= {(3, 1)}
        assert all(c.bark_wraps == () for g in plan.graphs for c in g.chains if c.bark_setups)

    def test_the_measured_twig_pose_travels_with_the_densities(
        self, tmp_path, forest_root
    ):
        # Session 7 (2026-09-14): the pose was measured on probe prisms and
        # judged inside the crown; a plan that dropped it would export sprays
        # standing on their tips again while every density looked right.
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        by_species = {
            c.mesh_name.split("_")[1]: c.distributor
            for g in plan.graphs
            for c in g.chains
        }
        fir, beech = by_species["SilverFir"], by_species["EuropeanBeech"]
        # owner C1 (2026-11-12): fir carries the spruce profile, random roll, no aim
        assert (fir.axil_angle, beech.axil_angle) == (45.0, 40.0)
        assert [(j.mode, j.degrees) for j in fir.jitter] == [("ROLL", 180.0)]
        assert fir.aim is None and fir.face is None
        assert [(j.mode, j.degrees) for j in beech.jitter] == [
            ("PITCH", 20.0),
            ("ROLL", 12.0),
            ("YAW", 8.0),
        ]
        for spec in (fir, beech):
            assert spec.phyllotaxy_formation == "DISTICHOUS"
            assert spec.reset_phyllotaxy and spec.single_bud_tip
            assert spec.auto_align_end
            assert spec.axil_angle_ramp == (1.0, 1.0)
        assert beech.aim is not None and beech.aim.dual
        assert beech.aim.blend_attribute == "WORLD_UP_DOT"
        assert beech.face is not None and beech.face.affect_tip

    def test_graphs_voxelize_by_default(self, tmp_path, forest_root):
        # VOXELIZE is the owner's ask. It was blamed for bare exports on
        # 2026-09-16; the real cause was the unsaved SKM_ palette parts, and
        # the 2026-09-17 probe showed Voxelize keeps every leaf. NONE stays
        # available for iterating on densities.
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        assert all(g.nanite_shape_preservation == "VOXELIZE" for g in plan.graphs)

    def test_none_is_still_reachable_for_iteration(self, tmp_path, forest_root):
        plan = plan_pve_graphs(
            tmp_path,
            forest_root,
            content_root="/Game/PVE_Test",
            nanite_shape_preservation="NONE",
        )
        assert all(g.nanite_shape_preservation == "NONE" for g in plan.graphs)

    def test_the_h05_tier_ships_sapling_wind_and_the_rest_tree_wind(
        self, tmp_path, forest_root
    ):
        # XRFF-461 (2026-09-15). The Export node's constructor pre-fills the
        # tree preset on every node, saplings included; the plan is where the
        # tier is known, so the plan is where the split is applied.
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        by_tree = {c.mesh_name: c.wind_settings for g in plan.graphs for c in g.chains}
        assert by_tree["SK_SilverFir_r08_h05m"] == DEFAULT_SAPLING_WIND_SETTINGS
        assert by_tree["SK_EuropeanBeech_r20_h05m"] == DEFAULT_SAPLING_WIND_SETTINGS
        assert by_tree["SK_EuropeanBeech_r08_h10m"] == DEFAULT_TREE_WIND_SETTINGS
        assert by_tree["SK_SilverFir_r20_h25m"] == DEFAULT_TREE_WIND_SETTINGS
        tiers = {name.rsplit("_", 1)[1] for name in by_tree}
        assert tiers == {"h05m", "h10m", "h15m", "h25m"}
        for name, asset in by_tree.items():
            expected = (
                DEFAULT_SAPLING_WIND_SETTINGS
                if name.endswith("_h05m")
                else DEFAULT_TREE_WIND_SETTINGS
            )
            assert asset == expected, name

    def test_the_profile_pin_comes_from_the_calibration(self, tmp_path, forest_root):
        # Half a contract each: the pin and profile_mean must agree, and
        # nothing in the engine checks that they do.
        calibration = load_pve_calibration()
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        assert all(g.profile_pin == calibration.profile_pin for g in plan.graphs)

    def test_an_uncalibrated_species_is_skipped_and_reported(
        self, tmp_path, forest_root
    ):
        # Authoring a chain at a plausible-looking density would export a tree
        # carrying the wrong leaf area, visible only by measuring it.
        directory = forest_root / "wild_cherry" / "r05"
        directory.mkdir(parents=True)
        (directory / "Wild_Cherry_r05_h10m_d10cm_growth_data.json").write_text("{}")

        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        assert plan.chain_count == 27
        assert any("wild_cherry" in line for line in plan.skipped)

    def test_both_halves_land_in_one_place(self, tmp_path, forest_root):
        """The palette import and the graph authoring are two halves of one
        job, so they are emitted together rather than one being a separate CLI
        someone has to know about."""
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        assert plan.asset_script is not None
        assert plan.asset_script.parent == plan.script.parent
        assert plan.asset_script.is_file()

    def test_the_asset_script_covers_only_the_species_the_run_produced(
        self, tmp_path, forest_root
    ):
        # Not every calibrated species -- the palette a graph names is the
        # palette that graph needs.
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        text = plan.asset_script.read_text(encoding="utf-8")
        assert "european_beech" in text
        assert "silver_fir" in text
        assert "wild_cherry" not in text

    def test_the_graph_script_refuses_to_build_without_the_palette(
        self, tmp_path, forest_root
    ):
        # Run order is enforced, not documented: a graph names its palette and
        # bark by Content Browser path, and a half-authored graph left behind
        # after a mid-build failure is an asset to be clicked by mistake.
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        text = plan.script.read_text(encoding="utf-8")
        assert "def preflight()" in text
        assert "growpy_pve_assets.py" in text
        assert text.index("\npreflight()") < text.index("tools.create_asset")

    def test_the_palette_the_graph_names_is_the_palette_the_assets_import(
        self, tmp_path, forest_root
    ):
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        graph_text = plan.script.read_text(encoding="utf-8")
        asset_text = plan.asset_script.read_text(encoding="utf-8")
        # whatever palette the species wears (flat twigs, or compounds since 1.2 beech)
        foliage = r"/Game/PVE_Test/Twigs/[\w/]+/StaticMeshes/SM_\w+"
        meshes = set(re.findall(foliage, graph_text))
        assert meshes
        assert all(mesh in asset_text for mesh in meshes)

    def test_an_empty_export_authors_nothing(self, tmp_path):
        plan = plan_pve_graphs(tmp_path, tmp_path / "absent")
        assert plan.graphs == ()
        assert plan.script is None
        assert plan.asset_script is None

    def test_the_generated_script_carries_every_mesh(self, tmp_path, forest_root):
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        text = plan.script.read_text(encoding="utf-8")
        for graph in plan.graphs:
            for chain in graph.chains:
                assert f"'mesh_name': '{chain.mesh_name}'" in text

    def test_the_manifest_and_the_script_agree(self, tmp_path, forest_root):
        plan = plan_pve_graphs(tmp_path, forest_root, content_root="/Game/PVE_Test")
        data = json.loads(plan.manifest.read_text())
        assert data["expected_mesh_count"] == plan.chain_count

    def test_static_twins_land_per_species_beside_the_catalog(
        self, tmp_path, forest_root
    ):
        root = "/Game/PVE_Test"
        off = plan_pve_graphs(tmp_path / "off", forest_root, content_root=root)
        assert all(g.static_export_folder is None for g in off.graphs)
        on = plan_pve_graphs(
            tmp_path / "on", forest_root, content_root=root, static_twins=True
        )
        assert on.graphs
        for graph in on.graphs:
            species = graph.export_folder.rsplit("/", 1)[1]
            assert graph.export_folder == f"{root}/Trees/{species}"
            assert graph.static_export_folder == f"{root}/TreesStatic/{species}"


class TestPipelineWiring:
    def test_the_new_route_is_off_by_default(self):
        from growpy.config.core import GrowPyConfig

        assert GrowPyConfig().unreal_generate_pve_graphs is False

    def test_it_is_not_the_deprecated_preset_flag(self):
        # generate_pve_presets drives the Preset Loader node, which UE 5.8
        # deprecated to a no-op; its own note warns against repurposing it.
        from growpy.config.core import GrowPyConfig

        config = GrowPyConfig()
        assert config.unreal_generate_pve_presets is not (
            config.unreal_generate_pve_graphs
        )

    def test_the_flag_reads_from_toml(self, tmp_path):
        from growpy.config.core import GrowPyConfig

        toml = tmp_path / "growpy.toml"
        toml.write_bytes(
            b"[unreal]\ngenerate_pve_graphs = true\npve_triangle_cap = 2.5e8\n"
        )
        config = GrowPyConfig.from_toml(toml, set_as_global=False)
        assert config.unreal_generate_pve_graphs is True
        assert config.unreal_pve_triangle_cap == 2.5e8
        assert config.unreal_pve_static_twins is False

    def test_static_twins_read_from_toml(self, tmp_path):
        from growpy.config.core import GrowPyConfig

        toml = tmp_path / "growpy.toml"
        toml.write_bytes(b"[unreal]\npve_static_twins = true\n")
        config = GrowPyConfig.from_toml(toml, set_as_global=False)
        assert config.unreal_pve_static_twins is True

    def test_a_nonpositive_cap_is_refused(self, tmp_path):
        from growpy.config.core import GrowPyConfig

        toml = tmp_path / "growpy.toml"
        toml.write_bytes(b"[unreal]\npve_triangle_cap = 0\n")
        with pytest.raises(ValueError, match="pve_triangle_cap"):
            GrowPyConfig.from_toml(toml, set_as_global=False)

    def test_script_generation_calls_the_new_planner(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "io/unreal/script_generation.py"
        ).read_text(encoding="utf-8")
        assert "plan_pve_graphs" in source
        assert "unreal_generate_pve_graphs" in source



def _floor_tree() -> dict:
    """A 10 m tree with every attribute the crown-floor prune reads: a low limb
    wholly under 3 m, a high limb with a twig; limbs 10 mm, twig 4 mm thick."""
    positions, radii, gens = [], [], []

    def run(pts, r, g):
        out = []
        for x, y in pts:
            positions.append([x, y, 0.0])
            radii.append([r, 0.0])
            gens.append([g])
            out.append(len(positions) - 1)
        return out

    trunk = run([(0.0, float(i)) for i in range(11)], 0.06, 1)
    low = [trunk[1]] + run([(0.5, 1.2), (1.0, 1.5), (1.5, 1.8)], 0.005, 2)
    high = [trunk[5]] + run([(0.8, 5.8), (1.6, 6.8), (2.4, 7.8)], 0.005, 2)
    twig = [high[2]] + run([(2.0, 7.2), (2.4, 7.6)], 0.002, 3)
    branches = [trunk, low, high, twig]
    chains = [[0], [0, 1], [0, 1], [0, 1, 3]]
    n = len(branches)

    def attr(values):
        return {"values": values}

    return {
        "points": {
            "positions": positions,
            "attributes": {
                "budLateralMeristem": attr(radii),
                "budDevelopment": attr(gens),
            },
        },
        "primitives": {
            "points": branches,
            "attributes": {
                "parents": attr(chains),
                "children": attr([[2, 3], [], [4], []]),
                "branchNumber": attr(list(range(1, n + 1))),
                "branchSourceBudNumber": attr([0] * n),
                "branchParentNumber": attr([0, 1, 1, 3]),
                "branchHierarchyNumber": attr([len(c) for c in chains]),
                "plantNumber": attr([1] * n),
            },
        },
    }


def _skeleton(tmp_path, limb_radius: float, twig_radius: float = 0.005) -> Path:
    """Trunk (r 0.20 at the base) + two gen-2 limbs + one gen-3 twig each.

    Every side branch starts on its parent's point, which carries the parent's
    radius -- the trap that made spruce limbs look half as thick as the trunk.
    """
    positions, radii, gens, branches = [], [], [], []

    def point(x, y, r, g):
        positions.append([x, y, 0.0])
        radii.append([r, 0.0])
        gens.append([g])
        return len(positions) - 1

    trunk = [point(0.0, float(i), 0.20 - 0.015 * i, 1) for i in range(10)]
    branches.append((trunk, 0, 1))
    for n, at in enumerate((3, 5)):
        limb = [trunk[at]] + [
            point(0.5 * j, at + 0.2 * j, limb_radius, 2) for j in range(1, 4)
        ]
        branches.append((limb, 1, 2 + n))
        twig = [limb[2]] + [
            point(1.0, at + 0.4 + 0.1 * j, twig_radius, 3) for j in (1, 2)
        ]
        branches.append((twig, 2 + n, 4 + n))
    path = tmp_path / "Test_r08_h10m_d40cm_growth_data.json"
    path.write_text(
        json.dumps(
            {
                "points": {
                    "positions": positions,
                    "attributes": {
                        "budLateralMeristem": {"values": radii},
                        "budDevelopment": {"values": gens},
                    },
                },
                "primitives": {
                    "points": [b[0] for b in branches],
                    "attributes": {
                        "branchParentNumber": {"values": [b[1] for b in branches]},
                        "branchNumber": {"values": [b[2] for b in branches]},
                    },
                },
            }
        )
    )
    return path


class TestBarkWraps:
    """Grove's ``texture_repeat`` rule ported onto PVE's per-generation X Range."""

    def test_thin_branches_wrap_once_whatever_their_attach_point_says(
        self, tmp_path
    ):
        from growpy.io.unreal.pve_graph_plan import bark_wraps_by_generation

        # Limbs at 0.02 of a 0.20 trunk: 3 x 0.1 rounds to 0 -> 1. Read off
        # the attach point (0.155 / 0.125) they would have come out 2.
        assert bark_wraps_by_generation(_skeleton(tmp_path, 0.02)) == (3, 1)

    def test_a_limb_near_the_trunk_size_keeps_more_wraps(self, tmp_path):
        from growpy.io.unreal.pve_graph_plan import bark_wraps_by_generation

        # 3 x 0.12 / 0.20 = 1.8 -> 2 for the limbs, the twigs fall to 1.
        assert bark_wraps_by_generation(_skeleton(tmp_path, 0.12)) == (3, 2, 1)
        assert bark_wraps_by_generation(_skeleton(tmp_path, 0.12), 5) == (5, 3, 1)

    def test_an_unreadable_skeleton_falls_back(self, tmp_path):
        from growpy.io.unreal.pve_graph_plan import bark_wraps_by_generation

        stub = tmp_path / "stub.json"
        stub.write_text("{}")
        assert bark_wraps_by_generation(stub) == (3, 1)
        assert bark_wraps_by_generation(stub, 1) == (1,)


class TestBarkTilePair:
    """XRFF-679: a trunk tile and a branch tile, wrapped at their real size."""

    TILES = {"trunk_tile": (0.5, 1.0), "branch_tile": (0.3, 0.6), "grove": None}

    def _setups(self, path, trunk="trunk_tile", branch="branch_tile"):
        from growpy.io.unreal.pve_graph_plan import bark_tile_pair_setups

        return bark_tile_pair_setups(
            path, trunk, branch, self.TILES, "MI_trunk", "MI_branch", 3, 0.25
        )

    def test_each_generation_wraps_its_tile_at_its_base_circumference(self, tmp_path):
        # trunk 2 pi 0.20 / 0.5 = 2.51 -> 3; limbs 2 pi 0.12 / 0.3 = 2.51 -> 3;
        # twigs 2 pi 0.005 / 0.3 -> 1, which ends the list.
        setups = self._setups(_skeleton(tmp_path, 0.12))
        assert [(s.material, s.u_range, s.y_scale) for s in setups] == [
            ("MI_trunk", (0.0, 3.0), 0.5),
            ("MI_branch", (0.0, 3.0), 0.5),
            ("MI_branch", (0.0, 1.0), 0.5),
        ]

    def test_an_atlas_trunk_keeps_its_strip(self, tmp_path):
        from growpy.config.pve_calibration import BarkAtlasStrip

        strip = BarkAtlasStrip("MI_atlas", (0.003785, 0.710256), 0.8)
        setups = self._setups(_skeleton(tmp_path, 0.02), trunk=strip)
        assert (setups[0].u_range, setups[0].y_scale) == ((0.003785, 0.710256), 0.8)
        assert [(s.material, s.u_range) for s in setups[1:]] == [
            ("MI_branch", (0.0, 1.0))
        ]

    def test_a_grove_wraps_source_falls_back_to_the_grove_ratio(self, tmp_path):
        # limbs 3 x 0.12 / 0.20 = 1.8 -> 2, twigs -> 1; the Grove texture aspect.
        setups = self._setups(_skeleton(tmp_path, 0.12), branch="grove")
        assert [(s.u_range[1], s.y_scale) for s in setups[1:]] == [
            (2.0, 0.25),
            (1.0, 0.25),
        ]

    def test_an_unknown_source_or_unreadable_skeleton_is_an_error(self, tmp_path):
        with pytest.raises(KeyError, match="intake catalog"):
            self._setups(_skeleton(tmp_path, 0.12), branch="nope")
        stub = tmp_path / "stub.json"
        stub.write_text("{}")
        with pytest.raises((KeyError, ValueError)):
            self._setups(stub)

    def test_intake_tiles_reads_sizes_and_grove_wraps(self, tmp_path):
        from growpy.io.unreal.pve_graph_plan import intake_tiles

        catalog = tmp_path / "catalog.toml"
        catalog.write_text(
            "[materials.a]\ntile_size_m = [1.0, 2.0]\n"
            '[materials.b]\ntile_size_m = "grove-wraps"\n',
            encoding="utf-8",
        )
        assert intake_tiles(catalog) == {"a": (1.0, 2.0), "b": None}


class TestTrunkBark:
    """Generation 0's bark: young wins, else the bark zone class, else the trunk."""

    RANGES = {"y": (0.0, 20.0)}

    @staticmethod
    def _cal(**kwargs):
        from growpy.config.pve_calibration import SpeciesCalibration

        return SpeciesCalibration(
            species="x",
            relative_start=0.4,
            fraction=0.06,
            prototype_leaf_area_m2=None,
            palette_flat_mean_triangles=None,
            history_relative_start=0.0,
            trees={},
            bark_trunk_source="t",
            bark_branch_source="b",
            **kwargs,
        )

    ZONE = {
        "bark_upper_source": "u",
        "bark_blend_height_by_height": ((20.0, 2.0), (30.0, 1.5)),
    }

    def test_a_normal_tree_reads_its_height_class_zone(self):
        from growpy.io.unreal.pve_graph_plan import trunk_bark

        got = trunk_bark(self._cal(**self.ZONE), "/G/MI_x_bark", "r10_h25m", 40.0, {})
        assert got == (
            "t",
            "/G/MI_x_bark_zone_h25",
            {"material": "/G/MI_x_bark_zone_h25", "stage_m": 25, "blend_height": 1.75},
        )
        assert trunk_bark(self._cal(**self.ZONE), "M", "r07_h05m", 4.0, {})[1] == (
            "M_zone_h05"
        )

    def test_young_bark_wins_over_the_zone(self):
        from growpy.io.unreal.pve_graph_plan import trunk_bark

        cal = self._cal(bark_young_source="y", **self.ZONE)
        assert trunk_bark(cal, "M", "r10_h10m", 12.0, self.RANGES) == (
            "y",
            "M_young",
            None,
        )
        assert trunk_bark(cal, "M", "r10_h30m", 35.0, self.RANGES)[1] == "M_zone_h30"

    def test_a_species_without_a_zone_keeps_its_trunk_bark(self):
        from growpy.io.unreal.pve_graph_plan import trunk_bark

        assert trunk_bark(self._cal(), "M", "r10_h25m", 40.0, {}) == ("t", "M", None)

    def test_the_plan_builds_a_zone_instance_per_height_class_of_the_pine(
        self, tmp_path
    ):
        (tmp_path / "skeleton").mkdir()
        skeleton = _skeleton(tmp_path / "skeleton", 0.08).read_text(encoding="utf-8")
        root = tmp_path / "forest" / "scots_pine" / "r10"
        root.mkdir(parents=True)
        for h in ("h20m", "h30m"):
            name = f"Scots_Pine_r10_{h}_d40cm_d100_growth_data.json"
            (root / name).write_text(skeleton, encoding="utf-8")
        # the shipped pine zone (owner 2026-11-19, BZ150 with our orange), in an
        # uncarved copy (the stub skeleton has no meristem data)
        shipped = Path("config/pve_calibration.toml").read_text(encoding="utf-8")
        zone = (
            'scots_pine = { trunk = "fab_pine_bark_plated", '
            'branch = "fab_pine_bark_orange_branch", '
            'upper = "fab_pine_bark_orange_branch", '
            "blend_height_by_height = [[20.0, 2.0], [30.0, 1.5]]"
        )
        assert zone in shipped
        cal = tmp_path / "pve_calibration.toml"
        cal.write_text(shipped.replace("carve_trim = 0.15", "carve_trim = 0.0"))
        plan = plan_pve_graphs(
            tmp_path / "out", tmp_path / "forest", calibration_path=cal
        )
        trunks = {
            c.mesh_name: c.bark_setups[0].material.rsplit("/", 1)[1]
            for g in plan.graphs
            for c in g.chains
        }
        assert trunks == {
            "SK_ScotsPine_r10_h20m": "MI_scots_pine_bark_zone_h20",
            "SK_ScotsPine_r10_h30m": "MI_scots_pine_bark_zone_h30",
        }
        script = plan.asset_script.read_text(encoding="utf-8")
        assert "'bark_zone_heights': [[20, 2.0], [30, 1.5]]" in script
        manifest = plan.manifest.read_text(encoding="utf-8")
        assert "bark_zone" in manifest and "MI_scots_pine_bark_zone_h30" in manifest


class TestCrownBase:
    """E124: the plan gives each pine chain its crown base for the Manual Edit node."""

    RAMP = "crown_base_by_height = [[10.0, 1.0], [20.0, 4.0], [30.0, 9.0]]\n"

    @staticmethod
    def _plan(tmp_path, species_block_extra):
        (tmp_path / "skeleton").mkdir()
        skeleton = _skeleton(tmp_path / "skeleton", 0.08).read_text(encoding="utf-8")
        root = tmp_path / "forest" / "scots_pine" / "r10"
        root.mkdir(parents=True)
        for h in ("h05m", "h15m", "h30m"):
            name = f"Scots_Pine_r10_{h}_d30cm_d100_growth_data.json"
            (root / name).write_text(skeleton, encoding="utf-8")
        shipped = Path("config/pve_calibration.toml").read_text(encoding="utf-8")
        # test-local: drop the shipped pine crown base (pine 1.2) before adding the ramp
        shipped = re.sub(r"(?m)^crown_base_(by_height|max_share) = .*\n", "", shipped)
        block = "[pve_calibration.species.scots_pine]\n"
        assert block in shipped
        # test-local, uncarved (the stub skeleton has no meristem data)
        cal = tmp_path / "pve_calibration.toml"
        cal.write_text(
            shipped.replace(block, block + species_block_extra).replace(
                "carve_trim = 0.15", "carve_trim = 0.0"
            )
        )
        return plan_pve_graphs(
            tmp_path / "out", tmp_path / "forest", calibration_path=cal
        )

    def test_each_chain_and_the_manifest_carry_the_crown_base(self, tmp_path):
        plan = self._plan(tmp_path, self.RAMP)
        got = {
            c.mesh_name: (
                c.crown_base.stage_m,
                c.crown_base.height_m,
                c.crown_base.max_share,
                c.crown_base.node,
            )
            for g in plan.graphs
            for c in g.chains
        }
        assert got == {
            "SK_ScotsPine_r10_h05m": (5, 1.0, 0.3, "XRFF_CrownBase_r10_h05m"),
            "SK_ScotsPine_r10_h15m": (15, 2.5, 0.3, "XRFF_CrownBase_r10_h15m"),
            "SK_ScotsPine_r10_h30m": (30, 9.0, 0.3, "XRFF_CrownBase_r10_h30m"),
        }
        manifest = json.loads(plan.manifest.read_text(encoding="utf-8"))
        meshes = {m["mesh_name"]: m for g in manifest["graphs"] for m in g["meshes"]}
        assert meshes["SK_ScotsPine_r10_h15m"]["crown_base"] == {
            "stage_m": 15,
            "height_m": 2.5,
            "max_share": 0.3,
            "node": "XRFF_CrownBase_r10_h15m",
        }
        body = plan.script.read_text(encoding="utf-8")
        assert "'node': 'XRFF_CrownBase_r10_h15m'" in body

    def test_a_species_without_the_key_gets_no_node(self, tmp_path):
        plan = self._plan(tmp_path, "")
        assert all(c.crown_base is None for g in plan.graphs for c in g.chains)
        manifest = json.loads(plan.manifest.read_text(encoding="utf-8"))
        assert all(
            m["crown_base"] is None for g in manifest["graphs"] for m in g["meshes"]
        )


class TestFullnessByHeight:
    """E119 (a): the ramp scales a young tree's leaf target, not an old one's."""

    @staticmethod
    def _targets(tmp_path, label, ramp_line):
        root = tmp_path / label / "forest" / "douglas_fir" / "r10"
        root.mkdir(parents=True)
        (tmp_path / label / "skeleton").mkdir()
        skeleton = _skeleton(tmp_path / label / "skeleton", 0.08).read_text(
            encoding="utf-8"
        )
        for h in ("h10m", "h30m"):
            name = f"Douglas_Fir_r10_{h}_d30cm_d100_growth_data.json"
            (root / name).write_text(skeleton, encoding="utf-8")
        shipped = Path("config/pve_calibration.toml").read_text(encoding="utf-8")
        shipped = re.sub(r"(?m)^fullness_by_height = .*$", "", shipped)
        # test-local: ramp or not regardless of the shipped line; uncarved stub
        block = "[pve_calibration.species.douglas_fir]\n"
        assert block in shipped
        cal = tmp_path / label / "pve_calibration.toml"
        cal.write_text(
            shipped.replace(block, block + ramp_line).replace(
                "carve_trim = 0.15", "carve_trim = 0.0"
            )
        )
        plan = plan_pve_graphs(
            tmp_path / label / "out", tmp_path / label / "forest", calibration_path=cal
        )
        found = {}

        def walk(node):
            if isinstance(node, dict):
                if "tree_id" in node and "target_m2" in node:
                    found[node["tree_id"]] = (node["target_m2"], node["fullness"])
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)

        walk(json.loads(plan.manifest.read_text(encoding="utf-8")))
        return found

    def test_a_young_tree_triples_and_an_old_one_holds(self, tmp_path):
        flat = self._targets(tmp_path, "flat", "")
        ramp = self._targets(
            tmp_path, "ramp", "fullness_by_height = [[20.0, 3.6], [25.0, 1.2]]\n"
        )
        assert flat["r10_h10m"][1] == flat["r10_h30m"][1] == 1.2
        assert ramp["r10_h10m"][1] == 3.6
        assert ramp["r10_h10m"][0] == pytest.approx(3 * flat["r10_h10m"][0], rel=1e-3)
        assert ramp["r10_h30m"] == flat["r10_h30m"]


class TestStepBaseScale:
    """XRFF-681: large twigs put small trees on the one-per-branch floor."""

    @staticmethod
    def _solve(threshold_scale: float):
        # density falls as the base scale grows: 100 at 1.0, ~11 at 3.0
        def solve(spec):
            return dataclasses.make_dataclass("S", ["density"])(
                max(1, int(100 / spec.base_scale**2))
            )

        return solve

    def test_a_dense_tree_keeps_its_scale(self):
        from growpy.io.unreal.pve_graph_builder import DistributorSpec
        from growpy.io.unreal.pve_graph_plan import _step_base_scale

        base = DistributorSpec(branch_density=1, base_scale=3.0)
        solved, out = _step_base_scale(self._solve(0), base, min_density=10)
        assert out.base_scale == 3.0 and solved.density == 11

    def test_a_tree_on_the_floor_steps_down_until_it_is_off_it(self):
        from growpy.io.unreal.pve_graph_builder import DistributorSpec
        from growpy.io.unreal.pve_graph_plan import _step_base_scale

        base = DistributorSpec(branch_density=1, base_scale=3.0)
        solved, out = _step_base_scale(self._solve(0), base, min_density=40)
        assert solved.density >= 40 and 1.0 <= out.base_scale < 3.0

    def test_it_never_goes_below_one_and_zero_switches_it_off(self):
        from growpy.io.unreal.pve_graph_builder import DistributorSpec
        from growpy.io.unreal.pve_graph_plan import _step_base_scale

        base = DistributorSpec(branch_density=1, base_scale=3.0)
        _, floor = _step_base_scale(self._solve(0), base, min_density=1000)
        assert floor.base_scale == 1.0
        _, off = _step_base_scale(self._solve(0), base, min_density=0)
        assert off.base_scale == 3.0

    def test_a_lower_min_scale_lets_a_floored_tree_shrink_further(self):
        # XRFF-686: young Douglas fir still sits on the floor at 1.0
        from growpy.io.unreal.pve_graph_builder import DistributorSpec
        from growpy.io.unreal.pve_graph_plan import _step_base_scale

        base = DistributorSpec(branch_density=1, base_scale=1.5)
        solved, out = _step_base_scale(
            self._solve(0), base, min_density=150, min_scale=0.7
        )
        assert 0.7 <= out.base_scale < 1.0 and solved.density >= 150
