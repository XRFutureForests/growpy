# ruff: noqa: E501
"""Limb rule (E236, C3): typed species curves, checked on load, values against their sources."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from growpy.tools.limb_pose import maguire_eq6c_cm
from growpy.utils.limb_rule import limb_targets, load_limb_rules

RULES = load_limb_rules(Path(__file__).parents[3] / "config" / "limb_rules.toml")


def test_all_four_species_load_with_named_sources():
    assert set(RULES) >= {
        "douglas_fir",
        "norway_spruce",
        "european_beech",
        "european_oak",
    }
    for r in RULES.values():
        assert r.angle_source and r.length_source and r.turn_share_source


def test_douglas_fir_angle_is_hein_2008_at_the_third_centres():
    # hein2008effect Table 3, 100 trees/ha, crown-third medians 57.8 / 75.6 / 79.2 deg
    angle, _ = limb_targets(RULES["douglas_fir"], [1 / 6, 1 / 2, 5 / 6], 30.0)
    assert np.allclose(angle, [57.8, 75.6, 79.2])


def test_douglas_fir_cap_follows_maguire_eq6c_through_the_length_allometry():
    # Maguire 1999 eq 6c at the library tree h35 / DBH 53 cm, crown ratio 0.5, depth 0.9,
    # as a length through D[cm] = 1.13 L[m]^0.79 (St. Clair 1994)
    bd = float(maguire_eq6c_cm(0.9, 53.0, 35.0, 17.5))
    want = (bd / 1.13) ** (1 / 0.79)
    _, cap = limb_targets(RULES["douglas_fir"], 0.9, 35.0)
    assert abs(float(cap) - want) / want < 0.05


def test_store_caps_peak_inside_the_crown():
    # real beech, oak, spruce limbs (tree-structure store p90) are longest mid-crown, not at the base
    for sp in ("european_beech", "european_oak", "norway_spruce"):
        _, cap = limb_targets(RULES[sp], np.linspace(0, 1, 11), 30.0)
        assert cap.argmax() not in (0, 10)


@pytest.mark.parametrize(
    "change",
    [
        {"angle_depth": (0.5, 0.2, 0.8)},
        {"angle_deg": (57.8, 190.0, 79.2)},
        {"length_coef": (0.0067, 0.0, 0.0284, 0.0317, 0.0324)},
        {"length_exponent": 0.0},
        {"turn_share": 1.5},
        {"length_source": " "},
        {"length_depth": (0.1, 0.3, 0.5, 0.7, 1.2)},
        {"angle_deg": (57.8, 75.6)},
        {"length_height_m": (30.0, 20.0)},
    ],
)
def test_invalid_entries_raise(change):
    with pytest.raises(ValueError):
        replace(RULES["douglas_fir"], **change)


def test_height_must_be_positive():
    with pytest.raises(ValueError):
        limb_targets(RULES["european_oak"], 0.5, 0.0)


def test_cap_is_not_extrapolated_below_the_source_heights():
    # Maguire 1999 covers H 18-55 m: a 10 m tree gets the 18 m cap, not the fitted power law
    rule = RULES["douglas_fir"]
    assert rule.length_height_m == (18.0, 55.0)
    _, at10 = limb_targets(rule, 0.9, 10.0)
    _, at18 = limb_targets(rule, 0.9, 18.0)
    assert float(at10) == float(at18)


def test_library_pose_only_for_douglas_fir_and_spruce():
    # owner 2026-12-09 (E236 verdict): angle in the library for Douglas fir and Norway spruce, beech/oak keep theirs
    assert {s for s, r in RULES.items() if r.library} == {"douglas_fir", "norway_spruce"}
    # Douglas fir keeps the adopted E209 t80jL pose: 80 % turn, jitter, limbs x0.88
    d = RULES["douglas_fir"]
    assert (d.turn_share, d.library.jitter, d.library.length_scale) == (0.8, True, 0.88)
    s = RULES["norway_spruce"]
    assert (s.turn_share, s.library.jitter, s.library.length_scale) == (1.0, True, 1.0)


@pytest.mark.parametrize("length_scale, source", [(0.3, "x"), (1.0, " ")])
def test_invalid_library_entries_raise(length_scale, source):
    from growpy.utils.limb_rule import LibraryPose

    with pytest.raises(ValueError):
        LibraryPose(jitter=True, length_scale=length_scale, source=source)
