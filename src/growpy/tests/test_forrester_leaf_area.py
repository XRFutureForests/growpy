"""forrester_leaf_area picks the equation fitted over the tree's diameter (OD-055).

Spec: Forrester et al. (2017) Table A.5, leaf area = CF * exp(ln_b0) * d ** beta, fitted DBH range per row.
Prunus avium: ln_b0 -2.4215, beta 1.42, CF 1.001107, d 1.0-10.0 cm. Pooled broadleaved: ln_b0 -1.5623,
beta 1.8628, CF 1.066264, d 0.1-88.2 cm. These tests also guard the pylometree repin: from the release
after v0.4.0 the range is `entry.d_min`/`d_max` (`entry.in_range`), no longer `entry.parameters`, and a
range read from the old place would let every equation cover every tree.
"""

import math

import pytest

from growpy.tools.calibrate_crown_density import forrester_leaf_area

PRUNUS = (-2.4215, 1.42, 1.001107)
BROADLEAVED = (-1.5623, 1.8628, 1.066264)


def _la(coef, d):
    ln_b0, beta, cf = coef
    return cf * math.exp(ln_b0) * d**beta


def test_inside_its_own_range_the_species_equation_is_used():
    m2, model, extrapolated = forrester_leaf_area("Prunus avium", 5.0)
    assert model == "forrester2017_prunus_avium_la" and not extrapolated
    assert m2 == pytest.approx(_la(PRUNUS, 5.0), rel=1e-6)


def test_past_its_own_range_the_pooled_fit_that_covers_the_tree_is_used():
    m2, model, extrapolated = forrester_leaf_area("Prunus avium", 40.0)
    assert model == "forrester2017_broadleaved_la" and not extrapolated
    assert m2 == pytest.approx(_la(BROADLEAVED, 40.0), rel=1e-6)


def test_no_equation_covers_the_tree_so_it_is_flagged_extrapolated():
    _, model, extrapolated = forrester_leaf_area("Prunus avium", 100.0)
    assert model == "forrester2017_prunus_avium_la" and extrapolated
