"""Measured stem widths at 1.3 m (the trunk-DBH shader's A): reader and tracked file."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from growpy.io.unreal.stem_width import (
    STEM_WIDTHS,
    MissingStemWidth,
    StemWidth,
    StemWidths,
    section_widths,
)
from growpy.tools.pve_catalog import library_rows
from growpy.tools.tree_catalog import MANIFEST

REPO = Path(__file__).resolve().parents[3]


HEADER = "mesh,width_cm,min_cm,max_cm,uv2_y,triangles,bones,measured_on,source\n"
ROW = "SK_A_r07_h10m,14.41,13.90,14.90,0.8000,900,40,2026-12-23,m3"


def _write(path: Path, lines: list[str]) -> Path:
    path.write_text(HEADER + "\n".join(lines) + "\n", encoding="utf-8")
    return path


def _square(side, x=0.0, y=0.0):
    half = side / 2
    return [(x + i * half, y + j * half) for i in (-1, 1) for j in (-1, 1)]


def _hexagon(radius, x=0.0, y=0.0):
    turns = np.radians(np.arange(0.0, 360.0, 60.0))
    return [(x + radius * np.cos(t), y + radius * np.sin(t)) for t in turns]


class TestTapeWidth:
    def test_a_square_stem_by_hand(self):
        # a tape round a 10 cm square runs 40 cm; the views are the side and the diagonal
        tape, narrow, wide = section_widths(_square(10.0))
        assert tape == pytest.approx(40.0 / math.pi)
        assert (narrow, wide) == pytest.approx((10.0, 10.0 * math.sqrt(2)))

    def test_a_tape_spans_a_groove(self):
        grooved = [*_square(10.0), (0.0, 1.0)]
        assert section_widths(grooved) == section_widths(_square(10.0))

    def test_tape_is_the_mean_view_over_all_bearings(self):
        # Cauchy: mean caliper of a convex section = girth / pi; a 3-4-5 triangle's is 12
        triangle = np.array([(0.0, 0.0), (3.0, 0.0), (0.0, 4.0)])
        bearings = np.radians(np.arange(0.0, 180.0, 0.1))
        views = np.ptp(triangle @ [np.cos(bearings), np.sin(bearings)], axis=0)
        assert section_widths(triangle)[0] == pytest.approx(12.0 / math.pi)
        assert views.mean() == pytest.approx(12.0 / math.pi, rel=1e-4)


def _record(**heights) -> dict:
    """A dump record: a hexagonal stem (radius 5 cm) leaning from x = 20, and a twig."""
    sections = {
        str(h): [
            {"points": _hexagon(2.0, x=60.0), "uv2_y": 0.3},
            {"points": _hexagon(5.0, x=20.0 + h / 50), "uv2_y": 0.8},
        ]
        for h in (30, *range(80, 171, 5))
    }
    sections.update(heights)
    return {"tags": {"Triangles": 900, "Bones": 40}, "sections": sections}


class TestFromSections:
    def test_follows_the_stem_not_the_twig(self):
        row = StemWidth.from_sections("SK_A_r07_h10m", _record(), "2026-12-23", "m3")
        assert row.width_cm == 9.55  # six sides of 5 cm / pi
        assert (row.min_cm, row.max_cm) == (8.66, 10.0)  # flat to flat, corner to corner
        assert (row.triangles, row.bones) == (900, 40)
        assert row.foot_r == pytest.approx(1.25)  # 1 / 0.8

    def test_follows_a_leaning_stem_over_the_gap_above_the_foot(self):
        # as silver birch r07 h05: 23 cm sideways between the cuts at 30 and 80 cm
        lean = {
            str(h): [{"points": _hexagon(5.0, x=0.46 * (h - 30)), "uv2_y": 0.8}]
            for h in (30, *range(80, 171, 5))
        }
        row = StemWidth.from_sections("SK_A_r07_h10m", _record(**lean), "2026-12-23", "m3")
        assert row.width_cm == 9.55

    def test_no_stem_at_breast_height_is_an_error(self):
        gone = {str(h): [] for h in range(120, 141, 5)}
        with pytest.raises(ValueError, match="no stem section"):
            StemWidth.from_sections("SK_A_r07_h10m", _record(**gone), "2026-12-23", "m3")

    def test_updated_replaces_measured_trees_and_leaves_copies_out(self, tmp_path):
        dump = tmp_path / "d.json"
        meshes = {"/G/SK_A_r07_h10m": _record(), "/G/SK_A_r07_h10m_LeafOff": _record()}
        dump.write_text(json.dumps({"meshes": meshes, "failed": {}}), encoding="utf-8")
        old = StemWidths.load(_write(tmp_path / "w.csv", [ROW]))
        new = old.updated(dump, "2026-12-24", "m4")
        assert list(new.rows) == ["SK_A_r07_h10m"]
        assert new.rows["SK_A_r07_h10m"].width_cm == 9.55

    def test_a_dump_with_failed_meshes_is_refused(self, tmp_path):
        dump = tmp_path / "d.json"
        dump.write_text('{"meshes": {}, "failed": {"/G/SK_B": "x"}}', encoding="utf-8")
        with pytest.raises(ValueError, match="failed meshes"):
            StemWidths({}).updated(dump, "2026-12-24", "m4")


class TestReader:
    def test_round_trip(self, tmp_path):
        w = StemWidths.load(_write(tmp_path / "w.csv", [ROW]))
        w.save(tmp_path / "back.csv")
        assert StemWidths.load(tmp_path / "back.csv") == w
        assert w.row("SK_A_r07_h10m").width_cm == 14.41

    def test_missing_mesh_is_an_error_not_a_default(self, tmp_path):
        w = StemWidths.load(_write(tmp_path / "w.csv", [ROW]))
        with pytest.raises(MissingStemWidth, match="SK_B_r07_h10m"):
            w.row("SK_B_r07_h10m")

    def test_a_row_of_an_older_export_is_an_error(self, tmp_path):
        w = StemWidths.load(_write(tmp_path / "w.csv", [ROW]))
        assert w.row("SK_A_r07_h10m", (900, 40)).bones == 40
        with pytest.raises(MissingStemWidth, match="re-exported"):
            w.row("SK_A_r07_h10m", (901, 40))

    def test_duplicate_row(self, tmp_path):
        with pytest.raises(ValueError, match="twice"):
            StemWidths.load(_write(tmp_path / "w.csv", [ROW, ROW]))

    @pytest.mark.parametrize(
        "bad",
        [
            {"mesh": "SM_A_r07_h10m"},
            {"width_cm": 0.0},
            {"width_cm": float("nan")},
            {"width_cm": 15.0},  # above the widest view
            {"uv2_y": 0.0},
            {"bones": 0},
        ],
    )
    def test_invalid_rows(self, bad):
        good = {
            "mesh": "SK_A_r07_h10m", "width_cm": 14.41, "min_cm": 13.9, "max_cm": 14.9,
            "uv2_y": 0.8, "triangles": 900, "bones": 40,
            "measured_on": "2026-12-23", "source": "m3",
        }  # fmt: skip
        StemWidth(**good)
        with pytest.raises(ValueError):
            StemWidth(**{**good, **bad})

    def test_wrong_columns(self, tmp_path):
        p = tmp_path / "w.csv"
        p.write_text("mesh,dbh\nSK_A_r07_h10m,14\n", encoding="utf-8")
        with pytest.raises(ValueError, match="columns"):
            StemWidths.load(p)


class TestTrackedFile:
    """The tracked stem width file against the library manifest and the test plot."""

    @pytest.fixture(scope="class")
    def widths(self):
        return StemWidths.load(REPO / STEM_WIDTHS)

    def test_every_accepted_library_tree_has_a_width_of_its_last_export(self, widths):
        # raises on any accepted summer tree without a row, or with an outdated one
        rows = library_rows(REPO / MANIFEST, widths)
        assert len(rows) == 146
        assert all(r["DBH"] == widths.rows[r["Name"]].width_cm for r in rows)

    # Independent source: stems photographed on the ECOSENSE test plot (E206 v0,
    # 2026-12-23, depth views from four directions). The bark shader scales these meshes
    # to D / A, so drawn width x A / D is the mesh's own width.
    @pytest.mark.parametrize(
        "mesh,width_seen",
        [
            ("SK_DouglasFir_r07_h20m", 22.83),
            ("SK_DouglasFir_r07_h25m", 31.15),
            ("SK_DouglasFir_r07_h30m", 50.78),
            ("SK_EuropeanOak_r07_h25m", 47.28),
            ("SK_EuropeanOak_r07_h30m", 58.67),
            ("SK_NorwaySpruce_r07_h30m", 45.33),
            ("SK_SilverFir_r07_h30m", 45.79),
        ],
    )
    def test_rows_agree_with_the_stems_seen_on_the_plot(self, widths, mesh, width_seen):
        assert widths.rows[mesh].width_cm == pytest.approx(width_seen, rel=0.015)
