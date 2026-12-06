import numpy as np
import pytest

from growpy.tools import stylized_export as se


def synthetic_growth(h: float = 20.0, n_branch: int = 60, seed: int = 0) -> dict:
    """Trunk polyline (order 1) plus order-2 branches with a few twig points, Z up like load_growth."""
    rng = np.random.default_rng(seed)
    trunk = np.c_[np.zeros(21), np.zeros(21), np.linspace(0, h, 21)]
    pos, lines, order = [trunk], [np.arange(21)], [1]
    n = 21
    for i in range(n_branch):
        z = rng.uniform(0.3 * h, 0.95 * h)
        ang = rng.uniform(0, 2 * np.pi)
        reach = 0.35 * (h - z) + 1.0
        t = np.linspace(0, 1, 6)[:, None]
        b = (
            np.array([0, 0, z])
            + t * np.array([np.cos(ang) * reach, np.sin(ang) * reach, 0.0])
            + rng.normal(0, 0.05, (6, 3))
        )
        pos.append(b)
        lines.append(np.arange(n, n + 6))
        order.append(2)
        n += 6
    return dict(
        pos=np.concatenate(pos),
        lines=lines,
        number=np.arange(len(lines)),
        parent=np.r_[0, np.zeros(len(lines) - 1, int)],
        order=np.array(order),
    )


@pytest.mark.parametrize("species", ["european_beech", "norway_spruce", "scots_pine"])
def test_lod_budgets(species):
    meshes, info = se.build(synthetic_growth(), species, 25.0)
    counts = [m.count() for m in meshes]
    assert all(0 < n <= b for n, b in zip(counts, se.LOD_BUDGETS, strict=True))
    assert info["triangles"] == {
        "LOD0": counts[0],
        "LOD1": counts[1],
        "LOD2": counts[2],
    }


def test_reference_envelope():
    bands = [0.0] * 4 + [0.3] * 8 + [0.1] * 8  # bands 0-3 below the crown base
    ref = dict(
        bands=bands,
        crown_base_frac=0.3,
        top_frac=0.95,
        palette={"foliage": ["#336633", "#99cc66"], "bark": "#775533"},
    )
    g = synthetic_growth()
    meshes, _ = se.build(g, "european_beech", 25.0, ref=ref)
    prof, H, z0 = se.PROFILES["european_beech"], 20.0, 0.0
    rng = np.random.default_rng(1)
    axis = g["pos"][0, :2]
    anchors = np.concatenate(
        [g["pos"][ln] for ln, o in zip(g["lines"], g["order"], strict=True) if o >= 2]
    )
    cl = se.crown_clumps(anchors, 12, prof, z0, H, axis, 5.0, rng, ref)
    assert cl
    for c in cl:
        v = se.clump_tris(c, 1, prof, rng, z0, H, axis, ref).reshape(-1, 3)
        r = np.hypot(*(v[:, :2] - axis).T)
        assert (r <= se.band_limit(ref, v[:, 2], z0, H) + 1e-6).all()
        assert v[:, 2].min() >= 0.3 * H - 1e-9
    assert all(m.count() > 0 for m in meshes)


def test_reduce_closed_hits_target():
    from growpy.tools import stylized_shapes as sh

    o = se.reduce_closed(np.asarray(sh.LEAF_OUTLINES["european_oak"]), 18)
    assert 8 <= len(o) <= 18


@pytest.mark.parametrize("tips", ["cluster", "shorten"])
def test_tips_option_keeps_budget_and_changes_branches(tips):
    g = synthetic_growth()
    base, _ = se.build(g, "european_beech", 25.0, tips=None)
    meshes, info = se.build(g, "european_beech", 25.0, tips=tips)
    assert meshes[0].count() <= se.LOD_BUDGETS[0]
    assert meshes[0].count() != base[0].count() or tips == "cluster"
    assert info["branches_lod0"] >= 0
    # owner 2026-12-06: the stem keeps its full height at every tips setting
    top = float(g["pos"][:, 2].max())
    for lod in range(2):
        assert meshes[lod].arrays()[0][..., 2].max() == pytest.approx(base[lod].arrays()[0][..., 2].max(), abs=1e-6)
    assert base[0].arrays()[0][..., 2].max() >= top - 0.05 * (top - float(g["pos"][:, 2].min()))


def test_cluster_is_default():
    g = synthetic_growth()
    a, _ = se.build(g, "european_beech", 25.0)
    b, _ = se.build(g, "european_beech", 25.0, tips="cluster")
    assert a[0].count() == b[0].count()
