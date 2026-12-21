"""Tests for growpy.config.pve_calibration and the tracked calibration file.

Half of these guard the *data* rather than the code: the fifteen densities in
``config/pve_calibration.toml`` each cost an Export click in the live editor, so
a silent edit to them is the expensive failure this file exists to catch.
"""

from __future__ import annotations

import dataclasses
import re
import tomllib
from pathlib import Path

import pytest

from growpy.config.pve_calibration import (
    LadderSpec,
    PVECalibration,
    SpeciesCalibration,
    TreeCalibration,
    TwigJitter,
    TwigPose,
    WindPresets,
    _ladder,
    _pose,
    _with_bark_source,
    load_pve_calibration,
)
from growpy.io.unreal.pve_graph_builder import (
    DistributorSpec,
    FoliageVectorSpec,
    PVEGraphSpec,
    TreeChainSpec,
    generate_pve_graph_builder_script,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR = REPO_ROOT / "config"
CALIBRATION_TOML = CONFIG_DIR / "pve_calibration.toml"

# What was exported on 2026-09-11 and verified against Forrester, with the three
# fir h05 trees re-solved one density step up and re-measured on 2026-09-15
# (XRFF-462: 20/19/20 -> 21/22/23). Restated here
# rather than read from the file so an edit to either has to be deliberate.
SHIPPED_DENSITIES = {
    "european_beech": {
        "r05_h05m": 8,
        "r05_h10m": 17,
        "r05_h15m": 40,
        "r10_h05m": 10,
        "r10_h10m": 29,
        "r10_h15m": 66,
        "r20_h05m": 12,
        "r20_h10m": 39,
        "r20_h15m": 95,
    },
    "silver_fir": {
        "r05_h05m": 21,
        "r05_h25m": 158,
        "r10_h05m": 22,
        "r10_h25m": 133,
        "r20_h05m": 23,
        "r20_h25m": 86,
    },
}

# The r08/r16 trees, solved OFFLINE with the validated distributor model
# against Forrester and not yet measured by an Export click. Beech: the
# 2026-09-14 run. Fir: the run as REGENERATED 2026-09-15 by the surround
# sweep, solved for the Scale-graded ladder (XRFF-412: main layer gen >= 2
# plus one apex spray, so build_instances = main + 1).
OFFLINE_R08_R16_DENSITIES = {
    "european_beech": {
        "r08_h05m": 10,
        "r08_h10m": 24,
        "r08_h15m": 59,
        "r16_h05m": 11,
        "r16_h10m": 36,
        "r16_h15m": 96,
    },
    "silver_fir": {
        "r08_h05m": 19,
        "r08_h10m": 30,
        "r08_h15m": 47,
        "r16_h05m": 20,
        "r16_h10m": 29,
        "r16_h15m": 46,
    },
}

# What the ladder solve of 2026-09-15 placed on the six fir trees: (main
# instances + 1 apex, expected leaf area per instance under the grading).
FIR_LADDER_BUILDS = {
    "r08_h05m": (270, 0.01944615),
    "r08_h10m": (552, 0.01978260),
    "r08_h15m": (1520, 0.02000940),
    "r16_h05m": (435, 0.02005515),
    "r16_h10m": (837, 0.01923569),
    "r16_h15m": (1908, 0.02047263),
}


@pytest.fixture(scope="module")
def shipped() -> PVECalibration:
    return load_pve_calibration(CALIBRATION_TOML)


def _tree(**kwargs) -> TreeCalibration:
    defaults = {
        "tree_id": "r05_h05m",
        "growth_json": "beech_r05_h05m_f006.json",
        "fraction": 0.06,
        "branches": 321,
        "points": 4093,
        "target_m2": 6.32,
        "target_instances": 399,
        "history": ((17, 394),),
        "history_relative_start": 0.0,
    }
    defaults.update(kwargs)
    return TreeCalibration(**defaults)


def _species(**kwargs) -> SpeciesCalibration:
    defaults = {
        "species": "test_species",
        "relative_start": 0.0,
        "fraction": 0.06,
        "prototype_leaf_area_m2": 0.0158,
        "palette_flat_mean_triangles": 13456.4,
        "history_relative_start": 0.0,
        "trees": {"r05_h05m": _tree()},
    }
    defaults.update(kwargs)
    return SpeciesCalibration(**defaults)


# Owner C1-C4 (2026-11-12): every catalog conifer carries the spruce placement
# profile in its own block, so a conifer on the defaults is one without a block,
# e.g. a future larch.
PROFILE_CONIFERS = ("norway_spruce", "silver_fir", "douglas_fir", "scots_pine")
DERIVED_CONIFER = "european_larch"


class TestShippedCalibration:
    def test_the_file_is_tracked_and_loads(self, shipped):
        assert CALIBRATION_TOML.is_file()
        # spruce has a block since XRFF-681 (2026-11-12): its pose, no measured rows
        # ash has a block since 2026-11-26 (E182): fullness like beech, no measured rows
        # oak has a block since 2026-12-19 (E279): larger twig parts, no measured rows
        # linden has a block since 2026-12-21 (E286): compound parts x1.2, no rows
        assert set(shipped.species) == {
            "european_beech", "common_ash", "european_oak", "small_leaved_linden",
            *PROFILE_CONIFERS,
        }  # fmt: skip
        assert sum(len(s.trees) for s in shipped.species.values()) == 27

    def test_defaults_synthesise_a_species_per_habit(self, shipped):
        # The species without a block build from the defaults, refined by
        # habit; beech and fir keep their own blocks and now build offline.
        conifer = shipped.for_species(DERIVED_CONIFER, habit="conifer")
        broadleaf = shipped.for_species("wild_cherry", habit="broadleaf")
        assert conifer.derived and broadleaf.derived
        for name in PROFILE_CONIFERS:  # C1-C4: spruce profile, default fullness
            cal = shipped.for_species(name, habit="conifer")
            # pine 1.2 (owner 2026-11-19): the MegaPlants parts' AIM_FACE pose
            orient = "AIM_FACE" if name == "scots_pine" else "RANDOM_ROLL"
            assert not cal.derived and cal.pose.orient == orient, name
            # 1.2 B2 (XRFF-686): 0.6 x the 1.1 fullness (spruce/Douglas 2.0, fir/pine 4.0)
            assert cal.fullness == (1.2 if name in ("norway_spruce", "douglas_fir") else 2.4), name
            assert cal.phyllotaxy_formation == "DISTICHOUS", name
        # XRFF-681: spruce left the defaults for its own Greenleaf-style block
        spruce = shipped.for_species("norway_spruce", habit="conifer")
        assert not spruce.derived and spruce.pose.orient == "RANDOM_ROLL"
        assert spruce.fullness == 1.2 and spruce.trees == {}
        assert conifer.trees == {} and broadleaf.trees == {}
        # Broadleaf defaults are round-2 R4 (2026-09-16): x6, outer 15 %, 70 deg.
        assert conifer.fullness == 4.0 and broadleaf.fullness == 6.0
        assert conifer.relative_start == 0.0 and broadleaf.relative_start == 0.85
        assert broadleaf.pose.axil_angle == 70.0
        # Beech keeps its own block beside the R4 defaults: x1.5 since the
        # 2026-09-21 thinning (x2 before), start 0.4; since 2026-11-13 a crown
        # floor only on the two tallest r10 trees (owner: E72 seed 4's shoot clump);
        # 1.2 (2026-11-17) adds the h20-h30 water-sprout floors.
        beech = shipped.for_species("european_beech")
        assert beech.fullness == 1.5 and beech.relative_start == 0.4
        assert beech.crown_floor == {
            "r07_h20m": 0.25, "r07_h25m": 0.25, "r10_h20m": 0.25, "r10_h25m": 0.25,
            "r10_h30m": 0.40, "r10_h35m": 0.40, "r10_h40m": 0.30,
        }  # fmt: skip
        assert beech.crown_floor_for("r07_h40m") == 0.0
        # Ash (owner 2026-11-26, E182): own block, fullness like beech, the rest = broadleaf defaults
        ash = shipped.for_species("common_ash", habit="broadleaf")
        assert not ash.derived and ash.fullness == 1.5
        same = ("bone_reduction_strength", "fullness", "derived", "species")  # per-species fields, not habit fields
        same += tuple(f.name for f in dataclasses.fields(ash) if f.name.startswith("bark_"))
        keep = {n: getattr(broadleaf, n) for n in same}
        assert dataclasses.replace(ash, **keep) == broadleaf
        # Oak (owner 2026-12-19, E279): own block, base scale 3.0, its library leaf
        # area as ceiling (TestMaxLeafArea), the rest = defaults
        oak = shipped.for_species("european_oak", habit="broadleaf")
        assert not oak.derived and oak.pose.base_scale == 3.0
        keep = {n: getattr(broadleaf, n) for n in (*same, "max_leaf_area_m2")}
        keep["pose"] = dataclasses.replace(
            oak.pose,
            base_scale=broadleaf.pose.base_scale,
            min_density=broadleaf.pose.min_density,
        )
        assert dataclasses.replace(oak, **keep) == broadleaf
        # its bark: the English oak atlas strips every library oak graph carries
        # (PVG_EuropeanOak_*, read off the .uasset 2026-12-19), on the library MI
        assert oak.bark_trunk_source is None and oak.bark_y_scale == 1.0
        assert oak.bark_u_ranges == (
            (0.003785, 0.503907), (0.511722, 0.761783), (0.769597, 0.894628)
        )  # fmt: skip
        assert oak.bark_material_source.endswith("/european_oak/MI_european_oak_bark")
        assert broadleaf.crown_floor == {}
        assert conifer.ladder is not None and broadleaf.ladder is not None
        assert broadleaf.pose.jitter and not conifer.pose.jitter
        assert conifer.fraction == 0.06
        for name in ("european_beech", "silver_fir"):
            assert not shipped.for_species(name).derived
            assert shipped.for_species(name).build_from == "offline"

    def test_no_defaults_means_no_synthesis(self, shipped):
        bare = PVECalibration(
            schema_version=shipped.schema_version,
            profile_mean=shipped.profile_mean,
            profile_pin=shipped.profile_pin,
            species=shipped.species,
        )
        with pytest.raises(KeyError, match="no PVE calibration"):
            bare.for_species(DERIVED_CONIFER, habit="conifer")

    @pytest.mark.parametrize("species", sorted(SHIPPED_DENSITIES))
    def test_build_densities_are_the_shipped_ones(self, shipped, species):
        cal = shipped.for_species(species)
        resolved = {t: cal.resolve_density(t).density for t in cal.trees}
        assert resolved == {
            **SHIPPED_DENSITIES[species],
            **OFFLINE_R08_R16_DENSITIES[species],
        }

    def test_beech_runs_on_the_outer_span_and_fir_does_not(self, shipped):
        # Beech adopted relative_start 0.4 to keep leaves off primary limbs;
        # fir could not, because its branch count already exceeds its target.
        assert shipped.for_species("european_beech").relative_start == 0.4
        assert shipped.for_species("silver_fir").relative_start == 0.0

    def test_beech_densities_were_re_solved_not_reused(self, shipped):
        # Its history is at relative_start 0.0 and the species builds at 0.4,
        # so every beech tree must carry an explicit build_density.
        cal = shipped.for_species("european_beech")
        assert cal.history_relative_start == 0.0
        assert all(t.build_density is not None for t in cal.trees.values())
        sources = {t: cal.resolve_density(t).source for t in cal.trees}
        assert {sources[t] for t in SHIPPED_DENSITIES["european_beech"]} == {"offline"}
        # The r08/r16 set was solved offline too, but its one-pair history IS
        # the 0.4 export, so it builds from a measurement.
        assert {sources[t] for t in OFFLINE_R08_R16_DENSITIES["european_beech"]} == {
            "measured"
        }

    def test_fir_builds_from_its_measurements(self, shipped):
        cal = shipped.for_species("silver_fir")
        sources = {t: cal.resolve_density(t).source for t in cal.trees}
        # Five shipped on 2026-09-11 are exported measurements; r20_h25m was
        # finished offline. Of the six r08/r16 ladder trees (solved on the
        # regenerated run -- their 2026-09-14 clicks measured trees that no
        # longer exist) two were clicked on PVG_Ladder_Probe and landed exact.
        assert sources["r20_h25m"] == "offline"
        assert set(sources.values()) == {"measured", "offline"}
        assert sum(1 for s in sources.values() if s == "measured") == 7
        clicked = {"r08_h05m": ((19, 270),), "r08_h15m": ((47, 1520),)}
        for tree_id in OFFLINE_R08_R16_DENSITIES["silver_fir"]:
            tree = cal.tree(tree_id)
            if tree_id in clicked:
                assert sources[tree_id] == "measured", tree_id
                assert tree.history == clicked[tree_id], tree_id
                assert tree.build_instances == tree.history[-1][1], tree_id
            else:
                assert sources[tree_id] == "offline", tree_id
                assert tree.history == (), tree_id

    def test_aggregate_leaf_area_is_what_shipped(self, shipped):
        total = sum(
            cal.leaf_area_m2(tree_id)
            for species, cal in shipped.species.items()
            # spruce: a block, but no measured rows
            for tree_id in SHIPPED_DENSITIES.get(species, {})
        )
        # 815.4 m2 as shipped on 2026-09-11; +7.6 m2 from the three fir h05
        # re-solves of 2026-09-15 (+48, +157, +171 instances at 0.0201 m2).
        assert total == pytest.approx(823.0, abs=0.5)

    def test_the_offline_r08_r16_set_lands_on_its_targets(self, shipped):
        # Solved, not measured: the model that solved them reproduces 13 of 14
        # logged exports exactly, so the aggregate should sit on Forrester
        # until a click says otherwise. Beech 302.5 m2 against 302.0; fir
        # (ladder, per-instance areas) 110.5 against 111.9.
        placed = target = 0.0
        for species, cal in shipped.species.items():
            for tree_id in OFFLINE_R08_R16_DENSITIES.get(species, {}):
                placed += cal.leaf_area_m2(tree_id)
                target += cal.tree(tree_id).target_m2
        assert placed / target == pytest.approx(1.0, abs=0.005)

    def test_the_fir_ladder_rows_are_the_solved_ones(self, shipped):
        # XRFF-412 (2026-09-15). Eight targets per tree in ascending
        # prototype-area order, at the tree's own placement-radius quantiles;
        # the per-instance area replaces the species' flat mean in
        # leaf_area_m2(). Restated so an edit has to be deliberate.
        cal = shipped.for_species("silver_fir")
        for tree_id, (instances, per_instance) in FIR_LADDER_BUILDS.items():
            tree = cal.tree(tree_id)
            assert tree.build_instances == instances, tree_id
            assert tree.instance_leaf_area_m2 == pytest.approx(per_instance), tree_id
            assert tree.scale_targets is not None and len(tree.scale_targets) == 8
            assert list(tree.scale_targets) == sorted(tree.scale_targets)
            assert 0.0 < tree.scale_targets[0] < tree.scale_targets[-1] < 0.1
            assert cal.leaf_area_m2(tree_id) == pytest.approx(instances * per_instance)
            assert tree.growth_json.endswith("_full_growth_data.json")
        # The legacy fir radii stay flat and use the species mean.
        for tree_id in SHIPPED_DENSITIES["silver_fir"]:
            assert cal.tree(tree_id).scale_targets is None, tree_id
            assert cal.tree(tree_id).instance_leaf_area_m2 is None, tree_id

    def test_every_shipped_tree_is_within_five_percent_of_target(self, shipped):
        # Until 2026-09-15 the aggregate hid three fir h05 trees short by
        # 13-33 %: one density step short on the distributor's staircase, where
        # a branch whose loop count is 1 contributes nothing at relative_start
        # 0.0. XRFF-462 re-solved them on the validated model and the click
        # landed exactly (329 / 463 / 560). This pins every tree inside +-5 %.
        def delta(species: str, tree_id: str) -> float:
            cal = shipped.for_species(species)
            placed = cal.resolve_density(tree_id).instances
            return placed / cal.tree(tree_id).target_instances - 1.0

        fir_h05 = {
            t: delta("silver_fir", t) for t in ("r05_h05m", "r10_h05m", "r20_h05m")
        }
        assert fir_h05 == pytest.approx(
            {"r05_h05m": 0.0123, "r10_h05m": 0.0221, "r20_h05m": -0.0278}, abs=0.0005
        )

        on_target = [
            delta(species, tree_id)
            for species in sorted(shipped.species)
            for tree_id in sorted(SHIPPED_DENSITIES.get(species, {}))
        ]
        assert len(on_target) == 15
        assert all(-0.03 <= d <= 0.032 for d in on_target), on_target

        # The offline r08/r16 set is finer: the worst is fir r16_h05m at
        # -3.5 %, again the staircase near the floor.
        offline = [
            delta(species, tree_id)
            for species in sorted(shipped.species)
            for tree_id in sorted(OFFLINE_R08_R16_DENSITIES.get(species, {}))
        ]
        assert len(offline) == 12
        assert all(-0.04 <= d <= 0.03 for d in offline), offline

    def test_every_tree_records_the_instances_its_density_places(self, shipped):
        for cal in shipped.species.values():
            for tree_id in cal.trees:
                assert cal.resolve_density(tree_id).instances is not None

    def test_the_two_species_spell_the_same_fraction_differently(self, shipped):
        # The reason filenames are recorded rather than derived.
        beech = shipped.for_species("european_beech").tree("r05_h05m")
        fir = shipped.for_species("silver_fir").tree("r05_h05m")
        assert beech.fraction == fir.fraction == 0.06
        assert "_f006" in beech.growth_json
        assert "_f060" in fir.growth_json

    def test_profile_mean_agrees_with_unreal_toml(self, shipped):
        # Half a contract each: a graph meshed on a profile whose mean differs
        # from the one growpy divided radii by produces plausible-looking
        # trunks of the wrong diameter, and nothing in the engine notices.
        with open(CONFIG_DIR / "unreal.toml", "rb") as handle:
            unreal = tomllib.load(handle)
        declared = unreal["unreal"]["growth_data_json"]["profile_mean"]
        assert shipped.profile_mean == declared

    def test_loading_the_config_dir_does_not_warn_about_this_section(self, caplog):
        # It is read by name rather than through the merge, so GrowPyConfig
        # does not own it -- but it is still a legitimate section, and being
        # reported as a probable typo on every run is noise. Seen in a live UE
        # run on 2026-09-14.
        import logging

        from growpy.config.core import GrowPyConfig

        with caplog.at_level(logging.WARNING):
            GrowPyConfig.from_toml(CONFIG_DIR, set_as_global=False)
        assert not [
            r for r in caplog.records if "pve_calibration" in r.message
        ], "the tracked calibration section is reported as a typo"

    def test_profile_pin_is_the_one_the_builder_defaults_to(self, shipped):
        assert PVEGraphSpec.profile_pin == shipped.profile_pin

    def test_only_fir_corrects_bark_aspect(self, shipped):
        # The fir block's 0.5 (Grove fir_70, 1024 x 2048) also fits its tiled
        # Megascans bark (2048 x 4096); a tiled source keeps the species' pin.
        assert shipped.for_species("silver_fir").bark_y_scale == 0.5
        assert shipped.for_species("european_beech").bark_y_scale is None

    def test_the_measured_twig_pose_ships(self, shipped):
        # Session 7 (2026-09-14): axil 30/40 measured on probe prisms, beech
        # jitter judged in the crown. Restated so an edit has to be deliberate.
        fir = shipped.for_species("silver_fir").pose
        beech = shipped.for_species("european_beech").pose
        # owner C1 (2026-11-12): fir left its measured 30 deg pose for the profile
        assert (fir.reset_phyllotaxy, fir.axil_angle, fir.orient) == (
            True,
            45.0,
            "RANDOM_ROLL",
        )
        assert (beech.reset_phyllotaxy, beech.axil_angle) == (True, 40.0)
        assert [(j.mode, j.degrees, j.seed) for j in beech.jitter] == [
            ("PITCH", 20.0, 11),
            ("ROLL", 12.0, 12),
            ("YAW", 8.0, 13),
        ]

    def test_a_species_without_a_pose_section_gets_the_default(self):
        assert _species().pose == TwigPose()

    def test_the_conifers_ship_the_branch_trim(self, shipped):
        # owner trim sheet (2026-11-12): 15 % of the lateral length;
        # broadleaves untrimmed
        for name in PROFILE_CONIFERS:
            assert shipped.for_species(name).carve_trim == 0.15, name
        assert shipped.for_species("european_beech").carve_trim == 0.0
        assert shipped.for_species(DERIVED_CONIFER, "conifer").carve_trim == 0.0

    def test_the_conifers_ship_the_profile_ladder(self, shipped):
        # XRFF-681 / owner C1-C4 (2026-11-12): no tip cap and no leader layer
        # (three-times-larger twigs would carry most of the area there)
        for name in PROFILE_CONIFERS:
            if name == "douglas_fir":
                continue  # own E207 rule, see test_the_shipped_douglas_twig_rule
            assert shipped.for_species(name).ladder == LadderSpec(
                scale_weight=1.0,
                minimum_candidates=1,
                cutoff_threshold=0.1,
                apex=True,
                main_generation_start=2,
                tip_tier=None,
                leader_spacing_m=0.0,
                leader_tier=("_h", "lateral_c"),
            ), name
        assert shipped.for_species("european_beech").ladder is None
        assert _species().ladder is None

    def test_the_conifers_foliate_the_leader_and_a_broadleaf_does_not(self, shipped):
        derived = shipped.for_species(DERIVED_CONIFER, habit="conifer")
        oak = shipped.for_species("european_oak", habit="broadleaf")
        # the conifer defaults still foliate the leader: `_h` first, then a pine's
        # lateral spray
        assert derived.ladder.leader_spacing_m == 0.3
        assert derived.ladder.leader_tier == ("_h", "lateral_c")
        # XRFF-681 / C1-C4: the profile's three-times-larger twigs leave no leader layer
        for name in PROFILE_CONIFERS:
            if name == "douglas_fir":
                continue  # E207 top layer, see test_the_shipped_douglas_twig_rule
            ladder = shipped.for_species(name, habit="conifer").ladder
            assert ladder.leader_spacing_m == 0.0, name
        assert oak.ladder.leader_spacing_m == 0.0
        assert oak.ladder.leader_tier == ()

    def test_leader_tier_takes_one_suffix_or_a_list(self):
        from growpy.config.pve_calibration import _ladder

        assert _ladder({"leader_tier": "_h"}).leader_tier == ("_h",)
        assert _ladder({"leader_tier": ["_h", "lateral_c"]}).leader_tier == (
            "_h",
            "lateral_c",
        )
        assert _ladder({"leader_tier": ""}).leader_tier == ()
        assert _ladder({}).leader_tier == ()

    def test_twig_rule_v2_keys_parse_and_are_bounded(self):
        # E207: compound parts joined to the ladder, bare zone by attach radius
        ladder = _ladder(
            {"compound_tiers": ["S_p00", "L_p00"], "bare_radius_quantile": 0.9}
        )
        assert ladder.compound_tiers == ("S_p00", "L_p00")
        assert ladder.bare_radius_quantile == 0.9
        assert _ladder({}).compound_tiers == ()
        assert _ladder({}).bare_radius_quantile is None
        assert _ladder({"compound_scale": 0.4}).compound_scale == 0.4
        assert _ladder({"top_scale": 1.5}).top_scale == 1.5
        whorl = _ladder({"top_whorl_buds": [3, 4], "top_apex_tier": "_a"})
        assert whorl.top_whorl_buds == (3, 4) and whorl.top_apex_tier == ("_a",)
        with pytest.raises(ValueError, match="top_whorl_buds"):
            _ladder({"top_whorl_buds": [4, 3]})
        assert _ladder({}).top_scale is None
        with pytest.raises(ValueError, match="top_scale"):
            _ladder({"top_scale": 0.0})
        assert _ladder({}).compound_scale == 1.0
        with pytest.raises(ValueError, match="compound_scale"):
            _ladder({"compound_scale": 1.5})
        with pytest.raises(ValueError, match="bare_radius_quantile"):
            _ladder({"bare_radius_quantile": 1.0})

    def test_a_negative_leader_spacing_is_refused(self):
        with pytest.raises(ValueError, match="leader_spacing_m"):
            LadderSpec(leader_spacing_m=-0.1)

    def test_conifer_defaults_carry_the_tip_tier_and_broadleaf_do_not(self, shipped):
        # Spruce and douglas share the fir twig, so they inherit the cap via
        # the conifer defaults; a broadleaf rosette has no branch-end spray.
        derived = shipped.for_species(DERIVED_CONIFER, habit="conifer")
        oak = shipped.for_species("european_oak", habit="broadleaf")
        assert derived.ladder.tip_tier == "_h"
        assert oak.ladder.tip_tier is None
        # XRFF-681 / C1-C4: the profile drops the cap (it carried most of the area
        # at base scale 3)
        for name in PROFILE_CONIFERS:
            assert shipped.for_species(name).ladder.tip_tier is None

    def test_an_empty_tip_tier_reads_as_none(self):
        assert _ladder({"tip_tier": ""}).tip_tier is None
        assert _ladder({}).tip_tier is None
        assert _ladder({"tip_tier": "_h"}).tip_tier == "_h"


class TestHeightKeyedOverrides:
    """XRFF-475 / XRFF-474: per-tree start and the base-scale ceiling."""

    def test_broadleaf_defaults_ramp_the_start_and_cap_the_scale(self, shipped):
        oak = shipped.for_species("european_oak", habit="broadleaf")
        assert oak.relative_start_by_height == ((11.0, 0.85), (25.0, 0.35))
        assert oak.max_base_scale == 1.5
        # h05-h10 keep what they were judged right at; h25 spreads.
        assert oak.relative_start_for(5.0) == 0.85
        assert oak.relative_start_for(10.0) == 0.85
        assert oak.relative_start_for(18.0) == pytest.approx(0.6)
        assert oak.relative_start_for(25.0) == 0.35
        assert oak.relative_start_for(30.0) == 0.35
        # Conifers on the defaults and beech are untouched.
        derived = shipped.for_species(DERIVED_CONIFER, habit="conifer")
        beech = shipped.for_species("european_beech")
        for cal in (derived, beech):
            assert cal.relative_start_by_height is None
            assert cal.max_base_scale == 1.0
            assert cal.relative_start_for(25.0) == cal.relative_start
        # Spruce (XRFF-681): small trees start further out, h20+ at 0 as approved
        spruce = shipped.for_species("norway_spruce")
        assert spruce.relative_start_for(5.0) == 0.5
        assert spruce.relative_start_for(20.0) == spruce.relative_start_for(40.0) == 0.0
        for name in PROFILE_CONIFERS:  # C1-C4: the same ramp on all four
            ramp = shipped.for_species(name).relative_start_by_height
            if name == "douglas_fir":  # E197 bare inner zone: h20+ start at 0.10
                assert ramp == ((5.0, 0.5), (15.0, 0.25), (20.0, 0.1)), name
                continue
            assert ramp == spruce.relative_start_by_height, name

    def test_no_ramp_means_the_flat_start(self):
        assert _species(relative_start=0.3).relative_start_for(25.0) == 0.3

    def test_a_ramp_needs_two_ascending_keys_in_range(self):
        with pytest.raises(ValueError, match="strictly ascending"):
            _species(relative_start_by_height=((25.0, 0.5), (10.0, 0.85)))
        with pytest.raises(ValueError, match=">= 2 keys"):
            _species(relative_start_by_height=((10.0, 0.85),))
        with pytest.raises(ValueError, match=r"\[0, 1\)"):
            _species(relative_start_by_height=((10.0, 0.85), (25.0, 1.0)))

    def test_max_base_scale_is_a_ceiling_at_or_above_one(self):
        assert _species(max_base_scale=2.0).max_base_scale == 2.0
        with pytest.raises(ValueError, match="max_base_scale"):
            _species(max_base_scale=0.9)


class TestDensityResolution:
    def test_solved_density_is_never_built_from(self):
        # It is the solver's recommendation and is not guaranteed to be on the
        # same growth JSON as the history; a stale one landed +47 % out.
        tree = _tree(history=((17, 394),), solved_density=99)
        assert tree.resolve_density(0.0).density == 17

    def test_build_density_wins_over_history(self):
        tree = _tree(history=((17, 394),), build_density=8, build_instances=391)
        resolved = tree.resolve_density(0.4)
        assert resolved.density == 8
        assert resolved.instances == 391

    def test_history_measured_at_another_relative_start_is_refused(self):
        # A non-zero relative_start keeps the branch-root sample 0.0 discards,
        # so it adds one instance per branch and the densities differ.
        tree = _tree(history=((17, 394),), history_relative_start=0.0)
        with pytest.raises(ValueError, match="interchangeable"):
            tree.resolve_density(0.4)

    def test_a_tree_with_neither_is_refused(self):
        tree = _tree(history=(), solved_density=17)
        with pytest.raises(ValueError, match="nothing to build it from"):
            tree.resolve_density(0.0)

    def test_the_last_history_pair_is_the_one_used(self):
        tree = _tree(history=((16, 357), (20, 523), (17, 394)))
        assert tree.resolve_density(0.0).density == 17

    def test_resolved_density_converts_to_int(self):
        assert int(_tree().resolve_density(0.0)) == 17


class TestGrowthJsonResolution:
    def test_resolves_the_recorded_name_under_a_caller_root(self, tmp_path):
        (tmp_path / "beech_r05_h05m_f006.json").write_text("{}")
        cal = _species()
        assert cal.resolve_growth_json(tmp_path, "r05_h05m").name == (
            "beech_r05_h05m_f006.json"
        )

    def test_a_missing_file_raises_rather_than_silently_globbing(self, tmp_path):
        # A glob on the tree id alone matches four files for fir r05_h05m.
        (tmp_path / "beech_r05_h05m_f060.json").write_text("{}")
        with pytest.raises(FileNotFoundError, match="r05_h05m"):
            _species().resolve_growth_json(tmp_path, "r05_h05m")

    def test_an_unknown_tree_lists_the_known_ones(self):
        with pytest.raises(KeyError, match="r05_h05m"):
            _species().tree("r99_h99m")


class TestValidation:
    def test_a_future_schema_version_is_refused(self):
        with pytest.raises(ValueError, match="schema_version"):
            PVECalibration(
                schema_version=99,
                profile_mean=0.8215,
                profile_pin="plantProfile_8",
                species={},
            )

    def test_an_unknown_build_source_is_refused(self):
        with pytest.raises(ValueError, match="build_density_source"):
            _tree(build_density=8, build_density_source="guessed")

    def test_a_species_with_no_trees_builds_nothing_from_rows(self):
        # Allowed since 2026-09-15: such a species is solved offline by the
        # plan, tree by tree. Nothing builds from a row it does not have.
        species = _species(trees={})
        assert species.trees == {}
        assert not species.builds_from_row("r08_h15m")

    def test_build_from_offline_ignores_measured_rows(self):
        species = _species(build_from="offline")
        assert species.trees
        assert not species.builds_from_row(next(iter(species.trees)))
        with pytest.raises(ValueError, match="build_from"):
            _species(build_from="guess")

    def test_fullness_must_be_positive(self):
        assert _species(fullness=4.0).fullness == 4.0
        with pytest.raises(ValueError, match="fullness"):
            _species(fullness=0.0)

    def test_compound_palette_gets_a_default_layout(self):
        species = _species(palette="compound")
        assert species.compound is not None
        assert species.compound.fill_tiers == ("p00", "p01", "p02")

    def test_a_tree_with_no_growth_json_is_refused(self):
        with pytest.raises(ValueError, match="names no growth JSON"):
            _tree(growth_json="")

    def test_a_masked_tree_needs_its_own_build_density(self):
        # A history pair is an unmasked measurement; masking changes the
        # spawned count, so it cannot stand in for a masked build.
        with pytest.raises(ValueError, match="mask_fraction"):
            _tree(mask_fraction=0.25)
        masked = _tree(mask_fraction=0.25, build_density=24, build_instances=318)
        assert masked.resolve_density(0.0).instances == 318
        with pytest.raises(ValueError, match="mask_fraction"):
            _tree(mask_fraction=1.0, build_density=24)
        assert _tree().mask_fraction == 0.0

    def test_a_graded_tree_needs_its_own_build_density(self):
        # A graded palette changes the area per instance, so a history pair
        # solved for the flat palette cannot stand in for it.
        with pytest.raises(ValueError, match="scale_targets"):
            _tree(scale_targets=(0.1, 0.5))
        with pytest.raises(ValueError, match="scale_targets"):
            _tree(scale_targets=(0.1, 1.5), build_density=20, build_instances=300)
        with pytest.raises(ValueError, match="instance_leaf_area_m2"):
            _tree(instance_leaf_area_m2=0.0)
        graded = _tree(
            scale_targets=(0.1, 0.5),
            build_density=20,
            build_instances=300,
            instance_leaf_area_m2=0.02,
        )
        assert graded.resolve_density(0.0).instances == 300
        assert _species(trees={"r05_h05m": graded}).leaf_area_m2(
            "r05_h05m"
        ) == pytest.approx(6.0)

    def test_ladder_settings_are_bounded(self):
        with pytest.raises(ValueError, match="scale_weight"):
            LadderSpec(scale_weight=0.0)
        with pytest.raises(ValueError, match="minimum_candidates"):
            LadderSpec(minimum_candidates=0)
        with pytest.raises(ValueError, match="cutoff_threshold"):
            LadderSpec(cutoff_threshold=1.5)
        with pytest.raises(ValueError, match="1-based"):
            LadderSpec(main_generation_start=0)

    def test_an_unknown_jitter_mode_is_refused(self):
        with pytest.raises(ValueError, match="mode"):
            TwigJitter(mode="TILT", degrees=5.0)

    def test_a_jitter_outside_the_half_turn_is_refused(self):
        with pytest.raises(ValueError, match="degrees"):
            TwigJitter(mode="ROLL", degrees=0.0)
        with pytest.raises(ValueError, match="degrees"):
            TwigJitter(mode="ROLL", degrees=181.0)

    def test_a_file_without_the_section_is_refused(self, tmp_path):
        path = tmp_path / "pve_calibration.toml"
        path.write_text("[something_else]\nx = 1\n")
        with pytest.raises(ValueError, match=r"\[pve_calibration\]"):
            load_pve_calibration(path)

    def test_a_missing_file_is_refused(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_pve_calibration(tmp_path / "absent.toml")


class TestWindPresets:
    def test_a_species_without_a_wind_section_defers_to_the_plugin_presets(self):
        # None per tier: the plan supplies DefaultSapling/DefaultTreeWindSettings.
        assert _species().wind == WindPresets()
        assert _species().wind.tree is None and _species().wind.sapling is None

    def test_no_shipped_species_overrides_the_plugin_presets_yet(self, shipped):
        # XRFF-235 is where a per-species asset would land. Until then a wind
        # block in the tracked file would be a silent change to every export.
        for species in shipped.species.values():
            assert species.wind == WindPresets(), species.species

    def test_an_override_is_read_per_tier(self, tmp_path):
        path = tmp_path / "pve_calibration.toml"
        path.write_text(
            CALIBRATION_TOML.read_text(encoding="utf-8")
            + "\n[pve_calibration.species.silver_fir.wind]\n"
            + 'tree = "/Game/PVE/Wind/WS_Fir"\n',
            encoding="utf-8",
        )
        wind = load_pve_calibration(path).for_species("silver_fir").wind
        assert wind == WindPresets(tree="/Game/PVE/Wind/WS_Fir", sapling=None)

    def test_a_bare_asset_name_is_refused(self):
        # The builder loads it by package path; a bare name resolves to nothing
        # and the preflight would fail a whole run over a typo here.
        with pytest.raises(ValueError, match="package path"):
            WindPresets(sapling="WS_Sapling")

class TestBoneReduction:
    def test_off_unless_configured(self):
        # 0 wires no Bone Reduction node.
        assert _species().bone_reduction_strength == 0.0

    def test_the_shipped_per_species_table(self, shipped):
        # Owner decision 2026-10-26. The table reaches the species with a block
        # (beech, fir, oak since 2026-12-19) and those built from the defaults.
        assert shipped.for_species("european_beech").bone_reduction_strength == 0.6
        oak = shipped.for_species("european_oak", "broadleaf")
        assert not oak.derived and oak.bone_reduction_strength == 0.7
        # owner 2026-11-12 (XRFF-681, C4): the conifers at Greenleaf's 1.0, sway
        # judged in the twin
        for name in PROFILE_CONIFERS:
            strength = shipped.for_species(name, "conifer").bone_reduction_strength
            assert strength == 1.0, name
        # a species missing from the table gets no Bone Reduction node
        derived = shipped.for_species(DERIVED_CONIFER, "conifer")
        assert derived.bone_reduction_strength == 0.0

    def test_read_from_the_defaults(self, tmp_path):
        path = tmp_path / "pve_calibration.toml"
        text = CALIBRATION_TOML.read_text(encoding="utf-8")
        assert "[pve_calibration.defaults]\n" in text
        path.write_text(
            text.replace(
                "[pve_calibration.defaults]\n",
                "[pve_calibration.defaults]\nbone_reduction_strength = 0.6\n",
                1,
            ),
            encoding="utf-8",
        )
        derived = load_pve_calibration(path).for_species("not_a_listed_species")
        assert derived.derived
        assert derived.bone_reduction_strength == 0.6

    @pytest.mark.parametrize("strength", [-0.1, 1.5])
    def test_outside_zero_to_one_is_refused(self, strength):
        with pytest.raises(ValueError, match="bone_reduction_strength"):
            _species(bone_reduction_strength=strength)


class TestRoundTripToGeneratedScript:
    """config -> graph spec -> generated UE script, densities intact."""

    def _graphs(self, shipped, tmp_path) -> list[PVEGraphSpec]:
        graphs = []
        for species, prefix in (("european_beech", "Beech"), ("silver_fir", "Fir")):
            cal = shipped.for_species(species)
            chains = tuple(
                TreeChainSpec(
                    growth_json=tmp_path / cal.tree(tree_id).growth_json,
                    mesh_name=f"SK_Ship_{prefix}_{tree_id}",
                    distributor=DistributorSpec(
                        branch_density=cal.resolve_density(tree_id).density,
                        relative_start=cal.relative_start,
                        phyllotaxy_formation=cal.phyllotaxy_formation,
                        scale_ramp=(1.0, 1.0),
                        face=FoliageVectorSpec(kind="face", vector2="AXIS_AIM"),
                        auto_align_end=False,
                    ),
                )
                for tree_id in sorted(cal.trees)
            )
            graphs.append(
                PVEGraphSpec(
                    graph_name=f"PVG_{prefix}_Ship",
                    chains=chains,
                    palette_meshes=("/Game/Foliage/SM_twig_a",),
                    bark_material=f"/Game/Bark/MI_{species}_bark",
                    bark_y_scale=cal.bark_y_scale,
                    export_folder=f"/Game/Exported/{prefix}",
                )
            )
        return graphs

    def test_every_shipped_density_reaches_the_generated_script(
        self, shipped, tmp_path
    ):
        script = generate_pve_graph_builder_script(
            tmp_path, self._graphs(shipped, tmp_path)
        )
        text = script.read_text(encoding="utf-8")
        for species, prefix in (("european_beech", "Beech"), ("silver_fir", "Fir")):
            for tree_id, density in SHIPPED_DENSITIES[species].items():
                mesh = f"SK_Ship_{prefix}_{tree_id}"
                chunk = text.split(f"'mesh_name': '{mesh}'", 1)[1][:400]
                assert f"'branch_density': {density}" in chunk, mesh

    def test_the_relative_start_travels_with_the_densities(self, shipped, tmp_path):
        script = generate_pve_graph_builder_script(
            tmp_path, self._graphs(shipped, tmp_path)
        )
        text = script.read_text(encoding="utf-8")
        beech = text.split("PVG_Beech_Ship", 1)[1].split("PVG_Fir_Ship", 1)[0]
        assert "'relative_start': 0.4" in beech
        assert "'relative_start': 0.0" not in beech

    def test_the_fir_bark_aspect_correction_survives(self, shipped, tmp_path):
        script = generate_pve_graph_builder_script(
            tmp_path, self._graphs(shipped, tmp_path)
        )
        text = script.read_text(encoding="utf-8")
        fir = text.split("PVG_Fir_Ship", 1)[1]
        assert "'bark_y_scale': 0.5" in fir


class TestPerInstanceVariance:
    """XRFF-467 (2026-09-16): the shipped spread, and how it is keyed.

    A species block replaces the defaults wholesale, so a randomiser added to
    ``[pve_calibration.defaults.<habit>.pose]`` does NOT reach beech or fir --
    they carry their own pose tables. That is the trap these tests exist for:
    the catalog would rebuild with nine species varied and two not.
    """

    def test_the_shipped_defaults_carry_a_spread_per_habit(self, shipped):
        conifer = shipped.for_species(DERIVED_CONIFER, habit="conifer").pose
        broadleaf = shipped.for_species("european_oak", habit="broadleaf").pose
        # Widened 2026-09-17 with the golden-angle phyllotaxy and the tip-heavy
        # spacing gradient (owner: still a caterpillar on the 1.5x ash ladder).
        assert broadleaf.randomize_scale == (0.6, 1.4)
        assert broadleaf.randomize_axil_angle == (-30.0, 30.0)
        assert broadleaf.phyllotaxy_additional_angle == 137.5
        assert broadleaf.spacing_ramp == (
            (0.0, 0.0), (0.25, 0.366), (0.5, 0.618), (0.75, 0.823), (1.0, 1.0)
        )
        graded = shipped.for_species("european_oak", habit="broadleaf")
        assert graded.phyllotaxy_formation == "PARASTICHOUS"
        assert shipped.for_species("european_beech").phyllotaxy_formation != "PARASTICHOUS"
        assert shipped.for_species("european_beech").pose.spacing_ramp is None
        # A pectinate spray is a flat, regular structure: half the spread.
        assert conifer.randomize_scale == (0.8, 1.2)
        assert conifer.randomize_axil_angle == (-12.0, 12.0)

    def test_the_two_species_with_their_own_block_are_not_left_behind(self, shipped):
        beech = shipped.for_species("european_beech").pose
        fir = shipped.for_species("silver_fir").pose
        assert beech.randomize_scale == (0.7, 1.3)
        assert beech.randomize_axil_angle == (-20.0, 20.0)
        # owner C1 (2026-11-12): fir follows the spruce profile's spread; 1.2 B2 widened it (XRFF-686)
        assert fir.randomize_scale == (0.5, 1.5)
        assert fir.randomize_axil_angle == (-25.0, 25.0)

    def test_the_spacing_ramp_ships_only_as_the_broadleaf_gradient(self, shipped):
        # The ramp is shared by every branch, so it is a repeated motif rather
        # than variance -- which is why it stays off everywhere except the
        # graded broadleaves, where it is the inboard-to-tip density GRADIENT
        # the owner asked for on 2026-09-17 (not a randomiser).
        for name, habit in (
            ("norway_spruce", "conifer"),
            ("european_beech", None),
            ("silver_fir", None),
        ):
            assert shipped.for_species(name, habit=habit).pose.spacing_ramp is None
        ramp = shipped.for_species("european_oak", habit="broadleaf").pose.spacing_ramp
        assert ramp is not None and ramp[0] == (0.0, 0.0) and ramp[-1] == (1.0, 1.0)
        # Monotonic and concave: every quarter of the samples covers less
        # branch than the one before it, so the tip end is the dense one.
        spans = [b[1] - a[1] for a, b in zip(ramp, ramp[1:], strict=False)]
        assert all(s > 0 for s in spans) and spans == sorted(spans, reverse=True)

    def test_a_pose_without_the_keys_is_the_engine_identity(self):
        pose = _pose({"axil_angle": 25.0})
        assert pose.randomize_scale == (1.0, 1.0)
        assert pose.randomize_axil_angle == (0.0, 0.0)
        assert pose.spacing_ramp is None

    def test_the_pose_defaults_keep_the_aimed_flat_ramp(self):
        # XRFF-681: a pose without the new keys is the shipped catalog pose
        pose = _pose({"axil_angle": 25.0})
        assert pose.orient == "AIM_FACE"
        assert (pose.scale_ramp_basis, pose.scale_ramp) == ("PLANT", (1.0, 1.0))

    def test_the_greenleaf_pose_parses(self):
        pose = _pose({
            "orient": "random_roll",
            "jitter": [{"mode": "ROLL", "degrees": 180.0}],
            "scale_ramp_basis": "branch",
            "scale_ramp": [1.89, 0.56],
        })
        assert pose.orient == "RANDOM_ROLL"
        assert (pose.scale_ramp_basis, pose.scale_ramp) == ("BRANCH", (1.89, 0.56))

    def test_random_roll_without_a_roll_jitter_is_refused(self):
        with pytest.raises(ValueError, match="ROLL jitter"):
            TwigPose(
                orient="RANDOM_ROLL",
                jitter=(TwigJitter(mode="PITCH", degrees=10.0),),
            )

    def test_a_graded_ramp_takes_either_basis(self):
        # E197: the main layer solve reads simulated scales, so PLANT may grade too
        TwigPose(scale_ramp=(1.0, 0.35))
        TwigPose(scale_ramp_basis="BRANCH", scale_ramp=(1.89, 0.56))

    def test_branch_scale_impact_needs_the_branch_basis(self):
        with pytest.raises(ValueError, match="BRANCH"):
            TwigPose(branch_scale_impact=0.5)
        with pytest.raises(ValueError, match=r"\[0, 1\]"):
            TwigPose(scale_ramp_basis="BRANCH", branch_scale_impact=1.5)
        pose = _pose({"scale_ramp_basis": "branch", "branch_scale_impact": 0.5})
        assert pose.branch_scale_impact == 0.5

    def test_random_roll_reaches_the_distributor_without_aim_or_face(self, shipped):
        from dataclasses import replace

        from growpy.io.unreal.pve_graph_plan import _pose_distributor

        cal = shipped.for_species(DERIVED_CONIFER, habit="conifer")
        pose = replace(
            cal.pose,
            orient="RANDOM_ROLL",
            jitter=(TwigJitter(mode="ROLL", degrees=180.0),),
            scale_ramp_basis="BRANCH",
            scale_ramp=(1.89, 0.56),
        )
        spec = _pose_distributor(replace(cal, pose=pose), 80)
        assert spec.aim is None and spec.face is None
        assert [(j.mode, j.degrees) for j in spec.jitter] == [("ROLL", 180.0)]
        assert (spec.scale_ramp_basis, spec.scale_ramp) == ("BRANCH", (1.89, 0.56))
        # a conifer on the defaults keeps its aimed pose ...
        shipped_spec = _pose_distributor(cal, 80)
        assert shipped_spec.aim is not None and shipped_spec.face is not None
        # ... and the shipped spruce block is the owner-approved profile (E60), with the
        # release 1.1 dressing: half-size twigs drooping toward the ground (round 2, s15d5)
        spruce = _pose_distributor(shipped.for_species("norway_spruce"), 81)
        assert spruce.face is None and spruce.aim.axis == (0.0, 0.0, -1.0)
        assert spruce.aim.strength == 0.5
        assert (spruce.scale_ramp, spruce.base_scale, spruce.axil_angle) == (
            (1.89, 0.56),
            1.5,
            45.0,
        )

    def test_droop_aims_random_roll_twigs_toward_world_down(self, shipped):
        from dataclasses import replace

        from growpy.io.unreal.pve_graph_plan import _pose_distributor

        assert _pose({"droop": 0.93}).droop == 0.93
        with pytest.raises(ValueError, match="droop"):
            TwigPose(droop=1.5)
        cal = shipped.for_species("norway_spruce")
        spec = _pose_distributor(replace(cal, pose=replace(cal.pose, droop=0.93)), 81)
        assert spec.face is None
        assert (spec.aim.kind, spec.aim.vector2, spec.aim.axis, spec.aim.strength) == (
            "aim", "AXIS_AIM", (0.0, 0.0, -1.0), 0.93,
        )
        assert [j.mode for j in spec.jitter] == ["ROLL"]  # the roll still follows
        lift = _pose_distributor(replace(cal, pose=replace(cal.pose, droop=-0.44)), 81)
        assert (lift.aim.axis, lift.aim.strength) == ((0.0, 0.0, 1.0), 0.44)

    def test_a_pose_base_scale_reaches_the_distributor_and_the_area(self, shipped):
        from dataclasses import replace

        from growpy.io.unreal.pve_distributor_model import expected_area_factor
        from growpy.io.unreal.pve_graph_plan import _pose_distributor

        cal = shipped.for_species(DERIVED_CONIFER, habit="conifer")
        big = replace(cal, pose=replace(cal.pose, base_scale=3.0))
        assert _pose_distributor(big, 80).base_scale == 3.0
        # the solve sees 9x the area per instance, so it places a ninth as many
        ratio = expected_area_factor(_pose_distributor(big, 80)) / expected_area_factor(
            _pose_distributor(cal, 80)
        )
        assert ratio == pytest.approx(9.0)
        # an explicit value (a measured row passes 1.0) wins over the pose
        assert _pose_distributor(big, 80, base_scale=1.0).base_scale == 1.0
        with pytest.raises(ValueError, match="base_scale"):
            TwigPose(base_scale=0.0)

    def test_the_knobs_reach_the_distributor_the_plan_builds(self, shipped):
        from growpy.io.unreal.pve_graph_plan import _pose_distributor

        cal = shipped.for_species("european_oak", habit="broadleaf")
        spec = _pose_distributor(cal, 12)
        assert spec.randomize_scale == (0.6, 1.4)
        assert spec.randomize_axil_angle == (-30.0, 30.0)
        assert spec.spacing_ramp == cal.pose.spacing_ramp
        assert spec.phyllotaxy_formation == "PARASTICHOUS"
        assert spec.phyllotaxy_additional_angle == 137.5


class TestBarkSource:
    """bark_source_per_species: MegaPlants bark as textures or as a template."""

    @staticmethod
    def _source(shipped, **entry):
        beech = shipped.for_species("european_beech", "broadleaf")
        return beech, _with_bark_source(
            beech, {"european_beech": {"material": "/Game/MI", **entry}}
        )

    def test_source_textures_need_the_atlas_strips(self, shipped):
        with pytest.raises(ValueError, match="u_ranges"):
            self._source(shipped, y_scale=1.0)

    def test_a_template_keeps_the_grove_tiling(self, shipped):
        beech, got = self._source(shipped, textures="grove")
        assert got.bark_material_source == "/Game/MI"
        assert got.bark_source_textures is False
        assert got.bark_u_ranges == ()
        assert got.bark_y_scale == beech.bark_y_scale

    def test_an_unknown_texture_mode_is_refused(self, shipped):
        with pytest.raises(ValueError, match="textures"):
            self._source(shipped, textures="x")

    def test_a_tiled_source_wraps_like_a_grove_bark(self, shipped):
        beech, got = self._source(shipped, tiled=True)
        assert got.bark_source_textures is True
        assert got.bark_source_tiled is True
        assert got.bark_u_ranges == ()
        assert got.bark_y_scale == beech.bark_y_scale

    def test_the_conifers_leave_the_grove_moss_bark(self, shipped):
        assert shipped.for_species("douglas_fir", "conifer").bark_material_source
        # owner 2026-12-04 (E212): silver fir is a tile pair; 2026-12-06: the branches
        # match the stem -- the library MI_silver_fir_bark_branch wears T_fab_fir_bark_C/_NAH
        # (sandbox r61, read off the .uasset 2026-12-19), so both name the fir scan
        fir = shipped.for_species("silver_fir", "conifer")
        assert (fir.bark_trunk_source, fir.bark_branch_source) == (
            "fab_fir_bark",
            "fab_fir_bark",
        )
        assert fir.bark_upper_source is None and fir.bark_blend_height_by_height is None
        # release 1.1: spruce and pine are tile pairs from the material intake
        spruce = shipped.for_species("norway_spruce", "conifer")
        assert spruce.bark_trunk_source == "fab_nordic_spruce_detail_bark"
        assert spruce.bark_branch_source == "fab_nordic_spruce_bark"
        pine = shipped.for_species("scots_pine", "conifer")
        assert (pine.bark_trunk_source, pine.bark_branch_source) == (
            "fab_pine_bark_plated",
            "fab_pine_bark_orange_branch",
        )


def test_ash_and_linden_keep_the_library_bark_tiling(shipped, tmp_path):
    """Every library ash and linden graph (PVG_CommonAsh_*, PVG_SmallLeavedLinden_*,
    read off the .uasset 2026-12-19) carries one bark setup, U (0, 1): one wrap."""
    from growpy.io.unreal.pve_graph_plan import bark_wraps_by_generation

    ash = shipped.for_species("common_ash", habit="broadleaf")
    linden = shipped.for_species("small_leaved_linden", habit="broadleaf")
    assert not linden.derived and not ash.derived  # both carry a block (linden: E286)
    assert ash.bark_texture_repeat == linden.bark_texture_repeat == 1
    assert bark_wraps_by_generation(tmp_path / "none.json", 1) == (1,)
    cherry = shipped.for_species("wild_cherry", habit="broadleaf")
    assert cherry.bark_texture_repeat == 3  # library cherry graphs wrap the trunk 3x


def test_young_bark_needs_a_tile_pair_and_picks_thin_trees(tmp_path):
    from growpy.io.unreal.pve_graph_plan import intake_dbh, young_bark

    with pytest.raises(ValueError, match="young bark"):
        _species(bark_young_source="y")
    sp = _species(bark_trunk_source="t", bark_branch_source="b", bark_young_source="y")
    cat = tmp_path / "catalog.toml"
    cat.write_text("[materials.y]\ndbh_cm = [0, 20]\n[materials.t]\ndbh_cm = [0, 9]\n")
    ranges = intake_dbh(cat)
    assert (young_bark(sp, 19.9, ranges), young_bark(sp, 20.0, ranges)) == (True, False)
    assert young_bark(_species(), 5.0, ranges) is False  # no young bark: never
    with pytest.raises(KeyError):
        young_bark(sp, 5.0, {})


class TestBarkMaster:
    """2026-11-19 (decision (a)): each species names the parent of its bark MIs."""

    TRUNK_DBH = "/Game/00_XRFF/30_Forest/TreeLibrary/Materials/MA_Foliage_Trees_TrunkDBH"

    def test_the_shipped_default_reaches_blocks_and_derived_species(self):
        shipped = load_pve_calibration()
        assert shipped.bark_master_material == self.TRUNK_DBH
        for name in ("douglas_fir", "european_beech", "scots_pine"):
            assert shipped.for_species(name).bark_master_material == self.TRUNK_DBH
        derived = shipped.for_species(DERIVED_CONIFER, habit="conifer")
        assert derived.derived and derived.bark_master_material == self.TRUNK_DBH

    def test_a_species_block_overrides_the_default(self, tmp_path):
        shipped = Path("config/pve_calibration.toml").read_text(encoding="utf-8")
        block = "[pve_calibration.species.scots_pine]\n"
        assert block in shipped
        local = tmp_path / "pve_calibration.toml"
        own = 'bark_master_material = "/Game/X/MA_Pine"\n'
        local.write_text(shipped.replace(block, block + own), encoding="utf-8")
        cal = load_pve_calibration(local)
        assert cal.for_species("scots_pine").bark_master_material == "/Game/X/MA_Pine"
        assert cal.for_species("douglas_fir").bark_master_material == self.TRUNK_DBH

    def test_no_key_leaves_the_plan_master(self):
        assert _species().bark_master_material is None

    @pytest.mark.parametrize(
        "master",
        [
            "/ProceduralVegetationEditor/SampleAssets/Materials/MasterMaterials/MA_Foliage_Trees",
            "D:/Unreal/MA_X",
            "",
        ],
    )
    def test_a_master_outside_game_is_refused(self, tmp_path, master):
        with pytest.raises(ValueError, match="/Game/ content path"):
            _species(bark_master_material=master)
        shipped = Path("config/pve_calibration.toml").read_text(encoding="utf-8")
        local = tmp_path / "pve_calibration.toml"
        local.write_text(
            shipped.replace(
                f'bark_master_material = "{self.TRUNK_DBH}"',
                f'bark_master_material = "{master}"',
            ),
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match=r"\[pve_calibration\] bark_master"):
            load_pve_calibration(local)


class TestFullnessByHeight:
    """Owner 2026-11-19, E119 (a): young Douglas dressed at 3.6, h25+ keep 1.2."""

    RAMP = ((20.0, 3.6), (25.0, 1.2))

    def test_absent_keeps_the_flat_fullness(self):
        sp = _species(fullness=1.2)
        assert sp.fullness_by_height is None
        assert (sp.fullness_for(5.0), sp.fullness_for(40.0)) == (1.2, 1.2)

    def test_the_ramp_replaces_the_flat_value_and_clamps(self):
        sp = _species(fullness=1.2, fullness_by_height=self.RAMP)
        got = [sp.fullness_for(h) for h in (5.0, 20.0, 22.5, 25.0, 40.0)]
        assert got == pytest.approx([3.6, 3.6, 2.4, 1.2, 1.2])

    @pytest.mark.parametrize(
        ("ramp", "match"),
        [
            (((20.0, 3.6),), ">= 2"),
            (((25.0, 1.2), (20.0, 3.6)), "ascending"),
            (((20.0, 3.6), (25.0, 0.0)), "positive"),
        ],
    )
    def test_a_bad_ramp_is_refused(self, ramp, match):
        with pytest.raises(ValueError, match=match):
            _species(fullness_by_height=ramp)

    def test_the_shipped_douglas_ramp(self):
        douglas = load_pve_calibration().for_species("douglas_fir", "conifer")
        assert douglas.fullness == 1.2
        assert douglas.fullness_by_height == ((20.0, 2.34), (25.0, 0.78))
        young = [douglas.fullness_for(h) for h in (5, 10, 15, 20)]
        old = [douglas.fullness_for(h) for h in (25, 30, 35, 40)]
        assert (young, old) == ([2.34] * 4, [0.78] * 4)

    def test_the_shipped_douglas_twig_rule(self):
        # owner 2026-12-04 (E207 round 4, arm F65): fullness x0.65, outward shift, own top layer
        ladder = load_pve_calibration().for_species("douglas_fir", "conifer").ladder
        assert ladder.top_scale == 2.0
        assert ladder.top_apex_tier == ("_a",)
        assert ladder.top_whorl_buds == (3, 4)
        assert ladder.compound_tiers == ("S_p00", "M_p00")
        assert ladder.bare_radius_quantile == 0.9


class TestMaxLeafArea:
    """Owner 2026-12-19 (E279 option b): each oak keeps its library leaf area."""

    def test_absent_keeps_forrester_times_fullness(self):
        sp = _species(fullness=6.0)
        assert sp.max_leaf_area_m2 is None
        assert sp.leaf_area_target(1000.0, 30.0) == pytest.approx(6000.0)

    def test_the_ceiling_holds_only_the_trees_above_it(self):
        sp = _species(fullness=6.0, max_leaf_area_m2=1595.0)
        assert sp.leaf_area_target(1000.0, 30.0) == 1595.0
        assert sp.leaf_area_target(100.0, 10.0) == pytest.approx(600.0)

    def test_a_ceiling_at_or_below_zero_is_refused(self):
        with pytest.raises(ValueError, match="max_leaf_area_m2"):
            _species(max_leaf_area_m2=0.0)

    def test_the_shipped_oak(self):
        # the library oaks h20-h35 at 1,592-1,600 m2 on the instance cap
        oak = load_pve_calibration().for_species("european_oak", "broadleaf")
        assert oak.max_leaf_area_m2 == 1595.0
        assert (oak.pose.base_scale, oak.pose.min_density) == (3.0, 5)


class TestCrownBaseByHeight:
    """Owner 2026-11-19, E124: pine drops its stray low limbs in a Manual Edit node."""

    RAMP = ((10.0, 1.0), (20.0, 4.0), (30.0, 9.0))

    def test_it_parses_from_a_species_block(self, tmp_path):
        shipped = Path("config/pve_calibration.toml").read_text(encoding="utf-8")
        # test-local: drop the shipped pine crown base (pine 1.2) before adding keys
        shipped = re.sub(r"(?m)^crown_base_(by_height|max_share) = .*\n", "", shipped)
        block = "[pve_calibration.species.scots_pine]\n"
        assert block in shipped
        local = tmp_path / "pve_calibration.toml"
        keys = (
            "crown_base_by_height = [[10.0, 1.0], [20.0, 4.0], [30.0, 9.0]]\n"
            "crown_base_max_share = 0.25\n"
        )
        local.write_text(shipped.replace(block, block + keys), encoding="utf-8")
        pine = load_pve_calibration(local).for_species("scots_pine", "conifer")
        assert pine.crown_base_by_height == self.RAMP
        assert pine.crown_base_max_share == 0.25

    def test_absent_means_no_crown_base_and_the_default_share(self):
        sp = _species()
        assert sp.crown_base_by_height is None
        assert sp.crown_base_max_share == 0.3
        with pytest.raises(ValueError, match="no crown_base_by_height"):
            sp.crown_base_for(20.0)

    def test_interpolation_and_clamping(self):
        sp = _species(crown_base_by_height=self.RAMP)
        got = [sp.crown_base_for(h) for h in (5.0, 10.0, 15.0, 20.0, 25.0, 30.0, 45.0)]
        assert got == pytest.approx([1.0, 1.0, 2.5, 4.0, 6.5, 9.0, 9.0])

    def test_a_valid_ramp_never_falls_over_the_ladder(self):
        # one tree over time: what is gone at one stage stays gone at the next
        sp = _species(crown_base_by_height=self.RAMP)
        ladder = [sp.crown_base_for(h) for h in range(5, 35, 5)]
        assert ladder == sorted(ladder)
        assert all(b >= a for a, b in zip(ladder, ladder[1:], strict=False))

    @pytest.mark.parametrize(
        ("kwargs", "match"),
        [
            ({"crown_base_by_height": ((10.0, 1.0),)}, ">= 2"),
            ({"crown_base_by_height": ((20.0, 1.0), (10.0, 2.0))}, "ascending"),
            ({"crown_base_by_height": ((10.0, 1.0), (10.0, 2.0))}, "ascending"),
            ({"crown_base_by_height": ((10.0, -0.5), (20.0, 2.0))}, ">= 0"),
            ({"crown_base_by_height": ((10.0, 3.0), (20.0, 2.0))}, "must not fall"),
            ({"crown_base_max_share": 0.0}, r"\(0, 1\]"),
            ({"crown_base_max_share": 1.2}, r"\(0, 1\]"),
        ],
    )
    def test_every_bad_value_is_refused(self, kwargs, match):
        with pytest.raises(ValueError, match=match):
            _species(**kwargs)

    def test_a_flat_ramp_and_a_full_share_are_allowed(self):
        sp = _species(
            crown_base_by_height=((10.0, 2.0), (20.0, 2.0)), crown_base_max_share=1.0
        )
        assert sp.crown_base_for(15.0) == 2.0


class TestBarkZone:
    """Owner 2026-11-19 (Scots pine fox bark): a two-bark height blend on the trunk."""

    PAIR = {"trunk": "t", "branch": "b"}

    def test_upper_and_ramp_parse_and_interpolate(self):
        sp = _with_bark_source(
            _species(),
            {
                "test_species": {
                    **self.PAIR,
                    "upper": "u",
                    "blend_height_by_height": [[20.0, 2.0], [30.0, 1.5]],
                }
            },
        )
        assert sp.bark_upper_source == "u"
        assert sp.bark_blend_height_by_height == ((20.0, 2.0), (30.0, 1.5))
        got = [sp.blend_height_for(h) for h in (15.0, 20.0, 25.0, 30.0, 40.0)]
        assert got == pytest.approx([2.0, 2.0, 1.75, 1.5, 1.5])

    @pytest.mark.parametrize(
        "entry",
        [{"upper": "u"}, {"blend_height_by_height": [[20.0, 2.0], [30.0, 1.5]]}],
    )
    def test_upper_and_ramp_come_together(self, entry):
        with pytest.raises(ValueError, match="needs both"):
            _with_bark_source(_species(), {"test_species": {**self.PAIR, **entry}})

    @pytest.mark.parametrize(
        ("ramp", "match"),
        [
            ([[20.0, 2.0]], ">= 2"),
            ([[30.0, 1.5], [20.0, 2.0]], "ascending"),
            ([[20.0, 2.0], [30.0, 0.0]], "positive"),
        ],
    )
    def test_a_bad_ramp_is_refused(self, ramp, match):
        with pytest.raises(ValueError, match=match):
            _species(
                bark_trunk_source="t",
                bark_branch_source="b",
                bark_upper_source="u",
                bark_blend_height_by_height=tuple(tuple(k) for k in ramp),
            )

    def test_a_zone_needs_a_tile_pair(self):
        with pytest.raises(ValueError, match="upper bark without a tile pair"):
            _species(
                bark_upper_source="u",
                bark_blend_height_by_height=((20.0, 2.0), (30.0, 1.5)),
            )

    def test_the_owner_pine_zone_line_parses(self):
        # The config line held back until the two-bark master exists in UE.
        line = (
            'bark_source_per_species.scots_pine = { trunk = "fab_pine_bark_plated", '
            'branch = "fab_pine_bark_orange_branch", '
            'upper = "fab_pine_bark_orange_branch", '
            "blend_height_by_height = [[20.0, 2.0], [30.0, 1.5]] }"
        )
        entries = tomllib.loads(line)["bark_source_per_species"]
        pine = _with_bark_source(_species(species="scots_pine"), entries)
        assert pine.bark_upper_source == "fab_pine_bark_orange_branch"
        assert (pine.blend_height_for(20.0), pine.blend_height_for(30.0)) == (2.0, 1.5)
        intake = tomllib.loads(
            Path("data/input/materials/catalog.toml").read_text(encoding="utf-8")
        )["materials"]
        assert pine.bark_upper_source in intake


def test_shipped_young_spruce_and_scanned_ash_birch_barks():
    from growpy.config.pve_calibration import load_pve_calibration

    shipped = load_pve_calibration()
    assert shipped.for_species("norway_spruce", "conifer").bark_young_source == (
        "fab_spruce_bark_young"
    )
    scans = (("common_ash", "fab_ash_bark"), ("silver_birch", "fab_silver_birch_bark"))
    for sp, intake in scans:
        got = shipped.for_species(sp, "broadleaf")
        assert intake in got.bark_material_source and got.bark_source_tiled, sp
