"""Turn a finished forest export into runnable PVE graph scripts.

This is the join between the four pieces that already exist separately: the
growth JSONs a forest export emits, the densities tracked in
``config/pve_calibration.toml``, the palette and bark paths
:mod:`growpy.io.unreal.pve_asset_script` resolves, and the graph authoring in
:mod:`growpy.io.unreal.pve_graph_builder`. Until XRFF-442 nothing called the
builder at all -- the pipeline still called ``pve_graph_script``, which wires
the Preset Loader node that UE 5.8 deprecated to a no-op, so it could not build
a working graph on the engine we ship on.

WHAT THIS REFUSES TO GUESS
--------------------------

A density is a measurement. Where a tree has none, this reports it and leaves
the tree out, rather than authoring a chain at a plausible-looking number: a
graph built at the wrong density looks entirely normal and exports a tree
carrying the wrong leaf area, which is only visible by measuring it.

The same applies to the tree id. It is read from the export's own directory and
filename tokens -- ``<species>/<r05>/<...>_h15m_<...>_growth_data.json`` -- and
a file those tokens cannot be read from is reported, never matched by position
or by sorting.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from growpy.config.ue_layout import (
    STRUCTURES_PATH,
    TREES_DIR,
    TREES_ROOT,
    TREES_STATIC_DIR,
)
from growpy.io.unreal.growth_source import GrowthSource
from growpy.io.unreal.pve_graph_builder import (
    CROWN_BASE_NODE,
    DEFAULT_SAPLING_WIND_SETTINGS,
    DEFAULT_TREE_WIND_SETTINGS,
    BarkSetup,
    ConditionInfluence,
    ConditionSpec,
    CrownBaseEdit,
    DistributorSpec,
    FoliageLayer,
    FoliageVectorSpec,
    JitterSpec,
    PaletteAttributes,
    PaletteEntry,
    PVEGraphSpec,
    TreeChainSpec,
    generate_pve_graph_builder_script,
    generate_pve_retune_script,
    mask_fraction_of,
    masked_palette,
    split_by_triangles,
    write_coverage_manifest,
)

if TYPE_CHECKING:
    from growpy.config.pve_calibration import (
        LadderSpec,
        SpeciesCalibration,
        WindPresets,
    )
    from growpy.io.unreal.pve_asset_script import SpeciesAssetSpec

logger = logging.getLogger(__name__)

__all__ = [
    "GrowthJson",
    "PVEGraphPlanResult",
    "discover_growth_jsons",
    "mask_entries_for",
    "plan_pve_graphs",
    "prototype_leaf_areas",
    "tree_id_for",
    "wind_settings_for",
]

_RADIUS = re.compile(r"^r\d+$")
_HEIGHT = re.compile(r"_(h\d+m)_")
_TREE_ID_HEIGHT = re.compile(r"_h(\d+)m$")

# The h05 tier ships the sapling wind preset (no trunk group -- the whole
# plant sways), everything taller the tree preset. Epic's own split is per
# graph, not per height: its sapling graphs top out at 5.7 m and its beech
# C/D (5.7 / 7.9 m) also take the sapling preset, while its 5 m aspen D takes
# the tree one. A height cut is the nearest rule a per-tree pipeline can
# apply; XRFF-235 can move it per species through the calibration.
SAPLING_MAX_HEIGHT_M = 5

GROWTH_JSON_SUFFIX = "_growth_data.json"


@dataclass(frozen=True)
class GrowthJson:
    """One emitted skeleton, and the calibration tree it corresponds to."""

    path: Path
    species: str
    tree_id: str
    # the source's dead-wood generation when it declares one (growth_source.toml)
    dead_generation: int | None = None


@dataclass(frozen=True)
class PVEGraphPlanResult:
    """What was planned, and everything that was deliberately left out.

    ``asset_script`` imports the twig palette and builds the bark material;
    ``script`` authors the graphs that name both by path. They must be run in
    that order, and the graph script's own preflight refuses to build anything
    if they were not. ``gallery_scripts`` lay the exported meshes out in one
    gallery level per species (split where the wind-bone budget needs it); they
    are run after the Export, or by ``growpy-pve-gallery``.
    """

    graphs: tuple[PVEGraphSpec, ...] = ()
    asset_script: Path | None = None
    script: Path | None = None
    manifest: Path | None = None
    retune_script: Path | None = None
    gallery_scripts: tuple[Path, ...] = ()
    skipped: tuple[str, ...] = field(default=())

    @property
    def chain_count(self) -> int:
        return sum(len(g.chains) for g in self.graphs)


def tree_id_for(path: Path) -> str | None:
    """Calibration tree id for one growth JSON, or None if it cannot be read.

    The pipeline writes a dataset tree to
    ``<species>/<radius_label>/<Prefix>_<h##m>_<d##cm>_<density>_growth_data.json``
    and the calibration keys trees ``<radius_label>_<h##m>`` -- the same two
    tokens. The radius comes from the parent directory rather than the filename
    because the directory is that one token exactly, while the filename embeds
    it among several.

    Returns None rather than a best guess: a tree matched to the wrong
    calibration row builds at the wrong density and looks entirely normal.
    """
    radius = path.parent.name
    if not _RADIUS.match(radius):
        return None
    height = _HEIGHT.search(path.name)
    if not height:
        return None
    return f"{radius}_{height.group(1)}"


def discover_growth_jsons(forest_root: Path) -> dict[str, list[GrowthJson]]:
    """Find every growth JSON under a forest export, keyed by species.

    Species is the top-level directory name the pipeline exports into, which is
    the standardized name the calibration and the asset resolver both use.
    """
    found: dict[str, list[GrowthJson]] = {}
    if not forest_root.is_dir():
        return found
    dead_generation = GrowthSource.load(forest_root).dead_generation

    for path in sorted(forest_root.rglob(f"*{GROWTH_JSON_SUFFIX}")):
        try:
            species = path.relative_to(forest_root).parts[0]
        except (ValueError, IndexError):
            continue
        tree_id = tree_id_for(path)
        if tree_id is None:
            logger.debug("no tree id readable from %s", path)
            continue
        found.setdefault(species, []).append(
            GrowthJson(
                path=path,
                species=species,
                tree_id=tree_id,
                dead_generation=dead_generation,
            )
        )
    return found


def wind_settings_for(tree_id: str, presets: WindPresets | None = None) -> str:
    """The ``PVWindSettings`` asset a tree's Export node carries.

    Reads the height tier off the tree id (``r08_h05m`` -> 5 m). A species
    override in ``presets`` replaces the plugin preset of its tier; the tier
    rule itself is not overridable, because wind is a per-tree annotation and
    a 15 m tree on the sapling preset would sway from the root.

    Raises:
        ValueError: If the tree id carries no readable height token.
    """
    match = _TREE_ID_HEIGHT.search(tree_id)
    if not match:
        raise ValueError(f"tree id {tree_id!r} carries no height token to tier by")
    sapling = int(match.group(1)) <= SAPLING_MAX_HEIGHT_M
    override = None
    if presets is not None:
        override = presets.sapling if sapling else presets.tree
    if override:
        return override
    return DEFAULT_SAPLING_WIND_SETTINGS if sapling else DEFAULT_TREE_WIND_SETTINGS


# Real entries may be repeated up to this many times to reach a mask
# fraction the palette size alone cannot express (f = m / (r * k + m)).
MAX_PALETTE_REPEATS = 4
_MASK_TOLERANCE = 1e-6


def mask_entries_for(mask_fraction: float, palette_size: int) -> tuple[int, int]:
    """``(repeats, masks)`` that realise ``mask_fraction`` over ``palette_size``.

    The picker is uniform over entries, so the fraction is a ratio of whole
    entries and only some values exist. Returns the smallest ``repeats`` that
    hits the fraction exactly; raises otherwise, naming the nearest values a
    caller could ask for instead, because a fraction the palette cannot spell
    would silently build at the wrong count.
    """
    if not 0.0 <= mask_fraction < 1.0:
        raise ValueError(f"mask_fraction must be in [0, 1), got {mask_fraction}")
    if palette_size < 1:
        raise ValueError(f"palette_size must be >= 1, got {palette_size}")
    if mask_fraction == 0.0:
        return 1, 0
    candidates: list[tuple[float, int, int]] = []
    for repeats in range(1, MAX_PALETTE_REPEATS + 1):
        real = repeats * palette_size
        # f = m / (real + m)  ->  m = f * real / (1 - f)
        masks_exact = mask_fraction * real / (1.0 - mask_fraction)
        masks = round(masks_exact)
        if masks >= 1 and abs(masks - masks_exact) < _MASK_TOLERANCE * real:
            return repeats, masks
        for m in (max(1, int(masks_exact)), int(masks_exact) + 1):
            candidates.append((m / (real + m), repeats, m))
    nearest = sorted(candidates, key=lambda c: abs(c[0] - mask_fraction))[:3]
    spelled = ", ".join(f"{f:.4f} (repeats {r}, masks {m})" for f, r, m in nearest)
    raise ValueError(
        f"mask_fraction {mask_fraction} is not a ratio of whole palette entries "
        f"over {palette_size} meshes with up to {MAX_PALETTE_REPEATS} repeats; "
        f"nearest: {spelled}"
    )


CROWN_FLOOR_SUFFIX = "_growth_data.floor.json"


def apply_crown_floor(entry: GrowthJson, floor: float) -> tuple[GrowthJson, float]:
    """The skeleton a floored tree's chain reads, and the floor in metres.

    Writes ``<stem>_growth_data.floor.json`` beside the emitted growth JSON
    with every side branch dropped whose whole subtree lies below ``floor``
    x the tree's height (the emitted file is untouched, and the suffix keeps
    the copy out of :func:`discover_growth_jsons`). Derived at plan time,
    not at emit, so the floor lives in one place -- the species' calibration
    -- beside the foliage gate that draws the same line on the palette.
    """
    from growpy.io.unreal.pve_growth_data_exporter import (
        prune_subtrees_below_height,
    )

    data = json.loads(entry.path.read_text(encoding="utf-8"))
    ys = [p[1] for p in data["points"]["positions"]]
    if not ys:
        return entry, 0.0
    lo, hi = min(ys), max(ys)
    cut_m = lo + floor * (hi - lo)
    pruned = prune_subtrees_below_height(data, cut_m)
    out = entry.path.with_name(
        entry.path.name[: -len(GROWTH_JSON_SUFFIX)] + CROWN_FLOOR_SUFFIX
    )
    out.write_text(json.dumps(pruned, separators=(",", ":")), encoding="utf-8")
    return dataclasses.replace(entry, path=out), cut_m


CARVE_MODEL_SUFFIX = ".carve.json"


def apply_carve(entry: GrowthJson, trim: float) -> tuple[Path, float]:
    """The skeleton the solve reads for a trimmed tree, and the PVE Carve value.

    The graph trims with PVE's own Carve node (radius basis) on the emitted
    skeleton; this writes ``<name>.carve.json`` beside it -- the same trim as
    :mod:`~growpy.io.unreal.pve_carve_model` predicts it -- for the leaf-area
    solve only, so the twig density is solved on the branches PVE will keep.
    """
    from growpy.io.unreal.pve_carve_model import carve_for_trim, carve_skeleton

    data = json.loads(entry.path.read_text(encoding="utf-8"))
    carve = carve_for_trim(data, trim, dead_generation=entry.dead_generation)
    out = entry.path.with_name(entry.path.stem + CARVE_MODEL_SUFFIX)
    out.write_text(
        json.dumps(carve_skeleton(data, carve), separators=(",", ":")),
        encoding="utf-8",
    )
    return out, carve


def crown_floor_gate(
    floor: float, palette: Sequence[PaletteEntry]
) -> tuple[tuple[PaletteEntry, ...], ConditionSpec]:
    """A palette and picker that spawn nothing below ``floor`` of the height.

    The picker sums ``|entry.attr - (sample + offset)| * weight`` per active
    condition and min-max normalises across entries, so with the real entries
    (and any thinning masks) advertising Height 1.0 and one gate mask
    advertising 0.0 there are exactly two weights: the nearer group
    normalises to 0 and is the candidate set, the other to 1 and is cut. The
    real group is nearer iff ``h + offset > 0.5``, so ``offset = 0.5 - floor``
    puts the line at ``floor``. Above it the thinning masks are picked at
    their usual share; below it only the gate mask is.
    """
    if not 0.0 < floor < 1.0:
        raise ValueError(f"crown floor must be in (0, 1), got {floor}")
    high = PaletteAttributes(height=1.0)
    gate = PaletteEntry(
        mesh=None, use_as_mask=True, attributes=PaletteAttributes(height=0.0)
    )
    gated = tuple(dataclasses.replace(e, attributes=high) for e in palette) + (gate,)
    conditions = ConditionSpec(
        cutoff_threshold=0.5,
        minimum_candidates=1,
        height=ConditionInfluence(weight=1.0, offset=0.5 - floor),
    )
    return gated, conditions


def bark_aspect_y_scale(texture: Path | str) -> float | None:
    """``YScale`` that keeps a W x H bark texture's pixel aspect on a PVE trunk.

    PVE's mesher maps the trunk square in world space: one U repeat is the
    circumference and one V repeat is one circumference of length
    (``MakeSegmentArray``: ``Dist / (2 pi PointScale)``), and
    ``TrunkGenerationMaterialSetup.YScale`` multiplies V. A tall texture
    therefore keeps its aspect only at ``YScale = W / H`` -- every bark the
    dataset ships is 1:2 or 1:4 (beech 1024 x 4096), and at the native 1.0 the
    bark reads squashed (owner, 2026-09-16). None if the file cannot be read.
    """
    try:
        from PIL import Image

        with Image.open(texture) as image:
            width, height = image.size
    except Exception as exc:  # noqa: BLE001 - a missing map is a plan warning
        logger.warning("bark texture %s unreadable (%s): native tiling", texture, exc)
        return None
    if not width or not height:
        return None
    return width / height


def bark_wraps_by_generation(
    growth_json: Path | str, texture_repeat: int = 3
) -> tuple[int, ...]:
    """Bark repeats around the girth per branch generation, trunk first.

    Grove wraps the bark ``texture_repeat`` times around the trunk and fewer
    times around a thinner branch, in proportion to the circumference of its
    first node (measured on a Grove h20 beech and spruce: the trunk ring spans
    exactly 3.000 U). PVE wraps it once around the LOCAL circumference, so on
    a trunk every texel is ``texture_repeat`` times larger than Grove drew it
    -- bark that looks zoomed and blurry. PVE's X Range (0, k) restores k
    wraps, but it is set per generation, not per branch, so each generation
    gets Grove's count for its median branch-base radius:
    ``max(1, round(texture_repeat * r_generation / r_trunk_base))``.

    Generations are read the way PVE reads them (``_branch_generations``) and
    the list is trimmed after the first 1: PVE gives every later generation
    the last setup. A skeleton that cannot be read gets ``(texture_repeat, 1)``,
    what every tree of the 2026-10 catalog measured.
    """
    fallback = (texture_repeat, 1) if texture_repeat > 1 else (1,)
    try:
        radii = _generation_base_radii(growth_json)
    except (OSError, KeyError, ValueError) as exc:
        logger.warning(
            "%s: no skeleton for bark wraps (%s), using %s", growth_json, exc, fallback
        )
        return fallback
    if radii is None:
        return fallback
    trunk_gen, trunk_radius, base_radii, last = radii
    wraps = [texture_repeat] * max(1, trunk_gen)
    for g in range(trunk_gen + 1, last + 1):
        if wraps[-1] == 1:
            break
        if g in base_radii:
            ratio = base_radii[g] / trunk_radius
            k = max(1, round(texture_repeat * ratio))
        else:
            k = wraps[-1]
        # A child is never wrapped more often than its parent generation.
        wraps.append(min(k, wraps[-1]))
    return tuple(wraps)


def _generation_base_radii(
    growth_json: Path | str,
) -> tuple[int, float, dict[int, float], int] | None:
    """(trunk generation, trunk base radius, median base radius per later
    generation, last generation) in PVE's generation numbering, radii in cm;
    None for a skeleton without radii or a trunk."""
    import statistics

    from growpy.io.unreal.pve_distributor_model import (
        _branch_generations,
        _load,
        _walk_order,
    )

    _, branch_points, parent, number, radii, gen_of_point = _load(growth_json)
    if not radii or not branch_points or not branch_points[0]:
        return None
    order, roots = _walk_order(parent, number)
    generations = _branch_generations(
        branch_points, parent, number, order, gen_of_point
    )
    trunk = roots[0] if roots else 0
    trunk_radius = radii[branch_points[trunk][0]]
    if trunk_radius <= 0.0:
        return None
    # A side branch's first point is its attach point on the parent and carries
    # the PARENT's radius (spruce h25: 10.8 cm there, 1.4 cm one node in), so
    # the branch's own first node is its second point.
    base_radii: dict[int, list[float]] = {}
    for b, pts in enumerate(branch_points):
        if len(pts) > 1 and b != trunk:
            base_radii.setdefault(generations[b], []).append(radii[pts[1]])
    return (
        generations[trunk],
        trunk_radius,
        {g: statistics.median(r) for g, r in base_radii.items()},
        max(generations, default=1),
    )


INTAKE_CATALOG = (
    Path(__file__).resolve().parents[4] / "data/input/materials/catalog.toml"
)
# An intake whose tile_size_m is this has no physical size (a Grove bark).
GROVE_WRAPS = "grove-wraps"


def intake_tiles(
    catalog: Path = INTAKE_CATALOG,
) -> dict[str, tuple[float, float] | None]:
    """Intake id -> tile size (width around the stem, height along it) in m;
    None for a ``grove-wraps`` intake, which has no physical size."""
    import tomllib

    if not catalog.is_file():
        return {}
    materials = tomllib.loads(catalog.read_text(encoding="utf-8")).get("materials", {})
    tiles: dict[str, tuple[float, float] | None] = {}
    for mid, entry in materials.items():
        size = entry.get("tile_size_m")
        tiles[mid] = (
            None
            if size is None or size == GROVE_WRAPS
            else (float(size[0]), float(size[1]))
        )
    return tiles


def intake_dbh(catalog: Path = INTAKE_CATALOG) -> dict[str, tuple[float, float]]:
    """Intake id -> its dbh_cm range (the bark stage it is for)."""
    import tomllib

    if not catalog.is_file():
        return {}
    materials = tomllib.loads(catalog.read_text(encoding="utf-8")).get("materials", {})
    return {
        mid: (float(e["dbh_cm"][0]), float(e["dbh_cm"][1]))
        for mid, e in materials.items()
        if "dbh_cm" in e
    }


def young_bark(species_cal, dbh_cm: float, ranges: dict) -> bool:
    """True when this tree is thin enough for the species' young bark."""
    young = species_cal.bark_young_source
    if young is None:
        return False
    if young not in ranges:
        raise KeyError(f"young bark {young!r} is not in the intake catalog")
    return dbh_cm < ranges[young][1]


def trunk_bark(
    species_cal, bark_material: str, tree_id: str, dbh_cm: float, ranges: dict
) -> tuple[object, str, dict | None]:
    """Generation 0's bark source, material and bark zone of a tile-pair tree.

    Young bark wins; otherwise a species with a bark zone reads
    ``<bark_material>_zone_h<NN>`` (NN = the tree id's height stage) with its
    Blend Height, and the trunk (lower) source keeps the U range and YScale.
    """
    if young_bark(species_cal, dbh_cm, ranges):
        return species_cal.bark_young_source, f"{bark_material}_young", None
    if species_cal.bark_upper_source is None:
        return species_cal.bark_trunk_source, bark_material, None
    match = _TREE_ID_HEIGHT.search(tree_id)
    if not match:
        raise ValueError(
            f"tree id {tree_id!r} carries no height token for its bark zone"
        )
    stage = int(match.group(1))
    zone = {
        "material": f"{bark_material}_zone_h{stage:02d}",
        "stage_m": stage,
        "blend_height": species_cal.blend_height_for(stage),
    }
    return species_cal.bark_trunk_source, zone["material"], zone


def crown_base_edit(species_cal, tree_id: str) -> CrownBaseEdit | None:
    """The chain's Manual Edit crown base (E124) at the tree id's height stage;
    None for a species without ``crown_base_by_height``."""
    if species_cal.crown_base_by_height is None:
        return None
    match = _TREE_ID_HEIGHT.search(tree_id)
    if not match:
        raise ValueError(f"tree id {tree_id!r} has no height token for its crown base")
    stage = int(match.group(1))
    return CrownBaseEdit(
        stage_m=stage,
        height_m=species_cal.crown_base_for(stage),
        max_share=species_cal.crown_base_max_share,
        # one node per chain, findable when a graph holds several trees
        node=f"{CROWN_BASE_NODE}_{tree_id}",
    )


def bark_tile_pair_setups(
    growth_json: Path | str,
    trunk_source: object,
    branch_source: str,
    tiles: dict[str, tuple[float, float] | None],
    trunk_material: str,
    branch_material: str,
    texture_repeat: int = 3,
    grove_y_scale: float | None = None,
) -> tuple[BarkSetup, ...]:
    """One bark setup per branch generation for a tile pair (XRFF-679).

    Generation 0 takes ``trunk_material``: an atlas strip (``BarkAtlasStrip``)
    keeps its own U range and YScale; a tile wraps ``max(1, round(2 pi r / w))``
    times around the trunk's base circumference with YScale ``w / h``, so the
    bark keeps its real scale. Generations 1+ take ``branch_material`` the same
    way, ``r`` the median base radius of that generation. A ``grove-wraps``
    intake has no size and falls back to Grove's ``texture_repeat`` ratio and
    the Grove texture's aspect (``grove_y_scale``). The list ends after the
    first single wrap, as PVE gives later generations the last setup. Raises
    on a skeleton without radii or an unknown intake id.
    """
    from growpy.config.pve_calibration import BarkAtlasStrip

    radii = _generation_base_radii(growth_json)
    if radii is None:
        raise ValueError(f"{growth_json}: no skeleton radii for the bark tile pair")
    trunk_gen, trunk_radius, base_radii, last = radii

    def tile(source: str) -> tuple[float, float] | None:
        if source not in tiles:
            raise KeyError(f"bark source {source!r} is not in the intake catalog")
        return tiles[source]

    def physical(radius_cm: float, size: tuple[float, float]) -> tuple[float, float]:
        return float(max(1, round(2.0 * math.pi * radius_cm / 100.0 / size[0]))), (
            size[0] / size[1]
        )

    if isinstance(trunk_source, BarkAtlasStrip):
        trunk = BarkSetup(trunk_material, trunk_source.u_range, trunk_source.y_scale)
    else:
        size = tile(str(trunk_source))
        if size is None:
            trunk = BarkSetup(
                trunk_material, (0.0, float(texture_repeat)), grove_y_scale
            )
        else:
            k, y_scale = physical(trunk_radius, size)
            trunk = BarkSetup(trunk_material, (0.0, k), y_scale)
    setups = [trunk] * max(1, trunk_gen)
    size = tile(branch_source)
    radius = trunk_radius
    previous = float(texture_repeat)
    for g in range(trunk_gen + 1, last + 1):
        radius = base_radii.get(g, radius)
        if size is None:
            # Grove's rule: a child never wraps more often than its parent.
            k = min(
                previous, float(max(1, round(texture_repeat * radius / trunk_radius)))
            )
            y_scale = grove_y_scale
        else:
            k, y_scale = physical(radius, size)
        setups.append(BarkSetup(branch_material, (0.0, k), y_scale))
        previous = k
        if k == 1.0:
            break
    return tuple(setups)


def prototype_leaf_areas(assets: SpeciesAssetSpec) -> tuple[float, ...]:
    """Leaf area (m2) of every palette prototype, in ``palette_meshes`` order.

    Read from the ``<name>_leaf_area_geom.json`` sidecar beside each
    ``_static.usda`` -- the wood-corrected one, which is what the species'
    ``prototype_leaf_area_m2`` averages; the plain ``_leaf_area.json`` counts
    the woody shoot as leaf (XRFF-274). Raises rather than guessing: a ladder
    graded on the wrong areas lands the tree on the wrong leaf area while
    every count looks right.
    """
    areas = []
    for proto in assets.prototypes:
        sidecar = Path(proto.source).parent / f"{proto.name}_leaf_area_geom.json"
        if not sidecar.is_file():
            raise FileNotFoundError(
                f"{assets.species}: no leaf-area sidecar for prototype "
                f"{proto.name!r} at {sidecar}"
            )
        area = float(json.loads(sidecar.read_text())["leaf_area_m2"])
        areas.append(area * proto.part_scale**2)  # a scaled part (E207)
    return tuple(areas)


def join_compound_tiers(
    assets, compound_assets, tiers: Sequence[str], scale: float = 1.0
):
    """``assets`` with the compound parts named by ``tiers`` (name suffixes)
    appended to its twig prototypes (E207, ``LadderSpec.compound_tiers``),
    each authored at ``scale`` (``LadderSpec.compound_scale``).

    Raises when a suffix matches no compound part or more than one, so a typo
    cannot silently leave the ladder without its inner parts.
    """
    chosen = []
    for tier in tiers:
        hits = [p for p in compound_assets.prototypes if p.name.endswith(tier)]
        if len(hits) != 1:
            raise ValueError(
                f"{assets.species}: compound tier {tier!r} matches {len(hits)} of "
                f"{[p.name for p in compound_assets.prototypes]}"
            )
        chosen.append(dataclasses.replace(hits[0], part_scale=scale))
    return dataclasses.replace(assets, prototypes=assets.prototypes + tuple(chosen))


def graded_palette(
    meshes: Sequence[str],
    areas: Sequence[float],
    scale_targets: Sequence[float],
    on_top: Sequence[bool] | None = None,
) -> tuple[PaletteEntry, ...]:
    """Each prototype with its Scale target, targets assigned by area rank.

    ``scale_targets`` are in ascending prototype-leaf-area order (the way the
    solver writes them); the k-th smallest prototype gets the k-th target.
    ``on_top`` marks prototypes ranked above every other whatever their area
    (E207: compound parts take the thick wood even when scaled below a spray).
    """
    if len(meshes) != len(areas):
        raise ValueError("meshes and areas must pair up")
    if len(scale_targets) != len(meshes):
        raise ValueError(
            f"scale_targets has {len(scale_targets)} entries for a palette of "
            f"{len(meshes)} prototypes"
        )
    top = on_top or [False] * len(meshes)
    by_area = sorted(range(len(meshes)), key=lambda i: (top[i], areas[i]))
    target_of = {i: scale_targets[rank] for rank, i in enumerate(by_area)}
    return tuple(
        PaletteEntry(mesh=m, attributes=PaletteAttributes(scale=target_of[i]))
        for i, m in enumerate(meshes)
    )


def _step_base_scale(
    solve,
    base: DistributorSpec,
    min_density: int,
    factor: float = 0.85,
    min_scale: float = 1.0,
):
    """Solve at ``base``; while the density is below ``min_density``, re-solve at a
    smaller base scale (``factor`` per step, never below ``min_scale``, the pose's
    ``min_base_scale``). Returns (solved, base).

    XRFF-681: large twigs put small trees on the one-per-branch floor, where they
    overshoot their leaf-area target; smaller twigs give the solve room again.
    """
    solved = solve(base)
    while min_density and solved.density < min_density and base.base_scale > min_scale:
        smaller = max(min_scale, round(base.base_scale * factor, 4))
        base = dataclasses.replace(base, base_scale=smaller)
        solved = solve(base)
    return solved, base


def _pose_distributor(
    calibration: SpeciesCalibration,
    density: int,
    *,
    conditions: ConditionSpec | None = None,
    generation_band: tuple[int | None, int | None] | None = None,
    relative_start: float | None = None,
    base_scale: float | None = None,
) -> DistributorSpec:
    """The species' measured twig pose at ``density`` (XRFF-438, 2026-09-14).

    Restated here so a change to the builder's defaults cannot silently change
    what a pipeline run emits. None of it changes instance counts -- but
    ``randomize_scale`` does change leaf AREA (as scale squared), which is why
    the offline solve reads it off this same spec (XRFF-467). ``relative_start``
    and ``base_scale`` are the per-tree values an offline build resolves from
    the species' height ramps (XRFF-475 / XRFF-474); a measured row keeps the
    species' flat start it was measured at.

    ``pose.orient = RANDOM_ROLL`` (XRFF-681) drops the aim and face vectors, so
    the jitter entries alone orient each twig; ``pose.scale_ramp`` grades size
    along the branch; ``base_scale`` defaults to ``pose.base_scale``.
    """
    roll = calibration.pose.orient == "RANDOM_ROLL"
    return DistributorSpec(
        branch_density=density,
        relative_start=(
            calibration.relative_start if relative_start is None else relative_start
        ),
        base_scale=calibration.pose.base_scale if base_scale is None else base_scale,
        phyllotaxy_formation=calibration.phyllotaxy_formation,
        reset_phyllotaxy=calibration.pose.reset_phyllotaxy,
        axil_angle=calibration.pose.axil_angle,
        axil_angle_ramp=(1.0, 1.0),  # constant; the engine default ramps it 0->1
        single_bud_tip=True,
        scale_ramp_basis=calibration.pose.scale_ramp_basis,
        scale_ramp=calibration.pose.scale_ramp,
        branch_scale_impact=calibration.pose.branch_scale_impact,
        randomize_scale=calibration.pose.randomize_scale,
        randomize_axil_angle=calibration.pose.randomize_axil_angle,
        spacing_ramp=calibration.pose.spacing_ramp,
        phyllotaxy_type=calibration.pose.phyllotaxy_type,
        node_buds=calibration.pose.node_buds,
        phyllotaxy_additional_angle=calibration.pose.phyllotaxy_additional_angle,
        # Tip Up = Apical first, then the aim entry flattens it -- except a
        # leader, which the WorldUpDot blend leaves pointing up.
        auto_align_end=True,
        aim=(
            FoliageVectorSpec(
                kind="aim", vector2="AXIS_AIM",
                axis=(0.0, 0.0, -1.0 if calibration.pose.droop > 0.0 else 1.0),
                strength=abs(calibration.pose.droop), affect_tip=True,
            )
            if calibration.pose.droop != 0.0
            else None
        )
        if roll
        else FoliageVectorSpec(
            kind="aim",
            vector1="AXIS_FLATTEN",
            vector2="AXIS_AIM",
            dual=True,
            affect_tip=True,
            blend_attribute="WORLD_UP_DOT",
            ramp=((0.0, 0.0), (0.9, 0.0), (1.0, 1.0)),
        ),
        face=None
        if roll
        else FoliageVectorSpec(kind="face", vector2="AXIS_AIM", affect_tip=True),
        jitter=tuple(
            JitterSpec(mode=j.mode, degrees=j.degrees, seed=j.seed)
            for j in calibration.pose.jitter
        ),
        conditions=conditions,
        generation_band=generation_band,
    )


def _chain_for(
    entry: GrowthJson,
    calibration: SpeciesCalibration,
    mesh_prefix: str,
    palette_meshes: Sequence[str] = (),
    palette_areas: Sequence[float] | None = None,
    palette_names: Sequence[str] = (),
) -> TreeChainSpec:
    """A chain from a MEASURED calibration row (the tree must have one)."""
    resolved = calibration.resolve_density(entry.tree_id)
    tree = calibration.tree(entry.tree_id)
    ladder = calibration.ladder
    palette = None
    conditions = None
    generation_band = None
    layers: tuple[FoliageLayer, ...] = ()
    if tree.mask_fraction > 0.0:
        # Thinning below the one-per-branch floor (XRFF-462): the chain gets
        # a palette of its own with masks beside the shared meshes.
        repeats, masks = mask_entries_for(tree.mask_fraction, len(palette_meshes))
        palette = masked_palette(palette_meshes, masks, repeats=repeats)
    if ladder is not None and tree.scale_targets is not None:
        # Scale-graded ladder (XRFF-412): each prototype advertises a Scale
        # target and the Scale condition picks the tiers nearest a point's
        # normalised radius; the main layer starts above the trunk and one
        # apex part goes on the leader. A tree without scale_targets stays
        # flat -- the legacy radii were solved that way and still build.
        if tree.mask_fraction > 0.0:
            raise ValueError(
                f"{entry.tree_id}: a masked and a graded palette cannot be "
                f"combined -- the mask would need the same Scale target"
            )
        if palette_areas is None:
            raise ValueError(
                f"{entry.tree_id}: the ladder needs the prototype leaf areas"
            )
        palette = graded_palette(palette_meshes, palette_areas, tree.scale_targets)
        conditions = ConditionSpec(
            scale=ConditionInfluence(weight=ladder.scale_weight),
            minimum_candidates=ladder.minimum_candidates,
            cutoff_threshold=ladder.cutoff_threshold,
        )
        if ladder.apex:
            generation_band = (ladder.main_generation_start, None)

    distributor = _pose_distributor(
        calibration,
        resolved.density,
        conditions=conditions,
        generation_band=generation_band,
        base_scale=1.0,  # measured densities were taken at base scale 1.0
    )
    if ladder is not None and ladder.apex and tree.scale_targets is not None:
        layers = (
            _apex_layer(
                distributor, palette_meshes, palette_areas, palette_names, ladder
            ),
        )
    if ladder is not None and ladder.tip_tier and tree.scale_targets is not None:
        # Tier names are the prototype names, never the mesh paths (those
        # end in _ZUP).
        layers += (
            _tip_cap_layer(distributor, ladder, palette_names, palette_meshes),
        )
    return TreeChainSpec(
        growth_json=entry.path,
        mesh_name=f"{mesh_prefix}_{entry.tree_id}",
        wind_settings=wind_settings_for(entry.tree_id, calibration.wind),
        bone_reduction_strength=calibration.bone_reduction_strength,
        palette=palette,
        distributor=distributor,
        layers=layers,
    )


def _apex_layer(
    distributor: DistributorSpec,
    palette_meshes: Sequence[str],
    palette_areas: Sequence[float],
    names: Sequence[str] | None = None,
    ladder: LadderSpec | None = None,
) -> FoliageLayer:
    """One largest-tier part at the leader tip (the largest twig spray when
    the ladder joins compounds, :func:`pve_offline_solve.apex_index`).

    Density 1 places a single sample at the end of the only generation-1
    branch.
    """
    from growpy.io.unreal.pve_offline_solve import apex_index, top_distributor

    if ladder is not None:
        distributor = top_distributor(distributor, ladder)
    largest = (
        apex_index(names, palette_areas, ladder)
        if ladder is not None
        else max(range(len(palette_meshes)), key=lambda i: palette_areas[i])
    )
    return FoliageLayer(
        distributor=dataclasses.replace(
            distributor,
            branch_density=1,
            generation_band=(1, 1),
            conditions=None,
        ),
        palette=(PaletteEntry(mesh=palette_meshes[largest]),),
    )


def _tip_cap_layer(
    distributor: DistributorSpec,
    ladder: LadderSpec,
    names: Sequence[str],
    palette_meshes: Sequence[str],
) -> FoliageLayer:
    """One ``tip_tier`` part at the end of every main-layer branch.

    Density 1 places a single sample at ``along = 1.0`` on every branch in
    the band -- including the short ones the main layer leaves bare, because
    their one loop lands on the root at ``relative_start = 0`` and is
    discarded. The offline solve counts these (``tip_cap_instances``).
    """
    from growpy.io.unreal.pve_offline_solve import _tier_index

    tier = _tier_index(names, ladder.tip_tier)
    return FoliageLayer(
        distributor=dataclasses.replace(
            distributor,
            branch_density=1,
            generation_band=(ladder.main_generation_start, None),
            conditions=None,
        ),
        palette=(PaletteEntry(mesh=palette_meshes[tier]),),
    )


def _leader_layer(
    distributor: DistributorSpec,
    ladder: LadderSpec,
    names: Sequence[str],
    palette_meshes: Sequence[str],
    span,
) -> FoliageLayer | None:
    """Sprays along the leader, between its topmost branch and the tip (XRFF-524).

    The apex layer puts one part at the tip and the main layer starts above the
    trunk, so without this the leader above the top whorl is a bare pole with a
    lonely spray. ``leader_tier`` (the ``tip_tier`` when unset) is placed on
    generation 1 at about ``leader_spacing_m``; None when the leader is shorter
    than one spacing.
    """
    from growpy.io.unreal.pve_offline_solve import (
        leader_layer_distributor,
        leader_tier_index,
    )

    spec = leader_layer_distributor(distributor, ladder, span)
    tier = leader_tier_index(names, ladder)
    if spec is None or tier is None:
        return None
    return FoliageLayer(
        distributor=spec, palette=(PaletteEntry(mesh=palette_meshes[tier]),)
    )


@dataclass(frozen=True)
class PlannedTree:
    """One chain plus what it was built from, for the manifest."""

    chain: TreeChainSpec
    instances: int
    detail: dict


def _offline_chain(
    entry: GrowthJson,
    calibration: SpeciesCalibration,
    mesh_prefix: str,
    assets: SpeciesAssetSpec,
    palette_areas: Sequence[float],
    profile_mean: float,
    max_instances: int | None = None,
) -> PlannedTree:
    """A chain for a tree with no measured row, from the offline model."""
    from growpy.io.unreal.pve_offline_solve import (
        bare_mask_entry,
        compound_flags,
        compound_layout,
        forrester_target,
        leader_span,
        leader_tier_index,
        solve_compound_spacing,
        solve_flat,
        solve_graded,
        tree_stats,
    )

    crown_floor = calibration.crown_floor_for(entry.tree_id)
    crown_floor_m = 0.0
    if crown_floor > 0.0:
        # A compound layout dresses side branches only (fill and caps from
        # generation 2, apex on the leader top), so the skeleton prune alone
        # keeps it off the floor; a flat palette also needs the picker gate.
        if calibration.palette not in ("twigs", "compound") or calibration.ladder:
            raise ValueError(
                f"{entry.species} {entry.tree_id}: crown_floor needs a flat twig "
                f"or compound palette; a graded ladder owns the picker"
            )
        entry, crown_floor_m = apply_crown_floor(entry, crown_floor)
    stats = tree_stats(entry.path, profile_mean)
    forrester_m2, model_id, extrapolated = forrester_target(entry.species, stats.dbh_cm)
    # Trimmed trees (owner, 2026-11-12): DBH, height and the leaf-area target
    # come from the full skeleton; the density is solved on the trimmed one.
    solve_path, carve = entry.path, 0.0
    if calibration.carve_trim > 0.0:
        solve_path, carve = apply_carve(entry, calibration.carve_trim)
    # Keyed on the stage, not the skeleton height (an h20 Douglas stands 20.2 m):
    # the owner sets fullness per catalog stage (E119: h05-h20 at 3.6).
    stage = _TREE_ID_HEIGHT.search(entry.tree_id)
    stage_m = float(stage.group(1)) if stage else stats.height_m
    fullness = calibration.fullness_for(stage_m)
    target_m2 = calibration.leaf_area_target(forrester_m2, stage_m)
    meshes = assets.palette_meshes
    names = [p.name for p in assets.prototypes]
    # Height-keyed per-tree start (XRFF-475): a fraction of each branch, so
    # it rides on the base spec and the solve and the graph agree.
    relative_start = calibration.relative_start_for(stats.height_m)
    base = _pose_distributor(calibration, 1, relative_start=relative_start)
    detail = {
        "species": entry.species,
        "tree_id": entry.tree_id,
        "density_source": "offline",
        "palette": calibration.palette,
        "dbh_cm": round(stats.dbh_cm, 2),
        "height_m": round(stats.height_m, 2),
        "branches": stats.branches,
        "points": stats.points,
        "forrester_m2": round(forrester_m2, 2),
        "forrester_model": model_id,
        "forrester_extrapolated": extrapolated,
        "fullness": fullness,
        "target_m2": round(target_m2, 2),
    }
    if carve > 0.0:
        detail.update(carve_trim=calibration.carve_trim, carve=carve)

    if calibration.palette == "compound":
        args = (solve_path, base, names, meshes, palette_areas, calibration.compound)
        if calibration.compound.solve_to_target:
            layout = solve_compound_spacing(*args, stats.longest_branch_m, target_m2)
        else:
            layout = compound_layout(*args, stats.longest_branch_m)
        chain = TreeChainSpec(
            growth_json=entry.path,
            mesh_name=f"{mesh_prefix}_{entry.tree_id}",
            wind_settings=wind_settings_for(entry.tree_id, calibration.wind),
            bone_reduction_strength=calibration.bone_reduction_strength,
            carve=carve,
            gravity=calibration.gravity,
            palette=layout.palette,
            distributor=layout.distributor,
            layers=layout.layers,
        )
        detail.update(
            layout="compound",
            fill_density=layout.distributor.branch_density,
            fill_instances=layout.fill_instances,
            cap_instances=layout.cap_instances,
            apex_instances=layout.apex_instances,
            predicted_instances=layout.instances,
            predicted_m2=round(layout.area_m2, 2),
        )
        if crown_floor > 0.0:
            detail.update(
                crown_floor=crown_floor,
                crown_floor_m=round(crown_floor_m, 2),
                growth_json_floored=str(entry.path),
            )
        return PlannedTree(chain=chain, instances=layout.instances, detail=detail)

    ladder = calibration.ladder
    if ladder is not None:
        if ladder.tip_tier and not any(n.endswith(ladder.tip_tier) for n in names):
            # The conifer defaults name the fir ladder's `_h`; a species with
            # its own sprays (the pine) has no such tier and gets no cap.
            logger.warning(
                "%s: ladder tip_tier %r matches none of %s -- no tip cap",
                entry.species,
                ladder.tip_tier,
                names,
            )
            ladder = dataclasses.replace(ladder, tip_tier=None)
        if ladder.leader_spacing_m > 0.0 and leader_tier_index(names, ladder) is None:
            logger.warning(
                "%s: leader_tier %s matches none of %s -- no leader layer",
                entry.species,
                list(ladder.leader_tier),
                names,
            )
            ladder = dataclasses.replace(ladder, leader_spacing_m=0.0)
        solved, base = _step_base_scale(
            lambda b: solve_graded(
                solve_path,
                b,
                meshes,
                palette_areas,
                ladder,
                target_m2,
                max_instances=max_instances,
                names=names,
            ),
            base,
            calibration.pose.min_density,
            min_scale=calibration.pose.min_base_scale,
        )
        conditions = ConditionSpec(
            scale=ConditionInfluence(weight=ladder.scale_weight),
            minimum_candidates=ladder.minimum_candidates,
            cutoff_threshold=ladder.cutoff_threshold,
        )
        distributor = dataclasses.replace(
            base,
            branch_density=solved.density,
            conditions=conditions,
            generation_band=(
                (ladder.main_generation_start, None) if ladder.apex else None
            ),
        )
        palette = graded_palette(
            meshes, palette_areas, solved.scale_targets, compound_flags(names, ladder)
        )
        if solved.bare_mask_target is not None:
            # E207 bare zone: thick wood picks the mask and spawns nothing
            palette += (bare_mask_entry(solved.bare_mask_target),)
            detail["bare_radius_quantile"] = ladder.bare_radius_quantile
            detail["bare_mask_target"] = round(solved.bare_mask_target, 6)
        layers = ()
        if ladder.apex:
            layers = (_apex_layer(distributor, meshes, palette_areas, names, ladder),)
        if ladder.tip_tier:
            layers += (_tip_cap_layer(distributor, ladder, names, meshes),)
            detail["tip_cap_instances"] = solved.tip_cap_instances
            detail["tip_tier"] = ladder.tip_tier
        if ladder.apex and (ladder.leader_spacing_m > 0.0 or ladder.top_whorl_buds):
            leader = _leader_layer(
                distributor, ladder, names, meshes, leader_span(solve_path)
            )
            if leader is not None:
                layers += (leader,)
                detail["leader_instances"] = solved.leader_instances
                detail["leader_spacing_m"] = ladder.leader_spacing_m
        detail["layout"] = "graded"
        detail["scale_targets"] = [round(t, 6) for t in solved.scale_targets]
    else:
        mean_area = sum(palette_areas) / len(palette_areas)
        mask = calibration.mask_fraction
        palette = None
        if mask > 0.0:
            # A random 1-in-n of the samples spawns nothing (XRFF-462's masks
            # at species level): the solve pays for it with a higher density
            # so the expected count and area are unchanged, and the manifest
            # carries the expected SPAWNED instances.
            repeats, masks = mask_entries_for(mask, len(meshes))
            palette = masked_palette(meshes, masks, repeats=repeats)
            mask = mask_fraction_of(palette)
        conditions = None
        if crown_floor > 0.0:
            # The gate mask is picked by height, not uniformly, so the
            # thinning share above is read before it joins the palette.
            palette, conditions = crown_floor_gate(
                crown_floor, palette or masked_palette(meshes, 0)
            )
        solved, base = _step_base_scale(
            lambda b: solve_flat(
                solve_path,
                b,
                mean_area * (1.0 - mask),
                target_m2,
                max_instances=(
                    None if max_instances is None else int(max_instances / (1.0 - mask))
                ),
                height_floor=crown_floor,
            ),
            base,
            calibration.pose.min_density,
            min_scale=calibration.pose.min_base_scale,
        )
        if mask > 0.0:
            solved = dataclasses.replace(
                solved, instances=int(round(solved.instances * (1.0 - mask)))
            )
            detail["mask_fraction"] = round(mask, 4)
            detail["placements"] = int(round(solved.instances / (1.0 - mask)))
        if crown_floor > 0.0:
            detail["crown_floor"] = crown_floor
            detail["crown_floor_m"] = round(crown_floor_m, 2)
            detail["growth_json_floored"] = str(entry.path)
        distributor = dataclasses.replace(
            base, branch_density=solved.density, conditions=conditions
        )
        layers = ()
        detail["layout"] = "flat"
    base_scale = distributor.base_scale  # the pose's own (1.0 unless it sets one)
    if solved.capped and calibration.max_base_scale > 1.0 and solved.area_m2 > 0:
        # The cap bound before the target was reached: spend instance scale
        # on the gap (XRFF-474). Area goes as scale squared and the density
        # at the cap does not move, so the solve is rescaled, not re-run. The
        # solved area already carries the pose's scale, so the gap multiplies it.
        factor = min(calibration.max_base_scale, math.sqrt(target_m2 / solved.area_m2))
        base_scale *= factor
        # the solved area already carries the pose's scale: only the gap's factor adds
        scaled_area = solved.area_m2 * factor * factor
        solved = dataclasses.replace(
            solved,
            area_m2=scaled_area,
            instance_area_m2=(
                scaled_area / solved.instances if solved.instances else None
            ),
        )
        distributor = dataclasses.replace(distributor, base_scale=base_scale)
        layers = tuple(
            dataclasses.replace(
                layer,
                distributor=dataclasses.replace(
                    layer.distributor, base_scale=layer.distributor.base_scale * factor
                ),
            )
            for layer in layers
        )
    detail.update(
        density=solved.density,
        predicted_instances=solved.instances,
        predicted_m2=round(solved.area_m2, 2),
        predicted_error=round(solved.error, 4),
        capped=solved.capped,
        max_instances=max_instances,
        # The cheap metric for XRFF-466: 177 instances strung along one of
        # ash's 196 branches is a caterpillar whatever the pose says.
        instances_per_branch=(
            round(solved.instances / stats.branches, 1) if stats.branches else None
        ),
    )
    chain = TreeChainSpec(
        growth_json=entry.path,
        mesh_name=f"{mesh_prefix}_{entry.tree_id}",
        wind_settings=wind_settings_for(entry.tree_id, calibration.wind),
        bone_reduction_strength=calibration.bone_reduction_strength,
        carve=carve,
        gravity=calibration.gravity,
        palette=palette,
        distributor=distributor,
        layers=layers,
    )
    return PlannedTree(chain=chain, instances=solved.instances, detail=detail)


def _measured_tree(
    entry: GrowthJson,
    calibration: SpeciesCalibration,
    mesh_prefix: str,
    assets: SpeciesAssetSpec,
    palette_areas: Sequence[float],
) -> PlannedTree:
    chain = _chain_for(
        entry,
        calibration,
        mesh_prefix,
        assets.palette_meshes,
        palette_areas,
        palette_names=[p.name for p in assets.prototypes],
    )
    resolved = calibration.resolve_density(entry.tree_id)
    if resolved.instances is None:
        raise ValueError(
            f"density {resolved.density} has no recorded instance count, so "
            f"its click cannot be sized"
        )
    tree = calibration.tree(entry.tree_id)
    detail = {
        "species": entry.species,
        "tree_id": entry.tree_id,
        "density_source": resolved.source,
        "palette": calibration.palette,
        "layout": "graded" if tree.scale_targets is not None else "flat",
        "dbh_cm": tree.dbh_cm,
        "target_m2": tree.target_m2,
        "density": resolved.density,
        "predicted_instances": resolved.instances,
        "predicted_m2": calibration.leaf_area_m2(entry.tree_id),
        "branches": tree.branches,
        "instances_per_branch": (
            round(resolved.instances / tree.branches, 1) if tree.branches else None
        ),
    }
    return PlannedTree(chain=chain, instances=resolved.instances, detail=detail)


def plan_pve_graphs(
    output_dir: Path,
    forest_root: Path,
    *,
    content_root: str = TREES_ROOT,
    graph_folder: str = STRUCTURES_PATH,
    triangle_cap: float = 120e6,
    nanite_shape_preservation: str = "VOXELIZE",
    collision_generation: str = "ALL_GENERATIONS",
    import_all_palettes: bool = True,
    calibration_path: Path | None = None,
    species: Sequence[str] | None = None,
    max_assembly_instances: int = 36_000,
    tree_triangle_cap: float = 400e6,
    static_twins: bool = False,
    allow_bark_reparent: bool = False,
) -> PVEGraphPlanResult:
    """Author graph scripts for every species in a finished forest export.

    A tree with a measured calibration row builds at that density; every
    other tree is solved offline against Forrester x the species' ``fullness``
    (see :mod:`~growpy.io.unreal.pve_offline_solve`), and a species with no
    calibration block at all is built from ``[pve_calibration.defaults]``. The
    manifest records which was which, per tree.

    Args:
        output_dir: Where to write the scripts and the manifest.
        forest_root: The export root the growth JSONs live under.
        content_root: UE package path the palette and bark live under, matching
            what ``growpy-pve-assets`` imported.
        graph_folder: Where the graph assets are created.
        triangle_cap: Predicted-triangle ceiling per graph, i.e. per Export
            click. One click is one failure unit -- see
            :func:`~growpy.io.unreal.pve_graph_builder.split_by_triangles`.
        nanite_shape_preservation: ``VOXELIZE`` by default (the owner's ask,
            2026-09-15). It was switched to ``PRESERVE_AREA`` for one day: the
            2026-09-16 production run saw every Voxelize export reload as a
            bare, pale skeleton and blamed the voxelisation. The real cause was
            found the same night -- the export creates ``SKM_`` skeletal-mesh
            palette parts that nobody saved, so EVERY export reloaded bare
            (fixed in ``growpy-pve-export``). A probe on 2026-09-17 (beech
            r08_h10m, Voxelize, fresh editor) rendered indistinguishable from
            the PRESERVE_AREA export. Voxelize costs ~5-10x the export time on
            a large tree (ash h25: 430-530 s against ~60 s). Pass ``NONE``
            while iterating on densities or wiring, where only the instance
            count matters.
        collision_generation: ``ALL_GENERATIONS`` by default (owner,
            2026-09-15) -- trunk and branches collide in VR.
        import_all_palettes: Stage every baked palette tier of each species
            in the asset script, not only the one its graphs name.
        calibration_path: Override for the tracked calibration file.
        species: Standardized names to plan; None plans every species found.
        max_assembly_instances: Ceiling on the instances an offline solve may
            ask for. The Nanite build asserts once the assembly's hierarchy
            passes 65,535 nodes (NaniteResources.h:93, 16-bit node index),
            which happens near 40-50k instances; 36,000 sits just above the
            largest verified build (ash, 34,715). A capped tree lands short of its leaf area and says
            so in the manifest (``capped``).
        tree_triangle_cap: Ceiling on one tree's predicted foliage triangles;
            an ash r16_h25m solved to 806 M on 2026-09-15, which no click
            should carry. Divided by the species' mean triangles per instance
            it is the other bound on ``max_instances``.
        static_twins: Also export every tree as a static Nanite mesh,
            ``SM_<name>`` under ``<content_root>/TreesStatic/<species>``, for
            the surround forest (owner, 2026-10-21). Roughly doubles the export
            time; oak static builds ran 16-18 min each.
        allow_bark_reparent: Let the asset script move an existing bark MI to
            the species' bark master; by default it reports the mismatch.

    Returns:
        What was planned, including a ``skipped`` line per tree left out.
    """
    from growpy.config.paths import get_species_growth_habit
    from growpy.config.pve_calibration import load_pve_calibration
    from growpy.io.unreal.pve_asset_script import (
        PALETTE_SOURCES,
        PVEAssetPlan,
        build_species_asset_spec,
        camel_species,
        generate_pve_asset_script,
    )
    from growpy.io.unreal.pve_offline_solve import mean_triangles_per_prototype

    discovered = discover_growth_jsons(forest_root)
    if species is not None:
        wanted = set(species)
        unknown = wanted - set(discovered)
        if unknown:
            logger.warning(
                "no growth JSONs under %s for %s", forest_root, sorted(unknown)
            )
        discovered = {k: v for k, v in discovered.items() if k in wanted}
    if not discovered:
        logger.info("No growth JSONs under %s -- nothing to author", forest_root)
        return PVEGraphPlanResult()

    calibration = load_pve_calibration(calibration_path)

    graphs: list[PVEGraphSpec] = []
    asset_specs = []
    skipped: list[str] = []
    details: dict[str, dict] = {}

    for species, entries in sorted(discovered.items()):
        try:
            species_cal = calibration.for_species(
                species, habit=get_species_growth_habit(species)
            )
        except KeyError as err:
            skipped.append(f"{species}: {err} ({len(entries)} tree(s) skipped)")
            continue
        try:
            # the graphs read MI_<species>_bark_branch/_young when the species has a
            # tile pair, so the asset script must build them (as growpy-pve-assets does)
            from growpy.tools.pve_assets import (
                bark_pair_sources,
                bark_young_source,
                bark_zone_source,
            )

            trunk, branch = bark_pair_sources(species_cal)
            upper, upper_tiling = bark_zone_source(species_cal)
            assets = build_species_asset_spec(
                species,
                content_root=content_root,
                palette=species_cal.palette,
                bark_source_material=trunk or species_cal.bark_material_source or "",
                bark_source_textures=species_cal.bark_source_textures,
                bark_branch_source_material=branch,
                bark_young_source_material=bark_young_source(species_cal),
                bark_zone_source_material=upper,
                bark_zone_upper_tiling=upper_tiling,
                bark_master_material=species_cal.bark_master_material or "",
            )
            if species_cal.ladder is not None and species_cal.ladder.compound_tiers:
                assets = join_compound_tiers(
                    assets,
                    build_species_asset_spec(
                        species, content_root=content_root, palette="compound"
                    ),
                    species_cal.ladder.compound_tiers,
                    species_cal.ladder.compound_scale,
                )
            palette_areas = prototype_leaf_areas(assets)
        except (FileNotFoundError, KeyError, ValueError) as err:
            skipped.append(f"{species}: {err}")
            continue

        # The graph names only the chosen palette's parts, but the import
        # stages every tier the pipeline baked for the species, so switching
        # a species to its other palette is a plan change and a click, not a
        # re-import.
        import_spec = assets
        if import_all_palettes:
            for other in PALETTE_SOURCES:
                if other == species_cal.palette:
                    continue
                try:
                    extra = build_species_asset_spec(
                        species, content_root=content_root, palette=other
                    )
                except FileNotFoundError as err:
                    logger.info("%s: no %s palette to stage (%s)", species, other, err)
                    continue
                staged = {p.name for p in import_spec.prototypes}  # joined tiers (E207)
                import_spec = dataclasses.replace(
                    import_spec,
                    prototypes=import_spec.prototypes
                    + tuple(p for p in extra.prototypes if p.name not in staged),
                )
        asset_specs.append(import_spec)
        # From the species, not from the folder: folders are lowercase, exported
        # ASSET names keep the UE-idiomatic spelling (SK_SilverFir_r05_h05m).
        mesh_prefix = f"SK_{camel_species(species)}"
        triangles = species_cal.palette_flat_mean_triangles
        if triangles is None:
            triangles = mean_triangles_per_prototype(
                [p.source for p in assets.prototypes]
            )
        logger.info(
            "%s: palette %s (%d prototypes, mean %.4f m2, ~%.0f tris), %s calibration, "
            "build from %s, fullness x%.2f%s",
            species,
            species_cal.palette,
            len(palette_areas),
            sum(palette_areas) / len(palette_areas),
            triangles,
            "derived" if species_cal.derived else "tracked",
            species_cal.build_from,
            species_cal.fullness,
            ""
            if species_cal.fullness_by_height is None
            else " (by height: "
            + " -> ".join(f"{h:g} m {f:g}" for h, f in species_cal.fullness_by_height)
            + ")",
        )
        chains: list[TreeChainSpec] = []
        instances: dict[str, int] = {}
        zones: dict[int, float] = {}  # bark zone stage m -> Blend Height
        for entry in entries:
            try:
                if species_cal.builds_from_row(entry.tree_id):
                    planned = _measured_tree(
                        entry, species_cal, mesh_prefix, assets, palette_areas
                    )
                else:
                    planned = _offline_chain(
                        entry,
                        species_cal,
                        mesh_prefix,
                        assets,
                        palette_areas,
                        calibration.profile_mean,
                        max_instances=min(
                            max_assembly_instances,
                            int(tree_triangle_cap / triangles),
                        ),
                    )
            except (KeyError, ValueError, FileNotFoundError) as err:
                skipped.append(f"{species} {entry.tree_id}: {err}")
                continue
            # The chain's own skeleton: a crown-floored tree reads a copy.
            wraps: tuple[int, ...] = ()
            bark_setups: tuple[BarkSetup, ...] = ()
            if species_cal.bark_trunk_source is not None:
                trunk_source, trunk_material, zone = trunk_bark(
                    species_cal,
                    assets.bark_material,
                    entry.tree_id,
                    planned.detail["dbh_cm"],
                    intake_dbh(),
                )
                if zone is not None:
                    planned.detail["bark_zone"] = zone
                    zones[zone["stage_m"]] = zone["blend_height"]
                bark_setups = bark_tile_pair_setups(
                    planned.chain.growth_json,
                    trunk_source,
                    species_cal.bark_branch_source,
                    intake_tiles(),
                    trunk_material,
                    f"{assets.bark_material}_branch",
                    species_cal.bark_texture_repeat,
                    species_cal.bark_y_scale
                    if species_cal.bark_y_scale is not None
                    else bark_aspect_y_scale(assets.bark_color),
                )
                planned.detail["bark_setups"] = [
                    [s.material, *s.u_range, s.y_scale] for s in bark_setups
                ]
            else:
                wraps = bark_wraps_by_generation(
                    planned.chain.growth_json, species_cal.bark_texture_repeat
                )
                planned.detail["bark_wraps"] = list(wraps)
            crown_base = crown_base_edit(species_cal, entry.tree_id)
            if crown_base is not None:
                planned.detail["crown_base"] = crown_base.payload()
            planned = dataclasses.replace(
                planned,
                chain=dataclasses.replace(
                    planned.chain,
                    bark_wraps=wraps,
                    bark_setups=bark_setups,
                    crown_base=crown_base,
                ),
            )
            chains.append(planned.chain)
            instances[planned.chain.mesh_name] = planned.instances
            details[planned.chain.mesh_name] = planned.detail
            logger.info(
                "  %s: %s %s density %s -> %d instances, %s m2 (target %s)",
                entry.tree_id,
                planned.detail.get("density_source"),
                planned.detail.get("layout"),
                planned.detail.get("density", planned.detail.get("fill_density")),
                planned.instances,
                planned.detail.get("predicted_m2"),
                planned.detail.get("target_m2"),
            )

        if zones:  # one zone instance per height class the plan contains
            asset_specs[-1] = dataclasses.replace(
                asset_specs[-1], bark_zone_heights=tuple(sorted(zones.items()))
            )
        if not chains:
            continue

        logger.info("%s: %d chain(s)", species, len(chains))
        groups = split_by_triangles(
            chains,
            # Bound explicitly rather than closed over: this species' counts,
            # even if the call is ever deferred past the loop.
            lambda c, counts=instances: counts[c.mesh_name],
            triangles,
            triangle_cap,
        )
        # Folders take the pipeline's lowercase species name; ASSET names keep
        # the UE-idiomatic spelling (PVG_CommonAsh_1). See camel_species.
        label = camel_species(species)
        # The calibration may pin the bark aspect; otherwise it follows the
        # texture's own W/H (the fir's hand-set 0.5 is exactly its 1024/2048).
        bark_y_scale = species_cal.bark_y_scale
        if bark_y_scale is None:
            bark_y_scale = bark_aspect_y_scale(assets.bark_color)
            logger.info(
                "%s: bark YScale %s from %s",
                species,
                "native" if bark_y_scale is None else f"{bark_y_scale:.4f}",
                Path(assets.bark_color).name,
            )
        for index, group in enumerate(groups, 1):
            suffix = "" if len(groups) == 1 else f"_{index}"
            graphs.append(
                PVEGraphSpec(
                    graph_name=f"PVG_{label}{suffix}",
                    chains=group,
                    palette_meshes=assets.palette_meshes,
                    bark_material=assets.bark_material,
                    bark_y_scale=bark_y_scale,
                    bark_u_ranges=species_cal.bark_u_ranges,
                    export_folder=f"{content_root}/{TREES_DIR}/{species}",
                    graph_folder=graph_folder,
                    profile_pin=calibration.profile_pin,
                    nanite_shape_preservation=nanite_shape_preservation,
                    collision_generation=collision_generation,
                    static_export_folder=(
                        f"{content_root}/{TREES_STATIC_DIR}/{species}"
                        if static_twins
                        else None
                    ),
                )
            )

    for line in skipped:
        logger.warning("PVE graph plan skipped %s", line)

    if not graphs:
        return PVEGraphPlanResult(skipped=tuple(skipped))

    # Emitted beside the graph script and for exactly the species the run
    # produced, rather than for every calibrated species: the palette a graph
    # names is the palette that graph needs.
    asset_script = generate_pve_asset_script(
        output_dir,
        PVEAssetPlan(
            species=tuple(asset_specs), allow_bark_reparent=allow_bark_reparent
        ),
    )

    manifest = write_coverage_manifest(output_dir, graphs, details=details)
    return PVEGraphPlanResult(
        graphs=tuple(graphs),
        asset_script=asset_script,
        script=generate_pve_graph_builder_script(output_dir, graphs),
        manifest=manifest,
        retune_script=generate_pve_retune_script(output_dir, graphs),
        gallery_scripts=_write_gallery_scripts(manifest, output_dir),
        skipped=tuple(skipped),
    )


def _write_gallery_scripts(manifest: Path, output_dir: Path) -> tuple[Path, ...]:
    """The gallery scripts for this plan's meshes; none, with a warning, if the
    manifest cannot be laid out (a gallery is a check, never a reason to fail)."""
    from growpy.tools.pve_gallery import write_gallery_scripts

    try:
        written = write_gallery_scripts(
            json.loads(manifest.read_text(encoding="utf-8")), output_dir
        )
    except ValueError as exc:
        logger.warning("No PVE gallery scripts: %s", exc)
        return ()
    return tuple(script for _, script in written)
