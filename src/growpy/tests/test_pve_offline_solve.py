"""Tests for the offline PVE foliage solve (pve_offline_solve).

The distributor model underneath is validated against logged exports in
test_pve_distributor_model; here the question is whether the solver lands a
density on its target, reads a tree's DBH the way the exporter wrote it, and
lays out the compound chain the way the plan expects.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from growpy.config.pve_calibration import CompoundSpec, LadderSpec
from growpy.io.unreal.pve_distributor_model import (
    pick_candidates,
    scale_range_cm,
    simulate_placements,
)
from growpy.io.unreal.pve_graph_builder import (
    DistributorSpec,
    PaletteAttributes,
    PaletteEntry,
)
from growpy.io.unreal.pve_graph_plan import _leader_layer
from growpy.io.unreal.pve_offline_solve import (
    compound_layout,
    leader_layer_distributor,
    leader_span,
    leader_tier_index,
    mean_triangles_per_prototype,
    quantile_targets,
    size_bin_targets,
    solve_compound_spacing,
    solve_flat,
    solve_graded,
    tree_stats,
)

PROFILE_MEAN = 0.8215


def _tree(tmp_path: Path, branches: int = 10) -> Path:
    """A synthetic growth JSON in the exporter's frame: Y-up, metres.

    One 12 m trunk of radius 0.10 m at the base tapering to 0.02 m at the
    top, with ``branches`` side branches of varying length, radius 0.02.
    """
    positions: list[list[float]] = []
    branch_points: list[list[int]] = []
    parents: list[int] = []
    numbers: list[int] = []
    radii: list[list[float]] = []
    generations: list[list[int]] = []

    trunk = []
    steps = 13
    for i in range(steps):
        positions.append([0.0, i * 1.0, 0.0])
        radii.append([0.10 - 0.08 * i / (steps - 1), 0.0])
        generations.append([1])
        trunk.append(len(positions) - 1)
    branch_points.append(trunk)
    parents.append(-1)
    numbers.append(0)

    for b in range(branches):
        attach = trunk[min(2 + b, steps - 1)]
        points = [attach]
        span = 3 + (b % 4)
        for j in range(1, span + 1):
            base = positions[attach]
            positions.append(
                [base[0] + j * 0.6, base[1] + j * 0.25, base[2] + j * 0.12]
            )
            radii.append([0.02, 0.0])
            generations.append([2])
            points.append(len(positions) - 1)
        branch_points.append(points)
        parents.append(0)
        numbers.append(b + 1)

    path = tmp_path / "Test_Species_r08_h10m_d10cm_growth_data.json"
    path.write_text(
        json.dumps(
            {
                "points": {
                    "positions": positions,
                    "attributes": {
                        "budLateralMeristem": {"values": radii},
                        "budDevelopment": {"values": generations},
                    },
                },
                "primitives": {
                    "points": branch_points,
                    "attributes": {
                        "branchParentNumber": {"values": parents},
                        "branchNumber": {"values": numbers},
                    },
                },
            }
        )
    )
    return path


def _base(**overrides) -> DistributorSpec:
    defaults = {"branch_density": 1, "scale_ramp": (1.0, 1.0)}
    defaults.update(overrides)
    return DistributorSpec(**defaults)


class TestTreeStats:
    def test_dbh_is_the_trunk_radius_at_breast_height_in_cm(self, tmp_path):
        stats = tree_stats(_tree(tmp_path), PROFILE_MEAN)
        # radius at 1.3 m on a 0.10 -> 0.02 taper over 12 m
        radius = 0.10 - 0.08 * 1.3 / 12.0
        assert stats.dbh_cm == pytest.approx(2 * radius * PROFILE_MEAN * 100, rel=1e-6)
        assert stats.height_m == pytest.approx(12.0)
        assert stats.branches == 11
        assert stats.longest_branch_m == pytest.approx(12.0)


class TestQuantiles:
    def test_mid_quantiles_ascend_and_cover_the_range(self):
        targets = quantile_targets([0.1 * i for i in range(1, 11)], 4)
        assert list(targets) == sorted(targets)
        assert targets[0] >= 0.1 and targets[-1] <= 1.0

    def test_empty_samples_give_zeros(self):
        assert quantile_targets([], 3) == (0.0, 0.0, 0.0)


class TestSolveFlat:
    def test_lands_on_the_nearest_reachable_area(self, tmp_path):
        path = _tree(tmp_path)
        solved = solve_flat(path, _base(), 0.02, target_m2=2.0)
        assert solved.density >= 1
        assert solved.instances > 0
        assert solved.area_m2 == pytest.approx(solved.instances * 0.02)
        # The neighbours on the staircase must not be closer to the target.
        for other in (solved.density - 1, solved.density + 1):
            if other < 1:
                continue
            neighbour = solve_flat(path, _base(), 0.02, target_m2=2.0)
            assert abs(neighbour.area_m2 - 2.0) >= abs(solved.area_m2 - 2.0) - 1e-9
        assert solved.target_m2 == 2.0

    def test_more_target_never_means_fewer_instances(self, tmp_path):
        path = _tree(tmp_path)
        low = solve_flat(path, _base(), 0.02, target_m2=0.5)
        high = solve_flat(path, _base(), 0.02, target_m2=3.0)
        assert high.instances >= low.instances


class TestSolveGraded:
    def test_grades_every_tier_and_adds_the_apex(self, tmp_path):
        path = _tree(tmp_path)
        meshes = ("/G/SM_small", "/G/SM_mid", "/G/SM_big")
        areas = (0.005, 0.01, 0.03)
        solved = solve_graded(path, _base(), meshes, areas, LadderSpec(), 1.0)
        assert solved.scale_targets is not None and len(solved.scale_targets) == 3
        assert list(solved.scale_targets) == sorted(solved.scale_targets)
        # main placements (gen >= 2) plus exactly one apex spray
        assert solved.instances >= 2
        assert solved.instance_area_m2 == pytest.approx(
            solved.area_m2 / solved.instances
        )

    def test_a_tip_tier_caps_every_main_layer_branch_and_is_counted(self, tmp_path):
        # 2026-09-16: the picker hands a branch end the smallest tier and the
        # short branches get nothing; a tip_tier puts one named part on every
        # branch end at density 1, and the solve lands the total WITH it.
        path = _tree(tmp_path)
        names = ("fir_foliage_f", "fir_foliage_a", "fir_foliage_h", "fir_foliage")
        meshes = tuple(f"/G/SM_{n}" for n in names)
        areas = (0.005, 0.009, 0.0225, 0.09)
        plain = solve_graded(path, _base(), meshes, areas, LadderSpec(), 1.0)
        capped = solve_graded(
            path,
            _base(),
            meshes,
            areas,
            LadderSpec(tip_tier="_h"),
            1.0,
            names=names,
        )
        assert plain.tip_cap_instances == 0
        assert capped.tip_cap_instances == 10  # one per side branch end
        # main placements (gen >= 2) plus the apex still ride beside the cap
        assert capped.instances - capped.tip_cap_instances >= 2
        # The cap carries 10 x 0.0225 m2 of the 1.0 m2 target, so the main
        # layer is solved to a LOWER density than without it.
        assert capped.density <= plain.density
        assert abs(capped.area_m2 - 1.0) < 0.5

    def test_a_tip_tier_needs_the_prototype_names(self, tmp_path):
        path = _tree(tmp_path)
        with pytest.raises(ValueError, match="prototype names"):
            solve_graded(
                path,
                _base(),
                ("/G/a", "/G/b"),
                (0.1, 0.2),
                LadderSpec(tip_tier="_h"),
                1.0,
            )


class TestLeaderLayer:
    """Sprays along the conifer leader (XRFF-524, 2026-10-05).

    The apex layer puts ONE part at the tip and the main layer starts above the
    trunk, so the leader above the top whorl was a bare pole with a lonely spray.
    ``_tree``'s trunk is 12 m and its topmost first-order branch attaches at
    11 m, so the leader is 1 m.
    """

    def test_the_leader_is_the_trunk_above_its_topmost_first_order_branch(
        self, tmp_path
    ):
        span = leader_span(_tree(tmp_path))
        assert span.trunk_m == pytest.approx(12.0)
        assert span.length_m == pytest.approx(1.0)
        assert span.start_along == pytest.approx(11.0 / 12.0)

    def test_a_trunk_with_no_branches_has_no_leader(self, tmp_path):
        assert leader_span(_tree(tmp_path, branches=0)) is None

    def test_n_sprays_each_in_the_middle_of_its_own_stretch(self, tmp_path):
        path = _tree(tmp_path)
        ladder = LadderSpec(leader_spacing_m=0.3, leader_tier=("_h",))
        spec = leader_layer_distributor(_base(), ladder, leader_span(path))
        assert spec.branch_density == 3  # 1.0 m / 0.3 m = 3.3 -> 3
        assert spec.generation_band == (1, 1)
        assert spec.conditions is None
        # not the apex part's random seed: same (branch, loop) index, same draws
        assert spec.random_seed != _base().random_seed
        placed = simulate_placements(path, spec)
        assert len(placed) == 3
        assert all(p.generation == 1 for p in placed)
        # a sixth of a metre in, then every third of a metre; never the tip
        along = [p.along_branch for p in placed]
        assert along == pytest.approx([(11 + 1 / 6) / 12, 11.5 / 12, (11 + 5 / 6) / 12])
        assert max(along) < 1.0

    def test_no_layer_when_off_too_short_or_without_a_span(self, tmp_path):
        span = leader_span(_tree(tmp_path))
        assert leader_layer_distributor(_base(), LadderSpec(), span) is None
        short = LadderSpec(leader_spacing_m=2.0)  # the leader is 1 m
        assert leader_layer_distributor(_base(), short, span) is None
        assert leader_layer_distributor(_base(), LadderSpec(leader_spacing_m=0.3), None) is None

    def test_at_least_two_samples(self, tmp_path):
        # 1 m at 0.9 m spacing rounds to ONE sample, and at density 1 the
        # distributor places at the tip, underneath the apex part.
        spec = leader_layer_distributor(
            _base(), LadderSpec(leader_spacing_m=0.9), leader_span(_tree(tmp_path))
        )
        assert spec.branch_density == 2

    def test_the_tier_is_the_first_suffix_the_palette_has(self):
        names = ("pine_foliage_a", "pine_foliage_lateral_c", "pine_foliage")
        both = LadderSpec(leader_tier=("_h", "lateral_c"))
        assert leader_tier_index(names, both) == 1
        assert leader_tier_index(names, LadderSpec(leader_tier=("_h",))) is None
        assert leader_tier_index(names, LadderSpec()) is None

    def test_the_solve_counts_the_leader_as_fixed_instances_and_area(self, tmp_path):
        path = _tree(tmp_path)
        names = ("fir_foliage_f", "fir_foliage_a", "fir_foliage_h", "fir_foliage")
        meshes = tuple(f"/G/SM_{n}" for n in names)
        areas = (0.005, 0.009, 0.0225, 0.09)
        plain = LadderSpec(tip_tier="_h")
        led = LadderSpec(tip_tier="_h", leader_spacing_m=0.3, leader_tier=("_h",))
        before = solve_graded(path, _base(), meshes, areas, plain, 1.0, names=names)
        after = solve_graded(path, _base(), meshes, areas, led, 1.0, names=names)
        assert before.leader_instances == 0
        assert after.leader_instances == 3
        assert after.instances - after.leader_instances >= 2  # main + apex + cap
        # the leader's area comes off the main layer's budget
        assert after.density <= before.density
        assert abs(after.area_m2 - 1.0) < 0.5

    def test_a_leader_needs_the_names_and_a_tier_the_palette_has(self, tmp_path):
        path = _tree(tmp_path)
        ladder = LadderSpec(leader_spacing_m=0.3, leader_tier=("_zz",))
        args = (path, _base(), ("/G/a", "/G/b"), (0.1, 0.2), ladder, 1.0)
        with pytest.raises(ValueError, match="leader_tier"):
            solve_graded(*args, names=("a", "b"))
        with pytest.raises(ValueError, match="leader_tier"):
            solve_graded(*args)

    def test_the_plan_layer_places_the_tier_part_on_generation_one(self, tmp_path):
        path = _tree(tmp_path)
        names = ("fir_foliage_f", "fir_foliage_h")
        meshes = ("/G/SM_f", "/G/SM_h")
        ladder = LadderSpec(leader_spacing_m=0.3, leader_tier=("_h",))
        layer = _leader_layer(_base(), ladder, names, meshes, leader_span(path))
        assert layer.distributor.generation_band == (1, 1)
        assert [e.mesh for e in layer.palette] == ["/G/SM_h"]
        # no layer when the palette lacks the tier
        other = LadderSpec(leader_spacing_m=0.3, leader_tier=("_zz",))
        assert _leader_layer(_base(), other, names, meshes, leader_span(path)) is None


class TestOfflineFlatMask:
    """A species-level mask_fraction on the offline flat path (2026-09-16).

    Owner: beech rosettes toward the branch ends sit "in close and regular
    succession". PVE cannot randomise spacing; a masked palette makes a
    random 1-in-n of the evenly spaced samples spawn nothing, and the solve
    raises the density so the expected count and leaf area are unchanged.
    """

    def _plan(self, tmp_path, mask):
        from growpy.config.pve_calibration import SpeciesCalibration
        from growpy.io.unreal.pve_asset_script import build_species_asset_spec
        from growpy.io.unreal.pve_graph_plan import (
            GrowthJson,
            _offline_chain,
            prototype_leaf_areas,
        )

        assets = build_species_asset_spec("european_beech")
        calibration = SpeciesCalibration(
            species="european_beech",
            relative_start=0.4,
            fraction=0.03,
            prototype_leaf_area_m2=None,
            palette_flat_mean_triangles=None,
            history_relative_start=0.4,
            trees={},
            fullness=2.0,
            mask_fraction=mask,
            build_from="offline",
        )
        entry = GrowthJson(
            path=_tree(tmp_path, branches=12),
            species="european_beech",
            tree_id="r08_h10m",
        )
        return _offline_chain(
            entry, calibration, "SK_Beech", assets, prototype_leaf_areas(assets), PROFILE_MEAN
        )

    def test_a_mask_keeps_the_expected_count_and_area_at_a_higher_density(self, tmp_path):
        from growpy.io.unreal.pve_graph_builder import mask_fraction_of

        plain = self._plan(tmp_path, 0.0)
        masked = self._plan(tmp_path, 0.375)  # 3 masks over the 5 beech rosettes
        assert plain.chain.palette is None
        assert masked.chain.palette is not None
        assert mask_fraction_of(masked.chain.palette) == pytest.approx(0.375)
        assert (
            masked.chain.distributor.branch_density
            > plain.chain.distributor.branch_density
        )
        assert masked.detail["mask_fraction"] == pytest.approx(0.375)
        assert masked.detail["placements"] > masked.instances
        # Same leaf-area target, landed within the staircase either way.
        assert abs(masked.detail["predicted_m2"] - plain.detail["predicted_m2"]) < (
            0.35 * plain.detail["target_m2"]
        )

    def test_an_unspellable_mask_is_refused(self, tmp_path):
        with pytest.raises(ValueError, match="nearest"):
            self._plan(tmp_path, 0.3)


class TestLeafAreaCeilingAndCappedScale:
    """E279 (2026-12-19): the oak's leaf-area ceiling, and the area a capped tree
    reports when its pose already scales the twigs (oak: base scale 3.0)."""

    def _plan(self, tmp_path, pose_scale=1.0, cap=None, **calibration_kwargs):
        from growpy.config.pve_calibration import SpeciesCalibration, TwigPose
        from growpy.io.unreal.pve_asset_script import build_species_asset_spec
        from growpy.io.unreal.pve_graph_plan import (
            GrowthJson,
            _offline_chain,
            prototype_leaf_areas,
        )

        assets = build_species_asset_spec("european_beech")
        calibration = SpeciesCalibration(
            species="european_beech",
            relative_start=0.4,
            fraction=0.03,
            prototype_leaf_area_m2=None,
            palette_flat_mean_triangles=None,
            history_relative_start=0.4,
            trees={},
            fullness=2.0,
            build_from="offline",
            pose=TwigPose(base_scale=pose_scale),
            **calibration_kwargs,
        )
        entry = GrowthJson(
            path=_tree(tmp_path, branches=12),
            species="european_beech",
            tree_id="r08_h10m",
        )
        areas = prototype_leaf_areas(assets)
        return _offline_chain(
            entry, calibration, "SK_Beech", assets, areas, PROFILE_MEAN, cap
        )

    def test_the_ceiling_becomes_the_target(self, tmp_path):
        free = self._plan(tmp_path)
        held = self._plan(tmp_path, max_leaf_area_m2=free.detail["target_m2"] / 2)
        assert held.detail["target_m2"] == pytest.approx(free.detail["target_m2"] / 2)
        assert held.instances < free.instances

    def test_a_capped_tree_with_a_pose_scale_reports_its_real_area(self, tmp_path):
        free = self._plan(tmp_path, pose_scale=2.0)
        cap = max(1, free.instances // 4)
        capped = self._plan(tmp_path, pose_scale=2.0, cap=cap, max_base_scale=10.0)
        # the scale fills the gap to the target, so the area is the target, not
        # target x pose scale^2 (the 12-19 oak plan showed 9x on two trees)
        assert capped.detail["capped"]
        assert capped.detail["predicted_m2"] == pytest.approx(
            capped.detail["target_m2"], rel=0.02
        )
        assert capped.chain.distributor.base_scale > 2.0


class TestCompoundLayout:
    def test_fill_cap_and_apex_are_laid_out_and_counted(self, tmp_path):
        path = _tree(tmp_path)
        names = [f"test_compound_p0{i}" for i in range(5)]
        meshes = tuple(f"/G/SM_{n}_ZUP" for n in names)
        areas = (0.13, 0.19, 0.29, 0.45, 0.67)
        layout = compound_layout(
            path, _base(), names, meshes, areas, CompoundSpec(), longest_branch_m=12.0
        )
        # fill over the three small tiers, graded
        assert [e.mesh for e in layout.palette] == list(meshes[:3])
        assert layout.distributor.conditions is not None
        assert layout.distributor.generation_band == (2, None)
        assert layout.distributor.relative_start == pytest.approx(0.15)
        assert layout.distributor.relative_end == pytest.approx(0.90)
        # spacing rule: 12 m * 0.75 / 0.4 m = 22.5 -> 22 (or 23)
        assert layout.distributor.branch_density in (22, 23)
        # tip cap on p00 at density 1 over gen >= 2, apex on p02 on the leader
        assert len(layout.layers) == 2
        cap, apex = layout.layers
        assert cap.palette == (PaletteEntry(mesh=meshes[0]),)
        assert cap.distributor.branch_density == 1
        assert cap.distributor.generation_band == (2, None)
        assert apex.palette == (PaletteEntry(mesh=meshes[2]),)
        assert apex.distributor.generation_band == (1, 1)
        assert layout.apex_instances == 1
        assert layout.cap_instances == 10  # one per side branch end
        assert layout.instances == (
            layout.fill_instances + layout.cap_instances + layout.apex_instances
        )
        assert layout.area_m2 > 0

    def test_size_bins_pick_the_bin_holding_the_host_diameter(self, tmp_path):
        # every side branch of _tree is 40 mm thick: S (0-30) is unreachable and
        # dropped, all fill picks are M whatever the leaf areas (graded_palette
        # would sort by those); the S cap still resolves
        path = _tree(tmp_path)
        names = ["x_compound_S_p00", "x_compound_M_p00", "x_compound_L_p00"]
        meshes = tuple(f"/G/SM_{n}" for n in names)
        spec = CompoundSpec(
            size_bins_mm=(("S", 0.0, 30.0), ("M", 30.0, 60.0), ("L", 60.0, 90.0)),
            cap_tier="S_p00",
            apex_tier="M_p00",
        )
        layout = compound_layout(
            path, _base(), names, meshes, (0.9, 0.5, 0.1), spec, longest_branch_m=12.0
        )
        assert [e.mesh for e in layout.palette] == list(meshes[1:])
        # each pick is the bin holding its host diameter (near a branch base the
        # host radius blends into the trunk's, so a few picks are L)
        lo, hi = scale_range_cm(path, spec.fill_relative_start, spec.fill_relative_end)
        picks = {"M": 0, "L": 0}
        for p in simulate_placements(path, layout.distributor):
            (i,) = pick_candidates(
                {"scale": p.branch_scale}, layout.palette, layout.distributor.conditions
            )
            want = "M" if (lo + p.branch_scale * (hi - lo)) * 20 < 60.0 else "L"
            assert "ML"[i] == want or abs((lo + p.branch_scale * (hi - lo)) * 20 - 60) < 1
            picks[want] += 1
        assert picks["M"] > picks["L"] > 0
        assert layout.layers[0].palette == (PaletteEntry(mesh=meshes[0]),)

    def test_size_bins_split_at_their_edges(self, tmp_path):
        # thinnest host 40 mm: S starts at 0, M is chained so the split is the 50 mm edge
        path = _tree(tmp_path)
        spec = CompoundSpec(size_bins_mm=(("S", 0.0, 50.0), ("M", 50.0, 100.0)))
        lo, hi = scale_range_cm(path, spec.fill_relative_start, spec.fill_relative_end)
        t_s, t_m = size_bin_targets(path, spec, ["a_S_p00", "a_M_p00"])
        assert t_s == 0.0
        assert lo + (t_s + t_m) / 2 * (hi - lo) == pytest.approx(50.0 / 20.0)

    def test_a_bin_above_the_thickest_host_is_dropped(self, tmp_path):
        spec = CompoundSpec(
            size_bins_mm=(("S", 0.0, 50.0), ("M", 50.0, 500.0), ("L", 500.0, 600.0))
        )
        names = ["a_S_p00", "a_M_p00", "a_L_p00"]
        targets = size_bin_targets(_tree(tmp_path), spec, names)
        assert targets[2] is None and targets[1] is not None

    def test_the_top_bin_target_is_capped_at_the_thickest_host(self, tmp_path):
        # a 5 m beech at the 1.2 cut: the chained M target overshoots 1,
        # yet M is still reached
        path = _tree(tmp_path)
        lo, hi = scale_range_cm(path, 0.15, 0.90)
        edge = 20 * (lo + 0.9 * (hi - lo))
        spec = CompoundSpec(size_bins_mm=(("S", 0.0, edge), ("M", edge, 20 * hi + 10)))
        t_s, t_m = size_bin_targets(path, spec, ["a_S_p00", "a_M_p00"])
        assert 2 * 0.9 - t_s > 1.0  # the chained target would overshoot
        assert t_m == 1.0

    def test_size_bins_that_no_chained_target_fits_are_refused(self, tmp_path):
        spec = CompoundSpec(size_bins_mm=(("S", 0.0, 50.0), ("M", 50.0, 52.0)))
        with pytest.raises(ValueError, match="no chained target fits"):
            size_bin_targets(_tree(tmp_path), spec, ["a_S_p00", "a_M_p00"])

    def test_an_unknown_tier_is_refused(self, tmp_path):
        path = _tree(tmp_path)
        names = ["x_compound_p00", "x_compound_p01"]
        with pytest.raises(ValueError, match="tier 'p02'"):
            compound_layout(
                path,
                _base(),
                names,
                ("/G/a", "/G/b"),
                (0.1, 0.2),
                CompoundSpec(fill_tiers=("p00", "p01"), apex_tier="p02"),
                longest_branch_m=5.0,
            )


class TestMeanTriangles:
    def test_counts_faceVertexCounts_entries(self, tmp_path):
        a = tmp_path / "a_static.usda"
        b = tmp_path / "b_static.usda"
        a.write_text('def Mesh "m" {\n int[] faceVertexCounts = [3, 3, 3, 3]\n}\n')
        b.write_text('def Mesh "m" {\n int[] faceVertexCounts = [3, 3]\n}\n')
        assert mean_triangles_per_prototype([a, b]) == pytest.approx(3.0)

    def test_no_faces_is_refused(self, tmp_path):
        empty = tmp_path / "e_static.usda"
        empty.write_text("#usda 1.0\n")
        with pytest.raises(ValueError, match="faceVertexCounts"):
            mean_triangles_per_prototype([empty])


class TestRandomizeScaleInTheSolve:
    """XRFF-467: the solve has to divide E[scale^2] back out.

    Randomising instance scale raises the area each instance carries (E[U^2]
    >= 1 for any spread about 1.0), so a solve that ignores it asks for the
    same instance count and lands the tree over its target -- invisibly,
    because neither the count nor the triangle telemetry moves.
    """

    def test_the_identity_range_changes_nothing(self, tmp_path):
        path = _tree(tmp_path)
        plain = solve_flat(path, _base(), 0.02, 4.0)
        identity = solve_flat(path, _base(randomize_scale=(1.0, 1.0)), 0.02, 4.0)
        assert identity.density == plain.density
        assert identity.area_m2 == pytest.approx(plain.area_m2)

    def test_a_spread_lowers_the_density_it_asks_for(self, tmp_path):
        path = _tree(tmp_path)
        plain = solve_flat(path, _base(), 0.02, 4.0)
        varied = solve_flat(path, _base(randomize_scale=(0.7, 1.3)), 0.02, 4.0)
        assert varied.instance_area_m2 == pytest.approx(0.02 * 1.03)
        assert varied.instances <= plain.instances
        # Both still land on the target; that is the point of the correction.
        assert abs(varied.error) < 0.10

    def test_base_scale_enters_the_solve_as_its_square(self, tmp_path):
        # XRFF-474: base_scale is the free leaf-area lever once the cap
        # binds; the solve must credit each instance base_scale^2 x area.
        path = _tree(tmp_path)
        plain = solve_flat(path, _base(), 0.02, 4.0)
        scaled = solve_flat(path, _base(base_scale=2.0), 0.02, 4.0)
        assert scaled.instance_area_m2 == pytest.approx(0.02 * 4.0)
        assert scaled.instances < plain.instances
        assert abs(scaled.error) < 0.10


class TestSolveCompoundSpacing:
    def _args(self, tmp_path):
        names = [f"t_compound_p0{i}" for i in range(3)]
        return (_tree(tmp_path), _base(), names, tuple(f"/G/{n}" for n in names),
                (0.01, 0.02, 0.03), CompoundSpec(cap_tier=None, apex_tier=None), 12.0)  # fmt: skip

    def test_lands_the_fill_on_the_leaf_area_target(self, tmp_path):
        args = self._args(tmp_path)
        free = compound_layout(*args)
        solved = solve_compound_spacing(*args, free.area_m2 / 2.0)
        assert solved.area_m2 == pytest.approx(free.area_m2 / 2.0, rel=0.15)
        assert solved.distributor.branch_density < free.distributor.branch_density

    def test_an_unreachable_target_returns_the_sparsest_fill(self, tmp_path):
        solved = solve_compound_spacing(*self._args(tmp_path), 1e-6)
        assert solved.distributor.branch_density == 2


def _tapered_tree(tmp_path: Path) -> Path:
    """``_tree`` with side branches tapering 0.04 m -> 0.005 m, so thick inner
    wood and thin tips exist for the E207 bare zone."""
    path = _tree(tmp_path)
    data = json.loads(path.read_text())
    radii = data["points"]["attributes"]["budLateralMeristem"]["values"]
    for points in data["primitives"]["points"][1:]:
        for k, p in enumerate(points[1:], start=1):
            radii[p] = [0.04 - 0.035 * k / (len(points) - 1), 0.0]
    path.write_text(json.dumps(data))
    return path


class TestTwigRuleV2:
    """E207: compound parts on the inner wood, a bare zone on the thick wood."""

    def test_the_mask_target_puts_the_picker_split_at_the_cut(self):
        from growpy.io.unreal.pve_graph_builder import ConditionInfluence, ConditionSpec
        from growpy.io.unreal.pve_offline_solve import bare_mask_entry, bare_mask_target

        target = bare_mask_target(0.5, 0.3)
        assert target == pytest.approx(0.7)
        entries = (
            PaletteEntry(mesh="/G/a", attributes=PaletteAttributes(scale=0.3)),
            bare_mask_entry(target),
        )
        crisp = ConditionSpec(
            scale=ConditionInfluence(weight=1.0), cutoff_threshold=0.0
        )
        assert pick_candidates({"scale": 0.45}, entries, crisp) == [0]
        assert pick_candidates({"scale": 0.55}, entries, crisp) == [1]

    def test_the_bare_zone_masks_thick_wood_and_lands_the_target(self, tmp_path):
        from growpy.io.unreal.pve_offline_solve import bare_mask_entry

        path = _tapered_tree(tmp_path)
        meshes = ("/G/SM_small", "/G/SM_mid", "/G/SM_big")
        areas = (0.005, 0.01, 0.03)
        plain = solve_graded(path, _base(), meshes, areas, LadderSpec(), 1.0)
        bare = solve_graded(
            path, _base(), meshes, areas, LadderSpec(bare_radius_quantile=0.7), 1.0
        )
        assert plain.bare_mask_target is None
        assert bare.bare_mask_target > bare.scale_targets[-1]
        assert abs(bare.area_m2 - 1.0) < 0.5
        # the masked placements are the thick ones
        from growpy.io.unreal.pve_graph_builder import ConditionInfluence, ConditionSpec
        from growpy.io.unreal.pve_graph_plan import graded_palette

        placed = simulate_placements(
            path, _base(branch_density=bare.density, generation_band=(2, None))
        )
        entries = graded_palette(meshes, areas, bare.scale_targets) + (
            bare_mask_entry(bare.bare_mask_target),
        )
        conditions = ConditionSpec(
            scale=ConditionInfluence(weight=1.0), cutoff_threshold=0.1
        )
        # near the cut the picker draws between the mask and the top tier (soft
        # split, cutoff 0.1); every placement that may draw the mask is thick
        picks = [
            (r, pick_candidates({"scale": r}, entries, conditions))
            for r in (p.branch_scale for p in placed)
        ]
        masked = [r for r, c in picks if 3 in c]
        kept = [r for r, c in picks if 3 not in c]
        assert masked and kept
        assert min(masked) > sorted(kept)[len(kept) // 2]

    def test_the_apex_stays_a_twig_spray_when_compounds_join(self):
        from growpy.io.unreal.pve_offline_solve import apex_index

        names = ("fir_a", "fir_foliage", "douglas_fir_compound_L_p00")
        areas = (0.01, 0.09, 0.2)
        assert apex_index(names, areas, LadderSpec(compound_tiers=("L_p00",))) == 1
        assert apex_index(names, areas, LadderSpec()) == 2
        assert apex_index((), areas, LadderSpec(compound_tiers=("L_p00",))) == 2

    def test_joined_compounds_rank_above_the_sprays_whatever_their_area(self):
        # E207 round 2: compounds scaled to 0.4 carry less area than the big spray
        from growpy.io.unreal.pve_graph_plan import graded_palette
        from growpy.io.unreal.pve_offline_solve import compound_flags

        names = ("fir_a", "fir_foliage", "dfir_compound_S_p00")
        flags = compound_flags(names, LadderSpec(compound_tiers=("S_p00",)))
        assert flags == [False, False, True]
        assert compound_flags(names, LadderSpec()) is None
        args = (("/a", "/b", "/c"), (0.01, 0.09, 0.02), (0.1, 0.2, 0.3))
        palette = graded_palette(*args, flags)
        assert [e.attributes.scale for e in palette] == [0.1, 0.2, 0.3]
        plain = graded_palette(*args)
        assert [e.attributes.scale for e in plain] == [0.1, 0.3, 0.2]

    def test_compound_tiers_join_the_twig_palette_by_suffix(self):
        from dataclasses import dataclass

        from growpy.io.unreal.pve_graph_plan import join_compound_tiers

        @dataclass(frozen=True)
        class Proto:
            name: str
            part_scale: float = 1.0

        @dataclass(frozen=True)
        class Assets:
            species: str
            prototypes: tuple

        twigs = Assets("douglas_fir", (Proto("fir_a"), Proto("fir_foliage")))
        compound = Assets(
            "douglas_fir",
            tuple(Proto(f"douglas_fir_compound_{b}_p00") for b in ("S", "M", "L")),
        )
        joined = join_compound_tiers(twigs, compound, ("S_p00", "L_p00"))
        assert [p.name for p in joined.prototypes] == [
            "fir_a",
            "fir_foliage",
            "douglas_fir_compound_S_p00",
            "douglas_fir_compound_L_p00",
        ]
        with pytest.raises(ValueError, match="X_p00"):
            join_compound_tiers(twigs, compound, ("X_p00",))
        scaled = join_compound_tiers(
            twigs, compound, ("S_p00",), 0.4
        )  # E207 round 2: natural size under base scale 2.5
        assert scaled.prototypes[-1].part_scale == 0.4


class TestConiferTop:
    """E207 round 3 (owner 2026-12-03): the top above the last whorl is its own zone."""

    def test_the_top_takes_a_flat_ramp_at_its_own_scale(self, tmp_path):
        from growpy.io.unreal.pve_offline_solve import top_distributor

        base = _base(scale_ramp=(1.0, 0.18), scale_ramp_basis="PLANT", base_scale=2.5)
        assert top_distributor(base, LadderSpec()) is base
        top = top_distributor(base, LadderSpec(top_scale=1.5))
        assert top.scale_ramp == (1.0, 1.0) and top.base_scale == 1.5
        ladder = LadderSpec(leader_spacing_m=0.3, leader_tier=("_h",), top_scale=1.5)
        leader = leader_layer_distributor(base, ladder, leader_span(_tree(tmp_path)))
        assert leader.scale_ramp == (1.0, 1.0) and leader.base_scale == 1.5
        placed = simulate_placements(_tree(tmp_path), leader)
        assert all(p.scale == pytest.approx(1.5) for p in placed)

    def test_the_solve_counts_the_top_at_its_scale(self, tmp_path):
        path = _tree(tmp_path)
        names = ("fir_foliage_f", "fir_foliage_h", "fir_foliage")
        meshes = tuple(f"/G/SM_{n}" for n in names)
        areas = (0.005, 0.0225, 0.09)
        base = _base(scale_ramp=(1.0, 0.18), scale_ramp_basis="PLANT")
        plain = LadderSpec(leader_spacing_m=0.3, leader_tier=("_h",))
        top = LadderSpec(leader_spacing_m=0.3, leader_tier=("_h",), top_scale=2.0)
        a = solve_graded(path, base, meshes, areas, plain, 5.0, names=names)
        b = solve_graded(path, base, meshes, areas, top, 5.0, names=names)
        # a bigger top carries more of the target, so the main layer needs no more
        assert b.leader_instances == a.leader_instances == 3
        assert b.density <= a.density

    def test_the_top_whorl_is_one_node_halfway_up_the_leader(self, tmp_path):
        # round 4 (owner 2026-12-03): one upward twig at the tip, one small whorl
        # halfway between the topmost branch and the tip, nothing else
        path = _tree(tmp_path)
        ladder = LadderSpec(leader_tier=("_h",), top_scale=2.0, top_whorl_buds=(3, 4))
        spec = leader_layer_distributor(_base(), ladder, leader_span(path))
        assert spec.phyllotaxy_type == "WHORLED" and spec.node_buds == (3, 4)
        assert spec.aim is None and spec.base_scale == 2.0
        placed = simulate_placements(path, spec)
        assert len(placed) == 4  # the root sample is discarded; one node of 3-4 buds
        assert all(p.along_branch == pytest.approx(11.5 / 12.0) for p in placed)

    def test_the_apex_tier_is_named(self):
        from growpy.io.unreal.pve_offline_solve import apex_index

        names = ("fir_a", "fir_foliage", "fir_h")
        areas = (0.01, 0.09, 0.02)
        assert apex_index(names, areas, LadderSpec(top_apex_tier=("_a",))) == 0
        assert apex_index(names, areas, LadderSpec(top_apex_tier=("_zz",))) == 1
