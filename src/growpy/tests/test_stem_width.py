"""Measured stem widths at 1.3 m (the trunk-DBH shader's A): reader and tracked file."""

from __future__ import annotations

from pathlib import Path

import pytest

from growpy.io.unreal.stem_width import (
    STEM_WIDTHS,
    MissingStemWidth,
    StemWidth,
    StemWidths,
)
from growpy.tools.pve_catalog import library_rows
from growpy.tools.tree_catalog import MANIFEST

REPO = Path(__file__).resolve().parents[3]


def _write(path: Path, lines: list[str]) -> Path:
    path.write_text(
        "mesh,width_cm,wx_cm,wy_cm,measured_on,source\n" + "\n".join(lines) + "\n",
        encoding="utf-8",
    )
    return path


class TestReader:
    def test_round_trip(self, tmp_path):
        w = StemWidths(
            {
                "SK_A_r07_h10m": StemWidth(
                    "SK_A_r07_h10m", 14.24, 14.59, "2026-12-15", "m1"
                )
            }
        )
        w.save(tmp_path / "w.csv")
        back = StemWidths.load(tmp_path / "w.csv")
        assert back.width_cm("SK_A_r07_h10m") == 14.41

    def test_missing_mesh_is_an_error_not_a_default(self, tmp_path):
        w = StemWidths.load(
            _write(
                tmp_path / "w.csv", ["SK_A_r07_h10m,14.41,14.24,14.59,2026-12-15,m1"]
            )
        )
        with pytest.raises(MissingStemWidth, match="SK_B_r07_h10m"):
            w.width_cm("SK_B_r07_h10m")

    def test_width_must_be_the_mean_of_the_calipers(self, tmp_path):
        with pytest.raises(ValueError, match="not the mean"):
            StemWidths.load(
                _write(
                    tmp_path / "w.csv",
                    ["SK_A_r07_h10m,13.13,14.24,14.59,2026-12-15,m1"],
                )
            )

    def test_duplicate_row(self, tmp_path):
        row = "SK_A_r07_h10m,14.41,14.24,14.59,2026-12-15,m1"
        with pytest.raises(ValueError, match="twice"):
            StemWidths.load(_write(tmp_path / "w.csv", [row, row]))

    @pytest.mark.parametrize(
        "mesh,wx",
        [
            ("SM_A_r07_h10m", 14.0),
            ("SK_A_r07_h10m", 0.0),
            ("SK_A_r07_h10m", float("nan")),
        ],
    )
    def test_invalid_rows(self, mesh, wx):
        with pytest.raises(ValueError):
            StemWidth(mesh, wx, 14.0, "2026-12-15", "m1")

    def test_wrong_columns(self, tmp_path):
        p = tmp_path / "w.csv"
        p.write_text("mesh,dbh\nSK_A_r07_h10m,14\n", encoding="utf-8")
        with pytest.raises(ValueError, match="columns"):
            StemWidths.load(p)


class TestTrackedFile:
    """The tracked stem width file against its measurement run (E206 m1, 2026-12-15)."""

    @pytest.fixture(scope="class")
    def widths(self):
        return StemWidths.load(REPO / STEM_WIDTHS)

    def test_every_accepted_library_tree_has_a_width(self, widths):
        # raises on any accepted summer tree without a row
        assert len(library_rows(REPO / MANIFEST, widths)) == 146

    # Calipers read off the source model in the editor, run m1b (measure.json): median
    # x / y extent of the clean stem slabs 1.20-1.40 m.
    @pytest.mark.parametrize(
        "mesh,wx,wy",
        [
            ("SK_SilverFir_r07_h10m", 14.24, 14.38),
            ("SK_NorwaySpruce_r07_h30m", 45.27, 46.01),
            ("SK_DouglasFir_r07_h30m", 53.34, 50.50),
            ("SK_EuropeanBeech_r07_h05m", 4.56, 4.36),
        ],
    )
    def test_rows_hold_the_measured_calipers_and_the_table_uses_them(
        self, widths, mesh, wx, wy
    ):
        r = widths.rows[mesh]
        assert (r.wx_cm, r.wy_cm) == (wx, wy)
        row = next(
            x for x in library_rows(REPO / MANIFEST, widths) if x["Name"] == mesh
        )
        assert row["DBH"] == pytest.approx((wx + wy) / 2, abs=0.006)

    # Independent source: shown stem / database DBH measured on plot trees in earlier
    # editor campaigns (E206 items 10, 16, size check) times the A the material had
    # then; the shown stem is mesh width x D / A_old, so that product is the mesh
    # width. Campaign scatter about 5 % (two views, non-round stems).
    @pytest.mark.parametrize(
        "mesh,ratio_lo,ratio_hi,a_old",
        [
            ("SK_DouglasFir_r07_h15m", 0.71, 0.758, 23.84),
            ("SK_DouglasFir_r07_h30m", 1.12, 1.124, 45.64),
            ("SK_NorwaySpruce_r07_h15m", 0.938, 0.938, 22.42),
            ("SK_NorwaySpruce_r07_h20m", 1.036, 1.036, 26.91),
            ("SK_NorwaySpruce_r07_h30m", 1.271, 1.29, 34.07),
            ("SK_EuropeanBeech_r07_h05m", 0.673, 0.721, 6.49),
            ("SK_EuropeanOak_r07_h25m", 1.031, 1.058, 43.82),
        ],
    )
    def test_agrees_with_the_earlier_shown_stem_campaigns(
        self, widths, mesh, ratio_lo, ratio_hi, a_old
    ):
        w = widths.width_cm(mesh)
        assert ratio_lo * a_old * 0.94 <= w <= ratio_hi * a_old * 1.06
