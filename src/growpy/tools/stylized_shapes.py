"""Shape data for the stylized export profile (E216/E217 reference shapes, owner look direction 2026-12-06).

Outlines are in leaf coordinates: x = width, y = length, base at y = 0, tip at y = 1, size 1.
Traced from the PVE twig alpha atlases (beech), drawn by hand against them (oak, maple) and measured
from the own compound-part meshes (spruce and silver fir spray brushes). Hub:
05-PRESENTATION-TIER/stylized-lite-tier-plan-2026-12.
"""

LEAF_OUTLINES = {
    "european_beech": [
        [-0.008, 1.0],
        [-0.243, 0.765],
        [-0.308, 0.527],
        [-0.297, 0.408],
        [-0.234, 0.288],
        [-0.009, 0.0],
        [0.237, 0.301],
        [0.31, 0.593],
        [0.231, 0.807],
        [0.122, 0.922],
    ],
    "european_oak": [
        [0.03, 0.0],
        [0.06, 0.1],
        [0.13, 0.15],
        [0.17, 0.2],
        [0.16, 0.25],
        [0.09, 0.29],
        [0.2, 0.35],
        [0.25, 0.4],
        [0.23, 0.46],
        [0.13, 0.5],
        [0.25, 0.56],
        [0.31, 0.62],
        [0.28, 0.69],
        [0.15, 0.72],
        [0.22, 0.78],
        [0.24, 0.84],
        [0.17, 0.89],
        [0.09, 0.92],
        [0.0, 1.0],
        [-0.09, 0.92],
        [-0.17, 0.89],
        [-0.24, 0.84],
        [-0.22, 0.78],
        [-0.15, 0.72],
        [-0.28, 0.69],
        [-0.31, 0.62],
        [-0.25, 0.56],
        [-0.13, 0.5],
        [-0.23, 0.46],
        [-0.25, 0.4],
        [-0.2, 0.35],
        [-0.09, 0.29],
        [-0.16, 0.25],
        [-0.17, 0.2],
        [-0.13, 0.15],
        [-0.06, 0.1],
        [-0.03, 0.0],
    ],
    "sycamore_maple": [
        [0.02, 0.15],
        [0.4, 0.12],
        [0.22, 0.3],
        [0.62, 0.55],
        [0.2, 0.72],
        [0.17, 0.88],
        [0.0, 1.0],
        [-0.17, 0.88],
        [-0.2, 0.72],
        [-0.62, 0.55],
        [-0.22, 0.3],
        [-0.4, 0.12],
        [-0.02, 0.15],
    ],
}

# Conifer spray brush: blunt capsule, median 0.2 m long, ~55 degrees off the twig axis (spruce and silver fir agree).
SPRAY_OUTLINE = [
    [0.0, 0.0],
    [0.077, 0.062],
    [0.122, 0.188],
    [0.139, 0.312],
    [0.146, 0.438],
    [0.147, 0.562],
    [0.14, 0.688],
    [0.143, 0.812],
    [0.116, 0.938],
    [0.04, 1.0],
    [0.0, 1.03],
    [-0.04, 1.0],
    [-0.116, 0.938],
    [-0.143, 0.812],
    [-0.14, 0.688],
    [-0.147, 0.562],
    [-0.146, 0.438],
    [-0.139, 0.312],
    [-0.122, 0.188],
    [-0.077, 0.062],
]
SPRAY_LENGTH_M = 0.2
SPRAY_ANGLE_DEG = 55.0
# Exaggeration of the abstract spray against the traced brush, so a few big units close the tier.
SPRAY_LENGTH_SCALE = 1.0
SPRAY_WIDTH_SCALE = 1.6

# sRGB hex, artistic choices (no measured colour values exist in the literature found; owner 2026-12-06).
PALETTES = {
    "european_beech": dict(
        bark="#b3a58f", foliage=("#5e8a43", "#7fa650", "#9cbf5a", "#c3d77a")
    ),
    "european_oak": dict(
        bark="#8c7a66", foliage=("#4f7a3a", "#6b9446", "#88ad52", "#a9c565")
    ),
    "sycamore_maple": dict(
        bark="#a39580", foliage=("#5f8a3f", "#7ca64c", "#9cc05a", "#bdd36b")
    ),
    "norway_spruce": dict(
        bark="#8a7258", foliage=("#2f5d3a", "#3d7046", "#527f4a", "#27503a")
    ),
    "silver_fir": dict(
        bark="#a8a89c", foliage=("#4a8564", "#5d9c78", "#74b08a", "#8cc4a0")
    ),
    "scots_pine": dict(
        bark="#8a7560", bark_upper="#c4814f", foliage=("#5b8f55", "#6a9f5e", "#80b36a")
    ),
}
