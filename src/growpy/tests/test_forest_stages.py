"""Tests for growpy.pipelines.forest_stages constants and helpers.

The per-species height ceiling and milestone shortfall reporting are covered in
test_milestone_ceiling.py: the ceiling now comes from the authored
tree_asset_lookup.csv Max Height rather than from a simulated growth model.

TestTreeExportContextStages covers the per-tree/per-variant stage functions
extracted in XRFF-289 (resolve_target_dbh, compute_radial_scale,
export_assembly, write_wind_json, write_pve_json, write_previews,
write_icons, derive_static). Each uses a stub TreeExportContext with mocked
I/O -- no bpy, no Grove.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from growpy.config.core import GrowPyConfig
from growpy.pipelines.forest_stages import (
    GROWTH_CYCLE_LIMIT,
    SMOOTH_ITERATIONS,
    STAGES,
    _base_flare_for,
    _growth_data_json_settings,
    _min_branch_radius_fraction_for,
    _min_point_spacing_for,
    compute_radial_scale,
    derive_static,
    export_obj_direct,
    export_assembly,
    resolve_target_dbh,
    write_export_control,
    write_icons,
    write_previews,
    export_growth_json_only,
    write_growth_data_json,
    write_pve_json,
    write_wind_json,
)
from growpy.io.tamf import write_tamf
from growpy.pipelines.tree_export_context import TreeExportContext


class TestForestStagesConstants:
    """Tests for pipeline constants."""

    def test_growth_cycle_limit(self):
        assert isinstance(GROWTH_CYCLE_LIMIT, int)
        assert GROWTH_CYCLE_LIMIT > 0

    def test_smooth_iterations(self):
        assert isinstance(SMOOTH_ITERATIONS, int)
        assert SMOOTH_ITERATIONS >= 0


def _make_ctx(**overrides) -> TreeExportContext:
    """A stub TreeExportContext with sensible defaults, no bpy/Grove required."""
    defaults = {
        # the yield-table path; the measured DBH table has its own tests below
        "cfg": GrowPyConfig(export_dbh_target_table=""),
        "species_name": "European beech",
        "species_clean": "european_beech",
        "fid": 1,
        "tree_idx": 0,
        "height": 10.0,
        "grove_dbh": 0.15,
        "skeleton": MagicMock(name="skeleton"),
        "bones_info": ["bone0"],
        "twig_usd_map": {"twig_a": Path("twig_a.usda")},
        "instances_dir": Path("Instances"),
        "timer": MagicMock(),
        "grove": MagicMock(name="grove"),
        "use_skeletal": True,
        "use_static_only": False,
        "skip_validation": False,
        "include_grove_attributes": False,
        "skip_pve_json": False,
        "model": MagicMock(name="model"),
        "variant_name": None,
        "variant_idx": 0,
        "twig_density": 1.0,
        "tree_dir": Path("out/european_beech/tree_0001"),
        "file_prefix": "european_beech_h10m_d15cm",
    }
    defaults.update(overrides)
    ctx = TreeExportContext(**{k: v for k, v in defaults.items() if k in _CTX_FIELDS})
    for k, v in defaults.items():
        if k not in _CTX_FIELDS:
            setattr(ctx, k, v)
    return ctx


_CTX_FIELDS = {
    "cfg", "species_name", "species_clean", "fid", "tree_idx", "height",
    "grove_dbh", "skeleton", "bones_info", "twig_usd_map", "instances_dir",
    "timer", "grove", "use_skeletal", "use_static_only", "skip_validation",
    "include_grove_attributes", "skip_pve_json",
}


class TestResolveTargetDbh:
    """Tests for resolve_target_dbh (XRFF-289)."""

    def _patches(self, h_dbh_model=None):
        return patch.multiple(
            "growpy.pipelines.forest_stages",
            get_height_dbh_model=MagicMock(return_value=h_dbh_model),
            load_target_dbh_from_preset=MagicMock(return_value=[]),
            predict_dbh_from_height_model=MagicMock(return_value=0.2),
        )

    def test_no_model_no_csv_keeps_grove_dbh(self):
        ctx = _make_ctx(grove_dbh=0.12)
        with self._patches(h_dbh_model=None):
            resolve_target_dbh(
                ctx, cycle=1, h_dbh_model_cache={}, target_dbh_cache={}, csv_dbh_map={}
            )
        assert ctx.target_dbh_m is None
        assert ctx.dbh_from_csv is False
        assert ctx.filename_dbh == 0.12

    def test_height_dbh_model_sets_target(self):
        ctx = _make_ctx(height=10.0)
        with self._patches(h_dbh_model={"a": 1}):
            resolve_target_dbh(
                ctx, cycle=1, h_dbh_model_cache={}, target_dbh_cache={}, csv_dbh_map={}
            )
        assert ctx.target_dbh_m == 0.2
        assert ctx.filename_dbh == 0.2
        assert ctx.dbh_from_csv is False

    def test_csv_override_wins(self):
        ctx = _make_ctx(fid=7, height=10.0)
        with self._patches(h_dbh_model={"a": 1}):
            resolve_target_dbh(
                ctx, cycle=1, h_dbh_model_cache={}, target_dbh_cache={},
                csv_dbh_map={7: 0.33},
            )
        assert ctx.target_dbh_m == 0.33
        assert ctx.filename_dbh == 0.33
        assert ctx.dbh_from_csv is True

    def test_legacy_cache_fallback_used_when_no_height_model(self):
        """species already resolved (in h_dbh_model_cache) to 'no model', so the
        pre-populated target_dbh_cache fallback is used instead of being
        recomputed."""
        ctx = _make_ctx(species_name="oak")
        with self._patches(h_dbh_model=None):
            resolve_target_dbh(
                ctx, cycle=2,
                h_dbh_model_cache={"oak": None},
                target_dbh_cache={"oak": [0.1, 0.25, 0.4]},
                csv_dbh_map={},
            )
        assert ctx.target_dbh_m == 0.25
        assert ctx.filename_dbh == 0.25


class TestComputeRadialScale:
    """Tests for compute_radial_scale (XRFF-289)."""

    def test_no_target_dbh_keeps_scale_one(self):
        ctx = _make_ctx(target_dbh_m=None, grove_dbh=0.1)
        compute_radial_scale(ctx)
        assert ctx.radial_scale == 1.0

    def test_csv_dbh_clamps_wider_range(self):
        ctx = _make_ctx(target_dbh_m=1.0, grove_dbh=0.1, dbh_from_csv=True)
        ctx.cfg.export_dbh_from_allometry = True
        compute_radial_scale(ctx)
        assert ctx.radial_scale == pytest.approx(5.0)  # clamped at 5.0, not 10x
        assert ctx.filename_dbh == pytest.approx(0.1 * 5.0)

    def test_allometry_nudges_by_the_configured_weight(self):
        """Grove 0.1 m, table 1.0 m: at w = 0.5 the scale is sqrt(10), not the
        old clamp at 2.0 -- Grove's own diameter keeps half its say."""
        ctx = _make_ctx(target_dbh_m=1.0, grove_dbh=0.1, dbh_from_csv=False)
        ctx.cfg.export_dbh_from_allometry = True
        ctx.cfg.export_dbh_nudge_weight = 0.5
        with patch(
            "growpy.pipelines.forest_stages.correction_weight", return_value=1.0
        ):
            compute_radial_scale(ctx)
        assert ctx.radial_scale == pytest.approx(10.0**0.5)
        assert ctx.filename_dbh == pytest.approx(0.1 * 10.0**0.5)

    def test_nudge_weight_one_is_the_full_correction_unclamped(self):
        ctx = _make_ctx(target_dbh_m=1.0, grove_dbh=0.1, dbh_from_csv=False)
        ctx.cfg.export_dbh_from_allometry = True
        ctx.cfg.export_dbh_nudge_weight = 1.0
        with patch(
            "growpy.pipelines.forest_stages.correction_weight", return_value=1.0
        ):
            compute_radial_scale(ctx)
        assert ctx.radial_scale == pytest.approx(10.0)

    def test_correction_weight_fades_the_nudge(self):
        ctx = _make_ctx(target_dbh_m=0.4, grove_dbh=0.1, dbh_from_csv=False)
        ctx.cfg.export_dbh_from_allometry = True
        ctx.cfg.export_dbh_nudge_weight = 0.5
        with patch(
            "growpy.pipelines.forest_stages.correction_weight", return_value=0.5
        ):
            compute_radial_scale(ctx)
        assert ctx.radial_scale == pytest.approx(1.0 + (2.0 - 1.0) * 0.5)

    def test_allometry_disabled_keeps_scale_one(self):
        ctx = _make_ctx(target_dbh_m=1.0, grove_dbh=0.1)
        ctx.cfg.export_dbh_from_allometry = False
        compute_radial_scale(ctx)
        assert ctx.radial_scale == 1.0


class TestExportAssembly:
    """Tests for export_assembly (XRFF-289)."""

    def test_success_sets_usd_path_and_flag(self):
        ctx = _make_ctx(dims_suffix="h10m_d15cm")
        with patch(
            "growpy.pipelines.forest_stages.export_tree_as_nanite_assembly",
            return_value=True,
        ) as mock_export:
            export_assembly(ctx)
        assert ctx.export_success is True
        expected_path = ctx.tree_dir / f"{ctx.file_prefix}_assembly{ctx.cfg.usd_ext}"
        assert ctx.usd_path == expected_path
        mock_export.assert_called_once()
        assert mock_export.call_args.kwargs["model"] is ctx.model
        assert mock_export.call_args.kwargs["twig_density"] == ctx.twig_density

    def test_failure_sets_flag_false(self):
        ctx = _make_ctx()
        with patch(
            "growpy.pipelines.forest_stages.export_tree_as_nanite_assembly",
            return_value=False,
        ):
            export_assembly(ctx)
        assert ctx.export_success is False

    def test_bone_limit_error_handled_then_reraised(self):
        ctx = _make_ctx()
        err = ValueError("bone limit exceeded")
        with (
            patch(
                "growpy.pipelines.forest_stages.export_tree_as_nanite_assembly",
                side_effect=err,
            ),
            patch(
                "growpy.pipelines.forest_stages._is_bone_limit_error",
                return_value=True,
            ),
            patch(
                "growpy.pipelines.forest_stages._handle_bone_limit_error"
            ) as mock_handle,
            pytest.raises(ValueError),
        ):
            export_assembly(ctx)
        mock_handle.assert_called_once_with(err)


class TestExportObjDirect:
    """Tests for export_obj_direct (XRFF-311, config.export_mode == "helios")."""

    def test_success_sets_obj_path_and_flag(self, tmp_path):
        ctx = _make_ctx(tree_dir=tmp_path)
        obj_path = tmp_path / "european_beech_tree_1_helios.obj"
        with patch(
            "growpy.io.helios.obj_export.convert_tree_to_obj_direct",
            return_value=obj_path,
        ) as mock_convert:
            export_obj_direct(ctx)

        assert ctx.export_success is True
        assert ctx.usd_path == obj_path
        mock_convert.assert_called_once()
        assert mock_convert.call_args.kwargs["model"] is ctx.model
        assert mock_convert.call_args.kwargs["twig_usd_map"] is ctx.twig_usd_map
        assert mock_convert.call_args.kwargs["tree_id"] == str(ctx.fid)
        # Stage-specific file stem, so the height stages of a tree don't overwrite.
        assert mock_convert.call_args.kwargs["name"] == ctx.file_prefix

    def test_failure_sets_flag_false(self, tmp_path):
        ctx = _make_ctx(tree_dir=tmp_path)
        with patch(
            "growpy.io.helios.obj_export.convert_tree_to_obj_direct",
            return_value=None,
        ):
            export_obj_direct(ctx)
        assert ctx.export_success is False
        assert ctx.usd_path is None

    def test_no_classification_by_default(self, tmp_path):
        ctx = _make_ctx(tree_dir=tmp_path)
        with patch(
            "growpy.io.helios.obj_export.convert_tree_to_obj_direct",
            return_value=tmp_path / "x.obj",
        ) as mock_convert:
            export_obj_direct(ctx)
        assert mock_convert.call_args.kwargs["mat_prefix"] == ""
        assert mock_convert.call_args.kwargs["classification_codes"] is None

    def test_classification_enabled_builds_codes_and_prefix(self, tmp_path):
        ctx = _make_ctx(tree_dir=tmp_path, fid=3)
        ctx.cfg.helios_classification = True
        with patch(
            "growpy.io.helios.obj_export.convert_tree_to_obj_direct",
            return_value=tmp_path / "x.obj",
        ) as mock_convert:
            export_obj_direct(ctx)
        assert mock_convert.call_args.kwargs["mat_prefix"] == "t03_"
        assert mock_convert.call_args.kwargs["classification_codes"] == {
            "leaf": 13, "wood": 23, "bark": 23, "fruit": 23,
        }

    def test_classification_enabled_fid_above_max_falls_back(self, tmp_path):
        ctx = _make_ctx(tree_dir=tmp_path, fid=10)
        ctx.cfg.helios_classification = True
        with patch(
            "growpy.io.helios.obj_export.convert_tree_to_obj_direct",
            return_value=tmp_path / "x.obj",
        ) as mock_convert:
            export_obj_direct(ctx)
        assert mock_convert.call_args.kwargs["mat_prefix"] == ""
        assert mock_convert.call_args.kwargs["classification_codes"] is None

    def test_simplification_ratios_passed_when_enabled(self, tmp_path):
        ctx = _make_ctx(tree_dir=tmp_path)
        ctx.cfg.helios_simplification_enabled = True
        ctx.cfg.helios_simplification_ratios = {
            "bark": 0.2, "wood": 0.2, "leaf": 0.5, "fruit": 0.2,
        }
        with patch(
            "growpy.io.helios.obj_export.convert_tree_to_obj_direct",
            return_value=tmp_path / "x.obj",
        ) as mock_convert:
            export_obj_direct(ctx)
        assert mock_convert.call_args.kwargs["simplification_ratios"] == {
            "bark": 0.2, "wood": 0.2, "leaf": 0.5, "fruit": 0.2,
        }

    def test_simplification_ratios_none_when_disabled(self, tmp_path):
        ctx = _make_ctx(tree_dir=tmp_path)
        with patch(
            "growpy.io.helios.obj_export.convert_tree_to_obj_direct",
            return_value=tmp_path / "x.obj",
        ) as mock_convert:
            export_obj_direct(ctx)
        assert mock_convert.call_args.kwargs["simplification_ratios"] is None


class TestWriteWindJson:
    """Tests for write_wind_json (XRFF-289)."""

    def test_skipped_when_not_skeletal(self):
        ctx = _make_ctx(use_skeletal=False)
        with patch("growpy.io.unreal.wind_json.generate_wind_json") as mock_gen:
            write_wind_json(ctx)
        mock_gen.assert_not_called()

    def test_skipped_when_config_disables_wind(self):
        ctx = _make_ctx(use_skeletal=True)
        ctx.cfg.unreal_generate_wind_data = False
        with patch("growpy.io.unreal.wind_json.generate_wind_json") as mock_gen:
            write_wind_json(ctx)
        mock_gen.assert_not_called()

    def test_generates_when_gated_on(self):
        ctx = _make_ctx(use_skeletal=True, dims_suffix="h10m_d15cm")
        ctx.cfg.unreal_generate_wind_data = True
        with patch("growpy.io.unreal.wind_json.generate_wind_json") as mock_gen:
            write_wind_json(ctx)
        mock_gen.assert_called_once()
        assert mock_gen.call_args.kwargs["skeleton"] is ctx.skeleton

    def test_exception_logged_not_raised(self):
        ctx = _make_ctx(use_skeletal=True)
        ctx.cfg.unreal_generate_wind_data = True
        with patch(
            "growpy.io.unreal.wind_json.generate_wind_json",
            side_effect=RuntimeError("boom"),
        ):
            write_wind_json(ctx)  # must not raise


class TestGrowthDataJson:
    """The post-assembly stage and the growth_json_only export mode (XRFF-439).

    Both reach the exporter through _emit_growth_data_json, which is what makes
    the mode's output identical to the stage's rather than merely similar.
    """

    _EXPORTER = (
        "growpy.io.unreal.pve_growth_data_exporter.generate_growth_data_from_grove"
    )
    _SETTINGS = "growpy.pipelines.forest_stages._growth_data_json_settings"
    _ON = {
        "enabled": True,
        "profile_mean": 0.8215,
        "min_branch_radius": 0.0,
        "min_branch_radius_fraction": 0.06,
    }

    def test_stage_skipped_when_not_skeletal(self):
        ctx = _make_ctx(use_skeletal=False)
        with patch(self._SETTINGS, return_value=self._ON):
            with patch(self._EXPORTER) as mock_gen:
                write_growth_data_json(ctx)
        mock_gen.assert_not_called()

    def test_stage_skipped_when_flag_off(self):
        ctx = _make_ctx(use_skeletal=True)
        with patch(self._SETTINGS, return_value={**self._ON, "enabled": False}):
            with patch(self._EXPORTER) as mock_gen:
                write_growth_data_json(ctx)
        mock_gen.assert_not_called()

    def test_stage_emits_when_gated_on(self):
        ctx = _make_ctx(use_skeletal=True)
        ctx.radial_scale = 0.62
        with patch(self._SETTINGS, return_value=self._ON):
            with patch(self._EXPORTER) as mock_gen:
                write_growth_data_json(ctx)
        mock_gen.assert_called_once()

    def test_mode_ignores_both_gates(self):
        """A mode whose only output is this file must not be able to emit
        nothing because export_skeletal or [unreal.growth_data_json] enabled is
        off. The mode is the opt-in."""
        ctx = _make_ctx(use_skeletal=False)
        ctx.radial_scale = 0.62
        with patch(self._SETTINGS, return_value={**self._ON, "enabled": False}):
            with patch(self._EXPORTER) as mock_gen:
                export_growth_json_only(ctx)
        mock_gen.assert_called_once()
        assert ctx.export_success is True

    def test_mode_and_stage_emit_the_same_file(self):
        """The acceptance claim: the mode's JSON is what the unreal mode would
        have produced for the same tree -- same output path, same arguments."""
        calls = []

        def _capture(**kwargs):
            calls.append(kwargs)

        # The same tree down both paths -- one skeleton, one grove -- so the
        # only thing that differs is which function was called.
        tree = {
            "skeleton": MagicMock(name="skeleton"),
            "grove": MagicMock(name="grove"),
        }

        for fn, skeletal in (
            (write_growth_data_json, True),
            (export_growth_json_only, False),
        ):
            ctx = _make_ctx(use_skeletal=skeletal, **tree)
            ctx.radial_scale = 0.62
            with patch(self._SETTINGS, return_value=self._ON):
                with patch(self._EXPORTER, side_effect=_capture):
                    fn(ctx)

        assert len(calls) == 2
        stage, mode = calls
        assert stage == mode

    def test_radial_scale_is_passed_through_not_defaulted(self):
        # Grove's raw radii are not the calibrated diameter; a 1.0 here emits a
        # trunk several times too thick.
        ctx = _make_ctx(use_skeletal=False)
        ctx.radial_scale = 0.62
        with patch(self._SETTINGS, return_value=self._ON):
            with patch(self._EXPORTER) as mock_gen:
                export_growth_json_only(ctx)
        assert mock_gen.call_args.kwargs["radial_scale"] == 0.62

    def test_output_path_is_the_prefixed_json_beside_the_tree(self):
        ctx = _make_ctx(use_skeletal=False)
        ctx.radial_scale = 1.0
        with patch(self._SETTINGS, return_value=self._ON):
            with patch(self._EXPORTER) as mock_gen:
                export_growth_json_only(ctx)
        out = mock_gen.call_args.kwargs["output_path"]
        assert out == ctx.tree_dir / f"{ctx.file_prefix}_growth_data.json"

    def test_mode_reports_failure_rather_than_raising(self):
        ctx = _make_ctx(use_skeletal=False)
        ctx.radial_scale = 1.0
        with patch(self._SETTINGS, return_value=self._ON):
            with patch(self._EXPORTER, side_effect=RuntimeError("boom")):
                export_growth_json_only(ctx)  # must not raise
        assert ctx.export_success is False

    def test_stage_swallows_the_same_failure(self):
        ctx = _make_ctx(use_skeletal=True)
        ctx.radial_scale = 1.0
        with patch(self._SETTINGS, return_value=self._ON):
            with patch(self._EXPORTER, side_effect=RuntimeError("boom")):
                write_growth_data_json(ctx)  # must not raise


class TestWritePveJson:
    """Tests for write_pve_json (XRFF-289)."""

    def test_skipped_when_not_skeletal(self):
        ctx = _make_ctx(use_skeletal=False)
        with patch(
            "growpy.io.unreal.pve_grove_mapper.generate_pve_from_grove"
        ) as mock_gen:
            write_pve_json(ctx)
        mock_gen.assert_not_called()

    def test_skipped_when_skip_pve_json(self):
        ctx = _make_ctx(use_skeletal=True, skip_pve_json=True)
        with patch(
            "growpy.io.unreal.pve_grove_mapper.generate_pve_from_grove"
        ) as mock_gen:
            write_pve_json(ctx)
        mock_gen.assert_not_called()

    def test_generates_when_gated_on(self):
        ctx = _make_ctx(use_skeletal=True, skip_pve_json=False, tree_idx=3)
        with patch(
            "growpy.io.unreal.pve_grove_mapper.generate_pve_from_grove"
        ) as mock_gen:
            write_pve_json(ctx)
        mock_gen.assert_called_once()
        assert mock_gen.call_args.kwargs["tree_index"] == 3
        assert mock_gen.call_args.kwargs["grove"] is ctx.grove

    def test_forwards_twig_density_for_variant(self):
        """Density variants must get their own twig_density in the PVE JSON
        (XRFF-283) -- otherwise reduced/bare variants render with base foliage."""
        ctx = _make_ctx(
            use_skeletal=True, skip_pve_json=False, twig_density=0.3
        )
        with patch(
            "growpy.io.unreal.pve_grove_mapper.generate_pve_from_grove"
        ) as mock_gen:
            write_pve_json(ctx)
        assert mock_gen.call_args.kwargs["twig_density"] == 0.3

    def test_defaults_twig_density_when_unset(self):
        ctx = _make_ctx(use_skeletal=True, skip_pve_json=False, twig_density=None)
        with patch(
            "growpy.io.unreal.pve_grove_mapper.generate_pve_from_grove"
        ) as mock_gen:
            write_pve_json(ctx)
        assert mock_gen.call_args.kwargs["twig_density"] == 1.0

    def test_pve_config_dir_independent_of_cwd(self):
        """pve_config_dir must resolve via get_project_root(), not a CWD-relative
        Path("data/assets/pve_configs") (XRFF-283)."""
        ctx = _make_ctx(use_skeletal=True, skip_pve_json=False)
        with patch(
            "growpy.pipelines.forest_stages.get_data_directory",
            return_value=Path("/resolved/data"),
        ) as mock_data_dir, patch(
            "growpy.io.unreal.pve_grove_mapper.generate_pve_from_grove"
        ) as mock_gen:
            write_pve_json(ctx)
        mock_data_dir.assert_called_once()
        assert mock_gen.call_args.kwargs["pve_config_dir"] == Path(
            "/resolved/data"
        ) / "assets" / "pve_configs"


class TestWritePreviews:
    """Tests for write_previews (XRFF-289)."""

    def test_generates_preview_and_stashes_bounds(self):
        ctx = _make_ctx(dims_suffix="h10m_d15cm")
        with patch(
            "growpy.pipelines.forest_stages._generate_preview_image",
            return_value="bounds",
        ) as mock_preview:
            write_previews(ctx)
        mock_preview.assert_called_once()
        assert ctx.preview_bounds == "bounds"

    def test_does_not_generate_the_export_control_image(self):
        # Split into its own stage so it can be disabled independently.
        ctx = _make_ctx(dims_suffix="h10m_d15cm")
        with (
            patch(
                "growpy.pipelines.forest_stages._generate_preview_image",
                return_value="bounds",
            ),
            patch(
                "growpy.pipelines.forest_stages._generate_export_control_image"
            ) as mock_control,
        ):
            write_previews(ctx)
        mock_control.assert_not_called()


class TestWriteExportControl:
    """Tests for write_export_control, split out of write_previews."""

    def test_uses_the_preview_bounds_when_previews_ran(self):
        ctx = _make_ctx(dims_suffix="h10m_d15cm")
        ctx.preview_bounds = "bounds"
        with patch(
            "growpy.pipelines.forest_stages._generate_export_control_image"
        ) as mock_control:
            write_export_control(ctx)
        mock_control.assert_called_once()
        assert mock_control.call_args.kwargs["view_bounds"] == "bounds"

    def test_falls_back_to_its_own_bounds_when_previews_are_off(self):
        ctx = _make_ctx(dims_suffix="h10m_d15cm")
        with patch(
            "growpy.pipelines.forest_stages._generate_export_control_image"
        ) as mock_control:
            write_export_control(ctx)
        assert mock_control.call_args.kwargs["view_bounds"] is None


class TestWriteIcons:
    """Tests for write_icons (XRFF-289)."""

    def test_generates_three_views(self):
        ctx = _make_ctx()
        with patch(
            "growpy.pipelines.forest_stages._generate_icon_image"
        ) as mock_icon:
            write_icons(ctx)
        assert mock_icon.call_count == 3
        views = {c.kwargs["view"] for c in mock_icon.call_args_list}
        assert views == {"front", "side", "top"}


class TestDeriveStatic:
    """Tests for derive_static (XRFF-289)."""

    def test_skipped_when_not_skeletal(self):
        ctx = _make_ctx(use_skeletal=False)
        with patch(
            "growpy.pipelines.forest_stages._derive_static_from_skeletal"
        ) as mock_derive:
            derive_static(ctx)
        mock_derive.assert_not_called()
        assert ctx.static_path is None

    def test_skipped_when_export_static_disabled(self):
        ctx = _make_ctx(use_skeletal=True)
        ctx.cfg.export_static = False
        with patch(
            "growpy.pipelines.forest_stages._derive_static_from_skeletal"
        ) as mock_derive:
            derive_static(ctx)
        mock_derive.assert_not_called()

    def test_sets_static_path_when_gated_on(self):
        ctx = _make_ctx(use_skeletal=True)
        ctx.cfg.export_static = True
        with patch(
            "growpy.pipelines.forest_stages._derive_static_from_skeletal",
            return_value="out/static.usdc",
        ):
            derive_static(ctx)
        assert ctx.static_path == "out/static.usdc"


class TestStagesRegistry:
    """Tests for the STAGES registry (XRFF-290).

    generate_forest_stages() drives once-per-tree gating and ordering by
    iterating STAGES directly; that loop itself needs bpy/Grove to exercise
    end-to-end, so it's covered by a real before/after generation run (see
    the XRFF-290 Linear comment) rather than here. These tests cover the
    registry's own structure and gate functions, which are pure.
    """

    def test_stage_names_and_order(self):
        names = [name for name, *_ in STAGES]
        assert names == [
            "wind_json",
            "pve_json",
            "growth_data_json",
            "tamf",
            "preview",
            "export_control",
            "icons",
            "static_derive",
        ]

    def test_once_per_tree_flags(self):
        """pve_json (XRFF-283) and preview run per density variant; the rest don't.

        preview draws twig positions, which are exactly what a density variant
        changes -- running it once per tree would label variant 0's crown as
        every other variant's.
        """
        once_per_tree_by_name = {name: once for name, _gate, _fn, once in STAGES}
        assert once_per_tree_by_name["pve_json"] is False
        assert once_per_tree_by_name["preview"] is False
        # the asset id and twig density in the record differ per variant
        assert once_per_tree_by_name["tamf"] is False
        for name in (
            "wind_json",
            # the growth data IS the skeleton, which does not vary with density
            "growth_data_json",
            "export_control",
            "icons",
            "static_derive",
        ):
            assert once_per_tree_by_name[name] is True, f"{name} should be once_per_tree"

    def test_stage_functions_match_extracted_functions(self):
        expected = {
            "wind_json": write_wind_json,
            "pve_json": write_pve_json,
            "growth_data_json": write_growth_data_json,
            "tamf": write_tamf,
            "preview": write_previews,
            "export_control": write_export_control,
            "icons": write_icons,
            "static_derive": derive_static,
        }
        for name, _gate, fn, _once in STAGES:
            assert fn is expected[name]

    def _gate_for(self, name):
        for stage_name, gate, _fn, _once in STAGES:
            if stage_name == name:
                return gate
        raise AssertionError(f"no stage named {name!r}")

    def test_wind_json_gate_follows_config(self):
        gate = self._gate_for("wind_json")
        ctx = _make_ctx()
        ctx.cfg.unreal_generate_wind_data = True
        assert gate(ctx) is True
        ctx.cfg.unreal_generate_wind_data = False
        assert gate(ctx) is False

    def test_pve_json_gate_follows_skip_flag(self):
        gate = self._gate_for("pve_json")
        ctx = _make_ctx(skip_pve_json=False)
        assert gate(ctx) is True
        ctx.skip_pve_json = True
        assert gate(ctx) is False

    def test_preview_gate_follows_config(self):
        gate = self._gate_for("preview")
        ctx = _make_ctx()
        ctx.cfg.export_previews = True
        assert gate(ctx) is True
        ctx.cfg.export_previews = False
        assert gate(ctx) is False

    def test_icons_gate_follows_config(self):
        gate = self._gate_for("icons")
        ctx = _make_ctx()
        ctx.cfg.export_icons = True
        assert gate(ctx) is True
        ctx.cfg.export_icons = False
        assert gate(ctx) is False

    def test_static_derive_gate_follows_config(self):
        gate = self._gate_for("static_derive")
        ctx = _make_ctx()
        ctx.cfg.export_static = True
        assert gate(ctx) is True
        ctx.cfg.export_static = False
        assert gate(ctx) is False


class TestMinBranchRadiusFractionPerSpecies:
    """XRFF-466 (2026-09-16): the decimation fraction is a per-species knob.

    At a global 0.06 a h25 common ash keeps 196 branches and a Norway spruce
    3,016, so the solver strung 177 foliage instances along a single ash branch
    ("caterpillar") while the conifers looked right. 0.02 on ash takes the same
    instance count and the same leaf area onto 1,056 branches -- 33 per branch.
    Conifers keep 0.06 deliberately: a lower fraction there buys nothing and
    costs branches to mesh.
    """

    _BASE = {
        "enabled": True,
        "profile_mean": 0.8215,
        "min_branch_radius": 0.0,
        "min_branch_radius_fraction": 0.06,
    }

    def test_the_global_key_is_used_when_no_table_exists(self):
        assert _min_branch_radius_fraction_for(self._BASE, "Common ash") == 0.06

    def test_a_species_entry_wins(self):
        settings = {
            **self._BASE,
            "min_branch_radius_fraction_per_species": {"common_ash": 0.02},
        }
        assert _min_branch_radius_fraction_for(settings, "Common ash") == 0.02
        assert _min_branch_radius_fraction_for(settings, "common_ash") == 0.02
        # Untabled species still take the global value.
        assert _min_branch_radius_fraction_for(settings, "Norway spruce") == 0.06

    def test_the_stage_passes_the_resolved_fraction_to_the_exporter(self):
        ctx = _make_ctx(use_skeletal=True, species_name="Common ash")
        ctx.radial_scale = 0.62
        settings = {
            **self._BASE,
            "min_branch_radius_fraction_per_species": {"common_ash": 0.02},
        }
        with patch(
            "growpy.pipelines.forest_stages._growth_data_json_settings",
            return_value=settings,
        ):
            with patch(
                "growpy.io.unreal.pve_growth_data_exporter."
                "generate_growth_data_from_grove"
            ) as mock_gen:
                write_growth_data_json(ctx)
        assert mock_gen.call_args.kwargs["min_branch_radius_fraction"] == 0.02


class TestMinPointSpacingPerSpecies:
    """XRFF-471: the along-branch point spacing is per species, like the fraction.

    Points are the exported bones. Beech's 0.063 m internode gives it 2-3x
    the bones of an oak at the same fraction, and at 0.02 it stopped opening
    in UE (82,408 at r16_h15m); oak and fir never needed thinning.
    """

    _BASE = {
        "enabled": True,
        "profile_mean": 0.8215,
        "min_branch_radius": 0.0,
        "min_branch_radius_fraction": 0.06,
        "min_point_spacing": 0.0,
    }

    def test_off_by_default(self):
        assert _min_point_spacing_for(self._BASE, "European beech") == 0.0

    def test_a_species_entry_wins(self):
        settings = {
            **self._BASE,
            "min_point_spacing_per_species": {"european_beech": 0.2},
        }
        assert _min_point_spacing_for(settings, "European beech") == 0.2
        assert _min_point_spacing_for(settings, "european_beech") == 0.2
        assert _min_point_spacing_for(settings, "European oak") == 0.0

    def test_base_flare_off_unless_listed(self):
        assert _base_flare_for(self._BASE, "European beech") is None
        settings = {**self._BASE, "base_flare_species": ["norway_spruce"]}
        assert _base_flare_for(settings, "European beech") is None

    def test_base_flare_rows_from_the_shipped_table(self):
        settings = {**self._BASE, "base_flare_species": ["european_beech"]}
        rows = _base_flare_for(settings, "European beech")
        assert rows and all(r == 1.0 for d, h, r in rows if h == 1.3)
        assert all(1.0 < r < 1.3 for d, h, r in rows if h == 0.0)

    def test_base_flare_strength_scales_the_swell_not_dbh(self):
        on = {**self._BASE, "base_flare_species": ["european_beech"]}
        base = _base_flare_for(on, "European beech")
        twice = _base_flare_for({**on, "base_flare_strength": 2.0}, "European beech")
        assert [r2 - 1 for _, _, r2 in twice] == pytest.approx(
            [2 * (r - 1) for _, _, r in base]
        )
        assert all(r == 1.0 for _, h, r in twice if h == 1.3)

    def test_base_flare_foot_profile(self):
        on = {
            **self._BASE,
            "base_flare_species": ["european_beech"],
            "base_flare_profile": "foot",
            "base_flare_foot_ratio": 2.0,
            "base_flare_foot_height": 0.4,
        }
        rows = _base_flare_for(on, "European beech")
        by_h = {round(h, 4): r for _, h, r in rows}
        assert by_h[0.0] == pytest.approx(2.0)
        assert by_h[0.4] == pytest.approx(1.0) and by_h[1.3] == 1.0
        assert by_h[0.24] == pytest.approx(1.16)  # t = 0.6: 1 + 1 x 0.4^2
        ratios = [r for _, _, r in sorted(rows, key=lambda x: x[1])]
        assert ratios == sorted(ratios, reverse=True)  # monotone, no bulge
        with pytest.raises(ValueError, match="base_flare_profile"):
            _base_flare_for({**on, "base_flare_profile": "x"}, "European beech")

    def test_base_flare_foot_species_overrides_profile(self):
        on = {**self._BASE, "base_flare_species": ["european_beech", "european_oak"],
              "base_flare_foot_species": ["european_beech"]}
        foot = _base_flare_for(on, "European beech")
        assert {round(h, 4): r for _, h, r in foot}[0.0] == pytest.approx(1.6)
        tapes = _base_flare_for(on, "European oak")
        assert {round(h, 4): r for _, h, r in tapes}.get(0.0) != pytest.approx(1.6)

    def test_base_flare_listed_without_rows_raises(self):
        # every library species has rows since 2026-11-30; larch has no TapeS row here
        settings = {**self._BASE, "base_flare_species": ["european_larch"]}
        with pytest.raises(ValueError, match="no rows"):
            _base_flare_for(settings, "European larch")

    def test_the_stage_passes_the_resolved_spacing_to_the_exporter(self):
        ctx = _make_ctx(use_skeletal=True, species_name="European beech")
        ctx.radial_scale = 0.62
        settings = {
            **self._BASE,
            "min_point_spacing_per_species": {"european_beech": 0.2},
        }
        with patch(
            "growpy.pipelines.forest_stages._growth_data_json_settings",
            return_value=settings,
        ):
            with patch(
                "growpy.io.unreal.pve_growth_data_exporter."
                "generate_growth_data_from_grove"
            ) as mock_gen:
                write_growth_data_json(ctx)
        assert mock_gen.call_args.kwargs["min_point_spacing"] == 0.2

    def test_a_settings_dict_without_the_key_still_resolves(self):
        # Older callers and tests build the settings dict by hand without the
        # key; the reader itself always supplies the default.
        settings = {k: v for k, v in self._BASE.items() if k != "min_point_spacing"}
        assert _min_point_spacing_for(settings, "Common ash") == 0.0


class TestGrowthDataJsonSettingsFollowTheConfigDir:
    """A run pointed at another config dir must decimate at ITS fraction.

    The reader used to open the literal ``config/unreal.toml`` relative to the
    working directory, so a GROWPY_CONFIG probe silently used the repo's value
    and its output was indistinguishable from the production run's.
    """

    def test_growpy_config_is_honoured(self, tmp_path, monkeypatch):
        (tmp_path / "unreal.toml").write_text(
            "[unreal.growth_data_json]\n"
            "enabled = true\n"
            "min_branch_radius_fraction = 0.02\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("GROWPY_CONFIG", str(tmp_path))
        settings = _growth_data_json_settings()
        assert settings["enabled"] is True
        assert settings["min_branch_radius_fraction"] == 0.02
        # Keys the probe file does not name keep their defaults.
        assert settings["profile_mean"] == 0.8215


class TestMeasuredDbhTable:
    """XRFF-673: species with rows in the measured DBH table export at its median."""

    @pytest.fixture
    def table(self, tmp_path):
        f = tmp_path / "dbh_targets.csv"
        f.write_text(
            "# comment\n"
            "species,height_m,dbh_m,source,note\n"
            "european_beech,10,0.10,measured,n 20\n"
            "european_beech,20,0.20,measured,n 24\n",
            encoding="utf-8",
        )
        return str(f)

    def test_lookup_interpolates_log_log_and_extends_the_end_slope(self, table):
        from growpy.utils.allometry import measured_dbh_target as lookup

        assert lookup("European beech", 10.0, table) == pytest.approx(0.10)
        assert lookup("European beech", 14.142, table) == pytest.approx(0.14142, 1e-3)
        assert lookup("European beech", 40.0, table) == pytest.approx(0.40)
        assert lookup("Norway spruce", 10.0, table) is None

    def test_table_target_replaces_the_yield_table_and_scales_fully(self, table):
        ctx = _make_ctx(height=20.0, grove_dbh=0.29)
        ctx.cfg.export_dbh_target_table = table
        ctx.cfg.export_dbh_from_allometry = True
        resolve_target_dbh(
            ctx,
            cycle=1,
            h_dbh_model_cache={"European beech": {"a": 0.01, "b": 1.0}},
            target_dbh_cache={},
            csv_dbh_map={},
        )
        assert ctx.dbh_from_table and ctx.target_dbh_m == pytest.approx(0.20)
        fade = "growpy.pipelines.forest_stages.correction_weight"
        with patch(fade, return_value=0.0):
            compute_radial_scale(ctx)  # no sapling fade-out for a measured target
        assert ctx.radial_scale == pytest.approx(0.20 / 0.29)
        assert ctx.filename_dbh == pytest.approx(0.20)

    def test_csv_dbh_still_wins(self, table):
        ctx = _make_ctx(height=20.0, grove_dbh=0.29)
        ctx.cfg.export_dbh_target_table = table
        resolve_target_dbh(
            ctx,
            cycle=1,
            h_dbh_model_cache={"European beech": None},
            target_dbh_cache={},
            csv_dbh_map={1: 0.33},
        )
        assert ctx.dbh_from_csv and not ctx.dbh_from_table and ctx.target_dbh_m == 0.33
