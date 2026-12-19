"""Tests for growpy.io.unreal.pve_graph_builder."""

from __future__ import annotations

from pathlib import Path

import pytest

from growpy.io.unreal.pve_graph_builder import (
    DEFAULT_SAPLING_WIND_SETTINGS,
    DEFAULT_TREE_WIND_SETTINGS,
    BarkSetup,
    ConditionInfluence,
    ConditionSpec,
    DistributorSpec,
    FoliageLayer,
    FoliageVectorSpec,
    JitterSpec,
    PaletteAttributes,
    PaletteEntry,
    PVEGraphSpec,
    TreeChainSpec,
    generate_pve_graph_builder_script,
    mask_fraction_of,
    masked_palette,
    static_twin_name,
)


def _chain(name: str = "SK_Test", **kwargs) -> TreeChainSpec:
    return TreeChainSpec(
        growth_json=Path("data/tmp/tree.json"),
        mesh_name=name,
        distributor=DistributorSpec(branch_density=kwargs.pop("density", 17), **kwargs),
    )


def _graph(**kwargs) -> PVEGraphSpec:
    defaults = {
        "graph_name": "PVG_Test",
        "chains": (_chain(),),
        "palette_meshes": ("/Game/Foliage/SM_twig_a",),
        "bark_material": "/Game/Bark/MI_bark",
        "export_folder": "/Game/Exported",
    }
    defaults.update(kwargs)
    return PVEGraphSpec(**defaults)


class TestFoliageVectorSpec:
    def test_defaults_to_the_live_slot(self):
        spec = FoliageVectorSpec()
        assert spec.vector2 == "AXIS_AIM"
        assert spec.vector1 is None
        assert spec.dual is False

    def test_vector1_without_dual_is_rejected(self):
        # With duals off the distributor evaluates Vector2 only, so naming
        # Vector1 is a silent no-op in the engine.
        with pytest.raises(ValueError, match="only evaluated when dual"):
            FoliageVectorSpec(vector1="AXIS_FLATTEN")

    def test_vector1_with_dual_is_allowed(self):
        spec = FoliageVectorSpec(vector1="AXIS_FLATTEN", dual=True)
        assert spec.vector1 == "AXIS_FLATTEN"

    def test_aim_and_face_have_different_enums(self):
        FoliageVectorSpec(kind="aim", vector2="BRANCH_UP_FLATTEN")
        # BRANCH_UP_FLATTEN is an aim-only vector type.
        with pytest.raises(ValueError, match="not one of"):
            FoliageVectorSpec(kind="face", vector2="BRANCH_UP_FLATTEN")
        # APICAL is a face-only vector type.
        with pytest.raises(ValueError, match="not one of"):
            FoliageVectorSpec(kind="aim", vector2="APICAL")

    def test_rejects_bad_kind_strength_and_axis(self):
        with pytest.raises(ValueError, match="kind must be"):
            FoliageVectorSpec(kind="roll")
        with pytest.raises(ValueError, match="strength"):
            FoliageVectorSpec(strength=1.5)
        with pytest.raises(ValueError, match="non-zero 3-vector"):
            FoliageVectorSpec(axis=(0.0, 0.0, 0.0))

    def test_tips_obey_by_default(self):
        # The engine default skips tip instances, which are a majority of a
        # small tree's foliage.
        assert FoliageVectorSpec().affect_tip is True

    def test_explicit_ramp_keys_and_blend_attribute(self):
        # A dual entry blended on WorldUpDot is how a leader keeps pointing up
        # while every other twig is flattened: AxisFlatten everywhere, crossing
        # to AxisAim-on-up only when the growth axis is already near vertical.
        spec = FoliageVectorSpec(
            kind="aim", vector1="AXIS_FLATTEN", vector2="AXIS_AIM", dual=True,
            blend_attribute="WORLD_UP_DOT",
            ramp=((0.0, 0.0), (0.9, 0.0), (1.0, 1.0)),
        )
        assert spec.ramp[1] == (0.9, 0.0)
        with pytest.raises(ValueError, match="blend_attribute"):
            FoliageVectorSpec(blend_attribute="GRAVITY")
        with pytest.raises(ValueError, match="ascending"):
            FoliageVectorSpec(ramp=((1.0, 1.0), (0.0, 0.0)))
        with pytest.raises(ValueError, match="two"):
            FoliageVectorSpec(ramp=((0.0, 1.0),))


class TestJitterSpec:
    def test_degrees_become_a_fraction_of_a_half_turn(self, tmp_path):
        # The engine's strength is multiplied by PI, so 18 deg = 0.1.
        chain = _chain("SK_x", density=3)
        dist = DistributorSpec(
            branch_density=3, jitter=(JitterSpec("PITCH", 18.0, seed=7),)
        )
        chain = TreeChainSpec(chain.growth_json, chain.mesh_name, dist)
        body = generate_pve_graph_builder_script(tmp_path, [_graph(chains=(chain,))])
        body = body.read_text(encoding="utf-8")
        assert "'mode': 'PITCH'" in body
        assert "'strength': 0.1" in body
        assert "'seed': 7" in body

    def test_rejects_bad_mode_and_range(self):
        with pytest.raises(ValueError, match="mode"):
            JitterSpec("TWIST", 10.0)
        with pytest.raises(ValueError, match="degrees"):
            JitterSpec("ROLL", 0.0)
        with pytest.raises(ValueError, match="degrees"):
            JitterSpec("ROLL", 181.0)

    def test_no_jitter_by_default(self):
        assert DistributorSpec(branch_density=3).jitter == ()


class TestDistributorSpec:
    def test_scale_ramp_defaults_flat_at_one(self):
        # The engine default ramp of 1.0 -> 0.1 places foliage at roughly a
        # tenth of natural size under a Plant basis.
        assert DistributorSpec(branch_density=17).scale_ramp == (1.0, 1.0)

    def test_auto_align_end_off_by_default(self):
        assert DistributorSpec(branch_density=17).auto_align_end is False

    def test_axil_ramp_and_single_tip_are_emitted(self):
        # The engine ramps the axil angle 0 -> 1 along the plant by default,
        # so a constant angle needs the ramp flattened; and one instance at a
        # tip is what a conifer leader wants.
        spec = DistributorSpec(branch_density=17)
        assert spec.axil_angle_ramp == (0.0, 1.0)
        assert spec.single_bud_tip is True
        flat = DistributorSpec(branch_density=17, axil_angle_ramp=(1.0, 1.0))
        assert flat.axil_angle_ramp == (1.0, 1.0)

    def test_face_defaults_to_axis_aim(self):
        # AxisAim on world up lays sprays flat; AxisFlatten stands them on edge.
        spec = DistributorSpec(branch_density=17)
        assert spec.face is not None
        assert spec.face.vector2 == "AXIS_AIM"
        assert spec.aim is None

    @pytest.mark.parametrize("density", [0, -1])
    def test_rejects_non_positive_density(self, density):
        with pytest.raises(ValueError, match="branch_density"):
            DistributorSpec(branch_density=density)

    def test_rejects_unknown_enums(self):
        with pytest.raises(ValueError, match="spacing_basis"):
            DistributorSpec(branch_density=1, spacing_basis="TREE")
        with pytest.raises(ValueError, match="phyllotaxy_type"):
            DistributorSpec(branch_density=1, phyllotaxy_type="PECTINATE")
        with pytest.raises(ValueError, match="phyllotaxy_formation"):
            DistributorSpec(branch_density=1, phyllotaxy_formation="SPIRAL")

    def test_rejects_bad_relative_range_and_ramp(self):
        with pytest.raises(ValueError, match="relative_start"):
            DistributorSpec(branch_density=1, relative_start=0.8, relative_end=0.2)
        with pytest.raises(ValueError, match="scale_ramp"):
            DistributorSpec(branch_density=1, scale_ramp=(1.0, 0.0))

    def test_rejects_swapped_vector_kinds(self):
        with pytest.raises(ValueError, match="face spec"):
            DistributorSpec(
                branch_density=1,
                face=FoliageVectorSpec(kind="aim", vector2="AXIS_AIM"),
            )
        with pytest.raises(ValueError, match="aim spec"):
            DistributorSpec(
                branch_density=1,
                aim=FoliageVectorSpec(kind="face", vector2="AXIS_AIM"),
            )


class TestPVEGraphSpec:
    def test_rejects_empty_chains_and_palette(self):
        with pytest.raises(ValueError, match="no chains"):
            _graph(chains=())
        with pytest.raises(ValueError, match="empty foliage palette"):
            _graph(palette_meshes=())

    def test_rejects_duplicate_mesh_names(self):
        # Two chains exporting the same name silently overwrite each other.
        with pytest.raises(ValueError, match="duplicate mesh names"):
            _graph(chains=(_chain("SK_A"), _chain("SK_A")))

    def test_rejects_unknown_nanite_shape(self):
        with pytest.raises(ValueError, match="nanite_shape_preservation"):
            _graph(nanite_shape_preservation="SMOOTH")


class TestTreeChainSpec:
    def test_defaults_to_the_tree_wind_preset(self):
        # What the engine's own constructor would load; explicit so it is
        # visible in the plan and checked by the script's preflight.
        assert _chain().wind_settings == DEFAULT_TREE_WIND_SETTINGS
        assert DEFAULT_TREE_WIND_SETTINGS.startswith("/ProceduralVegetationEditor/")
        assert DEFAULT_SAPLING_WIND_SETTINGS != DEFAULT_TREE_WIND_SETTINGS

    def test_rejects_an_empty_wind_asset(self):
        # A null WindSettings exports bone chains with no simulation groups.
        with pytest.raises(ValueError, match="wind_settings"):
            TreeChainSpec(
                growth_json=Path("t.json"),
                mesh_name="SK_X",
                distributor=DistributorSpec(branch_density=3),
                wind_settings="",
            )

    @pytest.mark.parametrize("wraps", [(0,), (3, 1.5)])
    def test_bark_wraps_are_whole_numbers_of_one_or_more(self, wraps):
        # A fractional X Range leaves a seam down the trunk.
        with pytest.raises(ValueError, match="bark_wraps"):
            TreeChainSpec(
                growth_json=Path("t.json"),
                mesh_name="SK_X",
                distributor=DistributorSpec(branch_density=3),
                bark_wraps=wraps,
            )

    def test_bark_wraps_become_one_material_setup_per_generation(self, tmp_path):
        # 2026-10-07: PVE wrapped the bark once around the girth, Grove three
        # times -- the trunk read ~3x magnified. Each wrap count is a setup
        # with X Range (0, k), read back before the graph is saved.
        chain = TreeChainSpec(
            growth_json=Path("t.json"),
            mesh_name="SK_Bark",
            distributor=DistributorSpec(branch_density=3),
            bark_wraps=(3, 1),
        )
        path = generate_pve_graph_builder_script(tmp_path, [_graph(chains=(chain,))])
        body = path.read_text(encoding="utf-8")
        compile(body, str(path), "exec")
        assert "'bark_wraps': [3, 1]" in body
        build = body.split("def build(spec):", 1)[1]
        assert '[0.0, float(w)] for w in chain["bark_wraps"]] or [None]' in build
        assert "UpperBound=(Type=Exclusive,Value=%f)" in build
        assert "bark X Range read back" in build

    def test_a_tile_pair_writes_its_own_setups(self, tmp_path):
        # XRFF-679: an atlas strip on the trunk, a branch tile for the rest.
        chain = TreeChainSpec(
            growth_json=Path("t.json"),
            mesh_name="SK_Pair",
            distributor=DistributorSpec(branch_density=3),
            bark_setups=(
                BarkSetup("/Game/M/MI_trunk", (0.003785, 0.710256), 0.8),
                BarkSetup("/Game/M/MI_branch", (0.0, 2.0), 0.5),
            ),
        )
        path = generate_pve_graph_builder_script(tmp_path, [_graph(chains=(chain,))])
        body = path.read_text(encoding="utf-8")
        compile(body, str(path), "exec")
        assert "'material': '/Game/M/MI_branch', 'u_range': [0.0, 2.0]" in body
        build = body.split("def build(spec):", 1)[1]
        assert 'setup_specs.append((material, s["u_range"], s["y_scale"]))' in build
        assert "bark materials read back" in build

    def test_bark_setups_replace_the_wraps(self):
        with pytest.raises(ValueError, match="bark setups and bark wraps"):
            TreeChainSpec(
                growth_json=Path("t.json"),
                mesh_name="SK_X",
                distributor=DistributorSpec(branch_density=3),
                bark_wraps=(3, 1),
                bark_setups=(BarkSetup("/Game/M/MI_trunk", (0.0, 3.0)),),
            )

    def test_no_bark_wraps_keeps_the_native_single_setup(self, tmp_path):
        path = generate_pve_graph_builder_script(tmp_path, [_graph()])
        assert "'bark_wraps': []" in path.read_text(encoding="utf-8")

    def test_an_atlas_bark_takes_its_strip_ranges_over_the_wraps(self, tmp_path):
        # 2026-11-11: a MegaPlants bark is an atlas of strips; wrapping its
        # whole width put the cut-end strip on the oak trunk as a yellow line.
        ranges = ((0.003785, 0.503907), (0.511722, 0.761783))
        path = generate_pve_graph_builder_script(
            tmp_path, [_graph(bark_u_ranges=ranges)]
        )
        body = path.read_text(encoding="utf-8")
        assert "'bark_u_ranges': [[0.003785, 0.503907], [0.511722, 0.761783]]" in body
        assert 'ranges = spec["bark_u_ranges"] or [' in body


class TestPalette:
    def test_a_mask_needs_no_mesh_but_a_real_entry_does(self):
        # The palette node's own check skips masks; a [None] non-mask entry
        # fails the whole graph at execute time.
        assert PaletteEntry(mesh=None, use_as_mask=True).mesh is None
        with pytest.raises(ValueError, match="needs a mesh"):
            PaletteEntry(mesh=None)

    def test_attributes_are_unit_interval(self):
        PaletteAttributes(scale=1.0, tip=True)
        with pytest.raises(ValueError, match="height"):
            PaletteAttributes(height=1.5)

    def test_masked_palette_fraction_is_masks_over_entries(self):
        # Uniform pick over every entry, mask included: f = m / (r*k + m).
        palette = masked_palette(["/G/a", "/G/b", "/G/c"], 1)
        assert len(palette) == 4
        assert mask_fraction_of(palette) == pytest.approx(0.25)
        doubled = masked_palette(["/G/a", "/G/b", "/G/c"], 2, repeats=2)
        assert [e.mesh for e in doubled[:6]] == ["/G/a", "/G/b", "/G/c"] * 2
        assert mask_fraction_of(doubled) == pytest.approx(0.25)
        assert mask_fraction_of(masked_palette(["/G/a"], 0)) == 0.0

    def test_masked_palette_rejects_nonsense(self):
        with pytest.raises(ValueError, match="at least one mesh"):
            masked_palette([], 1)
        with pytest.raises(ValueError, match="repeats"):
            masked_palette(["/G/a"], 1, repeats=0)

    def test_a_chain_palette_of_only_masks_is_refused(self):
        # Every pick would spawn nothing and the tree would export bare.
        with pytest.raises(ValueError, match="no real entry"):
            TreeChainSpec(
                growth_json=Path("t.json"),
                mesh_name="SK_X",
                distributor=DistributorSpec(branch_density=3),
                palette=(PaletteEntry(mesh=None, use_as_mask=True),),
            )


class TestConditionSpec:
    def test_active_lists_only_the_set_conditions_in_engine_order(self):
        spec = ConditionSpec(
            tip=ConditionInfluence(),
            scale=ConditionInfluence(weight=0.863),
            minimum_candidates=2,
        )
        assert list(spec.active()) == ["scale", "tip"]
        assert ConditionSpec().active() == {}

    def test_ranges_follow_the_uproperty_clamps(self):
        with pytest.raises(ValueError, match="weight"):
            ConditionInfluence(weight=1.5)
        with pytest.raises(ValueError, match="offset"):
            ConditionInfluence(offset=-1.5)
        with pytest.raises(ValueError, match="cutoff_threshold"):
            ConditionSpec(cutoff_threshold=2.0)
        with pytest.raises(ValueError, match="minimum_candidates"):
            ConditionSpec(minimum_candidates=0)


class TestGenerationBand:
    def test_off_by_default_and_one_sided_bands_are_allowed(self):
        assert DistributorSpec(branch_density=3).generation_band is None
        assert DistributorSpec(branch_density=3, generation_band=(4, None))
        assert DistributorSpec(branch_density=3, generation_band=(None, 2))

    def test_rejects_an_empty_zero_based_or_inverted_band(self):
        # The convention is 1-based with the trunk = 1 (Epic's own graphs and
        # PVE's ComputeBudDevelopment: Generation = len(BranchParents)).
        with pytest.raises(ValueError, match="limits nothing"):
            DistributorSpec(branch_density=3, generation_band=(None, None))
        with pytest.raises(ValueError, match="1-based"):
            DistributorSpec(branch_density=3, generation_band=(0, 2))
        with pytest.raises(ValueError, match="start > end"):
            DistributorSpec(branch_density=3, generation_band=(3, 2))

    def test_the_script_sets_the_flag_and_the_bound_together(self, tmp_path):
        # StartGeneration without bLimitStartGeneration gates nothing.
        chain = _chain("SK_Fill", density=3, generation_band=(3, None))
        path = generate_pve_graph_builder_script(tmp_path, [_graph(chains=(chain,))])
        body = path.read_text(encoding="utf-8")
        assert "'generation_band': [3, None]" in body
        build = body.split("def build(spec):", 1)[1]
        assert '"limit_start_generation"' in build
        assert 'setp(spacing, "start_generation", int(gen_start))' in build
        assert '"limit_end_generation"' in build


class TestFoliageLayers:
    def test_a_layer_needs_a_real_entry(self):
        with pytest.raises(ValueError, match="real entry"):
            FoliageLayer(
                DistributorSpec(branch_density=1),
                (PaletteEntry(mesh=None, use_as_mask=True),),
            )

    def test_layers_chain_after_the_main_distributor(self, tmp_path):
        # Epic's apex: one part on the leader, density 1 on generation 1..1,
        # chained distributor -> distributor so the export sees the union.
        apex = FoliageLayer(
            DistributorSpec(branch_density=1, generation_band=(1, 1)),
            (PaletteEntry(mesh="/G/big"),),
        )
        chain = TreeChainSpec(
            growth_json=Path("t.json"),
            mesh_name="SK_Apex",
            distributor=DistributorSpec(branch_density=19, generation_band=(2, None)),
            layers=(apex,),
        )
        path = generate_pve_graph_builder_script(tmp_path, [_graph(chains=(chain,))])
        body = path.read_text(encoding="utf-8")
        compile(body, str(path), "exec")
        assert "'layers': [{'palette': [{'mesh': '/G/big'" in body
        assert "'generation_band': [1, 1]" in body
        build = body.split("def build(spec):", 1)[1]
        assert "configure_distributor(layer_settings, layer)" in build
        assert '(last_node, "Out", export_node, "In")' in build
        # 8 edges per chain plus 2 per layer (In from the previous distributor,
        # Foliage from the layer's own palette) is what the edge check expects.
        assert 'expected = 8 * len(spec["chains"]) + 2 * sum(' in build
        assert '(detail_node, "Out", mesh_node, "MeshDetails")' in build
        assert "'ring_divisions': [12, 64]" in body

    def test_a_chain_without_layers_keeps_the_eight_edge_shape(self, tmp_path):
        path = generate_pve_graph_builder_script(tmp_path, [_graph()])
        assert "'layers': []" in path.read_text(encoding="utf-8")


class TestStaticTwin:
    def test_the_twin_swaps_the_skinned_prefix(self):
        # PCG_ForestStatic derives the twin's path by the same rule
        # (Catalog/ -> CatalogStatic/, SK_ -> SM_), so it must not drift.
        assert static_twin_name("SK_Beech_r07_h10m") == "SM_Beech_r07_h10m"
        assert static_twin_name("Beech") == "SM_Beech"

    def test_off_by_default(self, tmp_path):
        assert _graph().static_export_folder is None
        body = generate_pve_graph_builder_script(tmp_path, [_graph()]).read_text(
            encoding="utf-8"
        )
        assert "'static_export_folder': None" in body

    def test_a_static_folder_adds_a_static_export_node_per_chain(self, tmp_path):
        graph = _graph(
            chains=(_chain("SK_A"), _chain("SK_B")),
            static_export_folder="/Game/Static/beech",
        )
        path = generate_pve_graph_builder_script(tmp_path, [graph])
        body = path.read_text(encoding="utf-8")
        compile(body, str(path), "exec")
        assert "'static_export_folder': '/Game/Static/beech'" in body
        assert "'static_mesh_name': 'SM_A'" in body
        assert "'static_mesh_name': 'SM_B'" in body
        build = body.split("def build(spec):", 1)[1]
        assert "unreal.PVExportMeshType.STATIC_MESH" in build
        # The twin hangs off the same distributor output as the skinned node,
        # and the edge check counts it.
        assert '(last_node, "Out", static_node, "In")' in build
        assert 'if spec["static_export_folder"] else 0' in build


class TestCrownBaseNode:
    """E124: a Manual Edit node per chain with a crown base, titled for the plugin."""

    def test_only_a_chain_with_a_crown_base_carries_one(self, tmp_path):
        from dataclasses import replace

        from growpy.io.unreal.pve_graph_builder import CROWN_BASE_NODE, CrownBaseEdit

        edit = CrownBaseEdit(stage_m=20, height_m=4.0, max_share=0.3)
        chains = (replace(_chain("SK_A"), crown_base=edit), _chain("SK_B"))
        path = generate_pve_graph_builder_script(tmp_path, [_graph(chains=chains)])
        body = path.read_text(encoding="utf-8")
        compile(body, str(path), "exec")
        assert CROWN_BASE_NODE == "XRFF_CrownBase"
        assert (
            "'crown_base': {'stage_m': 20, 'height_m': 4.0, 'max_share': 0.3, "
            "'node': 'XRFF_CrownBase'}" in body
        )
        assert "'crown_base': None" in body  # SK_B: no node
        build = body.split("def build(spec):", 1)[1]
        assert 'if chain["crown_base"]:' in build
        # its edge counts once per chain that has one
        assert 'sum(1 for c in spec["chains"] if c.get("crown_base"))' in build

    def test_it_sits_after_carve_and_gravity_before_the_mesh_builder(self, tmp_path):
        body = generate_pve_graph_builder_script(tmp_path, [_graph()]).read_text(
            encoding="utf-8"
        )
        build = body.split("def build(spec):", 1)[1]
        carve = build.index("unreal.PVCarveSettings")
        gravity = build.index("unreal.PVGravitySettings")
        edit = build.index("unreal.PVManualEditSettings")
        meshing = build.index('(skeleton, "Out", mesh_node, "In")')
        assert carve < gravity < edit < meshing
        block = build[edit : build.index("skeleton = edit_node")]
        assert 'carve_edges.append((skeleton, "Out", edit_node, "In"))' in block
        # titled and read back; RemovedPoints is the plugin's, never written here
        assert 'set_editor_property("node_title", title)' in block
        assert 'get_editor_property("node_title")' in block
        assert "removed_points" not in build.lower()

    def test_a_bad_crown_base_is_refused(self):
        from growpy.io.unreal.pve_graph_builder import CrownBaseEdit

        for height_m, max_share in ((-1.0, 0.3), (2.0, 0.0)):
            with pytest.raises(ValueError, match="crown base"):
                CrownBaseEdit(stage_m=20, height_m=height_m, max_share=max_share)


class TestGenerateScript:
    def test_writes_a_runnable_script(self, tmp_path):
        path = generate_pve_graph_builder_script(tmp_path, [_graph()])
        assert path.exists()
        body = path.read_text(encoding="utf-8")
        compile(body, str(path), "exec")  # syntactically valid Python
        assert "PVGrowthDataJsonImporterSettings" in body
        assert "PVPresetLoaderSettings" not in body  # the deprecated 5.8 no-op

    def test_a_failed_build_leaves_no_graph_asset(self, tmp_path):
        # growpy-pve-export waits forever on a half-built graph (2026-11-16)
        from unittest import mock

        import pytest

        path = generate_pve_graph_builder_script(tmp_path, [_graph()])
        body = path.read_text(encoding="utf-8")
        loop = "built = []" + body.split("built = []", 1)[1]
        eal = mock.Mock(does_asset_exist=lambda p: p.endswith("/PVG_X"))
        spec = {"graph_folder": "/Game/G", "graph_name": "PVG_X"}

        def build(_spec):
            raise RuntimeError("bark material did not resolve")

        ns = {"GRAPHS": [spec], "build": build, "eal": eal}
        ns.update(editors=mock.Mock(), unreal=mock.Mock())
        with pytest.raises(RuntimeError, match="bark material"):
            exec(loop, ns)
        eal.delete_asset.assert_called_once_with("/Game/G/PVG_X")

    def test_preflight_refuses_a_graph_that_already_exists(self, tmp_path):
        # E279 re-export 2026-12-19: delete + create in one session left the
        # library graph PVG_EuropeanOak_4 in place, the builder made
        # PVG_EuropeanOak_4_b, and the export clicked the old graph (390.7 M
        # triangles = the old ~30k twigs instead of the planned 99.8 M).
        from unittest import mock

        path = generate_pve_graph_builder_script(tmp_path, [_graph()])
        body = path.read_text(encoding="utf-8")
        preflight = "def preflight():" + body.split("def preflight():", 1)[1].split("\npreflight()", 1)[0]
        graph = "/Game/PVE/Graphs/PVG_Test"
        eal = mock.Mock(does_asset_exist=lambda p: True)
        spec = {
            "graph_folder": "/Game/PVE/Graphs",
            "graph_name": "PVG_Test",
            "palette_meshes": [],
            "chains": [],
            "bark_material": "/Game/Bark/MI_bark",
        }
        ns = {"GRAPHS": [spec], "eal": eal}
        exec(preflight, ns)
        with pytest.raises(RuntimeError, match="1 graph\\(s\\) already exist"):
            ns["preflight"]()
        # a free name passes
        eal.does_asset_exist = lambda p: p != graph
        ns["preflight"]()

    def test_a_graph_is_built_under_its_own_name_only(self, tmp_path):
        path = generate_pve_graph_builder_script(tmp_path, [_graph()])
        body = path.read_text(encoding="utf-8")
        assert '"_b"' not in body

    def test_embeds_chain_settings(self, tmp_path):
        path = generate_pve_graph_builder_script(
            tmp_path, [_graph(chains=(_chain("SK_Beech_r05", density=42),))]
        )
        body = path.read_text(encoding="utf-8")
        assert "SK_Beech_r05" in body
        assert "'branch_density': 42" in body
        assert "'single_bud_tip': True" in body
        assert "'axil_angle_ramp': '(EditorCurveData=" in body

    def test_the_wind_asset_is_set_checked_and_read_back(self, tmp_path):
        chain = TreeChainSpec(
            growth_json=Path("t.json"),
            mesh_name="SK_Sapling",
            distributor=DistributorSpec(branch_density=3),
            wind_settings=DEFAULT_SAPLING_WIND_SETTINGS,
        )
        path = generate_pve_graph_builder_script(tmp_path, [_graph(chains=(chain,))])
        body = path.read_text(encoding="utf-8")
        assert f"'wind_settings': '{DEFAULT_SAPLING_WIND_SETTINGS}'" in body
        # Preflight refuses before anything is built, and the write is read
        # back: the constructor pre-fills the TREE preset, so a dropped write
        # would otherwise pass for success on every non-sapling chain.
        preflight, build = body.split("def build(spec):", 1)
        assert 'chain["wind_settings"]' in preflight
        assert 'settings.set_editor_property("wind_settings", wind)' in build
        assert 'written.get_editor_property("wind_settings")' in build

    def test_a_masked_chain_gets_its_own_palette_node_and_conditions(self, tmp_path):
        chain = TreeChainSpec(
            growth_json=Path("t.json"),
            mesh_name="SK_Masked",
            distributor=DistributorSpec(
                branch_density=3,
                conditions=ConditionSpec(
                    scale=ConditionInfluence(weight=0.9), minimum_candidates=2
                ),
            ),
            palette=masked_palette(["/G/a", "/G/b"], 1),
        )
        path = generate_pve_graph_builder_script(tmp_path, [_graph(chains=(chain,))])
        body = path.read_text(encoding="utf-8")
        compile(body, str(path), "exec")
        assert "'use_as_mask': True" in body
        assert "'active': {'scale': {'weight': 0.9, 'offset': 0.0}}" in body
        assert "'minimum_candidates': 2" in body
        build = body.split("def build(spec):", 1)[1]
        # The shared palette stays; a chain with masks wires a node of its own.
        assert 'make_palette(graph, chain["palette"]' in build
        assert '(chain_palette, "Out", dist_node, "Foliage")' in build
        assert 'apply_conditions(dist_settings, d["conditions"])' in build
        assert "configure_distributor(dist_settings, chain)" in build

    def test_an_unmasked_chain_carries_no_palette_of_its_own(self, tmp_path):
        path = generate_pve_graph_builder_script(tmp_path, [_graph()])
        body = path.read_text(encoding="utf-8")
        assert "'palette': None" in body
        assert "'conditions': None" in body

    def test_ramp_keys_reach_the_script_in_order(self, tmp_path):
        chain = _chain("SK_x", density=3)
        dist = DistributorSpec(
            branch_density=3,
            aim=FoliageVectorSpec(
                kind="aim", vector1="AXIS_FLATTEN", vector2="AXIS_AIM", dual=True,
                blend_attribute="WORLD_UP_DOT",
                ramp=((0.0, 0.0), (0.9, 0.0), (1.0, 1.0)),
            ),
        )
        chain = TreeChainSpec(chain.growth_json, chain.mesh_name, dist)
        path = generate_pve_graph_builder_script(tmp_path, [_graph(chains=(chain,))])
        body = path.read_text(encoding="utf-8")
        assert "'blend_attribute': 'WORLD_UP_DOT'" in body
        assert (
            "(InterpMode=RCIM_Linear,Time=0.900000,Value=0.000000),"
            "(InterpMode=RCIM_Linear,Time=1.000000,Value=1.000000)"
        ) in body

    def test_ramp_is_serialised_for_the_native_importer(self, tmp_path):
        # EditorCurveData has no EditAnywhere, so it is only reachable through
        # import_text with UE's native struct syntax.
        path = generate_pve_graph_builder_script(tmp_path, [_graph()])
        body = path.read_text(encoding="utf-8")
        assert "EditorCurveData=(Keys=(" in body
        assert "InterpMode=RCIM_Linear,Time=0.000000,Value=1.000000" in body

    def test_growth_json_path_is_absolute_and_forward_slashed(self, tmp_path):
        json_path = tmp_path / "sub" / "tree.json"
        chain = TreeChainSpec(
            growth_json=json_path,
            mesh_name="SK_X",
            distributor=DistributorSpec(branch_density=3),
        )
        path = generate_pve_graph_builder_script(tmp_path, [_graph(chains=(chain,))])
        body = path.read_text(encoding="utf-8")
        assert str(json_path.resolve()).replace("\\", "/") in body
        assert "\\\\" not in body.split("'growth_json'")[1][:200]

    def test_rejects_empty_and_duplicate_graphs(self, tmp_path):
        with pytest.raises(ValueError, match="no graphs"):
            generate_pve_graph_builder_script(tmp_path, [])
        with pytest.raises(ValueError, match="duplicate graph names"):
            generate_pve_graph_builder_script(tmp_path, [_graph(), _graph()])

    def test_creates_missing_output_dir(self, tmp_path):
        target = tmp_path / "nested" / "scripts"
        path = generate_pve_graph_builder_script(target, [_graph()])
        assert path.parent == target


class TestPerInstanceVariance:
    """XRFF-467: the randomisers growpy wrote at their identity values.

    Every one of these settings exists in PVE and was written as 1.0/1.0 or
    0.0/0.0 by the generated script, so a branch carried N copies of the same
    spray at the same angle in the same rhythm. The tests here are about the
    values actually reaching the script -- a knob written at its identity is
    indistinguishable from a knob not written at all.
    """

    def test_defaults_are_the_engine_identity(self):
        spec = DistributorSpec(branch_density=5)
        assert spec.randomize_scale == (1.0, 1.0)
        assert spec.randomize_axil_angle == (0.0, 0.0)
        assert spec.spacing_ramp is None

    def test_values_reach_the_generated_script(self, tmp_path):
        chain = _chain(
            randomize_scale=(0.7, 1.3),
            randomize_axil_angle=(-20.0, 20.0),
            random_seed=4242,
        )
        body = generate_pve_graph_builder_script(
            tmp_path, [_graph(chains=(chain,))]
        ).read_text(encoding="utf-8")
        assert "'randomize_scale': [0.7, 1.3]" in body
        assert "'randomize_axil_angle': [-20.0, 20.0]" in body
        assert "'random_seed': 4242" in body
        # And the writer reads them rather than the constants it used to pass.
        assert 'float(d["randomize_scale"][0])' in body
        assert 'float(d["randomize_axil_angle"][1])' in body
        assert 'setp(dist_settings, "random_seed", int(d["random_seed"]))' in body

    def test_spacing_ramp_is_serialised_for_the_native_importer(self, tmp_path):
        chain = _chain(spacing_ramp=((0.0, 0.0), (0.5, 0.65), (1.0, 1.0)))
        body = generate_pve_graph_builder_script(
            tmp_path, [_graph(chains=(chain,))]
        ).read_text(encoding="utf-8")
        assert "InterpMode=RCIM_Linear,Time=0.500000,Value=0.650000" in body

    def test_an_unset_spacing_ramp_leaves_the_engine_curve_alone(self, tmp_path):
        body = generate_pve_graph_builder_script(
            tmp_path, [_graph()]
        ).read_text(encoding="utf-8")
        assert "'spacing_ramp': None" in body
        assert 'if d["spacing_ramp"] is not None:' in body

    @pytest.mark.parametrize(
        "kwargs, message",
        [
            ({"randomize_scale": (1.3, 0.7)}, "0 < min <= max"),
            ({"randomize_scale": (0.0, 1.0)}, "0 < min <= max"),
            ({"randomize_axil_angle": (20.0, -20.0)}, "min <= max"),
            ({"randomize_axil_angle": (-120.0, 0.0)}, "min <= max"),
            ({"spacing_ramp": ((0.0, 0.0),)}, "at least two keys"),
            ({"spacing_ramp": ((0.0, 0.0), (0.8, 1.0))}, "ascend from 0.0 to 1.0"),
            ({"spacing_ramp": ((0.0, 0.0), (1.0, 1.4))}, r"must be in \[0, 1\]"),
        ],
    )
    def test_out_of_range_values_are_refused(self, kwargs, message):
        with pytest.raises(ValueError, match=message):
            DistributorSpec(branch_density=5, **kwargs)

    def test_the_manifest_records_what_a_tree_was_built_with(self, tmp_path):
        from growpy.io.unreal.pve_graph_builder import write_coverage_manifest

        chain = _chain(randomize_scale=(0.8, 1.2), randomize_axil_angle=(-5.0, 5.0))
        path = write_coverage_manifest(tmp_path, [_graph(chains=(chain,))])
        import json

        mesh = json.loads(path.read_text())["graphs"][0]["meshes"][0]
        assert mesh["randomize_scale"] == [0.8, 1.2]
        assert mesh["randomize_axil_angle"] == [-5.0, 5.0]
        assert mesh["spacing_ramp"] is None


class TestBranchScaleImpactBasis:
    def test_it_is_refused_under_the_plant_basis(self):
        # XRFF-467 listed branch_scale_impact = 0.0 among the flat settings,
        # but ComputeAttachmentScale reads it only inside the
        # `ScaleRampBasis == Branch` arm: written under Plant it does nothing.
        with pytest.raises(ValueError, match="silent no-op"):
            DistributorSpec(branch_density=5, branch_scale_impact=0.3)

    def test_it_is_allowed_under_the_branch_basis(self):
        spec = DistributorSpec(
            branch_density=5, branch_scale_impact=0.3, scale_ramp_basis="BRANCH"
        )
        assert spec.branch_scale_impact == 0.3


class TestPhyllotaxyArrangement:
    """The knobs that decide whether sprays rank up along a branch or wrap it.

    XRFF-467's randomisers made every instance a different size and angle, but
    the ARRANGEMENT stayed Distichous -- a 180 degree advance, i.e. strictly
    two ranks, which is the caterpillar silhouette even at one spray per
    branch. These three were written as constants until 2026-09-16.
    """

    def test_defaults_are_the_shipped_arrangement(self):
        spec = DistributorSpec(branch_density=5)
        assert spec.node_buds == (1, 1)
        assert spec.phyllotaxy_additional_angle == 0.0
        assert spec.phyllotaxy_offset == 0.0

    def test_values_reach_the_generated_script(self, tmp_path):
        chain = _chain(
            phyllotaxy_type="WHORLED",
            node_buds=(2, 3),
            phyllotaxy_additional_angle=137.5,
            phyllotaxy_offset=15.0,
        )
        body = generate_pve_graph_builder_script(
            tmp_path, [_graph(chains=(chain,))]
        ).read_text(encoding="utf-8")
        assert "'node_buds': [2, 3]" in body
        assert "'phyllotaxy_additional_angle': 137.5" in body
        assert "'phyllotaxy_offset': 15.0" in body
        assert 'int(d["node_buds"][0])' in body
        assert 'float(d["phyllotaxy_additional_angle"])' in body

    def test_a_bud_range_outside_whorled_is_refused(self):
        # ResolvePhyllotaxy pins MinBuds/MaxBuds to 1 under Spiral, so a range
        # written there is a count knob that quietly does nothing.
        with pytest.raises(ValueError, match="only under phyllotaxy_type"):
            DistributorSpec(branch_density=5, node_buds=(2, 3))

    @pytest.mark.parametrize("buds", [(0, 2), (3, 2), (1,)])
    def test_a_malformed_bud_range_is_refused(self, buds):
        with pytest.raises(ValueError, match="node_buds"):
            DistributorSpec(
                branch_density=5, phyllotaxy_type="WHORLED", node_buds=buds
            )


class TestBoneReduction:
    def test_no_node_by_default(self, tmp_path):
        body = generate_pve_graph_builder_script(tmp_path, [_graph()])
        body = body.read_text(encoding="utf-8")
        assert "'bone_reduction_strength': 0.0" in body

    def test_strength_reaches_the_script(self, tmp_path):
        chain = TreeChainSpec(
            Path("data/tmp/tree.json"),
            "SK_Test",
            DistributorSpec(branch_density=17),
            bone_reduction_strength=0.6,
        )
        body = generate_pve_graph_builder_script(tmp_path, [_graph(chains=(chain,))])
        body = body.read_text(encoding="utf-8")
        assert "'bone_reduction_strength': 0.6" in body
        # The node sits between mesher and distributor, and its edge is counted.
        assert "unreal.PVBoneReductionSettings" in body
        assert '(upstream, "Out", dist_node, "In")' in body
        assert 'c["bone_reduction_strength"] > 0.0' in body

    @pytest.mark.parametrize("strength", [-0.2, 1.01])
    def test_outside_zero_to_one_is_refused(self, strength):
        with pytest.raises(ValueError, match="bone_reduction_strength"):
            TreeChainSpec(
                Path("data/tmp/tree.json"),
                "SK_Test",
                DistributorSpec(branch_density=17),
                bone_reduction_strength=strength,
            )
