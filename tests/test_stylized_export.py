import numpy as np

from growpy.tools import stylized_export as se


def test_reduce_closed_hits_target():
    from growpy.tools import stylized_shapes as sh

    o = se.reduce_closed(np.asarray(sh.LEAF_OUTLINES["european_oak"]), 18)
    assert 8 <= len(o) <= 18
