"""Solve a tree's PVE foliage layout offline, without an Export click.

The tracked calibration (``config/pve_calibration.toml``) holds measured
densities for a handful of trees. Every other tree of the catalog -- nine
species had none at all on 2026-09-15 -- gets its density from here, using the
offline distributor model (:mod:`~growpy.io.unreal.pve_distributor_model`,
exact to the instance on 13 of 14 logged exports) so the number is a
prediction of what the click will place, not a guess.

Three layouts, one per palette shape:

* **flat** -- one distributor over the whole twig palette, uniform pick. The
  density is bisected so ``instances x mean prototype area`` meets the target.
* **graded** (``LadderSpec``) -- the same distributor above the trunk with a
  Scale-graded palette (each prototype advertises a Scale target at the tree's
  own placement-radius quantiles) plus one apex spray on the leader. The
  density is bisected on the expected palette mix, the way the fir ladder was
  solved on 2026-09-15.
* **compound** (``CompoundSpec``) -- Epic's shape: a fill layer along every
  branch above the trunk at a spacing expressed against the trunk, a tip cap,
  an apex part. No leaf-area solve; the spacing is the rule and the area is
  reported.

The target is Forrester (2017) one-sided leaf area at the tree's own DBH
(re-derived from the growth JSON's trunk radii, the S7_p42 chain) times the
species' ``fullness``. Under the owner's direction of 2026-09-15 leaf area is
reported beside every tree and never the acceptance metric; ``fullness`` is
how a species' crowns are made fuller or sparser between looks.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from growpy.io.unreal.pve_graph_builder import (
    ConditionInfluence,
    ConditionSpec,
    DistributorSpec,
    FoliageLayer,
    PaletteAttributes,
    PaletteEntry,
)

if TYPE_CHECKING:
    from growpy.config.pve_calibration import CompoundSpec, LadderSpec

logger = logging.getLogger(__name__)

__all__ = [
    "CompoundLayout",
    "LeaderSpan",
    "SolvedDensity",
    "TreeStats",
    "compound_layout",
    "forrester_target",
    "leader_layer_distributor",
    "leader_span",
    "leader_tier_index",
    "quantile_targets",
    "solve_flat",
    "solve_graded",
    "tree_stats",
]

# Bisection bounds on the distributor's integer branch density.
_MIN_DENSITY = 1
_MAX_DENSITY = 50_000


@dataclass(frozen=True)
class TreeStats:
    """What the growth JSON says about the tree the foliage goes on."""

    dbh_cm: float
    branches: int
    points: int
    height_m: float
    longest_branch_m: float


@dataclass(frozen=True)
class SolvedDensity:
    """A density the offline model predicts to land ``area_m2`` of leaf."""

    density: int
    instances: int
    area_m2: float
    target_m2: float
    scale_targets: tuple[float, ...] | None = None
    instance_area_m2: float | None = None
    # True when an instance / triangle ceiling, not the target, chose the
    # density -- the tree is deliberately short of its leaf area.
    capped: bool = False
    # Instances a graded ladder's tip-cap layer adds (LadderSpec.tip_tier):
    # one per branch of the main layer's generations, at the branch end.
    tip_cap_instances: int = 0
    # Instances the leader layer adds (LadderSpec.leader_spacing_m): sprays
    # along the trunk between its topmost first-order branch and the tip.
    leader_instances: int = 0
    # Scale target of the bare-zone mask entry (LadderSpec.bare_radius_quantile),
    # None without one; the main layer's palette carries it after the tiers.
    bare_mask_target: float | None = None

    @property
    def error(self) -> float:
        return self.area_m2 / self.target_m2 - 1.0 if self.target_m2 else 0.0


@dataclass(frozen=True)
class CompoundLayout:
    """The compound chain: main fill distributor + palette, layers, prediction."""

    distributor: DistributorSpec
    palette: tuple[PaletteEntry, ...]
    layers: tuple[FoliageLayer, ...]
    instances: int
    area_m2: float
    fill_instances: int
    cap_instances: int
    apex_instances: int


def tree_stats(growth_json: Path | str, profile_mean: float) -> TreeStats:
    """DBH, size and the longest branch of the skeleton a growth JSON holds.

    DBH is read off the trunk's ``budLateralMeristem`` radius interpolated at
    1.3 m above the lowest trunk point, times ``profile_mean`` (growpy divides
    emitted radii by it so the meshed trunk carries the tape DBH -- XRFF-430),
    times 2 for diameter and 100 for cm. The JSON is Y-up (index 1 is height).
    """
    import numpy as np

    data = json.loads(Path(growth_json).read_text(encoding="utf-8"))
    positions = data["points"]["positions"]
    primitives = data["primitives"]["points"]
    radii = data["points"]["attributes"]["budLateralMeristem"]["values"]
    trunk = primitives[0]
    base = min(positions[i][1] for i in trunk)
    heights = np.array([positions[i][1] - base for i in trunk], dtype=float)
    trunk_radii = np.array([radii[i][0] for i in trunk], dtype=float)
    order = np.argsort(heights)
    dbh_cm = (
        2.0
        * float(np.interp(1.3, heights[order], trunk_radii[order]))
        * profile_mean
        * 100.0
    )
    P = np.asarray(positions, dtype=float)
    lengths = [
        float(np.linalg.norm(np.diff(P[pl], axis=0), axis=1).sum())
        if len(pl) > 1
        else 0.0
        for pl in primitives
    ]
    return TreeStats(
        dbh_cm=dbh_cm,
        branches=len(primitives),
        points=len(positions),
        height_m=float(max(q[1] for q in positions) - base),
        longest_branch_m=max(lengths) if lengths else 0.0,
    )


@dataclass(frozen=True)
class LeaderSpan:
    """The leader: the trunk above the attachment of its topmost first-order branch.

    ``start_along`` is that attachment as a fraction of the trunk's length, the
    unit ``DistributorSpec.relative_start`` is in; ``length_m`` runs from it to
    the trunk tip along the trunk, and ``trunk_m`` is the trunk's whole length.
    """

    start_along: float
    length_m: float
    trunk_m: float


def leader_span(growth_json: Path | str) -> LeaderSpan | None:
    """Where the leader starts and how long it is; ``None`` for a trunk with no branches.

    The trunk is the first primitive and a first-order branch is any branch whose
    parent is the trunk, so this needs only the topology every growth JSON
    carries. A branch attaches at the trunk point nearest its first point (Grove
    attaches at trunk nodes), measured along the trunk.
    """
    data = json.loads(Path(growth_json).read_text(encoding="utf-8"))
    positions = data["points"]["positions"]
    primitives = data["primitives"]["points"]
    attrs = data["primitives"]["attributes"]
    numbers = attrs["branchNumber"]["values"]
    parents = attrs["branchParentNumber"]["values"]
    trunk = primitives[0]
    along = [0.0]
    for a, b in zip(trunk, trunk[1:], strict=False):
        along.append(along[-1] + math.dist(positions[a], positions[b]))
    trunk_m = along[-1]
    if trunk_m <= 1e-6:
        return None
    attach = None
    for i, points in enumerate(primitives):
        if i == 0 or not points or parents[i] != numbers[0]:
            continue
        nearest = min(
            range(len(trunk)),
            key=lambda k: math.dist(positions[trunk[k]], positions[points[0]]),
        )
        attach = along[nearest] if attach is None else max(attach, along[nearest])
    if attach is None:
        return None
    return LeaderSpan(
        start_along=attach / trunk_m,
        length_m=trunk_m - attach,
        trunk_m=trunk_m,
    )


def leader_tier_index(names: Sequence[str], ladder: LadderSpec) -> int | None:
    """The prototype the leader layer places: the first ``leader_tier`` suffix the
    palette has exactly once, or ``None`` when it has none of them."""
    for suffix in ladder.leader_tier:
        matches = [i for i, n in enumerate(names) if n.endswith(suffix)]
        if len(matches) == 1:
            return matches[0]
    return None


def top_distributor(spec: DistributorSpec, ladder: LadderSpec) -> DistributorSpec:
    """``spec`` for the top above the last whorl (apex and leader layers): a flat
    size ramp at ``ladder.top_scale`` instead of the main layer's ramp; ``spec``
    itself without a top scale."""
    if ladder.top_scale is None:
        return spec
    return dataclasses.replace(
        spec, scale_ramp=(1.0, 1.0), base_scale=ladder.top_scale, aim=None
    )


def leader_layer_distributor(
    base: DistributorSpec, ladder: LadderSpec, span: LeaderSpan | None
) -> DistributorSpec | None:
    """The leader layer's distributor, or ``None`` when the leader gets no sprays.

    ``n`` samples, evenly spaced, each in the middle of its own stretch of the
    leader: the first half a step above the topmost branch and the last half a
    step below the tip, where the apex layer already puts its part. ``n`` is the
    leader's length over ``leader_spacing_m``, at least two (one sample at
    density 1 would land on the tip, under the apex); a leader shorter than one
    spacing gets none. Generation 1 only, ungraded, and its own random seed so it
    does not draw the apex part's randoms at the same loop index.
    """
    if ladder.top_whorl_buds is not None:
        # one whorl halfway up the leader: at density 2 the first sample sits on
        # the trunk root, which the engine discards, so one node remains at
        # relative_end (round 4, owner 2026-12-03)
        if span is None:
            return None
        return dataclasses.replace(
            top_distributor(base, ladder),
            branch_density=2,
            relative_start=0.0,
            relative_end=(span.trunk_m - span.length_m / 2.0) / span.trunk_m,
            generation_band=(1, 1),
            conditions=None,
            phyllotaxy_type="WHORLED",
            node_buds=tuple(ladder.top_whorl_buds),
            axil_angle=0.0,
            randomize_axil_angle=(0.0, 0.0),
            random_seed=base.random_seed + 1,
        )
    spacing = ladder.leader_spacing_m
    if spacing <= 0.0 or span is None or span.length_m < spacing:
        return None
    n = max(2, round(span.length_m / spacing))
    half = span.length_m / (2.0 * n)
    return dataclasses.replace(
        top_distributor(base, ladder),
        branch_density=n,
        relative_start=(span.trunk_m - span.length_m + half) / span.trunk_m,
        relative_end=(span.trunk_m - half) / span.trunk_m,
        generation_band=(1, 1),
        conditions=None,
        random_seed=base.random_seed + 1,
    )


def forrester_target(species: str, dbh_cm: float) -> tuple[float, str, bool]:
    """Forrester (2017) one-sided leaf area at ``dbh_cm`` for the species.

    Returns ``(m2, model id, extrapolated)``; the species' scientific name is
    resolved through ``tree_asset_lookup.csv`` and the pooled conifer /
    broadleaved fit stands in where no species equation covers the diameter.
    """
    from growpy.config.paths import _find_species_row
    from growpy.tools.calibrate_crown_density import forrester_leaf_area

    row = _find_species_row(species)
    scientific = str(row.get("Scientific Name") or species).strip()
    return forrester_leaf_area(scientific, dbh_cm)


def quantile_targets(samples: Sequence[float], k: int) -> tuple[float, ...]:
    """``k`` mid-quantiles of ``samples``, ascending -- one Scale target per tier."""
    ordered = sorted(samples)
    if not ordered:
        return tuple(0.0 for _ in range(k))
    return tuple(
        ordered[min(len(ordered) - 1, int(((i + 0.5) / k) * len(ordered)))]
        for i in range(k)
    )


def _bisect_density(area_at, target_m2: float) -> int:
    """Smallest-error integer density under a monotone (staircase) ``area_at``."""
    lo, hi = _MIN_DENSITY, _MIN_DENSITY
    while area_at(hi) < target_m2 and hi < _MAX_DENSITY:
        hi *= 2
    hi = min(hi, _MAX_DENSITY)
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if area_at(mid) < target_m2:
            lo = mid
        else:
            hi = mid
    candidates = sorted({max(_MIN_DENSITY, lo - 1), lo, hi, min(_MAX_DENSITY, hi + 1)})
    return min(candidates, key=lambda d: abs(area_at(d) - target_m2))


def _largest_density_under(instances_at, max_instances: int) -> int:
    """The largest density whose (monotone) instance count stays under the cap."""
    lo, hi = _MIN_DENSITY, _MIN_DENSITY
    while instances_at(hi) <= max_instances and hi < _MAX_DENSITY:
        lo, hi = hi, hi * 2
    hi = min(hi, _MAX_DENSITY)
    if instances_at(hi) <= max_instances:
        return hi
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if instances_at(mid) <= max_instances:
            lo = mid
        else:
            hi = mid
    return lo


def solve_flat(
    growth_json: Path,
    base: DistributorSpec,
    mean_prototype_area_m2: float,
    target_m2: float,
    max_instances: int | None = None,
    height_floor: float = 0.0,
) -> SolvedDensity:
    """Density for a flat palette: every instance carries the palette's mean area.

    ``max_instances`` caps the solve below the target when the target would
    need more instances than one Nanite assembly (or one click) can carry;
    the result then says ``capped`` and lands short of the target.

    ``height_floor`` is a species' crown floor as a fraction of the tree's
    height: a placement below it picks the graph's gate mask and spawns
    nothing, so it is neither counted nor paid for here. The sample is the
    Height condition's, min-max normalised over the plant's points, which is
    what the gate in the graph reads.
    """
    from growpy.io.unreal.pve_distributor_model import (
        expected_area_factor,
        simulate_placements,
    )

    # A randomised instance scale multiplies leaf area by E[scale^2], not by
    # its mean; 1.0 at the identity range, so this is inert for every graph
    # solved before XRFF-467.
    area_per_instance = mean_prototype_area_m2 * expected_area_factor(base)
    cache: dict[int, int] = {}

    def instances_at(density: int) -> int:
        if density not in cache:
            placements = simulate_placements(
                growth_json, dataclasses.replace(base, branch_density=density)
            )
            cache[density] = sum(1 for p in placements if p.height >= height_floor)
        return cache[density]

    density = _bisect_density(
        lambda d: instances_at(d) * area_per_instance, target_m2
    )
    capped = False
    if max_instances is not None and instances_at(density) > max_instances:
        density = _largest_density_under(instances_at, max_instances)
        capped = True
    instances = instances_at(density)
    return SolvedDensity(
        density=density,
        instances=instances,
        area_m2=instances * area_per_instance,
        target_m2=target_m2,
        instance_area_m2=area_per_instance,
        capped=capped,
    )


def solve_graded(
    growth_json: Path,
    base: DistributorSpec,
    meshes: Sequence[str],
    areas: Sequence[float],
    ladder: LadderSpec,
    target_m2: float,
    max_instances: int | None = None,
    names: Sequence[str] | None = None,
) -> SolvedDensity:
    """Density and Scale targets for a graded ladder plus its apex spray.

    Per candidate density: simulate the main layer (gen >= the ladder's start),
    set each tier's Scale target at the placements' radius quantiles, take the
    picker's expected mix over the graded palette and sum the area; the apex
    spray (the largest prototype, density 1 on generation 1) is added on top,
    and so is the tip cap when the ladder names a ``tip_tier`` -- one part of
    that tier at the end of every main-layer branch, density 1, whose count
    does not depend on the density being solved. ``names`` (the prototype
    names, in ``meshes`` order) is what the tier suffix is matched against
    and is required for a tip cap.
    """
    from growpy.io.unreal.pve_distributor_model import (
        expected_area_factor,
        expected_palette_mix,
        expected_scale_squared_factor,
        simulate_placements,
    )
    from growpy.io.unreal.pve_graph_plan import graded_palette

    conditions = ConditionSpec(
        scale=ConditionInfluence(weight=ladder.scale_weight),
        minimum_candidates=ladder.minimum_candidates,
        cutoff_threshold=ladder.cutoff_threshold,
    )
    # Randomised instance scale: leaf area goes as E[scale^2], 1.0 at the
    # identity range (XRFF-467).
    scale_sq = expected_area_factor(base)
    random_sq = expected_scale_squared_factor(base)
    largest = apex_index(names, areas, ladder)
    apex_area = (
        areas[largest] * expected_area_factor(top_distributor(base, ladder))
        if ladder.apex
        else 0.0
    )
    cap_instances = 0
    cap_area = 0.0
    if ladder.tip_tier:
        if names is None:
            raise ValueError(
                f"ladder tip_tier {ladder.tip_tier!r} needs the prototype names"
            )
        cap_idx = _tier_index(names, ladder.tip_tier)
        cap = dataclasses.replace(
            base,
            branch_density=1,
            generation_band=(ladder.main_generation_start, None),
            conditions=None,
        )
        cap_instances = len(simulate_placements(growth_json, cap))
        cap_area = cap_instances * areas[cap_idx] * scale_sq
    leader_instances = 0
    leader_area = 0.0
    leader = (
        leader_layer_distributor(base, ladder, leader_span(growth_json))
        if ladder.apex
        else None
    )
    if leader is not None:
        leader_idx = None if names is None else leader_tier_index(names, ladder)
        if leader_idx is None:
            raise ValueError(
                "leader_spacing_m needs the prototype names and a leader_tier "
                f"the palette has, got {ladder.leader_tier!r}"
            )
        leader_instances = len(simulate_placements(growth_json, leader))
        leader_area = (
            leader_instances * areas[leader_idx] * expected_area_factor(leader)
        )
    fixed_instances = cap_instances + leader_instances + (1 if ladder.apex else 0)
    fixed_area = apex_area + cap_area + leader_area
    cache: dict[int, tuple[int, tuple[float, ...], float, float | None]] = {}

    def evaluate(density: int) -> tuple[int, tuple[float, ...], float, float | None]:
        if density not in cache:
            main = dataclasses.replace(
                base,
                branch_density=density,
                generation_band=(ladder.main_generation_start, None),
            )
            placements = simulate_placements(growth_json, main)
            radii = [p.branch_scale for p in placements]
            mask_target = None
            if ladder.bare_radius_quantile is not None and radii:
                ordered = sorted(radii)
                cut = ordered[int(ladder.bare_radius_quantile * (len(ordered) - 1))]
                targets = quantile_targets([r for r in radii if r <= cut], len(meshes))
                mask_target = bare_mask_target(cut, targets[-1])
            else:
                targets = quantile_targets(radii, len(meshes))
            on_top = compound_flags(names, ladder)
            entries = graded_palette(meshes, areas, targets, on_top)
            if mask_target is not None:
                entries += (bare_mask_entry(mask_target),)
            # each pick at its simulated size (ramp, base scale, branch length
            # ratio, E197); only the random factor is left to the expectation
            mix = expected_palette_mix(
                placements, entries, conditions, scale_weighted=True
            )
            spawned = len(placements)
            if mask_target is not None:
                masked = expected_palette_mix(placements, entries, conditions)[-1]
                spawned -= round(masked)
            cache[density] = (
                spawned,
                targets,
                sum(m * a for m, a in zip(mix, areas, strict=False)) * random_sq,
                mask_target,
            )
        return cache[density]

    density = _bisect_density(lambda d: evaluate(d)[2] + fixed_area, target_m2)
    capped = False
    over = max_instances is not None and (
        evaluate(density)[0] + fixed_instances > max_instances
    )
    if over:
        density = _largest_density_under(
            lambda d: evaluate(d)[0] + fixed_instances, max_instances
        )
        capped = True
    main_instances, targets, main_area, mask_target = evaluate(density)
    instances = main_instances + fixed_instances
    area = main_area + fixed_area
    return SolvedDensity(
        density=density,
        instances=instances,
        area_m2=area,
        target_m2=target_m2,
        scale_targets=targets,
        instance_area_m2=area / instances if instances else None,
        capped=capped,
        tip_cap_instances=cap_instances,
        leader_instances=leader_instances,
        bare_mask_target=mask_target,
    )


def bare_mask_target(cut: float, top_target: float) -> float:
    """Scale target of the bare-zone mask so the picker splits at ``cut``.

    The picker takes the entry nearest the sample's normalised radius, so the
    split between the top tier and the mask falls at the midpoint of their
    targets: ``mask = 2 * cut - top``. It always lies above ``cut``.
    """
    return 2.0 * cut - min(top_target, cut)


def bare_mask_entry(target: float) -> PaletteEntry:
    """The bare-zone mask: spawns nothing on wood thicker than its split."""
    return PaletteEntry(
        mesh=None, use_as_mask=True, attributes=PaletteAttributes(scale=target)
    )


def compound_flags(
    names: Sequence[str] | None, ladder: LadderSpec
) -> list[bool] | None:
    """Which prototypes are joined compound tiers (``LadderSpec.compound_tiers``):
    they rank above the twig sprays on the ladder. None without any."""
    if not names or not ladder.compound_tiers:
        return None
    return [any(n.endswith(t) for t in ladder.compound_tiers) for n in names]


def apex_index(
    names: Sequence[str] | None, areas: Sequence[float], ladder: LadderSpec
) -> int:
    """The apex part: the largest by leaf area, a twig spray when the ladder
    joins compounds (a compound on the leader tip reads as a clump)."""
    for suffix in ladder.top_apex_tier if names else ():
        hits = [i for i, n in enumerate(names) if n.endswith(suffix)]
        if len(hits) == 1:
            return hits[0]
    pool = [
        i
        for i in range(len(areas))
        if not names or not any(names[i].endswith(t) for t in ladder.compound_tiers)
    ] or list(range(len(areas)))
    return max(pool, key=lambda i: areas[i])


def _tier_index(names: Sequence[str], tier: str) -> int:
    matches = [i for i, n in enumerate(names) if n.endswith(tier)]
    if len(matches) != 1:
        raise ValueError(
            f"compound tier {tier!r} matches {len(matches)} prototype(s) of "
            f"{list(names)}; the bake names tiers p00, p01, ... exactly once"
        )
    return matches[0]


def size_bin_targets(
    growth_json: Path, spec: CompoundSpec, names: Sequence[str]
) -> tuple[float | None, ...]:
    """Scale target per fill part so the picker's nearest-target rule splits
    host branches exactly at the size-bin edges; ``None`` for a part whose bin
    no host of this tree reaches (its upper edge is under the thinnest host, or
    its lower edge over the thickest).

    The picker takes the entry nearest the sample's normalised radius, so the
    split between two bins falls at the midpoint of their targets. In the
    tree's own Scale range (0 = thinnest host), targets are chained from the
    first reachable bin's middle, or 0 if that lies below the thinnest host:
    t1 = 2 * edge - t0, and so on. The top reachable bin's target is capped at
    1 (the thickest host): its split then lands a little above the edge, inside
    the few thickest hosts (a 5 m beech at the 1.2 cut, 2026-11-17).
    """
    from growpy.io.unreal.pve_distributor_model import scale_range_cm

    lo_cm, hi_cm = scale_range_cm(
        growth_json, spec.fill_relative_start, spec.fill_relative_end
    )

    def norm(mm: float) -> float:
        return (mm / 20.0 - lo_cm) / (hi_cm - lo_cm)

    bins = [b for b in spec.size_bins_mm if norm(b[2]) > 0.0 and norm(b[1]) < 1.0]
    if not bins:
        raise ValueError(
            f"{growth_json}: every host is thicker than {spec.size_bins_mm}"
        )
    by_bin = {bins[0][0]: max(norm((bins[0][1] + bins[0][2]) / 2.0), 0.0)}
    for (_, _, edge), (name, lo, hi) in zip(bins, bins[1:], strict=False):
        t = 2.0 * norm(edge) - by_bin[next(reversed(by_bin))]
        if name == bins[-1][0] and t > 1.0 >= norm(lo):
            t = 1.0
        if not norm(lo) <= t < norm(hi) or t > 1.0:
            raise ValueError(
                f"size bins {spec.size_bins_mm}: no chained target fits "
                f"bin {name!r} "
                f"on {growth_json} ({t:.3f} of its Scale range); make the bins more even"
            )
        by_bin[name] = t
    return tuple(
        next((t for b, t in by_bin.items() if f"_{b}_p" in n), None) for n in names
    )


def solve_compound_spacing(
    growth_json: Path,
    base: DistributorSpec,
    names: Sequence[str],
    meshes: Sequence[str],
    areas: Sequence[float],
    spec: CompoundSpec,
    longest_branch_m: float,
    target_m2: float,
) -> CompoundLayout:
    """The compound layout whose fill spacing lands its predicted leaf area
    nearest ``target_m2`` (bisection on log spacing; area falls with spacing).
    When the tip caps and apex alone exceed the target, the widest spacing
    (density 2) is returned and a warning names the overshoot."""
    span = spec.fill_relative_end - spec.fill_relative_start

    def at(spacing: float) -> CompoundLayout:
        return compound_layout(
            growth_json, base, names, meshes, areas,
            dataclasses.replace(spec, fill_spacing_m=spacing), longest_branch_m,
        )  # fmt: skip

    lo, hi = math.log(0.02), math.log(max(longest_branch_m * span / 2.0, 0.03))
    best = at(math.exp(hi))
    if best.area_m2 > target_m2:
        logger.warning(
            "%s: caps + apex + sparsest fill give %.1f m2 over the %.1f m2 target",
            growth_json, best.area_m2, target_m2,
        )  # fmt: skip
        return best
    for _ in range(14):
        mid = (lo + hi) / 2.0
        layout = at(math.exp(mid))
        if abs(layout.area_m2 - target_m2) < abs(best.area_m2 - target_m2):
            best = layout
        lo, hi = (mid, hi) if layout.area_m2 > target_m2 else (lo, mid)
    return best


def compound_layout(
    growth_json: Path,
    base: DistributorSpec,
    names: Sequence[str],
    meshes: Sequence[str],
    areas: Sequence[float],
    spec: CompoundSpec,
    longest_branch_m: float,
) -> CompoundLayout:
    """Epic's fill + tip-cap + apex chain over the baked compound parts.

    The fill density is the loop count that spaces parts ``fill_spacing_m``
    apart on the LONGEST branch: PVE's loop count on a branch is
    ``int(density * L / L_max)``, so a spacing has to be expressed against
    ``L_max`` (the trunk) -- density 6 gave exactly one part per branch on a
    15 m fir (2026-09-15). Predicted counts come from the offline model, the
    area from the expected mix; neither is solved to a target.
    """
    from growpy.io.unreal.pve_distributor_model import (
        expected_area_factor,
        expected_palette_mix,
        simulate_placements,
    )
    from growpy.io.unreal.pve_graph_plan import graded_palette

    if spec.size_bins_mm:
        bins = [b[0] for b in spec.size_bins_mm]
        fill_idx = [
            i for i, n in enumerate(names) if any(f"_{b}_p" in n for b in bins)
        ]
    else:
        fill_idx = [_tier_index(names, t) for t in spec.fill_tiers]
    fill_meshes = [meshes[i] for i in fill_idx]
    fill_areas = [areas[i] for i in fill_idx]
    span = spec.fill_relative_end - spec.fill_relative_start
    density = max(2, round(longest_branch_m * span / spec.fill_spacing_m))

    pose = dataclasses.replace(base, conditions=None, generation_band=None)
    fill_probe = dataclasses.replace(
        pose,
        branch_density=density,
        relative_start=spec.fill_relative_start,
        relative_end=spec.fill_relative_end,
        generation_band=(spec.fill_generation_start, None),
    )
    fill_placements = simulate_placements(growth_json, fill_probe)
    if spec.size_bins_mm:
        # targets in name order, not graded_palette's leaf-area order
        targets = size_bin_targets(growth_json, spec, [names[i] for i in fill_idx])
        fill_idx = [i for i, t in zip(fill_idx, targets, strict=True) if t is not None]
        targets = [t for t in targets if t is not None]
        fill_meshes = [meshes[i] for i in fill_idx]
        fill_areas = [areas[i] for i in fill_idx]
        palette = tuple(
            PaletteEntry(mesh=m, attributes=PaletteAttributes(scale=t))
            for m, t in zip(fill_meshes, targets, strict=True)
        )
    else:
        targets = quantile_targets(
            [p.branch_scale for p in fill_placements], len(fill_meshes)
        )
        palette = graded_palette(fill_meshes, fill_areas, targets)
    conditions = ConditionSpec(
        scale=ConditionInfluence(weight=spec.scale_weight),
        minimum_candidates=spec.minimum_candidates,
        cutoff_threshold=spec.cutoff_threshold,
    )
    fill = dataclasses.replace(fill_probe, conditions=conditions)
    mix = expected_palette_mix(fill_placements, palette, conditions)
    # Randomised instance scale: area goes as E[scale^2] (XRFF-467).
    scale_sq = expected_area_factor(base)
    area = sum(m * a for m, a in zip(mix, fill_areas, strict=True)) * scale_sq

    layers: list[FoliageLayer] = []
    cap_instances = apex_instances = 0
    if spec.cap_tier:
        cap_idx = _tier_index(names, spec.cap_tier)
        cap = dataclasses.replace(
            pose, branch_density=1, generation_band=(spec.fill_generation_start, None)
        )
        cap_instances = len(simulate_placements(growth_json, cap))
        area += cap_instances * areas[cap_idx] * scale_sq
        layers.append(
            FoliageLayer(distributor=cap, palette=(PaletteEntry(mesh=meshes[cap_idx]),))
        )
    if spec.apex_tier:
        apex_idx = _tier_index(names, spec.apex_tier)
        apex = dataclasses.replace(pose, branch_density=1, generation_band=(1, 1))
        apex_instances = len(simulate_placements(growth_json, apex))
        area += apex_instances * areas[apex_idx] * scale_sq
        layers.append(
            FoliageLayer(
                distributor=apex, palette=(PaletteEntry(mesh=meshes[apex_idx]),)
            )
        )

    return CompoundLayout(
        distributor=fill,
        palette=palette,
        layers=tuple(layers),
        instances=len(fill_placements) + cap_instances + apex_instances,
        area_m2=area,
        fill_instances=len(fill_placements),
        cap_instances=cap_instances,
        apex_instances=apex_instances,
    )


def mean_triangles_per_prototype(sources: Sequence[Path]) -> float:
    """Mean triangle count over ``*_static.usda`` prototypes, off ``faceVertexCounts``.

    growpy's converter triangulates before export, so the count is the number
    of entries in each mesh's ``faceVertexCounts``. Used to size Export clicks
    (one click is one failure unit) for a species whose calibration does not
    record ``palette_flat_mean_triangles``.
    """
    counts = []
    for source in sources:
        text = Path(source).read_text(encoding="utf-8", errors="replace")
        total = 0
        key = "faceVertexCounts = ["
        start = 0
        while True:
            at = text.find(key, start)
            if at < 0:
                break
            end = text.find("]", at)
            total += text.count(",", at, end) + 1
            start = end
        if total:
            counts.append(total)
    if not counts:
        raise ValueError("no faceVertexCounts found in the prototype USDs")
    return math.fsum(counts) / len(counts)
