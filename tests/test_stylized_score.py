import numpy as np

from growpy.tools import stylized_score as ss


def tree_mask(h: int, w: int, x: int, scale: int = 1) -> np.ndarray:
    """Cone crown over a stem, ``h`` rows high, axis at column ``x``; ``scale`` multiplies every size."""
    m = np.zeros((h * scale + 20, w * scale), bool)
    for r in range(h * scale):
        half = (
            max(1, int((r / (h * scale)) * 0.3 * h * scale))
            if r > 0.3 * h * scale
            else 1
        )
        m[r + 5, x * scale - half : x * scale + half + 1] = True
    return m


def test_iou_ignores_size_and_position():
    a = tree_mask(100, 200, 100)
    assert ss.mask_iou(a, a) == 1.0
    big = tree_mask(
        100, 200, 70, scale=2
    )  # same tree, twice the pixels, elsewhere in the frame
    assert ss.mask_iou(a, big) > 0.95


def test_iou_sees_shape_and_mirror():
    a = tree_mask(100, 200, 100)
    wide = a.copy()
    wide[60:80, 20:180] = True
    assert ss.mask_iou(a, wide) < 0.75
    lean = np.zeros((120, 200), bool)
    lean[5:100, 100:110] = True
    lean[5:30, 100:140] = True
    assert (
        ss.mask_iou(lean, lean[:, ::-1]) > 0.85
    )  # mirrored lean counts as the same (stem is off-axis by a pixel)


def test_band_errors_use_crown_bands_only():
    ref = [0, 0, 0.1, 0.3, 0.4, 0.4, 0.2, 0.01]
    e = ss.band_errors(
        ref, [0.2, 0, 0.1, 0.3, 0.36, 0.4, 0.2, 0.3]
    )  # band 0 and 7 lie outside the crown
    assert (
        e["bands_used"] == 5
        and abs(e["band_err_max"] - 0.1) < 1e-9
        and abs(e["band_err_mean"] - 0.02) < 1e-9
    )


def test_score_gate():
    ref = dict(bands=[0, 0.3, 0.3, 0.2], crown_base_frac=0.2)
    m = tree_mask(100, 200, 100)
    ok = ss.score(dict(bands=[0, 0.3, 0.3, 0.2], crown_base_frac=0.22), ref, m, m)
    assert ok["pass"] and ok["iou"] == 1.0
    bad = ss.score(dict(bands=[0, 0.3, 0.3, 0.2], crown_base_frac=0.4), ref, m, m)
    assert not bad["pass"]


def test_fill_mask_makes_sparse_crown_solid():
    solid = tree_mask(100, 200, 100)
    sparse = solid.copy()
    sparse[::4, ::4] = False  # speckled holes
    sparse[:, ::7] &= np.arange(sparse.shape[0])[:, None] % 3 == 0
    assert ss.mask_iou(solid, ss.fill_mask(sparse)) > 0.9
