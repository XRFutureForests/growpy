"""Read the tracked PVE foliage calibration (``config/pve_calibration.toml``).

Each density in that file cost an Export click in the live editor, so the file
is tracked and this module is the only supported way to read it. Nothing here
touches ``data/tmp/``.

The loader exists as much for what it *refuses* as for what it returns. Three
ways of using this data are wrong in ways the engine does not complain about:

* **Building from ``solved_density``.** It is the solver's recommendation, not a
  measurement, and is not guaranteed to have been computed against the growth
  JSON the history was measured on. For the fir h05 trees it was computed at a
  different decimation fraction, and near the distributor's ``max(loops, 1)``
  floor the instance response is a staircase, so a stale recommendation landed
  +47 % out. :meth:`TreeCalibration.resolve_density` never reads it.

* **Reusing a history across ``relative_start``.** A non-zero ``relative_start``
  keeps the branch-root sample that 0.0 discards, adding exactly one instance
  per branch, so a density solved at one value is wrong at the other. Beech runs
  at 0.4 with a history measured at 0.0; every beech tree therefore carries an
  explicit ``build_density``. Falling back to a mismatched history raises.

* **Reconstructing a growth-JSON filename from the fraction.** Beech spells 0.06
  ``_f006`` and fir spells it ``_f060``, and a glob on the tree id alone matches
  four files for fir ``r05_h05m``. Each tree names its file, and
  :meth:`SpeciesCalibration.resolve_growth_json` joins it to a caller-supplied
  root rather than guessing.
"""

from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from growpy.config.ue_layout import WIND_PATH

logger = logging.getLogger(__name__)

__all__ = [
    "CompoundSpec",
    "DensityLaw",
    "LadderSpec",
    "PVECalibration",
    "ResolvedDensity",
    "SpeciesCalibration",
    "TreeCalibration",
    "TwigJitter",
    "TwigPose",
    "WindPresets",
    "load_pve_calibration",
]

SCHEMA_VERSION = 1

_BUILD_SOURCES = frozenset({"measured", "offline"})


@dataclass(frozen=True)
class DensityLaw:
    """Fitted instances-per-tree law, used only to seed a solve."""

    slope_per_s: float
    floor_per_branch: float
    fitted_on: str


@dataclass(frozen=True)
class ResolvedDensity:
    """A build density and where it came from, so provenance survives a log."""

    density: int
    source: str
    instances: int | None = None

    def __int__(self) -> int:
        return self.density


@dataclass(frozen=True)
class TreeCalibration:
    """One calibrated tree."""

    tree_id: str
    growth_json: str
    fraction: float
    branches: int
    points: int
    target_m2: float
    target_instances: int
    history: tuple[tuple[int, int], ...]
    history_relative_start: float
    solved_density: int | None = None
    build_density: int | None = None
    build_instances: int | None = None
    build_density_source: str | None = None
    dbh_cm: float | None = None
    s_ratio: float | None = None
    source_height_m: float | None = None
    generations: int | None = None
    # Share of use_as_mask palette entries the tree builds with (XRFF-462).
    # A history pair is an UNMASKED measurement, so a masked tree must carry
    # an explicit build_density / build_instances of its own.
    mask_fraction: float = 0.0
    # Scale-graded ladder (XRFF-412): the Scale attribute each palette
    # prototype advertises, in ascending prototype-leaf-area order, solved as
    # quantiles of the tree's own placement radii so every tier is used about
    # equally. None = the palette is flat (uniform pick, no condition).
    scale_targets: tuple[float, ...] | None = None
    # Expected leaf area per spawned instance under that grading, m2; None =
    # the species' flat prototype mean applies.
    instance_leaf_area_m2: float | None = None

    def __post_init__(self) -> None:
        if not self.growth_json:
            raise ValueError(f"tree {self.tree_id!r} names no growth JSON")
        if self.build_density is not None and self.build_density < 1:
            raise ValueError(
                f"tree {self.tree_id!r} build_density must be >= 1, "
                f"got {self.build_density}"
            )
        if self.build_density_source not in (None, *_BUILD_SOURCES):
            raise ValueError(
                f"tree {self.tree_id!r} build_density_source must be one of "
                f"{sorted(_BUILD_SOURCES)}, got {self.build_density_source!r}"
            )
        for density, instances in self.history:
            if density < 1 or instances < 0:
                raise ValueError(
                    f"tree {self.tree_id!r} has a nonsensical history entry "
                    f"({density}, {instances})"
                )
        if not 0.0 <= self.mask_fraction < 1.0:
            raise ValueError(
                f"tree {self.tree_id!r} mask_fraction must be in [0, 1), "
                f"got {self.mask_fraction}"
            )
        if self.mask_fraction > 0.0 and self.build_density is None:
            raise ValueError(
                f"tree {self.tree_id!r} builds with mask_fraction "
                f"{self.mask_fraction} but names no build_density; its history "
                f"was measured unmasked and cannot stand in"
            )
        if self.scale_targets is not None:
            if not self.scale_targets or any(
                not 0.0 <= t <= 1.0 for t in self.scale_targets
            ):
                raise ValueError(
                    f"tree {self.tree_id!r} scale_targets must be non-empty "
                    f"values in [0, 1], got {self.scale_targets}"
                )
            if self.build_density is None:
                raise ValueError(
                    f"tree {self.tree_id!r} carries scale_targets but no "
                    f"build_density; a graded palette changes the leaf area per "
                    f"instance, so its history was solved for a flat one"
                )
        if self.instance_leaf_area_m2 is not None and self.instance_leaf_area_m2 <= 0:
            raise ValueError(
                f"tree {self.tree_id!r} instance_leaf_area_m2 must be positive"
            )

    def resolve_density(self, relative_start: float) -> ResolvedDensity:
        """The density to build this tree at, or a refusal explaining why not.

        ``build_density`` wins when present -- it is the value solved for the
        configuration actually being built. Otherwise the last measured history
        pair is used, but only if it was measured at the same ``relative_start``
        as the build, since the two are not interchangeable.

        ``solved_density`` is deliberately not consulted.
        """
        if self.build_density is not None:
            return ResolvedDensity(
                density=self.build_density,
                source=self.build_density_source or "offline",
                instances=self.build_instances,
            )
        if not self.history:
            raise ValueError(
                f"tree {self.tree_id!r} has neither a build_density nor a "
                f"measurement history, so there is nothing to build it from "
                f"(solved_density is a recommendation and is not usable)"
            )
        if abs(self.history_relative_start - relative_start) > 1e-9:
            raise ValueError(
                f"tree {self.tree_id!r} has no build_density and its history "
                f"was measured at relative_start="
                f"{self.history_relative_start}, but the build runs at "
                f"{relative_start}. A non-zero relative_start keeps the "
                f"branch-root sample that 0.0 discards, so it adds one "
                f"instance per branch and the densities are not "
                f"interchangeable -- re-solve, do not reuse"
            )
        density, instances = self.history[-1]
        return ResolvedDensity(density=density, source="measured", instances=instances)


@dataclass(frozen=True)
class TwigJitter:
    """One random RollPitchYaw entry of a twig pose, half-range in degrees."""

    mode: str
    degrees: float
    seed: int = 123456

    def __post_init__(self) -> None:
        if self.mode not in ("ROLL", "PITCH", "YAW"):
            raise ValueError(
                f"jitter mode must be ROLL, PITCH or YAW, got {self.mode!r}"
            )
        if not 0.0 < self.degrees <= 180.0:
            raise ValueError(f"jitter degrees must be in (0, 180], got {self.degrees}")


@dataclass(frozen=True)
class TwigPose:
    """How a species' twigs sit on their branches (XRFF-438, 2026-09-14).

    None of this changes instance COUNTS -- a pose is a rotation -- so the
    densities of a species stay valid whatever its pose says. The default is
    the measured silver-fir pose: sprays on the sides, tilted ``axil_angle``
    degrees toward the tip (0 = perpendicular), flattened, faces up; a leader
    keeps pointing up. Beech adds jitter, because its leaves incline ~20-30 deg
    in life rather than lying perfectly flat.

    The three variance knobs below are the exception to "nothing here changes
    anything but rotation" (XRFF-467, 2026-09-16). Without them every spray on
    a branch is the same size at the same angle in the same rhythm -- the
    caterpillar the 110-tree catalog was judged on.

    * ``randomize_scale`` is a uniform multiplier on each instance's scale. It
      changes no count, but leaf area goes as scale squared, so the offline
      solve corrects the density by ``E[scale^2]`` and a species' MEASURED
      densities are only valid at the range they were measured under.
    * ``randomize_axil_angle`` adds degrees to the axil angle per instance;
      rotation only, counts and area untouched.
    * ``spacing_ramp`` reshapes where along a branch the samples land. PVE
      evaluates it on the even loop value before the relative remap, so the
      count is untouched but the metronome rhythm is not.
    """

    reset_phyllotaxy: bool = True
    axil_angle: float = 30.0
    jitter: tuple[TwigJitter, ...] = ()
    randomize_scale: tuple[float, float] = (1.0, 1.0)
    randomize_axil_angle: tuple[float, float] = (0.0, 0.0)
    spacing_ramp: tuple[tuple[float, float], ...] | None = None
    # How successive instances advance around the branch. SPIRAL with the
    # species' formation is the shipped arrangement; WHORLED reads node_buds
    # and places that many at one node, which is the only random COUNT the
    # distributor has. phyllotaxy_additional_angle is added to the formation
    # angle, so under a PARASTICHOUS formation (base 0) it IS the advance --
    # 137.5 is the golden angle.
    phyllotaxy_type: str = "SPIRAL"
    node_buds: tuple[int, int] = (1, 1)
    phyllotaxy_additional_angle: float = 0.0
    # XRFF-681 (2026-11-12, swap test E57): "AIM_FACE" is the measured pectinate
    # pose (aim + face vectors lay every spray flat in the branch plane, which
    # reads as pressed fern fronds on a spruce). "RANDOM_ROLL" drops both and
    # leaves the orientation to the jitter entries -- the Greenleaf conifer pose,
    # a full-range ROLL -- which clumps the same twig around its branch.
    orient: str = "AIM_FACE"
    # Instance size along each branch. Under BRANCH the ramp is read at the
    # position along the branch (0 base, 1 tip); Greenleaf grades 1.89 -> 0.56,
    # big at the base and small at the tip. Leaf area goes as scale squared, so
    # the offline solve divides the ramp's mean square back out
    # (pve_distributor_model.expected_area_factor); the main layer solve reads the
    # simulated scales (E197).
    scale_ramp_basis: str = "PLANT"
    scale_ramp: tuple[float, float] = (1.0, 1.0)
    # Conifer twig rule (XRFF-725, E197): the engine multiplies the BRANCH ramp by
    # lerp(1, branch length / longest branch, impact), so at 1 a short (thin) shoot
    # wears proportionally smaller parts; with a falling ramp the part size follows
    # the branch diameter at the attach point. Under BRANCH the engine clamps the ramp
    # to [0, 1] before that product (ComputeAttachmentScale), so size comes from
    # base_scale. 0 = off. E197 measured the length ratio as a poor diameter proxy
    # (it is normalised by the trunk); a graded ramp on the PLANT basis (the inverted
    # plant gradient: 0 at the seed, 1 at every tip) tracks the attach diameter best.
    branch_scale_impact: float = 0.0
    # A fixed size multiplier on every instance (Greenleaf: 3.0). The offline
    # solve divides its square back out of the area, so a larger twig gets
    # proportionally fewer instances -- "fewer, larger". Measured densities were
    # taken at 1.0, so a measured row ignores it.
    base_scale: float = 1.0
    # Density floor for the offline solve (XRFF-681, 2026-11-12). With large twigs a
    # small tree (or a many-branched fir) reaches its leaf-area target below one twig
    # per branch, so the solve sits on the floor and overshoots. While the solved
    # density is below this, the plan re-solves at 0.85x the base scale, down to 1.0.
    # 0 keeps the pose's base scale whatever the density.
    min_density: int = 0
    # Lowest base scale that step may reach (2026-11-17, XRFF-686). 1.0 keeps the authored twig size; a
    # many-branched young Douglas fir still sits on the one-per-branch floor at 1.0 (leaf area 1.29-1.66x its
    # target at h10), so it may shrink its twigs further until the solve lands.
    min_base_scale: float = 1.0
    # Droop (2026-11-14, owner: "double effort" on a natural look): strength of an
    # aim entry that turns each twig toward world down, as MegaPlants' Norway spruce
    # hangs its branchlets (AxisAim, axis (0, 0, -1), strength 0.93). Rotation only,
    # applied before the jitter. 0 adds no entry. Negative lifts toward world up
    # instead, as MegaPlants' Baltic pine turns its shoots up (AxisAim, 0.44).
    droop: float = 0.0

    def __post_init__(self) -> None:
        if not -1.0 <= self.droop <= 1.0:
            raise ValueError(f"droop must be in [-1, 1], got {self.droop}")
        if self.base_scale <= 0.0:
            raise ValueError(f"base_scale must be positive, got {self.base_scale}")
        if self.min_density < 0:
            raise ValueError(f"min_density must be >= 0, got {self.min_density}")
        if not 0.0 < self.min_base_scale <= 1.0:
            raise ValueError(f"min_base_scale must be in (0, 1], got {self.min_base_scale}")
        if not -90.0 <= self.axil_angle <= 90.0:
            raise ValueError(f"axil_angle must be in [-90, 90], got {self.axil_angle}")
        if self.orient not in ("AIM_FACE", "RANDOM_ROLL"):
            raise ValueError(
                f"orient must be AIM_FACE or RANDOM_ROLL, got {self.orient!r}"
            )
        has_roll = any(j.mode == "ROLL" for j in self.jitter)
        if self.orient == "RANDOM_ROLL" and not has_roll:
            raise ValueError(
                "orient = RANDOM_ROLL needs a ROLL jitter entry; without one every "
                "twig keeps its default frame"
            )
        if self.scale_ramp_basis not in ("PLANT", "BRANCH"):
            raise ValueError(
                "scale_ramp_basis must be PLANT or BRANCH, "
                f"got {self.scale_ramp_basis!r}"
            )
        if any(v <= 0.0 for v in self.scale_ramp):
            raise ValueError(f"scale_ramp must be positive, got {self.scale_ramp!r}")
        if not 0.0 <= self.branch_scale_impact <= 1.0:
            raise ValueError(
                f"branch_scale_impact must be in [0, 1], got {self.branch_scale_impact}"
            )
        if self.branch_scale_impact and self.scale_ramp_basis != "BRANCH":
            raise ValueError("branch_scale_impact needs scale_ramp_basis = BRANCH")


@dataclass(frozen=True)
class WindPresets:
    """Which ``PVWindSettings`` asset a species' Export nodes carry, per tier.

    ``None`` means the plugin preset for that tier (the plan supplies it):
    ``DefaultSaplingWindSettings`` for the h05 tier, ``DefaultTreeWindSettings``
    above. A species that needs its own asset (XRFF-235) names it here; the
    tier split stays. Wind is a post-export annotation -- it changes no
    placement, so densities are unaffected.
    """

    tree: str | None = None
    sapling: str | None = None

    def __post_init__(self) -> None:
        for tier, value in (("tree", self.tree), ("sapling", self.sapling)):
            if value is not None and not value.startswith("/"):
                raise ValueError(
                    f"wind.{tier} must be a package path such as "
                    f"{WIND_PATH}/WS_x, got {value!r}"
                )


@dataclass(frozen=True)
class LadderSpec:
    """How a species' size ladder is graded onto its branches (XRFF-412).

    Epic's conifers give every palette entry a ``Scale`` target and activate
    the Scale condition, so thick limbs take large parts and thin tips small
    ones; the leader gets one large part from a dedicated apex layer gated to
    generation 1, and the main layer starts at generation 2 so the trunk is
    not sprayed along its whole length. The per-tree targets live on
    :class:`TreeCalibration` because the normalised radius distribution is
    the tree's own.

    The picker min-max normalises each entry's distance to the sample across
    the palette and keeps every entry under ``cutoff_threshold``. With
    targets set at the tree's radius quantiles, the small tiers sit within a
    few thousandths of one another while the two big sprays sit at 0.03 and
    0.08, so a wide cutoff (Epic's 0.3 with two candidates) draws six or
    seven candidates for most samples and the grading dissolves. 0.1 with a
    single candidate picks the big sprays crisply by radius and still draws
    among the near-equal small tiers at random -- measured on the six fir
    r08/r16 trees, 2026-09-15.

    ``tip_tier`` (2026-09-16) names one prototype, by name suffix, to sit at
    the END of every branch the main layer covers, as a density-1 cap layer
    like the compound layout's. Two reasons the main layer cannot do this on
    its own: the Scale picker hands a branch tip the SMALLEST tier, because
    the tip is the thinnest point (on the fir that is a single 0.005 m2
    shoot); and a branch shorter than ``2 x L_max / density`` gets one loop,
    which at ``relative_start = 0`` lands on the root and is discarded, so
    the short branches at the top of a conifer carry nothing at all. A cap
    at density 1 places at ``along = 1.0`` on every branch, both included.
    The solve counts its area, so the main density lands the total on target.
    None keeps the ladder as it was.

    ``leader_spacing_m`` (2026-10-05, XRFF-524) foliates the leader. The main
    layer starts above the trunk and the apex layer puts ONE part at its tip, so
    the metre or two of trunk above the topmost first-order branch read as a
    bare pole with a lonely spray. A leader layer places one ``leader_tier`` part
    at about this spacing between that branch and the tip, on generation 1 only.
    ``leader_tier`` is an ordered list of prototype-name suffixes and the first
    one the species' palette has is used (the fir family has ``_h``, the pine
    ``lateral_c``). 0.0 keeps the ladder as it was; a leader shorter than one
    spacing gets none.

    ``compound_tiers`` (E207, twig rule v2) joins the named compound parts
    (suffixes of the species' compound palette, e.g. ``"L_p00"``) to the twig
    sprays, authored at ``compound_scale`` (E207 round 2: 1 / base_scale keeps
    them at natural size when the base scale is tuned for single sprays). The
    ladder ranks tiers by (scaled) leaf area, so the compounds take the
    thick-wood Scale targets: older laterals with side shoots on the inner limb
    and low orders, single sprays toward the tips and on high orders. The apex
    keeps the largest twig spray. Empty keeps the twig palette alone.

    ``bare_radius_quantile`` (E207) leaves the thick wood bare: placements whose
    attach radius is above this quantile of the main layer's radii pick a mask
    entry and spawn nothing, and the tier targets are set on the foliated rest.
    Needles live on young shoots only (retention years), and the wood thickens
    with age, so the bare zone follows the wood rather than a fixed share of
    each branch: it does not restart on sub-branches and grows on the longer,
    thicker limbs of the lower crown. None keeps the ladder as it was.

    ``top_scale`` (E207, owner 2026-12-03, all conifers) dresses the top above
    the last whorl as its own zone: the apex part and the leader layer drop the
    main layer's size ramp (which shrinks parts toward the apex, 0.18 x base on
    the Douglas fir) and take a flat ramp at this base scale instead. Bigger
    and denser parts come from ``leader_tier`` and ``leader_spacing_m``. None
    keeps the top on the main layer's ramp. The top layers drop the main
    layer's aim (droop), so the apex part continues the leader upward.

    ``top_apex_tier`` (round 4) names the apex part by suffix (first match),
    instead of the largest spray. ``top_whorl_buds`` (round 4, owner: one
    twig at the tip, one small whorl halfway down the leader, nothing else)
    replaces the evenly spaced leader sprays with ONE whorl of that many
    ``leader_tier`` twigs (min, max), sideways, halfway between the topmost
    branch and the tip.
    """

    scale_weight: float = 1.0
    minimum_candidates: int = 1
    cutoff_threshold: float = 0.1
    apex: bool = True
    main_generation_start: int = 2
    tip_tier: str | None = None
    leader_spacing_m: float = 0.0
    leader_tier: tuple[str, ...] = ()
    compound_tiers: tuple[str, ...] = ()
    compound_scale: float = 1.0
    bare_radius_quantile: float | None = None
    top_scale: float | None = None
    top_apex_tier: tuple[str, ...] = ()
    top_whorl_buds: tuple[int, int] | None = None

    def __post_init__(self) -> None:
        buds = self.top_whorl_buds
        if buds is not None and not (len(buds) == 2 and 1 <= buds[0] <= buds[1]):
            raise ValueError(f"top_whorl_buds must be (min, max), got {buds}")
        if self.top_scale is not None and not self.top_scale > 0.0:
            raise ValueError(f"top_scale must be > 0, got {self.top_scale}")
        if not 0.0 < self.compound_scale <= 1.0:
            raise ValueError(
                f"compound_scale must be in (0, 1], got {self.compound_scale}"
            )
        if self.bare_radius_quantile is not None and not (
            0.0 < self.bare_radius_quantile < 1.0
        ):
            raise ValueError(
                "bare_radius_quantile must be in (0, 1), got "
                f"{self.bare_radius_quantile}"
            )
        if self.leader_spacing_m < 0.0:
            raise ValueError(
                f"leader_spacing_m must be >= 0, got {self.leader_spacing_m}"
            )
        if not 0.0 < self.scale_weight <= 1.0:
            raise ValueError(f"scale_weight must be in (0, 1], got {self.scale_weight}")
        if not 1 <= self.minimum_candidates <= 10:
            raise ValueError(
                f"minimum_candidates must be in [1, 10], got {self.minimum_candidates}"
            )
        if not 0.0 <= self.cutoff_threshold <= 1.0:
            raise ValueError(
                f"cutoff_threshold must be in [0, 1], got {self.cutoff_threshold}"
            )
        if self.main_generation_start < 1:
            raise ValueError("main_generation_start is 1-based (trunk = 1)")


@dataclass(frozen=True)
class CompoundSpec:
    """How a species' compound (foliated-branch) palette is laid out (XRFF-463).

    Epic's shape, read off the MegaPlants library (2026-09-15): a FILL layer
    places parts along every branch above the trunk over the outer span, big
    parts near the base and small ones toward the tip (Scale-graded), at a
    spacing expressed against the trunk (PVE's loop count is
    ``int(density * L / L_max)`` with ``L_max`` the longest branch); a TIP CAP
    layer puts one small part on every branch end; an APEX layer puts one
    mid-size part on the leader. Tiers are named by the bake's ``pNN`` suffix,
    ascending in span.

    ``size_bins_mm`` (XRFF-685, owner 2026-11-16) replaces the span grading:
    the fill wears every part named ``<bin>_pNN`` (the twig catalog's merged
    palette) and picks the bin whose cut-diameter range holds the host branch
    diameter; ``fill_tiers`` is then unused. ``solve_to_target`` solves the fill
    spacing so the tree's predicted leaf area lands on its Forrester target
    (times fullness) instead of keeping ``fill_spacing_m``.
    """

    fill_relative_start: float = 0.15
    fill_relative_end: float = 0.90
    fill_spacing_m: float = 0.4
    fill_generation_start: int = 2
    fill_tiers: tuple[str, ...] = ("p00", "p01", "p02")
    cap_tier: str | None = "p00"
    apex_tier: str | None = "p02"
    scale_weight: float = 1.0
    minimum_candidates: int = 1
    cutoff_threshold: float = 0.1
    size_bins_mm: tuple[tuple[str, float, float], ...] = ()
    solve_to_target: bool = False

    def __post_init__(self) -> None:
        edges = [(lo, hi) for _, lo, hi in self.size_bins_mm]
        if any(lo >= hi for lo, hi in edges) or any(
            a[1] != b[0] for a, b in zip(edges, edges[1:], strict=False)
        ):
            raise ValueError(
                "size_bins_mm must be ascending, contiguous ranges, "
                f"got {self.size_bins_mm}"
            )
        if not 0.0 <= self.fill_relative_start < self.fill_relative_end <= 1.0:
            raise ValueError(
                "compound fill needs 0 <= fill_relative_start < fill_relative_end "
                f"<= 1, got {self.fill_relative_start} / {self.fill_relative_end}"
            )
        if self.fill_spacing_m <= 0.0:
            raise ValueError("compound fill_spacing_m must be positive")
        if self.fill_generation_start < 1:
            raise ValueError("compound fill_generation_start is 1-based (trunk = 1)")
        if not self.fill_tiers:
            raise ValueError("compound fill_tiers must name at least one tier")
        if not 0.0 < self.scale_weight <= 1.0:
            raise ValueError(f"scale_weight must be in (0, 1], got {self.scale_weight}")
        if not 1 <= self.minimum_candidates <= 10:
            raise ValueError(
                f"minimum_candidates must be in [1, 10], got {self.minimum_candidates}"
            )
        if not 0.0 <= self.cutoff_threshold <= 1.0:
            raise ValueError(
                f"cutoff_threshold must be in [0, 1], got {self.cutoff_threshold}"
            )


@dataclass(frozen=True)
class CrownCut:
    """Crown-raise line by tree height class (E277): ``classes`` = ((min height m,
    fraction of tree height), ...), ascending from 0 m; a tree takes the last class whose
    minimum height it reaches. Fractions in [0, 1); 0 keeps every limb."""

    classes: tuple[tuple[float, float], ...]

    def __post_init__(self) -> None:
        heights = [h for h, _ in self.classes]
        if not heights or heights[0] != 0.0 or heights != sorted(set(heights)):
            raise ValueError(
                f"crown_cut classes need ascending distinct heights from 0, got {self.classes}"
            )
        if any(not 0.0 <= f < 1.0 for _, f in self.classes):
            raise ValueError(f"crown_cut fractions must be in [0, 1), got {self.classes}")

    def fraction_at(self, height_m: float) -> float:
        return [f for h, f in self.classes if h <= height_m][-1]


@dataclass(frozen=True)
class LimbDressingSpec:
    """Per-metre limb dressing for grower trees (E231, fitted to the MegaPlants spruce).

    Two tiers: single sprays evenly along every limb from ``spray_relative_start`` to
    the tip, and foliated compound systems on the outer part of limbs at least
    ``system_min_limb_m`` long (E235). Spray counts are per metre of branch (PVE places
    ``int(density * L / L_max)`` per branch, so density = per metre x the longest
    branch); sizes are constant along the branch (flat scale ramp). Systems use PVE's
    root skip: at relative start 0 the first sample sits on the branch root and is
    dropped, so with density 2 x L_max / ``system_min_limb_m`` a limb gets
    ``int(2 L / min) - 1`` systems -- none below the minimum, then about
    ``2 / min - 1 / L`` per metre -- and a spacing ramp moves them onto
    [``system_relative_start``, 1].

    Orientation (E235) replaces the species pose's aim, face and jitter: an aim entry
    flattens each part's growth axis toward the horizontal (``flatten_up``), a face
    entry turns its flat side to world up (``face_up``), and a roll jitter of
    +-``roll_deg`` keeps the sprays from lying in one plane. A pitch jitter of
    +-``tilt_jitter_deg`` (owner 2026-12-09) tips each part's growth axis up or down so
    the sprays are not all perfectly flat. Every part is flattest along its mesh Y,
    which PVE sets from the normal (``GetFoliageTransform``).

    ``crown_cut`` (E277, owner 2026-12-19) raises the crown before dressing: first-order
    limbs attached below a fraction of the tree height, set per height class
    (:class:`CrownCut`), and dead limbs go (``pve_limb_dressing.crown_cut``).

    Leaf area is reported, not solved. Over ``max_triangles`` both tiers thin by one
    factor f and the parts grow by 1/sqrt(f), at most ``max_upscale``. Read only by
    ``io/unreal/pve_limb_dressing.py``; the library plan does not use it.
    """

    spray_tiers: tuple[str, ...]
    spray_per_m: float
    spray_relative_start: float
    spray_base_scale: float
    spray_generations: tuple[int, int]
    system_tiers: tuple[str, ...]
    system_min_limb_m: float
    system_relative_start: float
    system_base_scale: float
    random_scale: tuple[float, float]
    max_triangles: float
    max_upscale: float
    flatten_up: float
    face_up: float
    roll_deg: float
    tilt_jitter_deg: float
    crown_cut: CrownCut

    def __post_init__(self) -> None:
        if not self.spray_tiers or not self.system_tiers:
            raise ValueError("limb dressing needs a spray tier and a system tier")
        if self.spray_per_m <= 0.0 or self.system_min_limb_m <= 0.0:
            raise ValueError(
                f"spray_per_m and system_min_limb_m must be > 0, "
                f"got {self.spray_per_m} / {self.system_min_limb_m}"
            )
        for name, s in (("flatten_up", self.flatten_up), ("face_up", self.face_up)):
            if not 0.0 <= s <= 1.0:
                raise ValueError(f"{name} is a vector strength in [0, 1], got {s}")
        if not 0.0 < self.roll_deg <= 180.0:
            raise ValueError(f"roll_deg must be in (0, 180], got {self.roll_deg}")
        if not 0.0 < self.tilt_jitter_deg < 90.0:
            # at 90 deg a pitched part stands on end (growth axis vertical)
            raise ValueError(
                f"tilt_jitter_deg must be in (0, 90), got {self.tilt_jitter_deg}"
            )
        for name, rs in (
            ("spray_relative_start", self.spray_relative_start),
            ("system_relative_start", self.system_relative_start),
        ):
            if not 0.0 <= rs < 1.0:
                raise ValueError(f"{name} must be in [0, 1), got {rs}")
        if self.spray_base_scale <= 0.0 or self.system_base_scale <= 0.0:
            raise ValueError("base scales must be positive")
        g0, g1 = self.spray_generations
        if not 2 <= g0 <= g1:
            raise ValueError(
                f"spray_generations needs 2 <= first <= last, got {g0, g1}"
            )
        lo, hi = self.random_scale
        if not 0.0 < lo <= hi:
            raise ValueError(
                f"random_scale must be 0 < lo <= hi, got {self.random_scale}"
            )
        if self.max_triangles <= 0.0 or self.max_upscale < 1.0:
            raise ValueError("max_triangles must be positive and max_upscale >= 1")


@dataclass(frozen=True)
class BarkAtlasStrip:
    """A trunk bark taken from one strip of an atlas (spruce's MegaPlants bark)."""

    material: str
    u_range: tuple[float, float]
    y_scale: float

    def __post_init__(self) -> None:
        lo, hi = self.u_range
        if not 0.0 <= lo < hi or self.y_scale <= 0.0:
            raise ValueError(
                f"atlas strip {self.material!r}: u_range must be 0 <= lo < hi and "
                f"y_scale > 0, got {self.u_range}, {self.y_scale}"
            )


@dataclass(frozen=True)
class SpeciesCalibration:
    """Every calibrated tree of one species, plus the settings they share.

    ``trees`` may be empty: a species with no measured rows is built entirely
    from the offline distributor model (see the plan). ``prototype_leaf_area_m2``
    and ``palette_flat_mean_triangles`` may be None for the same reason -- the
    plan derives them from the converted prototypes when the file does not
    record them.
    """

    species: str
    relative_start: float
    fraction: float
    prototype_leaf_area_m2: float | None
    palette_flat_mean_triangles: float | None
    history_relative_start: float
    trees: dict[str, TreeCalibration]
    phyllotaxy_formation: str = "OCTASTICHOUS"
    bark_y_scale: float | None = None
    prototype_area_per_triangle_m2: float | None = None
    forrester_model_id: str | None = None
    law: DensityLaw | None = None
    pose: TwigPose = TwigPose()
    wind: WindPresets = WindPresets()
    ladder: LadderSpec | None = None
    # Which prototype set the palette is built from (XRFF-463): "twigs" = the
    # per-object twig prototypes, "compound" = branch parts baked from a Grove
    # tree with its twigs welded on. Compound parts carry 0.1-0.7 m2 each, so a
    # density solved for one set is meaningless for the other.
    palette: str = "twigs"
    # Multiplier on the Forrester leaf-area target when a tree's density is
    # solved offline (owner direction 2026-09-15: optics first -- the
    # Forrester-calibrated fir read as a skeleton, x4 as a conifer). Leaf area
    # is reported beside every tree; this is where it is steered.
    fullness: float = 1.0
    # Share of foliage samples that spawn nothing (XRFF-462's palette masks,
    # lifted to the species). The offline solve raises the density to keep
    # the same expected count and leaf area; what changes is the rhythm --
    # the samples still sit on the distributor's even grid, but a random
    # 1 in n of them is missing, which is the one irregularity PVE offers
    # along a branch (spacing itself cannot be randomised). Owner, 2026-09-16:
    # beech rosettes toward the branch ends "placed in close and regular
    # succession". Must be a ratio the palette can spell (mask_entries_for);
    # a graded ladder cannot take it.
    mask_fraction: float = 0.0
    compound: CompoundSpec | None = None
    # E231 grower-tree dressing; read only by io/unreal/pve_limb_dressing.py
    limb_dressing: LimbDressingSpec | None = None
    # "measured": a tree with a row builds from it; "offline": every tree is
    # solved by the plan and the rows stay as the record of what was measured
    # (the 2026-09-15 direction: leaf area is reported, not held).
    build_from: str = "measured"
    # True when synthesised from [pve_calibration.defaults] rather than read
    # from a species block of its own.
    derived: bool = False
    # Per-tree start keyed on TREE HEIGHT (XRFF-475, 2026-09-17): a piecewise-
    # linear ramp of ``[[height_m, relative_start], ...]`` evaluated at the
    # tree's own height and held flat outside the keys. ``relative_start`` is
    # a fraction of EACH branch's length, so one value cannot be right for a
    # 0.7 m h10 twig and a 2 m h25 limb. None keeps the flat value. Only the
    # offline-built trees read it; a measured row was measured at one start
    # and stays valid only there.
    relative_start_by_height: tuple[tuple[float, float], ...] | None = None
    # Per-tree fullness keyed on the tree's height stage (owner 2026-11-19,
    # E119): ``[[height_m, fullness], ...]``, piecewise linear and held flat
    # outside the keys; replaces ``fullness`` when set. None keeps the flat value.
    fullness_by_height: tuple[tuple[float, float], ...] | None = None
    # Ceiling on the leaf-area target in m2 (owner 2026-12-19, E279 option b): the
    # oak's larger twig parts no longer hit the instance cap, so without it the
    # h20-h35 oaks would reach 2-4x the leaf area the library trees carry. None: no
    # ceiling. Offline-built trees only, like ``fullness``.
    max_leaf_area_m2: float | None = None
    # Crown base by height stage (owner 2026-11-19, E124): ``[[height_m,
    # crown_base_m], ...]``, held flat outside the keys. A species with it gets a
    # PVE Manual Edit node per chain whose RemovedPoints our editor plugin fills
    # with the first-order limbs below the crown base, at most
    # ``crown_base_max_share`` of them. Non-decreasing: one tree over time, a
    # limb removed at h20 stays gone at h25.
    crown_base_by_height: tuple[tuple[float, float], ...] | None = None
    crown_base_max_share: float = 0.3
    # Ceiling on the instance base scale the plan may spend to close a leaf-
    # area gap the instance cap leaves (XRFF-474): a capped tree gets
    # ``min(max_base_scale, sqrt(target / area_at_cap))``, an uncapped one
    # stays at 1.0. Area goes as scale squared; leaves grow with it.
    max_base_scale: float = 1.0
    # Branch trim (owner, 2026-11-12): the fraction of the lateral branch length
    # PVE's Carve node (radius basis) cuts off the thin, bendy ends before the mesh
    # builder. The plan finds each tree's Carve value for this fraction and solves
    # the twig density on the trimmed skeleton (pve_carve_model). 0 wires no node.
    carve_trim: float = 0.0
    # Branch sag (2026-11-14, owner: "double effort" on a natural look): PVE's
    # Gravity node, phototropic mode, after the Carve node -- MegaPlants' Norway
    # spruce runs it at 0.3 so the laterals sag and turn up at the tip. It bends the
    # skeleton the mesh, bones and twigs read; lengths stay, so the leaf-area solve
    # is unaffected. 0 wires no node.
    gravity: float = 0.0
    # Crown floor by stand radius label (2026-09-21): the fraction of the
    # tree's height below which no foliage is placed and side branches lying
    # wholly under the line are dropped from the skeleton the chain reads.
    # ``{"r07": 0.4, "r10": 0.3}``; a radius not listed (r00, open-grown)
    # keeps its full crown. Exists because PVE foliates every branch it is
    # given: Grove grew the r07 beech with a 16 m crown base at h20, and 40-52 %
    # of the placed instances still sat below it on the stubs the stand had
    # shed. Flat palettes only -- the gate is a Height-conditioned mask entry
    # and a graded ladder already owns the picker's conditions.
    crown_floor: dict[str, float] = field(default_factory=dict)
    # Bark repeats around the trunk's girth: Grove's ``texture_repeat`` (its
    # build default, 3, is what every growpy tree is built at). PVE wraps the
    # bark ONCE around the local circumference, which on an h20 trunk showed
    # it ~3x magnified and blurry (2026-10-07); the plan ports Grove's rule
    # onto PVE's per-generation X Range. See ``bark_wraps_by_generation``.
    bark_texture_repeat: int = 3
    # Strength of a PVE Bone Reduction node between the MeshBuilder and the
    # foliage distributor (0 = no node). It rebuilds only the bone data of the
    # finished mesh (``PVBoneFacade::CreateBoneData``: per run between two
    # child attachments it keeps ``lerp(n, 1, strength)`` bones), so geometry
    # and twig placement are unchanged and only the wind deformation gets
    # coarser. Epic runs it at 0.55-0.70 on the MegaPlants pines. Exists
    # because a scene's distinct wind-skinned meshes share one transform
    # buffer of 2^22 entries (16 per bone): the ECOSENSE plot sat at 95-97 %
    # in 2026-10, and meshes past it render in their rest pose.
    bone_reduction_strength: float = 0.0
    # A MegaPlants bark instance (UE path) whose textures and tuned values the
    # species' bark material copies, in place of the Grove bark (2026-11-11:
    # Grove maps carry no AO or height, MegaPlants' _NAH maps do). None keeps
    # the Grove bark. Set from ``bark_source_per_species``.
    bark_material_source: str | None = None
    # The source's atlas strips, one U range per branch generation, read off
    # the MegaPlants graph of the same bark. Its maps are not tiles: wrapping
    # the whole width (Grove's (0, k)) showed every strip on the trunk.
    bark_u_ranges: tuple[tuple[float, float], ...] = ()
    # False ("textures = grove"): the source is only a template -- its normal,
    # AO, roughness and specular values onto the Grove bark textures, whose
    # tiling (Grove wraps, texture aspect) stays as it is.
    bark_source_textures: bool = True
    # True ("tiled = true"): the source's maps are a seamless tile (Baltic pine),
    # not an atlas, so they wrap like a Grove bark and need no u_ranges.
    bark_source_tiled: bool = False
    # Tile pair (XRFF-679, ``trunk`` / ``branch`` in the species' bark source):
    # generation 0 reads MI_<species>_bark with the trunk source copied in, 1+
    # reads MI_<species>_bark_branch with the branch source. Sources are intake
    # ids (data/input/materials/catalog.toml); the trunk may instead be an
    # atlas strip. None: one bark for every generation, as before.
    bark_trunk_source: str | BarkAtlasStrip | None = None
    bark_branch_source: str | None = None
    # Young bark of a tile pair (``young`` in the species' bark source): an intake
    # id; a tree whose DBH is below the top of that intake's dbh_cm range reads
    # MI_<species>_bark_young on generation 0 instead of the trunk source.
    bark_young_source: str | None = None
    # Bark zone of a tile pair (``upper`` / ``blend_height_by_height``, owner
    # 2026-11-19, Scots pine fox bark): generation 0 of a non-young tree reads
    # MI_<species>_bark_zone_h<NN>, a two-bark height blend, lower = the trunk
    # source, upper = this intake id. Blend Height is absolute, not relative to
    # tree height, so it is a ramp over tree height (m -> Blend Height).
    bark_upper_source: str | None = None
    bark_blend_height_by_height: tuple[tuple[float, float], ...] | None = None
    # Parent of MI_<species>_bark (+ _branch, _young): the species block's
    # ``bark_master_material``, else the [pve_calibration] default (2026-11-19:
    # an empty plan master put three species back on PVE's MA_Foliage_Trees).
    bark_master_material: str | None = None

    def __post_init__(self) -> None:
        _check_master(f"species {self.species!r}", self.bark_master_material)
        if (self.bark_upper_source is None) != (
            self.bark_blend_height_by_height is None
        ):
            raise ValueError(
                f"species {self.species!r} names a bark upper source or a "
                "blend_height_by_height without the other; a bark zone needs both"
            )
        if self.bark_upper_source is not None and self.bark_trunk_source is None:
            raise ValueError(
                f"species {self.species!r} names an upper bark without a tile pair"
            )
        blend = self.bark_blend_height_by_height
        if blend is not None:
            if len(blend) < 2 or any(
                b[0] <= a[0] for a, b in zip(blend, blend[1:], strict=False)
            ):
                raise ValueError(
                    f"species {self.species!r} blend_height_by_height needs >= 2 "
                    f"keys with strictly ascending heights, got {blend}"
                )
            if any(v <= 0.0 for _, v in blend):
                raise ValueError(
                    f"species {self.species!r} blend_height_by_height values "
                    f"must be positive, got {blend}"
                )
        if (self.bark_trunk_source is None) != (self.bark_branch_source is None):
            raise ValueError(
                f"species {self.species!r} names a bark trunk or branch source "
                "without the other; a tile pair needs both"
            )
        if self.bark_young_source is not None and self.bark_trunk_source is None:
            raise ValueError(
                f"species {self.species!r} names a young bark without a tile pair"
            )
        if self.bark_trunk_source is not None and self.bark_u_ranges:
            raise ValueError(
                f"species {self.species!r} sets both atlas u_ranges and a bark "
                "tile pair; the trunk's strip goes in its trunk table"
            )
        if (
            self.bark_material_source is not None
            and self.bark_source_textures
            and not self.bark_source_tiled
            and (self.bark_y_scale is None or not self.bark_u_ranges)
        ):
            raise ValueError(
                f"species {self.species!r} takes its bark from "
                f"{self.bark_material_source!r} but pins no y_scale or no "
                f"u_ranges: the plan would tile its atlas like a Grove bark"
            )
        if self.bark_texture_repeat < 1:
            raise ValueError(
                f"species {self.species!r} bark_texture_repeat must be >= 1, "
                f"got {self.bark_texture_repeat}"
            )
        if not 0.0 <= self.bone_reduction_strength <= 1.0:
            raise ValueError(
                f"species {self.species!r} bone_reduction_strength must be in "
                f"[0, 1], got {self.bone_reduction_strength}"
            )
        if not 0.0 <= self.relative_start < 1.0:
            raise ValueError(
                f"species {self.species!r} relative_start must be in [0, 1), "
                f"got {self.relative_start}"
            )
        area = self.prototype_leaf_area_m2
        if area is not None and area <= 0.0:
            raise ValueError(
                f"species {self.species!r} prototype_leaf_area_m2 must be "
                f"positive, got {self.prototype_leaf_area_m2}"
            )
        if self.palette not in ("twigs", "compound"):
            raise ValueError(
                f"species {self.species!r} palette must be 'twigs' or "
                f"'compound', got {self.palette!r}"
            )
        if not 0.0 <= self.mask_fraction < 1.0:
            raise ValueError(
                f"species {self.species!r} mask_fraction must be in [0, 1), "
                f"got {self.mask_fraction}"
            )
        crown = self.crown_base_by_height
        if crown is not None:
            if len(crown) < 2 or any(
                b[0] <= a[0] for a, b in zip(crown, crown[1:], strict=False)
            ):
                raise ValueError(
                    f"species {self.species!r} crown_base_by_height needs >= 2 "
                    f"keys with strictly ascending heights, got {crown}"
                )
            if any(v < 0.0 for _, v in crown):
                raise ValueError(
                    f"species {self.species!r} crown_base_by_height values must "
                    f"be >= 0, got {crown}"
                )
            if any(b[1] < a[1] for a, b in zip(crown, crown[1:], strict=False)):
                raise ValueError(
                    f"species {self.species!r} crown_base_by_height must not "
                    f"fall with height (a limb removed at one stage stays gone "
                    f"at the next), got {crown}"
                )
        if not 0.0 < self.crown_base_max_share <= 1.0:
            raise ValueError(
                f"species {self.species!r} crown_base_max_share must be in "
                f"(0, 1], got {self.crown_base_max_share}"
            )
        ramp = self.fullness_by_height
        if ramp is not None:
            if len(ramp) < 2 or any(
                b[0] <= a[0] for a, b in zip(ramp, ramp[1:], strict=False)
            ):
                raise ValueError(
                    f"species {self.species!r} fullness_by_height needs >= 2 "
                    f"keys with strictly ascending heights, got {ramp}"
                )
            if any(v <= 0.0 for _, v in ramp):
                raise ValueError(
                    f"species {self.species!r} fullness_by_height values must "
                    f"be positive, got {ramp}"
                )
        if self.fullness <= 0.0:
            raise ValueError(
                f"species {self.species!r} fullness must be positive, "
                f"got {self.fullness}"
            )
        if self.max_leaf_area_m2 is not None and self.max_leaf_area_m2 <= 0.0:
            raise ValueError(
                f"species {self.species!r} max_leaf_area_m2 must be positive, "
                f"got {self.max_leaf_area_m2}"
            )
        if self.build_from not in _BUILD_SOURCES:
            raise ValueError(
                f"species {self.species!r} build_from must be one of "
                f"{sorted(_BUILD_SOURCES)}, got {self.build_from!r}"
            )
        if self.palette == "compound" and self.compound is None:
            object.__setattr__(self, "compound", CompoundSpec())
        ramp = self.relative_start_by_height
        if ramp is not None:
            if len(ramp) < 2 or any(
                b[0] <= a[0] for a, b in zip(ramp, ramp[1:], strict=False)
            ):
                raise ValueError(
                    f"species {self.species!r} relative_start_by_height needs >= 2 "
                    f"keys with strictly ascending heights, got {ramp}"
                )
            if any(not 0.0 <= v < 1.0 for _, v in ramp):
                raise ValueError(
                    f"species {self.species!r} relative_start_by_height values "
                    f"must be in [0, 1), got {ramp}"
                )
        if not 0.0 <= self.gravity <= 1.0:
            raise ValueError(
                f"species {self.species!r} gravity must be in [0, 1], "
                f"got {self.gravity}"
            )
        if not 0.0 <= self.carve_trim < 1.0:
            raise ValueError(
                f"species {self.species!r} carve_trim must be in [0, 1), "
                f"got {self.carve_trim}"
            )
        if self.max_base_scale < 1.0:
            raise ValueError(
                f"species {self.species!r} max_base_scale must be >= 1.0, "
                f"got {self.max_base_scale}"
            )
        for label, floor in self.crown_floor.items():
            if not 0.0 <= floor < 1.0:
                raise ValueError(
                    f"species {self.species!r} crown_floor[{label!r}] must be in "
                    f"[0, 1), got {floor}"
                )

    def relative_start_for(self, height_m: float) -> float:
        """``relative_start`` for a tree of ``height_m`` (the species' flat
        value when no height ramp is configured)."""
        if self.relative_start_by_height is None:
            return self.relative_start
        return _interp(self.relative_start_by_height, height_m)

    def fullness_for(self, height_m: float) -> float:
        """``fullness`` for a tree of ``height_m`` (the species' flat value when
        no height ramp is configured)."""
        if self.fullness_by_height is None:
            return self.fullness
        return _interp(self.fullness_by_height, height_m)

    def leaf_area_target(self, forrester_m2: float, height_m: float) -> float:
        """The offline solve's leaf-area target: Forrester x fullness at
        ``height_m``, held at ``max_leaf_area_m2`` when one is set."""
        target = forrester_m2 * self.fullness_for(height_m)
        if self.max_leaf_area_m2 is None:
            return target
        return min(target, self.max_leaf_area_m2)

    def crown_base_for(self, height_m: float) -> float:
        """Crown base (m) for a tree of ``height_m`` (the caller passes its
        height stage, as for ``fullness_for``), held flat outside the keys."""
        if self.crown_base_by_height is None:
            raise ValueError(f"species {self.species!r} has no crown_base_by_height")
        return _interp(self.crown_base_by_height, height_m)

    def blend_height_for(self, height_m: float) -> float:
        """Two-bark ``Blend Height`` for a tree of ``height_m``, linear between
        the ramp's keys and held flat outside them."""
        if self.bark_blend_height_by_height is None:
            raise ValueError(f"species {self.species!r} has no bark zone")
        return _interp(self.bark_blend_height_by_height, height_m)

    def crown_floor_for(self, tree_id: str) -> float:
        """Crown floor (fraction of height) for a tree: its own id (``r10_h35m``)
        first, then its radius label (``r10``); 0.0 when neither is listed."""
        radius = self.crown_floor.get(tree_id.split("_", 1)[0], 0.0)
        return float(self.crown_floor.get(tree_id, radius))

    def builds_from_row(self, tree_id: str) -> bool:
        """Whether ``tree_id`` builds from its measured row rather than offline."""
        return self.build_from == "measured" and tree_id in self.trees

    def tree(self, tree_id: str) -> TreeCalibration:
        try:
            return self.trees[tree_id]
        except KeyError:
            raise KeyError(
                f"species {self.species!r} has no calibrated tree {tree_id!r}; "
                f"known: {sorted(self.trees)}"
            ) from None

    def resolve_density(self, tree_id: str) -> ResolvedDensity:
        """Build density for one tree, checked against this species' settings."""
        return self.tree(tree_id).resolve_density(self.relative_start)

    def resolve_growth_json(self, root: Path | str, tree_id: str) -> Path:
        """Locate a tree's growth JSON under ``root`` by its recorded name.

        The name is recorded rather than derived: the two species encode the
        same decimation fraction differently (beech ``_f006``, fir ``_f060``)
        and a tree id alone can match several files.
        """
        path = Path(root) / self.tree(tree_id).growth_json
        if not path.is_file():
            raise FileNotFoundError(
                f"growth JSON for {self.species} {tree_id} not found at {path}"
            )
        return path

    def leaf_area_m2(self, tree_id: str) -> float | None:
        """Leaf area the build density places, or None if it was never counted.

        Valid only for a flat scale ramp at 1.0, which is what the shipped
        graphs use. A non-flat ramp scales area by ``mean(scale ** 2)`` and this
        would overstate it -- see XRFF-443.
        """
        resolved = self.resolve_density(tree_id)
        if resolved.instances is None:
            return None
        per_instance = self.tree(tree_id).instance_leaf_area_m2
        if per_instance is None:
            per_instance = self.prototype_leaf_area_m2
        if per_instance is None:
            return None
        return resolved.instances * per_instance


@dataclass(frozen=True)
class PVECalibration:
    """The whole tracked calibration.

    ``defaults`` is the raw ``[pve_calibration.defaults]`` table: the settings
    a species with no block of its own is built with, optionally refined by a
    ``conifer`` / ``broadleaf`` sub-table. Kept raw so :meth:`for_species` can
    synthesise a :class:`SpeciesCalibration` per habit without pre-declaring
    every species in the file.
    """

    schema_version: int
    profile_mean: float
    profile_pin: str
    species: dict[str, SpeciesCalibration]
    defaults: dict[str, Any] = field(default_factory=dict)
    # ``[pve_calibration] bone_reduction_strength_per_species``: species ->
    # PVE Bone Reduction strength. Wins over a species block or the defaults,
    # and reaches the species built from the defaults too, which have no
    # block to carry it.
    bone_reduction_per_species: dict[str, float] = field(default_factory=dict)
    # ``[pve_calibration] bark_texture_repeat_per_species``: species -> bark wraps
    # around the trunk; wins and reaches derived species like the bone reduction.
    bark_texture_repeat_per_species: dict[str, int] = field(default_factory=dict)
    # ``[pve_calibration.bark_source_per_species]``: species ->
    # ``{material = <MegaPlants bark MI>, y_scale = <W/H of its texture>}``.
    # A table of its own for the same reason as the bone reduction one.
    bark_source_per_species: dict[str, dict[str, Any]] = field(default_factory=dict)
    # ``[pve_calibration] bark_master_material``: the bark parent of every species
    # without its own; None leaves the asset plan's master.
    bark_master_material: str | None = None

    def __post_init__(self) -> None:
        _check_master("[pve_calibration]", self.bark_master_material)
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(
                f"pve_calibration schema_version {self.schema_version} is not "
                f"the {SCHEMA_VERSION} this loader understands"
            )

    def has_species(self, species: str) -> bool:
        return species in self.species

    def _overrides(self) -> dict[str, dict[str, float | int]]:
        """SpeciesCalibration field -> its ``*_per_species`` table."""
        return {
            "bone_reduction_strength": self.bone_reduction_per_species,
            "bark_texture_repeat": self.bark_texture_repeat_per_species,
        }

    def for_species(
        self, species: str, habit: str | None = None
    ) -> SpeciesCalibration:
        """The species' own block, or one synthesised from ``defaults``.

        A synthesised calibration carries no trees (every tree of the species
        is then solved offline by the plan) and marks itself ``derived`` so a
        log can say which trees were built on measured rows and which were not.

        Raises:
            KeyError: If the species has no block and there are no defaults.
        """
        try:
            return self.species[species]
        except KeyError:
            if not self.defaults:
                raise KeyError(
                    f"no PVE calibration for species {species!r} and no "
                    f"[pve_calibration.defaults] to build it from; "
                    f"calibrated: {sorted(self.species)}"
                ) from None
        data = dict(_merge_defaults(self.defaults, habit))
        data.pop("trees", None)
        if "fraction" not in data:
            raise KeyError(
                f"[pve_calibration.defaults] names no `fraction`, so a derived "
                f"calibration for {species!r} cannot record what decimation its "
                f"growth JSONs carry"
            )
        return _with_bark_master(
            _with_bark_source(
                _with_overrides(
                    _species(species, data, derived=True), self._overrides()
                ),
                self.bark_source_per_species,
            ),
            self.bark_master_material,
        )


_HABITS = ("conifer", "broadleaf")


def _law(data: dict[str, Any] | None) -> DensityLaw | None:
    if not data:
        return None
    return DensityLaw(
        slope_per_s=float(data["slope_per_s"]),
        floor_per_branch=float(data["floor_per_branch"]),
        fitted_on=str(data.get("fitted_on", "")),
    )


def _tree(tree_id: str, data: dict[str, Any], history_relative_start: float):
    history = tuple((int(d), int(n)) for d, n in data.get("history", []))
    return TreeCalibration(
        tree_id=tree_id,
        growth_json=str(data.get("growth_json", "")),
        fraction=float(data["fraction"]),
        branches=int(data["branches"]),
        points=int(data["points"]),
        target_m2=float(data["target_m2"]),
        target_instances=int(data["target_instances"]),
        history=history,
        history_relative_start=history_relative_start,
        solved_density=_opt_int(data.get("solved_density")),
        build_density=_opt_int(data.get("build_density")),
        build_instances=_opt_int(data.get("build_instances")),
        build_density_source=data.get("build_density_source"),
        dbh_cm=_opt_float(data.get("dbh_cm")),
        s_ratio=_opt_float(data.get("s_ratio")),
        source_height_m=_opt_float(data.get("source_height_m")),
        generations=_opt_int(data.get("generations")),
        mask_fraction=float(data.get("mask_fraction", 0.0)),
        scale_targets=(
            tuple(float(t) for t in data["scale_targets"])
            if data.get("scale_targets") is not None
            else None
        ),
        instance_leaf_area_m2=_opt_float(data.get("instance_leaf_area_m2")),
    )


def _opt_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _opt_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _pair(value: Any, default: tuple[float, float]) -> tuple[float, float]:
    """A two-float (min, max) from TOML, or ``default`` when absent."""
    if value is None:
        return default
    lo, hi = value
    return (float(lo), float(hi))


def _ramp(value: Any) -> tuple[tuple[float, float], ...] | None:
    """A ``[[x, y], ...]`` ramp from TOML, or None when absent."""
    if value is None:
        return None
    return tuple((float(x), float(y)) for x, y in value)


def _interp(keys: tuple[tuple[float, float], ...], x: float) -> float:
    """Piecewise-linear ``y`` at ``x``, held flat outside the first/last key."""
    if x <= keys[0][0]:
        return keys[0][1]
    if x >= keys[-1][0]:
        return keys[-1][1]
    for (x0, y0), (x1, y1) in zip(keys, keys[1:], strict=False):
        if x0 <= x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return keys[-1][1]


def _pose(data: dict[str, Any] | None) -> TwigPose:
    if not data:
        return TwigPose()
    jitter = tuple(
        TwigJitter(
            mode=str(j["mode"]).upper(),
            degrees=float(j["degrees"]),
            seed=int(j.get("seed", 123456)),
        )
        for j in data.get("jitter", [])
    )
    ramp = data.get("spacing_ramp")
    return TwigPose(
        reset_phyllotaxy=bool(data.get("reset_phyllotaxy", True)),
        axil_angle=float(data.get("axil_angle", 30.0)),
        jitter=jitter,
        randomize_scale=_pair(data.get("randomize_scale"), (1.0, 1.0)),
        randomize_axil_angle=_pair(data.get("randomize_axil_angle"), (0.0, 0.0)),
        spacing_ramp=(
            None
            if ramp is None
            else tuple((float(t), float(v)) for t, v in ramp)
        ),
        phyllotaxy_type=str(data.get("phyllotaxy_type", "SPIRAL")).upper(),
        node_buds=(
            (1, 1)
            if data.get("node_buds") is None
            else (int(data["node_buds"][0]), int(data["node_buds"][1]))
        ),
        phyllotaxy_additional_angle=float(
            data.get("phyllotaxy_additional_angle", 0.0)
        ),
        orient=str(data.get("orient", "AIM_FACE")).upper(),
        scale_ramp_basis=str(data.get("scale_ramp_basis", "PLANT")).upper(),
        scale_ramp=_pair(data.get("scale_ramp"), (1.0, 1.0)),
        branch_scale_impact=float(data.get("branch_scale_impact", 0.0)),
        base_scale=float(data.get("base_scale", 1.0)),
        min_density=int(data.get("min_density", 0)),
        min_base_scale=float(data.get("min_base_scale", 1.0)),
        droop=float(data.get("droop", 0.0)),
    )


def _wind(data: dict[str, Any] | None) -> WindPresets:
    if not data:
        return WindPresets()
    return WindPresets(
        tree=None if data.get("tree") is None else str(data["tree"]),
        sapling=None if data.get("sapling") is None else str(data["sapling"]),
    )


def _ladder(data: dict[str, Any] | None) -> LadderSpec | None:
    if data is None:
        return None
    return LadderSpec(
        scale_weight=float(data.get("scale_weight", 1.0)),
        minimum_candidates=int(data.get("minimum_candidates", 1)),
        cutoff_threshold=float(data.get("cutoff_threshold", 0.1)),
        apex=bool(data.get("apex", True)),
        main_generation_start=int(data.get("main_generation_start", 2)),
        tip_tier=(
            None if data.get("tip_tier") in ("", None) else str(data["tip_tier"])
        ),
        leader_spacing_m=float(data.get("leader_spacing_m", 0.0)),
        leader_tier=_suffixes(data.get("leader_tier")),
        compound_tiers=_suffixes(data.get("compound_tiers")),
        compound_scale=float(data.get("compound_scale", 1.0)),
        top_scale=_opt_float(data.get("top_scale")),
        top_apex_tier=_suffixes(data.get("top_apex_tier")),
        top_whorl_buds=(
            None
            if data.get("top_whorl_buds") is None
            else tuple(int(v) for v in data["top_whorl_buds"])
        ),
        bare_radius_quantile=_opt_float(data.get("bare_radius_quantile")),
    )


def _suffixes(value: Any) -> tuple[str, ...]:
    """A name suffix or a list of them, as an ordered tuple; ``""``/None -> ()."""
    if value in ("", None):
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(v) for v in value if v not in ("", None))


def _limb_dressing(data: dict[str, Any] | None) -> LimbDressingSpec | None:
    """Every field required; an unknown key raises (TypeError), lists become tuples,
    ``crown_cut`` a :class:`CrownCut` from its [[min height m, fraction], ...] list."""
    if data is None:
        return None
    kw = {k: tuple(v) if isinstance(v, list) else v for k, v in data.items()}
    if "crown_cut" in kw:
        kw["crown_cut"] = CrownCut(tuple((float(h), float(f)) for h, f in kw["crown_cut"]))
    return LimbDressingSpec(**kw)


def _compound(data: dict[str, Any] | None) -> CompoundSpec | None:
    if data is None:
        return None
    kwargs: dict[str, Any] = {}
    for key in (
        "fill_relative_start",
        "fill_relative_end",
        "fill_spacing_m",
        "scale_weight",
        "cutoff_threshold",
    ):
        if key in data:
            kwargs[key] = float(data[key])
    for key in ("fill_generation_start", "minimum_candidates"):
        if key in data:
            kwargs[key] = int(data[key])
    if "fill_tiers" in data:
        kwargs["fill_tiers"] = tuple(str(t) for t in data["fill_tiers"])
    for key in ("cap_tier", "apex_tier"):
        if key in data:
            kwargs[key] = None if data[key] in ("", None) else str(data[key])
    if "solve_to_target" in data:
        kwargs["solve_to_target"] = bool(data["solve_to_target"])
    if "size_bins_mm" in data:
        kwargs["size_bins_mm"] = tuple(
            sorted(
                (
                    (str(k), float(v[0]), float(v[1]))
                    for k, v in data["size_bins_mm"].items()
                ),
                key=lambda b: b[1],
            )
        )
    return CompoundSpec(**kwargs)


def _species(
    name: str, data: dict[str, Any], *, derived: bool = False
) -> SpeciesCalibration:
    relative_start = float(data.get("relative_start", 0.0))
    # Defaults to the species' own relative_start: a history with no recorded
    # measurement configuration is assumed to have been measured under the one
    # in force, which is the only reading that cannot silently invent a
    # mismatch.
    history_relative_start = float(data.get("history_relative_start", relative_start))
    trees = {
        tree_id: _tree(tree_id, tree_data, history_relative_start)
        for tree_id, tree_data in sorted(data.get("trees", {}).items())
    }
    return SpeciesCalibration(
        species=name,
        relative_start=relative_start,
        fraction=float(data["fraction"]),
        prototype_leaf_area_m2=_opt_float(data.get("prototype_leaf_area_m2")),
        palette_flat_mean_triangles=_opt_float(data.get("palette_flat_mean_triangles")),
        history_relative_start=history_relative_start,
        trees=trees,
        phyllotaxy_formation=str(data.get("phyllotaxy_formation", "OCTASTICHOUS")),
        bark_y_scale=_opt_float(data.get("bark_y_scale")),
        bark_texture_repeat=int(data.get("bark_texture_repeat", 3)),
        bone_reduction_strength=float(data.get("bone_reduction_strength", 0.0)),
        prototype_area_per_triangle_m2=_opt_float(
            data.get("prototype_area_per_triangle_m2")
        ),
        forrester_model_id=data.get("forrester_model_id"),
        law=_law(data.get("law")),
        pose=_pose(data.get("pose")),
        wind=_wind(data.get("wind")),
        ladder=_ladder(data.get("ladder")),
        palette=str(data.get("palette", "twigs")),
        fullness=float(data.get("fullness", 1.0)),
        fullness_by_height=_ramp(data.get("fullness_by_height")),
        max_leaf_area_m2=_opt_float(data.get("max_leaf_area_m2")),
        crown_base_by_height=_ramp(data.get("crown_base_by_height")),
        crown_base_max_share=float(data.get("crown_base_max_share", 0.3)),
        mask_fraction=float(data.get("mask_fraction", 0.0)),
        compound=_compound(data.get("compound")),
        limb_dressing=_limb_dressing(data.get("limb_dressing")),
        relative_start_by_height=_ramp(data.get("relative_start_by_height")),
        max_base_scale=float(data.get("max_base_scale", 1.0)),
        carve_trim=float(data.get("carve_trim", 0.0)),
        gravity=float(data.get("gravity", 0.0)),
        crown_floor={
            str(k): float(v) for k, v in (data.get("crown_floor") or {}).items()
        },
        build_from=str(data.get("build_from", "measured")),
        bark_master_material=data.get("bark_master_material"),
        derived=derived,
    )


def _with_overrides(
    species: SpeciesCalibration, per_species: dict[str, dict[str, float | int]]
) -> SpeciesCalibration:
    """The species with its ``*_per_species`` entries (field -> species -> value)."""
    name = species.species
    got = {f: t[name] for f, t in per_species.items() if name in t}
    return replace(species, **got) if got else species


def _check_master(where: str, path: str | None) -> None:
    """A bark master must be a project content path (``/Game/...``)."""
    if path is not None and not (isinstance(path, str) and path.startswith("/Game/")):
        raise ValueError(
            f"{where} bark_master_material must be a /Game/ content path, got {path!r}"
        )


def _with_bark_master(
    species: SpeciesCalibration, default: str | None
) -> SpeciesCalibration:
    """The species with the calibration's bark master unless it names its own."""
    if species.bark_master_material is not None or default is None:
        return species
    return replace(species, bark_master_material=default)


def _with_bark_source(
    species: SpeciesCalibration, per_species: dict[str, dict[str, Any]]
) -> SpeciesCalibration:
    """The species with its ``bark_source_per_species`` entry, if any."""
    entry = per_species.get(species.species)
    if entry is None:
        return species
    textures = str(entry.get("textures", "source"))
    if textures not in ("source", "grove"):
        raise ValueError(
            f"bark_source_per_species.{species.species}: textures must be "
            f"'source' or 'grove', got {textures!r}"
        )
    y_scale = entry.get("y_scale")
    trunk = entry.get("trunk")
    if isinstance(trunk, dict):
        lo, hi = trunk["u_range"]
        trunk = BarkAtlasStrip(
            material=str(trunk["material"]),
            u_range=(float(lo), float(hi)),
            y_scale=float(trunk["y_scale"]),
        )
    elif trunk is not None:
        trunk = str(trunk)
    branch = entry.get("branch")
    # A tile pair names its sources in trunk/branch; every other species keeps
    # the single source material.
    material = entry.get("material") if trunk is not None else entry["material"]
    return replace(
        species,
        bark_trunk_source=trunk,
        bark_branch_source=None if branch is None else str(branch),
        bark_young_source=None if entry.get("young") is None else str(entry["young"]),
        bark_upper_source=None if entry.get("upper") is None else str(entry["upper"]),
        bark_blend_height_by_height=_ramp(entry.get("blend_height_by_height")),
        bark_material_source=None if material is None else str(material),
        bark_y_scale=species.bark_y_scale if y_scale is None else float(y_scale),
        bark_u_ranges=tuple(
            (float(lo), float(hi)) for lo, hi in entry.get("u_ranges", ())
        ),
        bark_source_textures=textures == "source",
        bark_source_tiled=bool(entry.get("tiled", False)),
    )


def _merge_defaults(defaults: dict[str, Any], habit: str | None) -> dict[str, Any]:
    """The defaults block with its ``conifer`` / ``broadleaf`` sub-table folded in.

    One level deep: a sub-table under the habit (``pose``, ``ladder``,
    ``compound``) replaces the general one wholesale rather than merging
    key-by-key, so a habit that names a pose owns that pose.
    """
    merged = {k: v for k, v in defaults.items() if k not in _HABITS}
    if habit in _HABITS and isinstance(defaults.get(habit), dict):
        merged.update(defaults[habit])
    return merged


def _default_path() -> Path:
    """``config/pve_calibration.toml``, found the way the rest of growpy does.

    Deliberately a single named file rather than the merged ``config/`` dict:
    the merge is keyed on sections :class:`~growpy.config.core.GrowPyConfig`
    knows about, and calibration data has no business growing a branch there.
    """
    from growpy.config.core import _find_config_dir

    cfg_dir = _find_config_dir()
    if cfg_dir is None:
        raise FileNotFoundError(
            "no config directory found -- set GROWPY_CONFIG, or run from a "
            "directory containing config/"
        )
    return cfg_dir / "pve_calibration.toml"


def load_pve_calibration(path: Path | str | None = None) -> PVECalibration:
    """Load the tracked calibration, defaulting to ``config/pve_calibration.toml``."""
    toml_path = Path(path) if path is not None else _default_path()
    if not toml_path.is_file():
        raise FileNotFoundError(f"PVE calibration not found at {toml_path}")
    with open(toml_path, "rb") as handle:
        raw = tomllib.load(handle)
    data = raw.get("pve_calibration")
    if not data:
        raise ValueError(f"{toml_path} has no [pve_calibration] section")
    defaults = data.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise ValueError(f"{toml_path}: [pve_calibration.defaults] must be a table")
    per_species = {
        str(k): float(v)
        for k, v in (data.get("bone_reduction_strength_per_species") or {}).items()
    }
    bark_repeat = {
        str(k): int(v)
        for k, v in (data.get("bark_texture_repeat_per_species") or {}).items()
    }
    bark_sources = {
        str(k): dict(v) for k, v in (data.get("bark_source_per_species") or {}).items()
    }
    bark_master = data.get("bark_master_material")
    _check_master("[pve_calibration]", bark_master)  # before a species inherits it
    calibration = PVECalibration(
        schema_version=int(data.get("schema_version", 0)),
        profile_mean=float(data["profile_mean"]),
        profile_pin=str(data["profile_pin"]),
        species={},
        defaults=defaults,
        bone_reduction_per_species=per_species,
        bark_texture_repeat_per_species=bark_repeat,
        bark_source_per_species=bark_sources,
        bark_master_material=bark_master,
    )
    # the blocks take the same per-species tables as the derived species
    calibration = replace(
        calibration,
        species={
            name: _with_bark_master(
                _with_bark_source(
                    _with_overrides(
                        _species(name, species_data), calibration._overrides()
                    ),
                    bark_sources,
                ),
                bark_master,
            )
            for name, species_data in sorted(data.get("species", {}).items())
        },
    )
    logger.debug(
        "loaded PVE calibration from %s: %d species, %d trees",
        toml_path,
        len(calibration.species),
        sum(len(s.trees) for s in calibration.species.values()),
    )
    return calibration
