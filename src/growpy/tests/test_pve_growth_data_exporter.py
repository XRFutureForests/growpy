"""Tests for growpy.io.unreal.pve_growth_data_exporter module."""

from types import SimpleNamespace

import pytest

from growpy.io.unreal.pve_growth_data_exporter import (
    build_growth_data_json,
    straighten_trunk_base,
)


def _make_skeleton(points, poly_lines):
    """Create a mock skeleton with points + poly_lines attributes."""
    return SimpleNamespace(points=points, poly_lines=poly_lines)


class TestBuildGrowthDataJson:
    """Tests for the minimal Growth Data JSON Importer schema builder."""

    def test_empty_skeleton_returns_empty_schema(self):
        skel = _make_skeleton(points=[], poly_lines=[])
        data = build_growth_data_json(skel)
        assert data["points"]["positions"] == []
        assert data["primitives"]["points"] == []
        assert data["primitives"]["attributes"]["parents"]["values"] == []

    def test_positions_are_origin_local_and_swapped_to_y_up(self):
        """Grove Z-up must be pre-swapped to Y-up, verified against a live editor.

        The loader does FVector3f(P[0], P[2], P[1]) * 100, so UE Z (up) comes
        from json index 1. Grove puts height at index 2, so writing its native
        order unconverted lands the height in UE Y and the tree falls over.
        This test previously asserted the unswapped form.
        """
        # Trunk: 0 -> 1 -> 2, straight up in Z (Grove Z-up convention).
        points = [(5.0, 5.0, 0.0), (5.0, 5.0, 1.0), (5.0, 5.0, 2.0)]
        skel = _make_skeleton(points=points, poly_lines=[[0, 1, 2]])
        data = build_growth_data_json(skel)
        # Origin-subtracted, metres, height moved to index 1. No *100 here --
        # the loader applies that.
        assert data["points"]["positions"] == [
            [0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 2.0, 0.0],
        ]

    def test_single_root_branch(self):
        points = [(0.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0, 2.0)]
        skel = _make_skeleton(points=points, poly_lines=[[0, 1, 2]])
        data = build_growth_data_json(skel)
        prim_attrs = data["primitives"]["attributes"]
        assert data["primitives"]["points"] == [[0, 1, 2]]
        # branchNumber is 1-BASED in Epic's own Beech_01 sample.
        assert prim_attrs["branchNumber"]["values"] == [1]
        # parents is the ancestor CHAIN of branchNumbers headed by a virtual 0,
        # and is TArray<int32> -- declaring it scalar registers the wrong C++
        # type and the facade accessor asserts.
        assert prim_attrs["parents"]["values"] == [[0]]
        assert prim_attrs["parents"]["isArray"] is True
        assert prim_attrs["children"]["values"] == [[]]
        # branchParentNumber carries the immediate parent; 0 for the trunk.
        assert prim_attrs["branchParentNumber"]["values"] == [0]
        assert prim_attrs["plantNumber"]["values"] == [1]

    def test_parent_child_hierarchy(self):
        points = [
            (0.0, 0.0, 0.0),
            (0.0, 0.0, 1.0),
            (0.0, 0.0, 2.0),
            (0.0, 0.0, 3.0),
            (1.0, 0.0, 2.0),
            (2.0, 0.0, 2.0),
        ]
        # Branch 0: trunk (0,1,2,3). Branch 1: side branch from point 2.
        skel = _make_skeleton(points=points, poly_lines=[[0, 1, 2, 3], [2, 4, 5]])
        data = build_growth_data_json(skel)
        prim_attrs = data["primitives"]["attributes"]
        # Trunk -> [0]; a child of the trunk -> [0, 1], root-first in 1-based
        # branchNumbers. growpy's own hierarchy builder uses the mirror-image
        # convention (self-first, 0-based), which is why this is built from the
        # immediate parents instead.
        assert prim_attrs["parents"]["values"] == [[0], [0, 1]]
        assert prim_attrs["children"]["values"][0] == [2]  # 1-based branchNumber
        assert prim_attrs["branchParentNumber"]["values"] == [0, 1]
        assert prim_attrs["branchHierarchyNumber"]["values"] == [1, 2]
        assert data["primitives"]["points"] == [[0, 1, 2, 3], [2, 4, 5]]

    def test_generation_is_the_branch_depth_and_the_attach_point_stays_the_parents(
        self,
    ):
        # budDevelopment[0] is what StartGeneration/EndGeneration gate on, read
        # off a branch's LAST point. A child's first point is the parent's
        # point: PVE gives it to the parent (ForEachUniquePointOnBranches skips
        # index 0 of a non-trunk branch), so writing it from the child would
        # stamp the child's depth onto a parent whose tip carries a child.
        points = [
            (0.0, 0.0, 0.0),
            (0.0, 0.0, 1.0),
            (0.0, 0.0, 2.0),  # trunk tip, and the attach point of branch 1
            (1.0, 0.0, 2.0),
            (2.0, 0.0, 2.0),  # branch 1 tip, and the attach point of branch 2
            (2.0, 1.0, 2.0),
        ]
        skel = _make_skeleton(
            points=points, poly_lines=[[0, 1, 2], [2, 3, 4], [4, 5]]
        )
        data = build_growth_data_json(skel)
        generation = [
            v[0] for v in data["points"]["attributes"]["budDevelopment"]["values"]
        ]
        assert data["primitives"]["attributes"]["branchHierarchyNumber"]["values"] == [
            1,
            2,
            3,
        ]
        # Trunk points 1, side branch interior 2, twig interior 3; the shared
        # attach points 2 and 4 keep the depth of the branch they end.
        assert generation == [1, 1, 1, 2, 2, 3]

    def test_branch_indices_rebased_to_zero(self):
        # Simulate Grove's global point indexing (offset starts at 10).
        points = [(0.0, 0.0, float(i)) for i in range(3)]
        skel = _make_skeleton(points=points, poly_lines=[[10, 11, 12]])
        data = build_growth_data_json(skel)
        assert data["primitives"]["points"] == [[0, 1, 2]]

    def test_bud_direction_present_per_point(self):
        points = [(0.0, 0.0, 0.0), (0.0, 0.0, 1.0)]
        skel = _make_skeleton(points=points, poly_lines=[[0, 1]])
        data = build_growth_data_json(skel)
        bud_dir = data["points"]["attributes"]["budDirection"]
        assert bud_dir["values"]
        assert len(bud_dir["values"]) == len(points)

    def test_branch_tip_apical_follows_incoming_segment(self):
        # A horizontal branch heading +X (Grove Z-up). The last point has no
        # next point; its apical must be the incoming segment direction, not
        # the (0,0,1) fallback, or PVE stands every tip twig vertically.
        points = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0)]
        skel = _make_skeleton(points=points, poly_lines=[[0, 1, 2]])
        data = build_growth_data_json(skel)
        tip = data["points"]["attributes"]["budDirection"]["values"][2]
        # JSON is Y-up: Grove (x, y, z) -> (x, z, y)
        assert tip[0:3] == [1.0, 0.0, 0.0]
        assert tip[15:18] == [0.0, 1.0, 0.0]  # up stays the most-upward perpendicular

    def test_schema_metadata_matches_pve_schema_conventions(self):
        points = [(0.0, 0.0, 0.0), (0.0, 0.0, 1.0)]
        skel = _make_skeleton(points=points, poly_lines=[[0, 1]])
        data = build_growth_data_json(skel)
        prim_attrs = data["primitives"]["attributes"]
        assert prim_attrs["branchNumber"]["isArray"] is False
        assert prim_attrs["children"]["isArray"] is True
        assert data["points"]["attributes"]["budDirection"]["isArray"] is True


class TestMinPointSpacing:
    """Points are the exported bones; the spacing thins them WITHIN a branch.

    Beech at fraction 0.02 was 82,408 points at r16_h15m and UE would not open
    it (XRFF-471). The fraction sets branch count (the look); Grove's internode
    sets points per branch (the weight), and this is the only knob for it --
    quality.toml's skeleton_length tags USD bones and never reaches this file.
    """

    # Trunk 0..5 straight up at 0.5 m steps; a side branch from point 2 with
    # 0.5 m steps; a twig from the side branch's interior point 7.
    _POINTS = [
        (0.0, 0.0, 0.0),
        (0.0, 0.0, 0.5),
        (0.0, 0.0, 1.0),  # attach point of branch 1
        (0.0, 0.0, 1.5),
        (0.0, 0.0, 2.0),
        (0.0, 0.0, 2.5),
        (0.5, 0.0, 1.0),
        (1.0, 0.0, 1.0),  # attach point of branch 2 (interior of branch 1)
        (1.5, 0.0, 1.0),
        (2.0, 0.0, 1.0),
        (1.0, 0.5, 1.0),
        (1.0, 1.0, 1.0),
    ]
    _LINES = [[0, 1, 2, 3, 4, 5], [2, 6, 7, 8, 9], [7, 10, 11]]

    def test_zero_keeps_every_node(self):
        skel = _make_skeleton(points=self._POINTS, poly_lines=self._LINES)
        data = build_growth_data_json(skel, min_point_spacing=0.0)
        assert len(data["points"]["positions"]) == 12
        assert data["primitives"]["points"] == self._LINES

    def test_keeps_root_tip_and_attach_points_and_thins_between(self):
        skel = _make_skeleton(points=self._POINTS, poly_lines=self._LINES)
        data = build_growth_data_json(skel, min_point_spacing=1.0)
        prims = data["primitives"]["points"]
        pos = data["points"]["positions"]
        # Trunk: root, the attach point at 1.0 m, 2.0 m, the tip at 2.5 m.
        assert [pos[i][1] for i in prims[0]] == [0.0, 1.0, 2.0, 2.5]
        # Side branch: attach, the twig's anchor at 1.0 m along, tip at 2.0 m.
        assert [pos[i][0] for i in prims[1]] == [0.0, 1.0, 2.0]
        # The twig is shorter than the spacing: root and tip only.
        assert len(prims[2]) == 2
        # Shared points stay shared after renumbering.
        assert prims[1][0] == prims[0][1]
        assert prims[2][0] == prims[1][1]
        # No branch dropped, hierarchy untouched, every point attribute
        # renumbered with the positions.
        assert data["primitives"]["attributes"]["branchParentNumber"]["values"] == [
            0,
            1,
            2,
        ]
        assert len(pos) == 4 + 2 + 1
        for attr in data["points"]["attributes"].values():
            assert len(attr["values"]) == len(pos)

    def test_an_attach_point_is_kept_even_short_of_the_spacing(self):
        # At 1.2 m the trunk would keep 1.5 m, not 1.0 m -- unless a child
        # hangs there. Same skeleton with the child decimated away: the point
        # is no longer an anchor and the plain spacing rule takes over.
        skel = _make_skeleton(points=self._POINTS, poly_lines=self._LINES)
        data = build_growth_data_json(skel, min_point_spacing=1.2)
        pos = data["points"]["positions"]
        assert [pos[i][1] for i in data["primitives"]["points"][0]] == [0.0, 1.0, 2.5]
        # Every radius is 0 on a mock skeleton, so an absolute cutoff keeps
        # only the trunk (the decimation never returns an empty tree).
        trunk_only = build_growth_data_json(
            skel, min_branch_radius=1.0, min_point_spacing=1.2
        )
        assert len(trunk_only["primitives"]["points"]) == 1
        pos = trunk_only["points"]["positions"]
        assert [pos[i][1] for i in trunk_only["primitives"]["points"][0]] == [
            0.0,
            1.5,
            2.5,
        ]


class TestCrownBaseCut:
    """``crown_base_cut_m`` drops side branches attached below it (XRFF-476)."""

    _POINTS = TestMinPointSpacing._POINTS
    _LINES = TestMinPointSpacing._LINES

    def test_none_keeps_every_branch(self):
        skel = _make_skeleton(points=self._POINTS, poly_lines=self._LINES)
        data = build_growth_data_json(skel, crown_base_cut_m=None)
        assert data["primitives"]["points"] == self._LINES

    def test_below_the_lowest_attachment_keeps_every_branch(self):
        skel = _make_skeleton(points=self._POINTS, poly_lines=self._LINES)
        data = build_growth_data_json(skel, crown_base_cut_m=0.5)
        assert data["primitives"]["points"] == self._LINES

    def test_a_branch_attached_below_the_cut_goes_with_its_subtree(self):
        # The side branch attaches to the trunk at 1.0 m and carries the
        # twig; a cut at 1.5 m removes both and leaves the trunk whole.
        skel = _make_skeleton(points=self._POINTS, poly_lines=self._LINES)
        data = build_growth_data_json(skel, crown_base_cut_m=1.5)
        prims = data["primitives"]["points"]
        pos = data["points"]["positions"]
        assert len(prims) == 1
        assert [pos[i][1] for i in prims[0]] == [0.0, 0.5, 1.0, 1.5, 2.0, 2.5]
        assert data["primitives"]["attributes"]["branchParentNumber"]["values"] == [0]
        for attr in data["points"]["attributes"].values():
            assert len(attr["values"]) == len(pos)

    def test_the_trunk_survives_a_cut_above_the_tree(self):
        skel = _make_skeleton(points=self._POINTS, poly_lines=self._LINES)
        data = build_growth_data_json(skel, crown_base_cut_m=100.0)
        assert len(data["primitives"]["points"]) == 1
        assert len(data["points"]["positions"]) == 6

    def test_cut_runs_before_resampling_so_a_dropped_attach_point_is_not_an_anchor(
        self,
    ):
        # At 1.2 m spacing the trunk keeps 1.0 m only because a child hangs
        # there (see TestMinPointSpacing); once the cut removes that child
        # the plain spacing rule takes over, exactly as decimation does.
        skel = _make_skeleton(points=self._POINTS, poly_lines=self._LINES)
        data = build_growth_data_json(
            skel, crown_base_cut_m=1.5, min_point_spacing=1.2
        )
        pos = data["points"]["positions"]
        assert [pos[i][1] for i in data["primitives"]["points"][0]] == [
            0.0,
            1.5,
            2.5,
        ]


def test_max_branch_cut_radius_bounds_the_fraction_cut(monkeypatch):
    """Owner 2026-11-16: beech is cut at 0.07 x trunk base radius, at most 12.5 mm."""
    from growpy.io.unreal import pve_growth_data_exporter as m

    seen = []
    monkeypatch.setattr(m, "_trunk_base_radius", lambda data: 0.30)
    monkeypatch.setattr(
        m, "_decimate_growth_data", lambda data, t: seen.append(t) or data
    )
    pts = [(0.0, 0.0, 0.0), (0.0, 0.0, 1.0)]
    skel = _make_skeleton(points=pts, poly_lines=[[0, 1]])
    m.build_growth_data_json(skel, min_branch_radius_fraction=0.07)
    m.build_growth_data_json(
        skel, min_branch_radius_fraction=0.07, max_branch_cut_radius=0.0125
    )
    assert [round(t, 4) for t in seen] == [0.021, 0.0125]


def _fed_tree(**kw):
    """Trunk 0-1-2-3 (up), one child 1-4-5 off point 1."""
    pts = [(0, 0, 0), (0, 0, 1), (0, 0, 2), (0, 0, 3), (1, 0, 1.5), (2, 0, 2)]
    skel = SimpleNamespace(
        points=pts,
        poly_lines=[[0, 1, 2, 3], [1, 4, 5]],
        point_attribute_radius=[0.1] * 6,
    )
    from growpy.io.unreal.pve_growth_data_exporter import build_growth_data_json

    return build_growth_data_json(skel, **kw)


def test_bud_attributes_are_constants_unless_derived():
    """Default: the catalog's parametric distributors are untouched."""
    a = _fed_tree()["points"]["attributes"]
    const = {(1.0, 0.0, 0.0, 0.0, 1.0, 0.0)}
    assert set(map(tuple, a["budHormoneLevels"]["values"])) == const
    assert set(a["plantGradient"]["values"]) == {1.0}


def test_derived_bud_attributes_follow_the_engine_formulas():
    """E136: hormone distributors keep points with Ethylene <= threshold."""
    a = _fed_tree(derive_bud_attributes=True)["points"]["attributes"]
    g = a["plantGradient"]["values"]
    assert g[:4] == pytest.approx([1.0, 2 / 3, 1 / 3, 0.0])  # trunk lerps 1 -> 0
    assert g[4] == pytest.approx(1 / 3)  # child: from 2/3, halfway
    assert g[5] == 0.0
    h = a["budHormoneLevels"]["values"]
    assert h[3][4] == 0.0 and h[0][4] == 1.0  # Ethylene = g
    assert h[3][1] == pytest.approx(1.0)  # Axillary 0.35 at the base, 1 at tips
    assert h[0][1] == pytest.approx(0.35)
    assert all(row[0] == 1.0 for row in h)
    dev = a["budDevelopment"]["values"]
    assert dev[0][1] == 4 and dev[3][1] == 1  # BudAge 1 + g * 3
    assert dev[2][2] == dev[1][2]  # BranchAge
    st = a["budStatus"]["values"]
    assert st[3][0] == 1 and st[5][0] == 1  # tips
    assert st[1][2] == 1 and st[1][6] == 1  # attach: 1 child
    assert st[0][3] == 1  # root


class TestBaseFlare:
    """E147: TapeS butt swell below 1.3 m, DBH untouched."""

    # two tabled DBHs, ratio d(h)/DBH at 0 / 1.0 / 1.3 m
    ROWS = [
        (20.0, 0.0, 1.30), (20.0, 1.0, 1.04), (20.0, 1.3, 1.0),
        (60.0, 0.0, 1.10), (60.0, 1.0, 1.02), (60.0, 1.3, 1.0),
    ]

    @staticmethod
    def _trunk(heights, radius=0.2):
        skel = _make_skeleton(
            points=[(0.0, 0.0, h) for h in heights],
            poly_lines=[list(range(len(heights)))],
        )
        skel.point_attribute_radius = [radius] * len(heights)
        return skel

    @staticmethod
    def _radii(data):
        values = data["points"]["attributes"]["budLateralMeristem"]["values"]
        return [m[0] for m in values]

    def test_point_at_1_3_m_is_untouched_and_base_follows_table(self):
        # radius 0.1 m -> DBH 20 cm (profile_mean 1): the 20 cm curve applies exactly
        data = build_growth_data_json(
            self._trunk([0.0, 1.0, 1.3, 2.0], radius=0.1), base_flare=self.ROWS
        )
        assert self._radii(data) == pytest.approx([0.13, 0.104, 0.1, 0.1])

    def test_last_point_below_1_3_m_keeps_its_radius(self):
        # no point at 1.3 m: the 1.0 m point bounds the segment crossing it, so it stays
        data = build_growth_data_json(
            self._trunk([0.0, 1.0, 1.6], radius=0.1), base_flare=self.ROWS
        )
        assert self._radii(data) == pytest.approx([0.13, 0.1, 0.1])

    def test_dbh_between_and_beyond_tabled_rows(self):
        # DBH 40 cm: halfway between the curves -> 1.20 at the base
        mid = build_growth_data_json(
            self._trunk([0.0, 1.3], radius=0.2), base_flare=self.ROWS
        )
        assert self._radii(mid)[0] == pytest.approx(0.2 * 1.20)
        # DBH 100 cm: clamped to the 60 cm curve
        big = build_growth_data_json(
            self._trunk([0.0, 1.3], radius=0.5), base_flare=self.ROWS
        )
        assert self._radii(big)[0] == pytest.approx(0.5 * 1.10)

    def test_profile_mean_enters_the_dbh_lookup_not_the_flare(self):
        # emitted 0.25 = 0.2 / 0.8: DBH reads 40 cm -> ratio 1.20 on the emitted radius
        data = build_growth_data_json(
            self._trunk([0.0, 1.3], radius=0.2), profile_mean=0.8, base_flare=self.ROWS
        )
        # (the 1.0 m knot is inserted: 1.03 halfway between the 1.04 / 1.02 curves)
        assert self._radii(data) == pytest.approx([0.25 * 1.20, 0.25 * 1.03, 0.25])

    def test_foot_rows_one_curve_for_every_dbh(self):
        # E213 foot: rows carry dbh 0 only; any DBH takes that curve, 1.3 m untouched
        rows = [(0.0, h, 1.0 + 0.8 * (1 - h / 0.4) ** 2) for h in (0.0, 0.2, 0.4)]
        rows.append((0.0, 1.3, 1.0))
        data = build_growth_data_json(self._trunk([0.0, 1.3, 2.0], radius=0.3), base_flare=rows)
        assert self._radii(data) == pytest.approx([0.3 * 1.8, 0.3 * 1.2, 0.3, 0.3, 0.3])

    def test_knot_heights_get_trunk_points_and_branch_indices_shift(self):
        # E147 board: with points only at 0 and 1.0 m the flare meshed as a cone.
        # Knots at 0.3 / 0.5 m are inserted on the trunk, interpolated, then flared.
        knots = ((0.0, 1.3), (0.3, 1.2), (0.5, 1.1), (1.0, 1.04), (1.3, 1.0))
        rows = [(20.0, h, r) for h, r in knots]
        pts = [(0.0, 0.0, h) for h in (0.0, 1.0, 1.3, 2.0)] + [(1.0, 0.0, 2.0)]
        skel = _make_skeleton(points=pts, poly_lines=[[0, 1, 2, 3], [3, 4]])
        skel.point_attribute_radius = [0.1] * 4 + [0.05]
        data = build_growth_data_json(skel, base_flare=rows)
        trunk, branch = data["primitives"]["points"]
        pos = data["points"]["positions"]
        heights = [round(pos[i][1] - pos[trunk[0]][1], 3) for i in trunk]
        assert heights == [0.0, 0.3, 0.5, 1.0, 1.3, 2.0]
        # the branch indices shift by the 2 inserts
        assert trunk == [0, 1, 2, 3, 4, 5] and branch == [5, 6]
        r = self._radii(data)
        # the DBH 20 cm curve on every trunk point below 1.3 m
        assert r[:5] == pytest.approx([0.13, 0.12, 0.11, 0.104, 0.1])
        assert r[6] == pytest.approx(0.05)  # the branch tip, untouched
        n = len(pos)
        assert all(len(a["values"]) == n for a in data["points"]["attributes"].values())

    def test_off_by_default(self):
        data = build_growth_data_json(self._trunk([0.0, 1.0, 1.3], radius=0.1))
        assert self._radii(data) == pytest.approx([0.1, 0.1, 0.1])


def test_profile_mean_divides_trunk_radii_only():
    # PVE applies the trunk profile to the trunk only; branches mesh at face value
    pts = [(0.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 0.0, 2.0), (1.0, 0.0, 2.0)]
    skel = _make_skeleton(points=pts, poly_lines=[[0, 1, 2], [2, 3]])
    skel.point_attribute_radius = [0.2, 0.2, 0.2, 0.1]
    data = build_growth_data_json(skel, profile_mean=0.8)
    r = [m[0] for m in data["points"]["attributes"]["budLateralMeristem"]["values"]]
    assert r == pytest.approx([0.25, 0.25, 0.25, 0.1])


def test_straighten_trunk_base_moves_by_trunk_offset_up_to_height():
    # trunk leans 0.5 m per metre of height up to 2 m, then rises; one branch at 3 m
    data = {
        "points": {"positions": [[1.0, 0.0, 0.0], [1.5, 1.0, 0.0], [2.0, 2.0, 0.0], [2.0, 4.0, 0.0], [3.0, 4.0, 1.0]]},
        "primitives": {"points": [[0, 1, 2, 3], [3, 4]]},
    }
    got = straighten_trunk_base(data, 2.0)["points"]["positions"]
    # the trunk stands over its base point; above 2 m every point moves by the same 1 m
    assert got == [[1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [1.0, 2.0, 0.0], [1.0, 4.0, 0.0], [2.0, 4.0, 1.0]]
