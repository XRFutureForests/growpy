"""Season function (XRFF-724 / XRFF-689, E200): keys, weights, tree hash, staggering."""

from pathlib import Path

import pytest

from growpy.tools import season

TABLE = season.load_table(
    Path(__file__).resolve().parents[3] / "config" / "season.toml"
)


def test_every_species_has_dates_and_named_stand_ins():
    for name, sp in TABLE["species"].items():
        assert sp["habit"] in ("broadleaf", "conifer"), name
        assert 90 < sp["flush"] < 130, name
        if sp["habit"] == "broadleaf":
            assert 270 < sp["colouring"] < sp["leaf_fall"] < 320, name
    # species DWD does not observe carry a named stand-in
    assert "leaf_fall_stand_in" in TABLE["species"]["sycamore_maple"]
    assert "flush_stand_in" in TABLE["species"]["douglas_fir"]
    assert "colouring_stand_in" not in TABLE["species"]["european_beech"]


def test_beech_keys_follow_the_mapping_rule():
    k = season.keys("european_beech", TABLE)
    assert k["Flush Start"] == pytest.approx(108.4)
    assert k["Colour Start"] == pytest.approx(275.8)
    assert k["Colour Full"] == pytest.approx(289.8)
    assert k["Brown Full"] == pytest.approx(299.6)


def test_weights_run_through_the_year():
    b = season.keys("european_beech", TABLE)
    assert season.weights(b, 182) == (0.0, 0.0, 0.0)  # summer = texture
    assert season.weights(b, 115)[0] > 0.9  # flush peak
    wa, wb, wc = season.weights(b, 295)
    assert wa == 0.0 and wb == 1.0 and 0.0 < wc < 1.0  # autumn 1 done, browning
    s = season.keys("norway_spruce", TABLE)
    assert (
        season.weights(s, 10)[1] == 1.0 and season.weights(s, 200)[1] == 0.0
    )  # winter / summer
    assert season.weights(s, 300)[2] == 0.0  # conifers never brown


def test_tree_hash_is_stable_inside_a_metre_cell_and_spread_over_trees():
    assert season.tree_hash(-1250.0, 3375.0) == season.tree_hash(-1201.0, 3399.0)
    hs = [
        season.tree_hash(x * 700.0 + 50, y * 700.0 + 50)
        for x in range(20)
        for y in range(20)
    ]
    assert all(0.0 <= h < 1.0 for h in hs)
    assert 0.4 < sum(hs) / len(hs) < 0.6 and len(set(hs)) > 390


def test_leaf_off_is_staggered_over_weeks_and_tied_to_the_tree():
    days = [
        season.leaf_off_day("european_beech", TABLE, x * 800.0 + 50, y * 800.0 + 50)
        for x in range(10)
        for y in range(10)
    ]
    assert max(days) - min(days) > 14  # weeks, not one date
    assert all(abs(d - 302.6) <= TABLE["tree_spread_days"] for d in days)
    x, y = 850.0, 1650.0
    off = season.tree_offset(x, y, TABLE["tree_spread_days"])
    assert season.leaf_off_day("european_beech", TABLE, x, y) == pytest.approx(
        302.6 + off
    )
    assert season.leaf_off_day("norway_spruce", TABLE, x, y) is None


def test_tints_are_ratios_to_the_leaf_mean():
    mean = [0.05, 0.09, 0.02]
    t = season.tints("silver_birch", TABLE, mean)
    yellow = [
        season.srgb_to_linear(c / 255)
        for c in TABLE["species"]["silver_birch"]["autumn1"]
    ]
    assert [m * r for m, r in zip(mean, t["Tint B"], strict=True)] == pytest.approx(
        yellow, rel=1e-3
    )
    w = season.tints("norway_spruce", TABLE, mean)["Tint B"]
    assert all(r < 1.0 for r in w[:2])  # winter darker
    p = season.mi_parameters("silver_birch", TABLE, mean)
    # every Custom node input the material feeds from a parameter exists on the MI
    assert set(season.HLSL_PARAMS.values()) == set(p["scalars"]) | set(p["vectors"])
