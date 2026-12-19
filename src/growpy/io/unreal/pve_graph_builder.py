"""Author PVE graphs on the Growth Data JSON route (UE 5.7+).

This is the working alternative to the USD assembly path: Grove's skeleton is
exported as a growth JSON, PVE's mesher rebuilds the trunk and branches from it,
and PVE's foliage distributor places twig prototypes procedurally. Proven
end-to-end for European beech and silver fir -- height passes through exactly,
trunk radius is preserved and reshaped by the trunk profile, and the foliage
distributor's instance count is predictable to the instance.

It supersedes :mod:`growpy.io.unreal.pve_graph_script`, which wires the Preset
Loader node. That node is deprecated in UE 5.8 and produces no output, so the
older module cannot build a working graph on the engine we ship on.

Chain shape, one per tree::

    GrowthDataJsonImporter ->|In
    PlantProfileLoader     ->|Profile        MeshBuilder -> FoliageDistributor -> Export
    MeshBuilderBranchRadius->|BranchRadius                      ^
    MeshBuilderMaterialDetail->|MaterialDetails      FoliagePalette

With ``bone_reduction_strength > 0`` a Bone Reduction node sits between
MeshBuilder and FoliageDistributor (``MeshBuilder -> BoneReduction ->
FoliageDistributor``), Epic's order on the MegaPlants pines.

The profile loader, palette and bark material are shared by every chain in a
graph; importer, mesher, distributor and export node are per tree.

WHAT IS ENCODED HERE, AND WHY IT IS NOT OBVIOUS
-----------------------------------------------

Several distributor settings behave in ways that cost several sessions to
establish. They are defaults here so no caller has to rediscover them.

* **A flat ``scale_ramp`` at 1.0.** The shipped default ramp is 1.0 -> 0.1 and,
  under ``ScaleRampBasis = Plant``, the lookup is the *inverted* plant gradient
  (0 at the seed, 1 at every tip). Foliage sits on outer branches whose whole
  span is near gradient 1, so the default places it at roughly a tenth of
  natural size. Leaf area goes as scale squared, and both of the obvious ways to
  measure it -- instance count times prototype area, and total foliage triangles
  times area per triangle -- are blind to scale, so a tree can measure exactly on
  target and carry about an eighth of the leaf it is credited with. A flat 1.0
  places every twig at the size Grove grew it.

* **``face.vector2``, never ``vector1``.** ``AdjustFaceVectors`` evaluates
  ``Vector1`` only when ``bDualVectors`` is set, and ``Vector2`` always.
  With duals off -- the normal case -- ``Vector1`` is dead. Writing it is a
  silent no-op, so :class:`FoliageVectorSpec` raises rather than let it happen.

* **``AXIS_AIM`` lays sprays flat; ``AXIS_FLATTEN`` stands them on edge.**
  ``AxisFlatten`` projects the spray *normal* into the plane perpendicular to the
  axis, which makes the spray plane vertical. ``AxisAim`` rotates the normal onto
  the axis, so with a world-up axis the spray lies flat -- the pectinate
  arrangement of a fir.

* **``affect_tip`` and ``auto_align_end``.** By engine default a tip instance has
  its frame overwritten by the branch frame (``bAutoAlignEnd``, default true) and
  is then skipped by every aim/face entry (``bAffectTip``, default false), so it
  ignores every orientation setting *and* the phyllotaxy. Tip instances are not a
  rounding error: they run from ~9 % of a large tree to over 60 % of a small one,
  because small trees sit near the distributor's one-instance-per-branch floor.
  Left at the engine defaults, orientation therefore bites several times harder
  on a large tree than a small one. The defaults here make every twig obey.

* **``relative_start`` is a strong lever with a hard cost.** It remaps each
  branch's placement span into ``[start, end]`` of its length, so foliage sits on
  the outer part of every branch rather than running back to the fork. On a 15 m
  beech it lifts the lowest foliage from 0.14 m to 1.60 m and keeps leaves off
  the thick inner span of primary limbs. But it is **not count-neutral against
  0.0**: ``LoopNumber = max(int(density * lengthRatio), 1)`` always yields at
  least one sample, and at 0.0 that sample lands exactly on the branch root and
  is discarded. Any non-zero value keeps it, so every branch gains one instance
  and the count acquires a floor of ``N >= branch count``. Re-solve densities
  whenever it changes, and check that floor against the leaf-area target first --
  on heavily decimated conifers it can already exceed the target at density 1.
  (This is also where the fitted density law's ``-1.039 * branches`` intercept
  comes from: it is the root-skip, not the ``max(loops, 1)`` floor.)

* **``node_buds`` is read only under Whorled phyllotaxy.** Setting it under
  Spiral is a no-op; the formation angle is what varies (Distichous 180 degrees,
  Octastichous 135, and so on).

* **``wind_settings`` is set explicitly, though the engine would fill it.**
  ``UPVExportSettings()`` runs ``FPVExportParams::Initialize`` for every new
  non-default node -- a Python ``add_node_of_type`` included -- and that loads
  ``DefaultTreeWindSettings``. Verified by T3D on the r08 h05/h15 exports of
  2026-09-15: every one carries ``DynamicWindSkeletalData`` with the tree
  preset's three groups (0.6 trunk / 0.6 / 0.6). So an unset field is not
  "no wind"; it is the tree preset on every tier, saplings included. Naming
  the asset here makes the tier rule the plan applies (sapling preset for the
  h05 tier, XRFF-461) and any per-species override (XRFF-235) visible in the
  generated script and checked by its preflight, and it holds if a future
  plugin drops the constructor default -- a null ``WindSettings`` exports bone
  chains with no simulation groups, which is a tree that cannot sway.

* **A ``use_as_mask`` palette entry thins below the one-per-branch floor.**
  The picker (``PVDistributionHelper.cpp:251-356``) chooses uniformly over
  EVERY palette entry when no condition is active, masks included, and a mask
  pick spawns nothing (``PVFoliage.cpp:104-176``). So with ``m`` masks beside
  ``k`` real entries the spawned count is ``N * (1 - f)``, ``f = m / (k + m)``,
  binomially spread (sd ``sqrt(N f (1 - f))``). That is a count knob the density
  cannot reach: ``LoopNumber = max(int(density * length), 1)`` steps by whole
  instances per branch, and on a small tree one density step is 10-15 % of the
  target. A mask needs no mesh; Epic's own beech ships ``Branch_03`` as a mask.
  With a condition active the pick is by attribute distance instead
  (``weight = sum |entry.attr - (point.attr + offset)| * w``, min-max normalised,
  candidates under ``cutoff_threshold`` but at least ``minimum_candidates``,
  uniform among them), so **an entry attribute does nothing until its condition
  is activated on the distributor, and vice versa** -- ``ConditionSpec`` and
  ``PaletteAttributes`` are two halves of one setting.

* **The static twin is a second Export node on the same distributor.**
  ``PVEGraphSpec.static_export_folder`` gives every chain an Export node with
  ``export_mesh_type = STATIC_MESH`` writing ``SM_<name>`` (``static_twin_name``)
  beside the skinned one. The plot keeps the skinned tree for its wind; the
  surround forest takes the static one, because skinned instances cost CPU per
  component and per instance (XRFF_Twin, 2026-10-20: a 180 k-tree skinned ring
  added 15-35 ms game thread, its static twin about 1 ms). One distributor
  output feeds both, so the twins cannot drift apart, and one click exports both.

Each Export node needs one manual click in the editor -- the export is modal --
but a graph with N chains yields N meshes per click, so a whole species costs a
handful of clicks rather than one per tree.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from growpy.config.ue_layout import STRUCTURES_PATH

logger = logging.getLogger(__name__)

__all__ = [
    "FoliageVectorSpec",
    "PaletteAttributes",
    "PaletteEntry",
    "ConditionInfluence",
    "ConditionSpec",
    "masked_palette",
    "mask_fraction_of",
    "JitterSpec",
    "DistributorSpec",
    "TreeChainSpec",
    "CrownBaseEdit",
    "CROWN_BASE_NODE",
    "FoliageLayer",
    "PVEGraphSpec",
    "generate_pve_graph_builder_script",
    "generate_pve_retune_script",
    "split_by_triangles",
    "write_coverage_manifest",
    "static_twin_name",
    "DEFAULT_TREE_WIND_SETTINGS",
    "DEFAULT_SAPLING_WIND_SETTINGS",
]

# The plugin's own wind presets; every one of Epic's 43 MegaPlants trees
# ships one of these or a per-species PVWindSettings asset. The sapling preset
# differs from the tree one only in having no trunk group.
DEFAULT_TREE_WIND_SETTINGS = (
    "/ProceduralVegetationEditor/SampleAssets/WindSettings/DefaultTreeWindSettings"
)
DEFAULT_SAPLING_WIND_SETTINGS = (
    "/ProceduralVegetationEditor/SampleAssets/WindSettings/DefaultSaplingWindSettings"
)


def static_twin_name(mesh_name: str) -> str:
    """The static twin's asset name: ``SK_X`` -> ``SM_X``.

    The surround forest finds a plot tree's twin by this rule plus the folder
    swap ``Trees/`` -> ``TreesStatic/`` (``PCG_ForestStatic`` derives the
    path in the graph), so the two must stay in step.
    """
    return "SM_" + (mesh_name[3:] if mesh_name.startswith("SK_") else mesh_name)

# The distributor's condition axes, as PVDistributionConditionParams spells
# them; each pairs a bActivate<Name> flag with a <Name>=(Weight, Offset).
_CONDITIONS = (
    "light",
    "scale",
    "up_alignment",
    "health",
    "tip",
    "height",
    "generation",
)


# Enum members as the UE Python API spells them.
_FACE_VECTORS = frozenset(
    {"APICAL", "BRANCH", "AXIS_FLATTEN", "AXIS_AIM", "LIGHT_OPTIMAL", "LIGHT_AVOID"}
)
_AIM_VECTORS = frozenset(
    {"BRANCH_UP_FLATTEN", "AXIS_FLATTEN", "AXIS_AIM", "LIGHT_OPTIMAL", "LIGHT_AVOID"}
)
_BASES = frozenset({"BRANCH", "PLANT"})
_PHYLLOTAXY_TYPES = frozenset(
    {"ALTERNATE", "OPPOSITE", "DECUSSATE", "WHORLED", "SPIRAL"}
)
_FORMATIONS = frozenset(
    {"DISTICHOUS", "TRISTICHOUS", "PENTASTICHOUS", "OCTASTICHOUS", "PARASTICHOUS"}
)
_NANITE_SHAPE = frozenset({"NONE", "PRESERVE_AREA", "VOXELIZE"})
# EPVCollisionGeneration (PVExportParams.h): None / TrunkOnly / AllGenerations.
_COLLISION = frozenset({"NONE", "TRUNK_ONLY", "ALL_GENERATIONS"})
_JITTER_MODES = frozenset({"ROLL", "PITCH", "YAW"})
_BLEND_ATTRIBUTES = frozenset(
    {
        "PLANT_GRADIENT",
        "PLANT_GRADIENT_NORMALIZED",
        "BRANCH_GRADIENT",
        "BRANCH_GRADIENT_NORMALIZED",
        "WORLD_UP_DOT",
    }
)


@dataclass(frozen=True)
class FoliageVectorSpec:
    """One aim or face vector entry.

    ``vector2`` is the slot the distributor reads. ``vector1`` is evaluated only
    when ``dual`` is set, so naming it without ``dual`` is silently ignored by
    the engine and is rejected here instead.
    """

    vector2: str = "AXIS_AIM"
    axis: tuple[float, float, float] = (0.0, 0.0, 1.0)
    strength: float = 1.0
    affect_tip: bool = True
    flat_ramp: bool = True
    # Explicit VectorRamp keys as (time, value) pairs; overrides flat_ramp.
    # The ramp is evaluated on blend_attribute and blends Vector1 -> Vector2
    # (0 -> 1) when dual, or scales Vector2's rotation when single.
    ramp: tuple[tuple[float, float], ...] | None = None
    blend_attribute: str = "PLANT_GRADIENT"
    vector1: str | None = None
    dual: bool = False
    kind: str = "face"

    def __post_init__(self) -> None:
        if self.kind not in ("face", "aim"):
            raise ValueError(f"kind must be 'face' or 'aim', got {self.kind!r}")
        allowed = _FACE_VECTORS if self.kind == "face" else _AIM_VECTORS
        if self.vector2 not in allowed:
            raise ValueError(
                f"{self.kind} vector2 {self.vector2!r} is not one of {sorted(allowed)}"
            )
        if self.vector1 is not None and not self.dual:
            raise ValueError(
                "vector1 is only evaluated when dual=True; with duals off the "
                "distributor reads vector2 and writing vector1 is a silent no-op"
            )
        if self.vector1 is not None and self.vector1 not in allowed:
            raise ValueError(
                f"{self.kind} vector1 {self.vector1!r} is not one of {sorted(allowed)}"
            )
        if not 0.0 <= self.strength <= 1.0:
            raise ValueError(f"strength must be in [0, 1], got {self.strength}")
        if len(self.axis) != 3 or all(abs(c) < 1e-9 for c in self.axis):
            raise ValueError(f"axis must be a non-zero 3-vector, got {self.axis!r}")
        if self.blend_attribute not in _BLEND_ATTRIBUTES:
            raise ValueError(
                f"blend_attribute must be one of {sorted(_BLEND_ATTRIBUTES)}"
            )
        if self.ramp is not None:
            if len(self.ramp) < 2 or any(len(k) != 2 for k in self.ramp):
                raise ValueError("ramp needs at least two (time, value) keys")
            times = [k[0] for k in self.ramp]
            if times != sorted(times):
                raise ValueError("ramp keys must be in ascending time order")


@dataclass(frozen=True)
class JitterSpec:
    """One random RollPitchYaw entry, applied AFTER the aim and face vectors.

    ``degrees`` is the half-range: each instance gets a uniform draw in
    ``[-degrees, +degrees]``. The engine stores it as a fraction of 180 deg
    (``strength * PI`` radians), which is what the payload converts to. ROLL
    spins about the growth axis, PITCH tilts about the spread axis, YAW swings
    about the face normal. Beech leaves incline ~20-30 deg in life, so a
    PITCH of that size on top of the planar spec is the natural amount.
    """

    mode: str
    degrees: float
    seed: int = 123456

    def __post_init__(self) -> None:
        if self.mode not in _JITTER_MODES:
            raise ValueError(f"mode must be one of {sorted(_JITTER_MODES)}")
        if not 0.0 < self.degrees <= 180.0:
            raise ValueError(f"degrees must be in (0, 180], got {self.degrees}")


@dataclass(frozen=True)
class PaletteAttributes:
    """Target values a palette entry advertises to the picker (0-1 each).

    Read only for the conditions activated on the distributor's
    :class:`ConditionSpec`; ``tip`` is a distance term like the others, not a
    filter.
    """

    light: float = 0.0
    scale: float = 0.0
    up_alignment: float = 0.0
    health: float = 0.0
    tip: bool = False
    height: float = 0.0
    generation: float = 0.0

    def __post_init__(self) -> None:
        for name in _CONDITIONS:
            if name == "tip":
                continue
            value = getattr(self, name)
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"attribute {name} must be in [0, 1], got {value}")


@dataclass(frozen=True)
class PaletteEntry:
    """One palette slot: a prototype mesh, or a mask that consumes the pick."""

    mesh: str | None
    use_as_mask: bool = False
    attributes: PaletteAttributes = PaletteAttributes()

    def __post_init__(self) -> None:
        if not self.use_as_mask and not self.mesh:
            raise ValueError(
                "a palette entry needs a mesh unless it is a mask; the palette "
                "node refuses to execute with a [None] non-mask entry"
            )


def masked_palette(
    meshes: Sequence[str],
    mask_entries: int,
    *,
    repeats: int = 1,
    attributes: PaletteAttributes | None = None,
) -> tuple[PaletteEntry, ...]:
    """``repeats`` copies of every mesh plus ``mask_entries`` masks.

    Repeating the real entries is what makes the mask fraction fine-grained:
    ``m / (r * k + m)`` steps by ~1/(r*k). Every entry carries the same
    ``attributes`` so the picker sees no difference between them.
    """
    if not meshes:
        raise ValueError("masked_palette needs at least one mesh")
    if mask_entries < 0 or repeats < 1:
        raise ValueError(
            f"need mask_entries >= 0 and repeats >= 1, got {mask_entries} / {repeats}"
        )
    attributes = attributes or PaletteAttributes()
    real = tuple(
        PaletteEntry(mesh=m, attributes=attributes)
        for _ in range(repeats)
        for m in meshes
    )
    masks = tuple(
        PaletteEntry(mesh=None, use_as_mask=True, attributes=attributes)
        for _ in range(mask_entries)
    )
    return real + masks


def mask_fraction_of(palette: Sequence[PaletteEntry]) -> float:
    """Share of picks that spawn nothing under an unconditioned picker."""
    if not palette:
        return 0.0
    return sum(1 for e in palette if e.use_as_mask) / len(palette)


@dataclass(frozen=True)
class ConditionInfluence:
    """Weight and offset of one activated condition."""

    weight: float = 1.0
    offset: float = 0.0

    def __post_init__(self) -> None:
        if not 0.0 <= self.weight <= 1.0:
            raise ValueError(f"weight must be in [0, 1], got {self.weight}")
        if not -1.0 <= self.offset <= 1.0:
            raise ValueError(f"offset must be in [-1, 1], got {self.offset}")


@dataclass(frozen=True)
class ConditionSpec:
    """The distributor's ``ConditionSettings``; a condition is active iff set."""

    cutoff_threshold: float = 0.3
    minimum_candidates: int = 1
    light: ConditionInfluence | None = None
    scale: ConditionInfluence | None = None
    up_alignment: ConditionInfluence | None = None
    health: ConditionInfluence | None = None
    tip: ConditionInfluence | None = None
    height: ConditionInfluence | None = None
    generation: ConditionInfluence | None = None

    def __post_init__(self) -> None:
        if not 0.0 <= self.cutoff_threshold <= 1.0:
            raise ValueError(
                f"cutoff_threshold must be in [0, 1], got {self.cutoff_threshold}"
            )
        if not 1 <= self.minimum_candidates <= 10:
            raise ValueError(
                f"minimum_candidates must be in [1, 10], got {self.minimum_candidates}"
            )

    def active(self) -> dict[str, ConditionInfluence]:
        return {
            name: influence
            for name in _CONDITIONS
            if (influence := getattr(self, name)) is not None
        }


@dataclass(frozen=True)
class DistributorSpec:
    """Parametric foliage distributor settings for one tree."""

    branch_density: int
    spacing_basis: str = "BRANCH"
    # Default 0.0 because a non-zero value changes the instance count, so it
    # must travel with densities solved for it. See the module docstring.
    relative_start: float = 0.0
    relative_end: float = 1.0
    phyllotaxy_type: str = "SPIRAL"
    phyllotaxy_formation: str = "OCTASTICHOUS"
    # Instances per NODE, drawn uniformly from this inclusive range. Read only
    # under Whorled phyllotaxy: `ResolvePhyllotaxy` pins both ends to 1 under
    # Spiral and to 2 under Opposite/Decussate. Under Whorled it is the one
    # genuinely random COUNT the distributor has -- 2-3 sprays at one node, at
    # 90 degrees plus the phyllotaxy advance, is a cluster rather than a row.
    node_buds: tuple[int, int] = (1, 1)
    # Added to the formation angle before the per-instance advance. The engine
    # writes it into FormationDegrees, so under Spiral/Parastichous (base 0)
    # it IS the advance: 137.5 gives the golden-angle spiral, which wraps
    # successive sprays around the branch instead of stacking them in ranks.
    phyllotaxy_additional_angle: float = 0.0
    # Rotates the whole branch's phyllotaxy phase. Constant per distributor,
    # so it shifts every branch by the same amount rather than varying them.
    phyllotaxy_offset: float = 0.0
    reset_phyllotaxy: bool = False
    axil_angle: float = 35.0
    # The engine default is linear 0 -> 1 on the plant gradient, i.e. the
    # effective angle is axil_angle * gradient: nil at the seed, full at the
    # tips. (1.0, 1.0) makes it constant.
    axil_angle_ramp: tuple[float, float] = (0.0, 1.0)
    single_bud_tip: bool = True
    rotation: float = 0.0
    base_scale: float = 1.0
    scale_ramp_basis: str = "PLANT"
    scale_ramp: tuple[float, float] = (1.0, 1.0)
    branch_scale_impact: float = 0.0
    # XRFF-467, the per-instance randomisers. PVE exposes all three; growpy
    # wrote them at their identity values until 2026-09-16, so every spray on
    # a branch came out the same size at the same angle in the same rhythm --
    # the "caterpillar" the owner saw on the 110-tree catalog.
    #
    # randomize_scale is a uniform (min, max) MULTIPLIER on the ramp value
    # (`ComputeAttachmentScale`: ScaleRamp x RandomScaleFactor x BaseScale).
    # Leaf area goes as scale squared, so turning it on multiplies a tree's
    # area by E[U^2] = (a^2 + ab + b^2) / 3 -- which is why the offline solve
    # reads it (see pve_distributor_model.expected_scale_squared_factor).
    randomize_scale: tuple[float, float] = (1.0, 1.0)
    # Degrees ADDED to axil_angle per instance, uniform in (min, max), before
    # the [-90, 90] clamp. Purely a rotation: it changes no count.
    randomize_axil_angle: tuple[float, float] = (0.0, 0.0)
    # SpacingRamp: PVE evaluates it on the even 0..1 loop value BEFORE the
    # relative_start/end remap, so it moves where along a branch the samples
    # land without changing how many there are. The engine default is the
    # identity linear ramp, which is the metronome spacing; None keeps it.
    spacing_ramp: tuple[tuple[float, float], ...] | None = None
    # The distributor node's own seed. Two layers over one skeleton draw the
    # same randoms at the same (branch, loop) index unless this differs.
    random_seed: int = 123456
    auto_align_end: bool = False
    face: FoliageVectorSpec | None = field(
        default_factory=lambda: FoliageVectorSpec(kind="face", vector2="AXIS_AIM")
    )
    aim: FoliageVectorSpec | None = None
    jitter: tuple[JitterSpec, ...] = ()
    # None leaves the engine's ConditionSettings untouched (nothing active).
    conditions: ConditionSpec | None = None
    # (start, end) branch generations this layer places on, inclusive, 1-based
    # with the trunk = 1; None on a side leaves that limit off. The gate reads
    # budDevelopment[0] of each branch's LAST point (XRFF-431).
    generation_band: tuple[int | None, int | None] | None = None

    def __post_init__(self) -> None:
        if self.branch_density < 1:
            raise ValueError(f"branch_density must be >= 1, got {self.branch_density}")
        for name, value in (
            ("spacing_basis", self.spacing_basis),
            ("scale_ramp_basis", self.scale_ramp_basis),
        ):
            if value not in _BASES:
                raise ValueError(
                    f"{name} must be one of {sorted(_BASES)}, got {value!r}"
                )
        if self.phyllotaxy_type not in _PHYLLOTAXY_TYPES:
            raise ValueError(
                f"phyllotaxy_type must be one of {sorted(_PHYLLOTAXY_TYPES)}"
            )
        if self.phyllotaxy_formation not in _FORMATIONS:
            raise ValueError(
                f"phyllotaxy_formation must be one of {sorted(_FORMATIONS)}"
            )
        if len(self.node_buds) != 2 or not 1 <= self.node_buds[0] <= self.node_buds[1]:
            raise ValueError(
                "node_buds must be (min, max) with 1 <= min <= max, got "
                f"{self.node_buds!r}"
            )
        if self.node_buds != (1, 1) and self.phyllotaxy_type != "WHORLED":
            # ResolvePhyllotaxy pins MinBuds/MaxBuds to 1 under Spiral and to 2
            # under Opposite/Decussate, so a range written anywhere else is a
            # silent no-op dressed as a count knob.
            raise ValueError(
                "node_buds is read only under phyllotaxy_type = 'WHORLED'; "
                f"under {self.phyllotaxy_type!r} the engine pins it"
            )
        if not 0.0 <= self.relative_start < self.relative_end <= 1.0:
            raise ValueError(
                "require 0 <= relative_start < relative_end <= 1, got "
                f"{self.relative_start} / {self.relative_end}"
            )
        if len(self.scale_ramp) != 2 or any(v <= 0.0 for v in self.scale_ramp):
            raise ValueError(
                f"scale_ramp must be two positive values, got {self.scale_ramp!r}"
            )
        if self.branch_scale_impact and self.scale_ramp_basis.upper() != "BRANCH":
            # ComputeAttachmentScale reads BranchScaleImpact only inside the
            # `ScaleRampBasis == Branch` arm, so under Plant it is a silent
            # no-op -- the same shape of lost write as Vector1 without duals.
            raise ValueError(
                "branch_scale_impact is read only under "
                "scale_ramp_basis = 'BRANCH'; under "
                f"{self.scale_ramp_basis!r} it is a silent no-op"
            )
        if len(self.randomize_scale) != 2 or not (
            0.0 < self.randomize_scale[0] <= self.randomize_scale[1]
        ):
            raise ValueError(
                "randomize_scale must be (min, max) with 0 < min <= max, got "
                f"{self.randomize_scale!r}"
            )
        lo, hi = (
            self.randomize_axil_angle
            if len(self.randomize_axil_angle) == 2
            else (None, None)
        )
        if lo is None or not -90.0 <= lo <= hi <= 90.0:
            raise ValueError(
                "randomize_axil_angle must be (min, max) degrees with "
                f"-90 <= min <= max <= 90, got {self.randomize_axil_angle!r}"
            )
        if self.spacing_ramp is not None:
            keys = self.spacing_ramp
            if len(keys) < 2:
                raise ValueError(
                    f"spacing_ramp needs at least two keys, got {keys!r}"
                )
            times = [t for t, _ in keys]
            if times != sorted(times) or times[0] != 0.0 or times[-1] != 1.0:
                raise ValueError(
                    "spacing_ramp times must ascend from 0.0 to 1.0, got "
                    f"{times!r}"
                )
            if any(not 0.0 <= v <= 1.0 for _, v in keys):
                raise ValueError(
                    "spacing_ramp values are the normalised position along the "
                    f"branch and must be in [0, 1], got {keys!r}"
                )
        if self.face is not None and self.face.kind != "face":
            raise ValueError("face spec must be built with kind='face'")
        if self.aim is not None and self.aim.kind != "aim":
            raise ValueError("aim spec must be built with kind='aim'")
        if self.generation_band is not None:
            start, end = self.generation_band
            if start is None and end is None:
                raise ValueError("generation_band=(None, None) limits nothing")
            if (start is not None and start < 1) or (end is not None and end < 1):
                raise ValueError(
                    f"generation_band is 1-based (trunk = 1), got "
                    f"{self.generation_band}"
                )
            if start is not None and end is not None and start > end:
                raise ValueError(f"generation_band start > end: {self.generation_band}")


@dataclass(frozen=True)
class FoliageLayer:
    """A distributor chained after the chain's main one, with its own palette.

    Epic's graphs are one linear chain of 1-6 distributor + palette pairs; each
    layer places over the same skeleton under its own gate and the export sees
    the union. This is how an apex part on the leader (``generation_band=(1,
    1)``, density 1) or a tip-cap layer rides beside the main placement.
    """

    distributor: DistributorSpec
    palette: tuple[PaletteEntry, ...]

    def __post_init__(self) -> None:
        if not any(not e.use_as_mask for e in self.palette):
            raise ValueError("a foliage layer's palette needs at least one real entry")


@dataclass(frozen=True)
class BarkSetup:
    """One TrunkGenerationMaterialSetup of a bark tile pair (XRFF-679)."""

    material: str
    u_range: tuple[float, float]
    y_scale: float | None = None

    def __post_init__(self) -> None:
        lo, hi = self.u_range
        if not 0.0 <= lo < hi:
            raise ValueError(f"bark setup {self.material!r} u_range {self.u_range}")


# Title of the per-chain PVE Manual Edit node (E124): our editor plugin finds the
# node by it and fills its RemovedPoints after a graph execution.
CROWN_BASE_NODE = "XRFF_CrownBase"


@dataclass(frozen=True)
class CrownBaseEdit:
    """A chain's crown base: the stage, the crown base in m and the cap on the
    share of first-order limbs removed, for the Manual Edit node ``node``."""

    stage_m: int
    height_m: float
    max_share: float
    node: str = CROWN_BASE_NODE

    def __post_init__(self) -> None:
        if self.height_m < 0.0 or not 0.0 < self.max_share <= 1.0:
            raise ValueError(
                f"crown base {self.height_m} m / max share {self.max_share}: "
                "need height >= 0 and a share in (0, 1]"
            )

    def payload(self) -> dict:
        return {
            "stage_m": self.stage_m,
            "height_m": self.height_m,
            "max_share": self.max_share,
            "node": self.node,
        }


@dataclass(frozen=True)
class TreeChainSpec:
    """One tree: a growth JSON in, one exported mesh out.

    ``wind_settings`` is the ``PVWindSettings`` asset the Export node assigns;
    the plan picks it by height tier (see :mod:`~growpy.io.unreal.pve_graph_plan`).
    ``palette`` gives the chain a palette node of its own -- masks and
    attributes are per tree, while the graph's ``palette_meshes`` is the shared
    plain palette every other chain uses.
    """

    growth_json: Path
    mesh_name: str
    distributor: DistributorSpec
    wind_settings: str = DEFAULT_TREE_WIND_SETTINGS
    palette: tuple[PaletteEntry, ...] | None = None
    layers: tuple[FoliageLayer, ...] = ()
    # Bark wraps around the girth per branch generation, trunk first (one
    # TrunkGenerationMaterialSetup each, X Range (0, k)); generations past the
    # end take the last entry. Empty keeps PVE's native single wrap.
    bark_wraps: tuple[int, ...] = ()
    # A bark tile pair (XRFF-679): one setup per generation, trunk first, each
    # with its own material, U range and YScale; replaces bark_wraps and the
    # graph's bark. Empty: the graph's bark on every setup, as before.
    bark_setups: tuple[BarkSetup, ...] = ()
    # PVE Bone Reduction strength between MeshBuilder and distributor; 0 wires
    # no node. It thins the bones of the finished mesh only (geometry and
    # foliage placement unchanged), see SpeciesCalibration.bone_reduction_strength.
    bone_reduction_strength: float = 0.0
    # PVE Carve (radius basis) between importer and MeshBuilder; 0 wires no node.
    # The plan sets it per tree from SpeciesCalibration.carve_trim.
    carve: float = 0.0
    # PVE Gravity (phototropic) after the Carve node; 0 wires no node. The plan sets
    # it from SpeciesCalibration.gravity.
    gravity: float = 0.0
    # PVE Manual Edit after Carve/Gravity, before MeshBuilder (E124); None wires
    # no node. The plan sets it from SpeciesCalibration.crown_base_by_height.
    crown_base: CrownBaseEdit | None = None

    def __post_init__(self) -> None:
        if not 0.0 <= self.gravity <= 1.0:
            raise ValueError(
                f"chain {self.mesh_name!r} gravity must be in [0, 1], "
                f"got {self.gravity}"
            )
        if not self.mesh_name:
            raise ValueError("mesh_name must not be empty")
        if any(not isinstance(k, int) or k < 1 for k in self.bark_wraps):
            raise ValueError(
                f"chain {self.mesh_name!r} bark_wraps must be whole numbers >= 1 "
                f"(a fractional wrap leaves a seam), got {self.bark_wraps}"
            )
        if self.bark_setups and self.bark_wraps:
            raise ValueError(
                f"chain {self.mesh_name!r} names bark setups and bark wraps; "
                "a tile pair's setups carry their own wraps"
            )
        if not self.wind_settings:
            raise ValueError(
                f"chain {self.mesh_name!r} names no wind_settings asset; a null "
                "WindSettings exports a tree with no simulation groups"
            )
        if not 0.0 <= self.carve <= 1.0:
            raise ValueError(
                f"chain {self.mesh_name!r} carve must be in [0, 1], got {self.carve}"
            )
        if not 0.0 <= self.bone_reduction_strength <= 1.0:
            raise ValueError(
                f"chain {self.mesh_name!r} bone_reduction_strength must be in "
                f"[0, 1], got {self.bone_reduction_strength}"
            )
        if self.palette is not None and not any(
            not e.use_as_mask for e in self.palette
        ):
            raise ValueError(
                f"chain {self.mesh_name!r} palette has no real entry -- every "
                "pick would be a mask and the tree would export bare"
            )


@dataclass(frozen=True)
class PVEGraphSpec:
    """One PVE graph asset holding one chain per tree."""

    graph_name: str
    chains: tuple[TreeChainSpec, ...]
    palette_meshes: tuple[str, ...]
    bark_material: str
    export_folder: str
    graph_folder: str = STRUCTURES_PATH
    profile_asset: str = (
        "/ProceduralVegetationEditor/SampleAssets/StarterContent"
        "/Trunk_Profiles/Trunk_Profiles_01"
    )
    profile_pin: str = "plantProfile_8"
    bark_y_scale: float | None = None
    da_vinci_rule_strength: float = 0.0
    min_radius: float = 0.0
    # Vertices around a branch ring (Mesh Details min/max divisions). PVE's
    # default 6..12 left a 40 cm trunk a visible 12-sided prism (2026-11-11);
    # 12..64 is what Epic's own MegaPlants oak graph runs the same mesher at.
    ring_divisions: tuple[int, int] = (12, 64)
    # U range per branch generation for an atlas bark (MegaPlants: strips of
    # trunk, branch and twig bark side by side). Empty: the chains' Grove
    # wraps, (0, k), on a plain tiling texture.
    bark_u_ranges: tuple[tuple[float, float], ...] = ()
    create_nanite_foliage: bool = True
    nanite_shape_preservation: str = "VOXELIZE"
    # ALL_GENERATIONS by default (owner, 2026-09-15): a twin tree is walked up
    # to and under in VR, so trunk AND branches collide. NONE is the engine
    # default and what every probe before this shipped.
    collision_generation: str = "ALL_GENERATIONS"
    # Folder for every chain's static twin (``static_twin_name``): a second
    # Export node, STATIC_MESH, on the same distributor. None exports the
    # skinned mesh only.
    static_export_folder: str | None = None

    def __post_init__(self) -> None:
        if not self.chains:
            raise ValueError(f"graph {self.graph_name!r} has no chains")
        if not self.palette_meshes:
            raise ValueError(f"graph {self.graph_name!r} has an empty foliage palette")
        if self.nanite_shape_preservation not in _NANITE_SHAPE:
            raise ValueError(
                f"nanite_shape_preservation must be one of {sorted(_NANITE_SHAPE)}"
            )
        if self.collision_generation not in _COLLISION:
            raise ValueError(
                f"collision_generation must be one of {sorted(_COLLISION)}, "
                f"got {self.collision_generation!r}"
            )
        names = [c.mesh_name for c in self.chains]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(
                f"graph {self.graph_name!r} exports duplicate mesh names: "
                f"{sorted(dupes)} -- each chain overwrites the last"
            )


def _ramp_text(start: float, end: float) -> str:
    """A two-key linear ramp; see ``_ramp_keys_text`` for the general form."""
    return _ramp_keys_text(((0.0, start), (1.0, end)))


def _ramp_keys_text(keys) -> str:
    """A linear FRichCurve over ``keys``, as UE's native struct serialiser
    spells it.

    ``FPVFloatRamp::EditorCurveData`` is a plain UPROPERTY with no EditAnywhere,
    so ``set_editor_property`` cannot reach it. ``import_text`` runs the native
    serialiser and does.
    """
    body = ",".join(
        f"(InterpMode=RCIM_Linear,Time={t:.6f},Value={v:.6f})" for t, v in keys
    )
    return f"(EditorCurveData=(Keys=({body})))"


def _vector_payload(spec: FoliageVectorSpec | None) -> dict | None:
    if spec is None:
        return None
    return {
        "kind": spec.kind,
        "vector1": spec.vector1,
        "vector2": spec.vector2,
        "axis": list(spec.axis),
        "strength": spec.strength,
        "affect_tip": spec.affect_tip,
        "dual": spec.dual,
        "ramp": (
            _ramp_keys_text(spec.ramp)
            if spec.ramp is not None
            else (_ramp_text(1.0, 1.0) if spec.flat_ramp else None)
        ),
        "blend_attribute": spec.blend_attribute,
    }


def _palette_payload(palette: Sequence[PaletteEntry] | None) -> list | None:
    if palette is None:
        return None
    return [
        {
            "mesh": e.mesh,
            "use_as_mask": e.use_as_mask,
            "attributes": {name: getattr(e.attributes, name) for name in _CONDITIONS},
        }
        for e in palette
    ]


def _conditions_payload(spec: ConditionSpec | None) -> dict | None:
    if spec is None:
        return None
    return {
        "cutoff_threshold": spec.cutoff_threshold,
        "minimum_candidates": spec.minimum_candidates,
        "active": {
            name: {"weight": inf.weight, "offset": inf.offset}
            for name, inf in spec.active().items()
        },
    }


def _distributor_payload(d: DistributorSpec) -> dict:
    return {
        "conditions": _conditions_payload(d.conditions),
        "generation_band": (
            list(d.generation_band) if d.generation_band is not None else None
        ),
        "branch_density": d.branch_density,
        "spacing_basis": d.spacing_basis,
        "relative_start": d.relative_start,
        "relative_end": d.relative_end,
        "phyllotaxy_type": d.phyllotaxy_type,
        "phyllotaxy_formation": d.phyllotaxy_formation,
        "node_buds": list(d.node_buds),
        "phyllotaxy_additional_angle": d.phyllotaxy_additional_angle,
        "phyllotaxy_offset": d.phyllotaxy_offset,
        "reset_phyllotaxy": d.reset_phyllotaxy,
        "axil_angle": d.axil_angle,
        "axil_angle_ramp": _ramp_text(*d.axil_angle_ramp),
        "single_bud_tip": d.single_bud_tip,
        "rotation": d.rotation,
        "base_scale": d.base_scale,
        "scale_ramp_basis": d.scale_ramp_basis,
        "scale_ramp": _ramp_text(*d.scale_ramp),
        "branch_scale_impact": d.branch_scale_impact,
        "randomize_scale": list(d.randomize_scale),
        "randomize_axil_angle": list(d.randomize_axil_angle),
        "spacing_ramp": (
            _ramp_keys_text(d.spacing_ramp) if d.spacing_ramp is not None else None
        ),
        "random_seed": d.random_seed,
        "auto_align_end": d.auto_align_end,
        "face": _vector_payload(d.face),
        "aim": _vector_payload(d.aim),
        "jitter": [
            {"mode": j.mode, "strength": j.degrees / 180.0, "seed": j.seed}
            for j in d.jitter
        ],
    }


def _graph_payload(graph: PVEGraphSpec) -> dict:
    return {
        "graph_name": graph.graph_name,
        "graph_folder": graph.graph_folder,
        "export_folder": graph.export_folder,
        "profile_asset": graph.profile_asset,
        "profile_pin": graph.profile_pin,
        "palette_meshes": list(graph.palette_meshes),
        "bark_material": graph.bark_material,
        "bark_y_scale": graph.bark_y_scale,
        "da_vinci_rule_strength": graph.da_vinci_rule_strength,
        "min_radius": graph.min_radius,
        "ring_divisions": list(graph.ring_divisions),
        "bark_u_ranges": [list(r) for r in graph.bark_u_ranges],
        "create_nanite_foliage": graph.create_nanite_foliage,
        "nanite_shape_preservation": graph.nanite_shape_preservation,
        "collision_generation": graph.collision_generation,
        "static_export_folder": graph.static_export_folder,
        "chains": [
            {
                "growth_json": str(Path(c.growth_json).resolve()).replace("\\", "/"),
                "mesh_name": c.mesh_name,
                "static_mesh_name": static_twin_name(c.mesh_name),
                "wind_settings": c.wind_settings,
                "bark_wraps": list(c.bark_wraps),
                "bark_setups": [
                    {
                        "material": s.material,
                        "u_range": list(s.u_range),
                        "y_scale": s.y_scale,
                    }
                    for s in c.bark_setups
                ],
                "bone_reduction_strength": c.bone_reduction_strength,
                "carve": c.carve,
                "gravity": c.gravity,
                "crown_base": c.crown_base.payload() if c.crown_base else None,
                "palette": _palette_payload(c.palette),
                **_distributor_payload(c.distributor),
                "layers": [
                    {
                        "palette": _palette_payload(layer.palette),
                        **_distributor_payload(layer.distributor),
                    }
                    for layer in c.layers
                ],
            }
            for c in graph.chains
        ],
    }


_SCRIPT_TEMPLATE = '''\
"""GrowPy PVE graph builder -- auto-generated, do not edit.

Generated by: growpy.io.unreal.pve_graph_builder

Builds one ProceduralVegetation asset per graph spec, each holding one
importer -> mesher -> distributor -> export chain per tree. Every chain's
settings are read back after writing and the edge count is checked, so a
silently-dropped property or edge shows up in this script's own log rather
than in a render an hour later.

Each graph then needs ONE manual Export click in the editor.
"""
import unreal

GRAPHS = {graphs!r}

PV = "/Script/ProceduralVegetation."
PVE_ED = "/Script/ProceduralVegetationEditor."

eal = unreal.EditorAssetLibrary
tools = unreal.AssetToolsHelpers.get_asset_tools()
editors = unreal.get_editor_subsystem(unreal.AssetEditorSubsystem)


def preflight():
    """Every palette mesh and bark material must exist BEFORE anything is built.

    A graph names these by path. They are imported by the companion asset
    script, which has to run first -- so without this the first graph would be
    half-authored before failing, leaving an asset behind to be clicked by
    mistake. Checked up front, nothing is created at all.
    """
    missing = []
    for spec in GRAPHS:
        for path in spec["palette_meshes"]:
            if not eal.does_asset_exist(path):
                missing.append("palette mesh %s" % path)
        for chain in spec["chains"]:
            for entry in chain["palette"] or ():
                if entry["mesh"] and not eal.does_asset_exist(entry["mesh"]):
                    missing.append("palette mesh %s" % entry["mesh"])
        if not eal.does_asset_exist(spec["bark_material"]):
            missing.append("bark material %s" % spec["bark_material"])
        for chain in spec["chains"]:
            if not eal.does_asset_exist(chain["wind_settings"]):
                missing.append("wind settings %s" % chain["wind_settings"])
    # delete_asset + create_asset in one session leaves the old package loaded:
    # the graph cannot be rebuilt under its own name (E279 re-export, 2026-12-19).
    taken = [
        "%s/%s" % (spec["graph_folder"], spec["graph_name"])
        for spec in GRAPHS
        if eal.does_asset_exist("%s/%s" % (spec["graph_folder"], spec["graph_name"]))
    ]
    if taken:
        for path in taken:
            print("EXISTS: %s" % path)
        raise RuntimeError(
            "%d graph(s) already exist. Remove their .uasset files before the "
            "editor starts; a graph is never rebuilt over itself in one session."
            % len(taken)
        )
    if missing:
        for item in sorted(set(missing)):
            print("MISSING: %s" % item)
        raise RuntimeError(
            "%d Content Browser asset(s) missing. Run the companion asset "
            "script first -- growpy_pve_assets.py, beside this file -- which "
            "imports the twig palette and builds the bark material. A graph "
            "names both by path and cannot build without them. A missing wind "
            "preset means the ProceduralVegetationEditor plugin content is not "
            "mounted."
            % len(set(missing))
        )
    print("preflight: palette, bark and wind present for %d graph(s)" % len(GRAPHS))


def make_palette(graph, entries, x, y):
    """A palette node from (mesh, use_as_mask, attributes) entries.

    A mask entry carries no mesh: the palette node's own check skips masks
    (PVFoliagePaletteSettings.cpp:203-206) and the picker still selects them.
    """
    node, settings = graph.add_node_of_type(unreal.PVFoliagePaletteSettings)
    node.set_node_position(x, y)
    infos = []
    missing = []
    for entry in entries:
        info = unreal.PVFoliageInfo()
        if entry["mesh"]:
            mesh = eal.load_asset(entry["mesh"])
            if mesh is None:
                missing.append(entry["mesh"])
                continue
            info.set_editor_property("mesh", mesh)
        setp(info, ("use_as_mask", "b_use_as_mask"), bool(entry["use_as_mask"]))
        attrs = info.get_editor_property("attributes")
        for name, value in entry["attributes"].items():
            setp(attrs, name, bool(value) if name == "tip" else float(value))
        info.set_editor_property("attributes", attrs)
        infos.append(info)
    if missing:
        raise RuntimeError("palette meshes did not resolve: %s" % missing)
    settings.set_editor_property("foliage_infos", infos)
    written = settings.get_editor_property("foliage_infos")
    masks = sum(1 for i in written if i.get_editor_property("use_as_mask"))
    wanted = sum(1 for e in entries if e["use_as_mask"])
    if len(written) != len(entries) or masks != wanted:
        raise RuntimeError(
            "palette read back %d entries / %d masks, wanted %d / %d"
            % (len(written), masks, len(entries), wanted)
        )
    return node


def apply_conditions(dist_settings, spec):
    """Write ConditionSettings; None leaves the engine defaults (none active)."""
    if spec is None:
        return
    cond = dist_settings.get_editor_property("condition_settings")
    setp(cond, "cutoff_threshold", float(spec["cutoff_threshold"]))
    setp(cond, "minimum_candidates", int(spec["minimum_candidates"]))
    for name, inf in spec["active"].items():
        setp(cond, ("activate_" + name, "b_activate_" + name), True)
        influence = cond.get_editor_property(name)
        setp(influence, "weight", float(inf["weight"]))
        setp(influence, "offset", float(inf["offset"]))
        cond.set_editor_property(name, influence)
    dist_settings.set_editor_property("condition_settings", cond)
    fresh = dist_settings.get_editor_property("condition_settings")
    for name in spec["active"]:
        on = False
        for prop in ("activate_" + name, "b_activate_" + name):
            try:
                on = bool(fresh.get_editor_property(prop))
                break
            except Exception:
                continue
        if not on:
            raise RuntimeError("condition %s did not activate on read-back" % name)


preflight()


def setp(obj, names, value):
    """Set the first property that exists, and RAISE if none do.

    A helper that swallowed the failure is how a Vector1Axis write was lost for
    a whole session: the property exists but wants a Vector3f, and a silent
    helper turned the type error into a no-op.
    """
    if isinstance(names, str):
        names = (names,)
    for n in names:
        try:
            obj.set_editor_property(n, value)
            return n
        except Exception:
            continue
    raise RuntimeError(
        "none of %s settable on %s" % (list(names), type(obj).__name__)
    )


def pin_label(pin):
    return str(pin.get_editor_property("properties").get_editor_property("label"))


def open_graph(asset):
    inst = unreal.new_object(
        unreal.load_class(None, PV + "ProceduralVegetationInstance")
    )
    gi = inst.get_editor_property("graph_instance")
    gi.set_editor_property("procedural_vegetation", asset)
    return gi.get_mutable_pcg_graph()


def make_graph(folder, name):
    """Create the graph asset under exactly this name and return its PCG graph.

    No other name: a graph built under a fallback name (the old ``_b`` retry)
    left the graph of that name unchanged, and the export clicked it (E279
    re-export, 2026-12-19). The preflight has checked that the name is free.
    """
    full = "%s/%s" % (folder, name)
    asset = tools.create_asset(
        name,
        folder,
        unreal.load_class(None, PV + "ProceduralVegetation"),
        unreal.new_object(
            unreal.load_class(None, PVE_ED + "ProceduralVegetationFactory")
        ),
    )
    if asset is None:
        raise RuntimeError("could not create graph asset %s" % full)
    graph = open_graph(asset)
    if graph is None:
        raise RuntimeError("graph %s has no mutable PCG graph" % full)
    return graph


def apply_vector_group(dist_settings, spec, group_prop, list_prop, entry_cls,
                       enum_cls, auto_align):
    vectors = dist_settings.get_editor_property("vector_settings")
    group = vectors.get_editor_property(group_prop)
    setp(group, ("auto_align_end", "b_auto_align_end"), bool(auto_align))
    if spec is None:
        group.set_editor_property(list_prop, [])
    else:
        entry = entry_cls()
        # Vector2 is the slot the distributor reads when duals are off.
        setp(entry, "vector2", getattr(enum_cls, spec["vector2"]))
        setp(entry, "vector2_axis", unreal.Vector3f(*spec["axis"]))
        setp(entry, "vector2_strength", float(spec["strength"]))
        setp(entry, "dual_vectors", bool(spec["dual"]))
        if spec["dual"] and spec["vector1"]:
            setp(entry, "vector1", getattr(enum_cls, spec["vector1"]))
            setp(entry, "vector1_axis", unreal.Vector3f(*spec["axis"]))
            setp(entry, "vector1_strength", float(spec["strength"]))
        setp(entry, ("affect_tip", "b_affect_tip"), bool(spec["affect_tip"]))
        setp(entry, "blend_attribute",
             getattr(unreal.PVAimVectorBlendAttribute, spec["blend_attribute"]))
        if spec["ramp"]:
            ramp = entry.get_editor_property("vector_ramp")
            ramp.import_text(spec["ramp"])
            setp(entry, "vector_ramp", ramp)
        group.set_editor_property(list_prop, [entry])
    vectors.set_editor_property(group_prop, group)
    dist_settings.set_editor_property("vector_settings", vectors)


def build(spec):
    name = spec["graph_name"]
    graph = make_graph(spec["graph_folder"], name)
    full = "%s/%s" % (spec["graph_folder"], name)

    profile_node, profile_settings = graph.add_node_of_type(
        unreal.PVPlantProfileLoaderSettings
    )
    profile_node.set_node_position(-260, 0)
    profile_asset = eal.load_asset(spec["profile_asset"])
    if profile_asset is None:
        raise RuntimeError("trunk profile %s did not resolve" % spec["profile_asset"])
    profile_settings.set_editor_property("plant_profile_data", profile_asset)
    pins = [
        p for p in
        [pin_label(x) for x in profile_node.get_editor_property("output_pins")]
        if p == spec["profile_pin"]
    ]
    if not pins:
        raise RuntimeError("trunk profile pin %s absent" % spec["profile_pin"])
    profile_pin = pins[0]

    palette_node = make_palette(
        graph,
        [
            dict(mesh=path, use_as_mask=False, attributes=dict())
            for path in spec["palette_meshes"]
        ],
        -260,
        220,
    )

    bark = eal.load_asset(spec["bark_material"])
    if bark is None:
        raise RuntimeError("bark material %s did not resolve" % spec["bark_material"])

    for index, chain in enumerate(spec["chains"]):
        row = index * 620

        import_node, import_settings = graph.add_node_of_type(
            unreal.PVGrowthDataJsonImporterSettings
        )
        import_node.set_node_position(0, row)
        file_path = unreal.FilePath()
        file_path.set_editor_property("file_path", chain["growth_json"])
        import_settings.set_editor_property("growth_data_file", file_path)

        mesh_node, _ = graph.add_node_of_type(unreal.PVMeshBuilderSettings)
        mesh_node.set_node_position(320, row)

        # Carve (radius basis) trims the thin, bendy branch ends before meshing,
        # so the mesh, its bones and the foliage all see the trimmed skeleton.
        skeleton = import_node
        carve_edges = []
        if chain["carve"] > 0.0:
            carve_node, carve_settings = graph.add_node_of_type(
                unreal.PVCarveSettings
            )
            carve_node.set_node_position(160, row + 120)
            params = unreal.PVCarveParams()
            params.set_editor_property("carve_basis", unreal.CarveBasis.RADIUS)
            params.set_editor_property("carve", float(chain["carve"]))
            carve_settings.set_editor_property("carve_settings", params)
            got = carve_settings.get_editor_property("carve_settings")
            basis = got.get_editor_property("carve_basis")
            value = got.get_editor_property("carve")
            if basis != unreal.CarveBasis.RADIUS or abs(value - chain["carve"]) > 1e-6:
                raise RuntimeError(
                    "%s: carve read back as %s, wanted RADIUS %s"
                    % (chain["mesh_name"], got, chain["carve"])
                )
            carve_edges.append((import_node, "Out", carve_node, "In"))
            skeleton = carve_node
        # Gravity (phototropic) sags the laterals after the trim, as MegaPlants' spruce.
        if chain.get("gravity", 0.0) > 0.0:
            gravity_node, gravity_settings = graph.add_node_of_type(
                unreal.PVGravitySettings
            )
            gravity_node.set_node_position(240, row + 120)
            params = gravity_settings.get_editor_property("gravity_settings")
            mode = type(params.get_editor_property("mode"))
            params.set_editor_property("mode", getattr(mode, "PHOTOTROPIC"))
            params.set_editor_property("gravity", float(chain["gravity"]))
            gravity_settings.set_editor_property("gravity_settings", params)
            got = gravity_settings.get_editor_property("gravity_settings")
            if abs(got.get_editor_property("gravity") - chain["gravity"]) > 1e-6:
                raise RuntimeError(
                    "%s: gravity read back as %s, wanted %s"
                    % (chain["mesh_name"], got, chain["gravity"])
                )
            carve_edges.append((skeleton, "Out", gravity_node, "In"))
            skeleton = gravity_node
        # Manual Edit (E124) on the trimmed, sagged skeleton, before meshing, so
        # a removed limb carries no mesh, bones or foliage. Its RemovedPoints is
        # left empty: the XRFF editor plugin fills it, finding the node by title.
        if chain["crown_base"]:
            edit_node, _ = graph.add_node_of_type(unreal.PVManualEditSettings)
            edit_node.set_node_position(280, row + 240)
            title = chain["crown_base"]["node"]
            edit_node.set_editor_property("node_title", title)
            if str(edit_node.get_editor_property("node_title")) != title:
                raise RuntimeError(
                    "%s: Manual Edit node title read back as %s, wanted %s"
                    % (chain["mesh_name"],
                       edit_node.get_editor_property("node_title"), title)
                )
            carve_edges.append((skeleton, "Out", edit_node, "In"))
            skeleton = edit_node

        radius_node, radius_settings = graph.add_node_of_type(
            unreal.PVMeshBuilderBranchRadiusSettings
        )
        radius_node.set_node_position(0, row + 180)
        params = radius_settings.get_editor_property("params")
        setp(params, "da_vinci_rule_strength", spec["da_vinci_rule_strength"])
        setp(params, "min_radius", spec["min_radius"])
        radius_settings.set_editor_property("params", params)

        detail_node, detail_settings = graph.add_node_of_type(
            unreal.PVMeshBuilderMeshDetailSettings
        )
        detail_node.set_node_position(-260, row + 460)
        detail = detail_settings.get_editor_property("params")
        setp(detail, "min_divisions", int(spec["ring_divisions"][0]))
        setp(detail, "max_divisions", int(spec["ring_divisions"][1]))
        detail_settings.set_editor_property("params", detail)
        detail = detail_settings.get_editor_property("params")
        got = [
            detail.get_editor_property(p) for p in ("min_divisions", "max_divisions")
        ]
        if got != list(spec["ring_divisions"]):
            raise RuntimeError(
                "%s: ring divisions read back %s, wanted %s"
                % (chain["mesh_name"], got, spec["ring_divisions"])
            )

        material_node, material_settings = graph.add_node_of_type(
            unreal.PVMeshBuilderMaterialDetailSettings
        )
        material_node.set_node_position(0, row + 320)
        # One setup per branch generation (Generation mode, Repeat: generation
        # g reads setup g-1, later ones the last). All share the bark material,
        # which the mesher merges into one section; only X Range differs. PVE
        # multiplies V by the same range, so YScale = W/H still holds.
        # A MegaPlants bark is an atlas of strips: its graph names one U range
        # per generation (bark_u_ranges). A Grove tile wraps k times: (0, k).
        ranges = spec["bark_u_ranges"] or [
            [0.0, float(w)] for w in chain["bark_wraps"]] or [None]
        # (material, U range, YScale) per setup. A tile pair (XRFF-679) names
        # its own, trunk first; otherwise every setup takes the graph's bark.
        setup_specs = [(bark, r, spec["bark_y_scale"]) for r in ranges]
        if chain["bark_setups"]:
            setup_specs = []
            for s in chain["bark_setups"]:
                material = unreal.load_asset(s["material"])
                if material is None:
                    raise RuntimeError(
                        "%s: bark material %s not found"
                        % (chain["mesh_name"], s["material"]))
                setup_specs.append((material, s["u_range"], s["y_scale"]))
            ranges = [s["u_range"] for s in chain["bark_setups"]]
        setups = []
        for material, u_range, y_scale in setup_specs:
            setup = unreal.TrunkGenerationMaterialSetup()
            setp(
                setup,
                (
                    "derive_from_trunk_texture_setup",
                    "b_derive_from_trunk_texture_setup",
                ),
                False,
            )
            setup.set_editor_property("material", material)
            if y_scale is not None:
                setp(setup, "y_scale", float(y_scale))
            if u_range is not None:
                setup.import_text(
                    "(URange=(LowerBound=(Type=Inclusive,Value=%f),"
                    "UpperBound=(Type=Exclusive,Value=%f)))"
                    % (float(u_range[0]), float(u_range[1]))
                )
            setups.append(setup)
        material_params = material_settings.get_editor_property("params")
        material_params.set_editor_property("material_setups", setups)
        material_settings.set_editor_property("params", material_params)
        written = material_settings.get_editor_property("params").get_editor_property(
            "material_setups")
        got = [
            [round(s.get_editor_property("u_range").get_editor_property(
                bound).get_editor_property("value"), 3)
             for bound in ("lower_bound", "upper_bound")]
            for s in written
        ]
        wanted = [[round(float(v), 3) for v in r] for r in ranges if r is not None]
        if (got if wanted else [g[1] for g in got]) != (wanted or [1.0]):
            raise RuntimeError(
                "%s: bark X Range read back %s, wanted %s"
                % (chain["mesh_name"], got, wanted or "native")
            )
        if chain["bark_setups"]:
            got_materials = [
                s.get_editor_property("material").get_path_name() for s in written]
            wanted_materials = [m.get_path_name() for m, _, _ in setup_specs]
            if got_materials != wanted_materials:
                raise RuntimeError(
                    "%s: bark materials read back %s, wanted %s"
                    % (chain["mesh_name"], got_materials, wanted_materials)
                )

        # Bone Reduction (Epic's place for it, MeshBuilder -> BoneReduction ->
        # distributor): rebuilds the mesh's bone data only, so the distributor
        # and both Export nodes see the same geometry with fewer bones.
        upstream = mesh_node
        bone_edges = []
        if chain["bone_reduction_strength"] > 0.0:
            bone_node, bone_settings = graph.add_node_of_type(
                unreal.PVBoneReductionSettings
            )
            bone_node.set_node_position(490, row + 120)
            bone_settings.set_editor_property(
                "strength", float(chain["bone_reduction_strength"])
            )
            got = bone_settings.get_editor_property("strength")
            if abs(got - chain["bone_reduction_strength"]) > 1e-6:
                raise RuntimeError(
                    "%s: bone reduction strength read back as %s, wanted %s"
                    % (chain["mesh_name"], got, chain["bone_reduction_strength"])
                )
            bone_edges.append((mesh_node, "Out", bone_node, "In"))
            upstream = bone_node

        dist_node, dist_settings = graph.add_node_of_type(
            unreal.PVFoliageDistributorSettings
        )
        dist_node.set_node_position(660, row)
        configure_distributor(dist_settings, chain)
        # A chain with masks or attributes gets a palette of its own; the
        # shared node stays the plain one every other chain reads.
        chain_palette = palette_node
        if chain["palette"] is not None:
            chain_palette = make_palette(graph, chain["palette"], 400, row + 220)

        # Further layers chain distributor -> distributor, Epic's shape: each
        # places over the same skeleton with its own palette and gate, and the
        # export sees the union.
        layer_edges = []
        last_node = dist_node
        for k, layer in enumerate(chain["layers"]):
            x = 660 + 360 * (k + 1)
            layer_node, layer_settings = graph.add_node_of_type(
                unreal.PVFoliageDistributorSettings
            )
            layer_node.set_node_position(x, row)
            configure_distributor(layer_settings, layer)
            layer_palette = make_palette(graph, layer["palette"], x - 260, row + 220)
            layer_edges.append((last_node, "Out", layer_node, "In"))
            layer_edges.append((layer_palette, "Out", layer_node, "Foliage"))
            last_node = layer_node

        export_node, export_settings = graph.add_node_of_type(unreal.PVExportSettings)
        export_node.set_node_position(1020 + 360 * len(chain["layers"]), row)
        settings = export_settings.get_editor_property("export_settings")
        folder = unreal.DirectoryPath()
        folder.set_editor_property("path", spec["export_folder"])
        settings.set_editor_property("content_browser_folder", folder)
        settings.set_editor_property("mesh_name", chain["mesh_name"])
        settings.set_editor_property(
            "export_mesh_type", unreal.PVExportMeshType.SKELETAL_MESH
        )
        settings.set_editor_property(
            "create_nanite_foliage", bool(spec["create_nanite_foliage"])
        )
        settings.set_editor_property(
            "collision_generation",
            getattr(unreal.PVCollisionGeneration, spec["collision_generation"]),
        )
        settings.set_editor_property(
            "nanite_shape_preservation",
            getattr(
                unreal.NaniteShapePreservation, spec["nanite_shape_preservation"]
            ),
        )
        wind = eal.load_asset(chain["wind_settings"])
        if wind is None:
            raise RuntimeError(
                "wind settings %s did not resolve" % chain["wind_settings"]
            )
        settings.set_editor_property("wind_settings", wind)
        export_settings.set_editor_property("export_settings", settings)
        # Read back: the constructor already put the TREE preset here, so a
        # dropped write would look exactly like success on every non-h05 chain.
        written = export_settings.get_editor_property("export_settings")
        got = written.get_editor_property("wind_settings")
        got_path = got.get_path_name().split(".")[0] if got is not None else None
        if got_path != chain["wind_settings"]:
            raise RuntimeError(
                "%s: wind_settings read back as %s, wanted %s"
                % (chain["mesh_name"], got_path, chain["wind_settings"])
            )
        for prop, enum_cls, wanted in (
            ("collision_generation", unreal.PVCollisionGeneration,
             spec["collision_generation"]),
            ("nanite_shape_preservation", unreal.NaniteShapePreservation,
             spec["nanite_shape_preservation"]),
        ):
            if written.get_editor_property(prop) != getattr(enum_cls, wanted):
                raise RuntimeError(
                    "%s: %s read back as %s, wanted %s"
                    % (chain["mesh_name"], prop, written.get_editor_property(prop), wanted)
                )

        # The static twin: a second Export node on the same distributor output,
        # carrying the skinned node's Nanite and collision settings.
        static_edges = []
        if spec["static_export_folder"]:
            static_node, static_settings = graph.add_node_of_type(
                unreal.PVExportSettings
            )
            static_node.set_node_position(
                1020 + 360 * len(chain["layers"]), row + 220
            )
            twin = static_settings.get_editor_property("export_settings")
            folder = unreal.DirectoryPath()
            folder.set_editor_property("path", spec["static_export_folder"])
            twin.set_editor_property("content_browser_folder", folder)
            twin.set_editor_property("mesh_name", chain["static_mesh_name"])
            twin.set_editor_property(
                "export_mesh_type", unreal.PVExportMeshType.STATIC_MESH
            )
            for prop in (
                "create_nanite_foliage",
                "collision_generation",
                "nanite_shape_preservation",
            ):
                twin.set_editor_property(prop, written.get_editor_property(prop))
            static_settings.set_editor_property("export_settings", twin)
            got = static_settings.get_editor_property(
                "export_settings").get_editor_property("export_mesh_type")
            if got != unreal.PVExportMeshType.STATIC_MESH:
                raise RuntimeError(
                    "%s: export_mesh_type read back as %s, wanted STATIC_MESH"
                    % (chain["static_mesh_name"], got)
                )
            static_edges.append((last_node, "Out", static_node, "In"))

        for src, src_pin, dst, dst_pin in (
            *carve_edges,
            (skeleton, "Out", mesh_node, "In"),
            (profile_node, profile_pin, mesh_node, "Profile"),
            (radius_node, "Out", mesh_node, "BranchRadius"),
            (detail_node, "Out", mesh_node, "MeshDetails"),
            (material_node, "Out", mesh_node, "MaterialDetails"),
            *bone_edges,
            (upstream, "Out", dist_node, "In"),
            (chain_palette, "Out", dist_node, "Foliage"),
            *layer_edges,
            (last_node, "Out", export_node, "In"),
            *static_edges,
        ):
            graph.add_edge(src, src_pin, dst, dst_pin)

    edges = 0
    for node in list(graph.get_editor_property("nodes")):
        for out_pin in node.get_editor_property("output_pins"):
            try:
                edges += len(out_pin.get_editor_property("edges"))
            except Exception:
                pass
    expected = 8 * len(spec["chains"]) + 2 * sum(
        len(c["layers"]) for c in spec["chains"]
    ) + (len(spec["chains"]) if spec["static_export_folder"] else 0) + sum(
        1 for c in spec["chains"] if c["bone_reduction_strength"] > 0.0
    ) + sum(1 for c in spec["chains"] if c["carve"] > 0.0) + sum(
        1 for c in spec["chains"] if c.get("gravity", 0.0) > 0.0
    ) + sum(1 for c in spec["chains"] if c.get("crown_base"))
    eal.save_asset(full)
    status = "OK" if edges == expected else "EDGE COUNT MISMATCH"
    unreal.log(
        "[PVE] %s: %d chain(s), %d/%d edges %s"
        % (name, len(spec["chains"]), edges, expected, status)
    )
    if edges != expected:
        raise RuntimeError(
            "%s wired %d edges, expected %d" % (name, edges, expected)
        )
    return full


def configure_distributor(dist_settings, d):
    """Write one distributor from a chain/layer payload and read the gate back."""
    dist_settings.set_editor_property(
        "mode", unreal.PVDistributionSettingsMode.PARAMETRIC_SETTINGS
    )
    setp(dist_settings, "random_seed", int(d["random_seed"]))
    parametric = dist_settings.get_editor_property("parametric_settings")

    spacing = parametric.get_editor_property("spacing_settings")
    setp(spacing, "branch_density", int(d["branch_density"]))
    setp(
        spacing,
        "spacing_basis",
        getattr(unreal.PVDistributionBasis, d["spacing_basis"]),
    )
    setp(spacing, "relative_start", float(d["relative_start"]))
    setp(spacing, "relative_end", float(d["relative_end"]))
    # Generation gating: both the limit flag and the bound, or the gate is
    # off. budDevelopment[0] of a branch's last point is what it compares.
    gen_start, gen_end = d["generation_band"] or (None, None)
    setp(
        spacing,
        ("limit_start_generation", "b_limit_start_generation"),
        gen_start is not None,
    )
    if gen_start is not None:
        setp(spacing, "start_generation", int(gen_start))
    setp(
        spacing,
        ("limit_end_generation", "b_limit_end_generation"),
        gen_end is not None,
    )
    if gen_end is not None:
        setp(spacing, "end_generation", int(gen_end))
    # SpacingRamp reshapes WHERE the even loop values land along the branch;
    # None leaves the engine's identity linear curve (metronome spacing).
    if d["spacing_ramp"] is not None:
        spacing_ramp = spacing.get_editor_property("spacing_ramp")
        spacing_ramp.import_text(d["spacing_ramp"])
        setp(spacing, "spacing_ramp", spacing_ramp)
    parametric.set_editor_property("spacing_settings", spacing)

    phyllotaxy = parametric.get_editor_property("phyllotaxy_settings")
    setp(
        phyllotaxy,
        ("reset_phyllotaxy", "b_reset_phyllotaxy"),
        bool(d["reset_phyllotaxy"]),
    )
    setp(
        phyllotaxy,
        "phyllotaxy_type",
        getattr(unreal.PhyllotaxyType, d["phyllotaxy_type"]),
    )
    setp(
        phyllotaxy,
        "phyllotaxy_formation",
        getattr(unreal.PhyllotaxyFormation, d["phyllotaxy_formation"]),
    )
    # Read only under Whorled; harmless and explicit elsewhere.
    setp(phyllotaxy, "minimum_node_buds", int(d["node_buds"][0]))
    setp(phyllotaxy, "maximum_node_buds", int(d["node_buds"][1]))
    setp(
        phyllotaxy,
        "phyllotaxy_additional_angle",
        float(d["phyllotaxy_additional_angle"]),
    )
    setp(phyllotaxy, "phyllotaxy_offset", float(d["phyllotaxy_offset"]))
    setp(
        phyllotaxy,
        ("single_bud_tip", "b_single_bud_tip"),
        bool(d["single_bud_tip"]),
    )
    parametric.set_editor_property("phyllotaxy_settings", phyllotaxy)

    angles = parametric.get_editor_property("angle_settings")
    setp(angles, "axil_angle", float(d["axil_angle"]))
    setp(angles, "rotation", float(d["rotation"]))
    setp(angles, "randomize_axil_angle_minimum", float(d["randomize_axil_angle"][0]))
    setp(angles, "randomize_axil_angle_maximum", float(d["randomize_axil_angle"][1]))
    axil_ramp = angles.get_editor_property("axil_angle_ramp")
    axil_ramp.import_text(d["axil_angle_ramp"])
    setp(angles, "axil_angle_ramp", axil_ramp)
    parametric.set_editor_property("angle_settings", angles)

    scale = parametric.get_editor_property("scale_settings")
    setp(
        scale,
        "scale_ramp_basis",
        getattr(unreal.PVDistributionBasis, d["scale_ramp_basis"]),
    )
    setp(scale, "base_scale", float(d["base_scale"]))
    setp(scale, "branch_scale_impact", float(d["branch_scale_impact"]))
    setp(scale, "randomize_scale_minimum", float(d["randomize_scale"][0]))
    setp(scale, "randomize_scale_maximum", float(d["randomize_scale"][1]))
    ramp = scale.get_editor_property("scale_ramp")
    ramp.import_text(d["scale_ramp"])
    setp(scale, "scale_ramp", ramp)
    parametric.set_editor_property("scale_settings", scale)
    dist_settings.set_editor_property("parametric_settings", parametric)
    apply_conditions(dist_settings, d["conditions"])

    apply_vector_group(
        dist_settings, d["aim"], "aim_vector_settings", "aim_vectors",
        unreal.PVAimVectorSettings, unreal.PVAimVectorType,
        d["auto_align_end"],
    )
    apply_vector_group(
        dist_settings, d["face"], "face_vector_settings", "face_vectors",
        unreal.PVFaceVectorSettings, unreal.PVFaceVectorType,
        d["auto_align_end"],
    )
    # Random roll/pitch/yaw is applied last in ApplyVectorSettings, so it
    # perturbs the posed twig rather than the pre-pose frame.
    vectors = dist_settings.get_editor_property("vector_settings")
    rpy_group = vectors.get_editor_property("roll_pitch_yaw_settings")
    rpy_entries = []
    for j in d["jitter"]:
        rpy = unreal.PVRollPitchYawSettings()
        setp(rpy, "mode", getattr(unreal.PVRollPitchYawMode, j["mode"]))
        setp(rpy, "min_strength", -float(j["strength"]))
        setp(rpy, "max_strength", float(j["strength"]))
        setp(rpy, "random_seed", int(j["seed"]))
        rpy_entries.append(rpy)
    rpy_group.set_editor_property("roll_pitch_yaw", rpy_entries)
    vectors.set_editor_property("roll_pitch_yaw_settings", rpy_group)
    dist_settings.set_editor_property("vector_settings", vectors)

    # Read the gate back: a bound without its flag gates nothing, and a
    # dropped flag would look like a graph that simply places everywhere.
    fresh = dist_settings.get_editor_property("parametric_settings")
    fresh = fresh.get_editor_property("spacing_settings")
    for want, names in (
        (gen_start is not None, ("limit_start_generation", "b_limit_start_generation")),
        (gen_end is not None, ("limit_end_generation", "b_limit_end_generation")),
    ):
        got = None
        for n in names:
            try:
                got = bool(fresh.get_editor_property(n))
                break
            except Exception:
                continue
        if got != want:
            raise RuntimeError("generation gate %s read back %s" % (names[0], got))


built = []
for graph_spec in GRAPHS:
    try:
        built.append(build(graph_spec))
    except Exception:
        # a half-built graph makes growpy-pve-export wait forever (2026-11-16); leave none behind
        stale = "%s/%s" % (graph_spec["graph_folder"], graph_spec["graph_name"])
        if eal.does_asset_exist(stale):
            editors.close_all_editors_for_asset(eal.load_asset(stale))
            eal.delete_asset(stale)
            unreal.log_warning("[PVE] deleted half-built graph %s" % stale)
        raise

unreal.log("[PVE] built %d graph(s):" % len(built))
for path in built:
    unreal.log("[PVE]   %s" % path)
unreal.log("[PVE] each graph now needs one manual Export click in the editor.")
'''


def split_by_triangles(
    chains: Sequence[TreeChainSpec],
    instances_for: Callable[[TreeChainSpec], int],
    triangles_per_instance: float,
    cap: float,
) -> list[tuple[TreeChainSpec, ...]]:
    """Bin-pack chains into graphs under a predicted-triangle cap.

    ONE EXPORT CLICK IS ONE FAILURE UNIT. The click builds every chain in its
    graph and holds the whole result in memory until it finishes, and an export
    is only durable once its package is saved -- so a click that dies takes its
    whole graph with it. An autosave crash on a beech click carrying roughly
    378 M foliage triangles destroyed nine meshes after every one of them had
    already exported and logged.

    SPLIT ON PREDICTED TRIANGLES, NOT ON CHAIN COUNT. A fir foliage instance
    averages 23,292 triangles against a beech one's 13,456, so an equal number
    of chains packs 1.7x the geometry into a fir click.

    Largest first, first fit: an oversized tree takes a bin of its own rather
    than pushing a nearly full bin over.

    Args:
        chains: Chains to pack.
        instances_for: Predicted instance count for one chain. The offline
            distributor model and the tracked calibration both supply this;
            neither is imported here, so the packing stays testable.
        triangles_per_instance: Mean triangles per placed foliage instance,
            per species.
        cap: Predicted-triangle ceiling for one graph, i.e. for one click.

    Returns:
        Groups of chains, each a graph. Order within a group is the packing
        order, not the input order.
    """
    if cap <= 0:
        raise ValueError(f"cap must be positive, got {cap}")
    if triangles_per_instance <= 0:
        raise ValueError(
            f"triangles_per_instance must be positive, got {triangles_per_instance}"
        )

    weighted = sorted(
        ((c, instances_for(c) * triangles_per_instance) for c in chains),
        key=lambda pair: -pair[1],
    )

    bins: list[list[TreeChainSpec]] = []
    loads: list[float] = []
    for chain, triangles in weighted:
        if triangles > cap:
            # Cannot be split further -- a chain is one mesh. Its own bin keeps
            # it from taking anything else down with it, but the click is still
            # over the ceiling, so say so rather than let it look packed.
            logger.warning(
                "chain %s is predicted at %.0f M triangles, over the %.0f M cap: "
                "it gets a click of its own, but that click is still oversized. "
                "Lower its density, or accept the risk knowingly",
                chain.mesh_name,
                triangles / 1e6,
                cap / 1e6,
            )
            bins.append([chain])
            loads.append(triangles)
            continue
        for i, load in enumerate(loads):
            if load + triangles <= cap:
                bins[i].append(chain)
                loads[i] = load + triangles
                break
        else:
            bins.append([chain])
            loads.append(triangles)

    for i, load in enumerate(loads):
        logger.info(
            "  graph %d: %d chain(s), %.0f M predicted triangles",
            i + 1,
            len(bins[i]),
            load / 1e6,
        )
    return [tuple(group) for group in bins]


def write_coverage_manifest(
    output_dir: Path,
    graphs: Sequence[PVEGraphSpec],
    manifest_name: str = "pve_export_manifest.json",
    details: dict[str, dict] | None = None,
) -> Path:
    """List every mesh each graph is expected to export.

    Post-export consolidation (XRFF-420) otherwise has to guess what should
    exist. It also makes a lost click legible: after the autosave crash that
    destroyed nine meshes, nothing recorded what the click had been asked for.

    Densities travel with the names, because a mesh that exists is not
    necessarily a mesh built at the density intended. ``details`` adds what
    the plan knew per mesh (species, tree id, density source, predicted
    instances and leaf area, target) so the catalog rows can be written from
    the manifest alone.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / manifest_name
    details = details or {}
    payload = {
        "graphs": [
            {
                "graph_name": g.graph_name,
                "graph_asset": f"{g.graph_folder}/{g.graph_name}",
                "export_folder": g.export_folder,
                "bark_material": g.bark_material,
                "palette_meshes": list(g.palette_meshes),
                "nanite_shape_preservation": g.nanite_shape_preservation,
                "collision_generation": g.collision_generation,
                "static_export_folder": g.static_export_folder,
                "meshes": [
                    {
                        "mesh_name": c.mesh_name,
                        "asset": f"{g.export_folder}/{c.mesh_name}",
                        **(
                            {
                                "static_asset": (
                                    f"{g.static_export_folder}/"
                                    f"{static_twin_name(c.mesh_name)}"
                                )
                            }
                            if g.static_export_folder
                            else {}
                        ),
                        "growth_json": str(Path(c.growth_json)).replace("\\", "/"),
                        "branch_density": c.distributor.branch_density,
                        "relative_start": c.distributor.relative_start,
                        "base_scale": c.distributor.base_scale,
                        "randomize_scale": list(c.distributor.randomize_scale),
                        "randomize_axil_angle": list(
                            c.distributor.randomize_axil_angle
                        ),
                        "spacing_ramp": (
                            [list(k) for k in c.distributor.spacing_ramp]
                            if c.distributor.spacing_ramp is not None
                            else None
                        ),
                        "wind_settings": c.wind_settings,
                        "layers": len(c.layers),
                        "crown_base": (
                            c.crown_base.payload() if c.crown_base else None
                        ),
                        **details.get(c.mesh_name, {}),
                    }
                    for c in g.chains
                ],
            }
            for g in graphs
        ],
    }
    payload["expected_mesh_count"] = sum(len(g["meshes"]) for g in payload["graphs"])
    manifest_path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    logger.info(
        "Wrote PVE coverage manifest: %s (%d graph(s), %d mesh(es))",
        manifest_path,
        len(payload["graphs"]),
        payload["expected_mesh_count"],
    )
    return manifest_path


_RETUNE_TEMPLATE = '''\
"""GrowPy PVE density retune -- auto-generated, do not edit.

Sets branch_density on existing graphs IN PLACE. Never deletes and recreates a
graph asset: delete_asset + create_asset leaves the package pending-kill, then
get_mutable_pcg_graph() returns None on the recreated asset and the builder's
old recovery renamed it under a _b suffix -- which happened on 2026-09-11 and
2026-12-19 and left superseded graphs behind to be clicked by mistake. The
builder now refuses a graph name that is taken.

    growpy-ue-exec <this file> --restart-ram-limit 0
"""

import unreal

RETUNES = {retunes}

eal = unreal.EditorAssetLibrary
PV = "/Script/ProceduralVegetation."

applied, missing = [], []

for entry in RETUNES:
    graph_path = entry["graph_asset"]
    pve = eal.load_asset(graph_path)
    if pve is None:
        missing.append("graph not found: %s" % graph_path)
        continue

    inst = unreal.new_object(
        unreal.load_class(None, PV + "ProceduralVegetationInstance"))
    gi = inst.get_editor_property("graph_instance")
    gi.set_editor_property("procedural_vegetation", pve)
    graph = gi.get_mutable_pcg_graph()
    if graph is None:
        missing.append("graph %s has no mutable PCG graph" % graph_path)
        continue

    nodes = list(graph.get_editor_property("nodes"))

    # Find each export node by the mesh name it writes, then walk its input
    # edges back to the distributor that feeds it. Matching on mesh name is
    # what makes this safe: a graph holds one chain per tree and they are
    # otherwise identical in shape.
    wanted = dict((m["mesh_name"], m["branch_density"]) for m in entry["meshes"])
    seen = set()

    for node in nodes:
        settings = node.get_settings()
        if type(settings).__name__ != "PVExportSettings":
            continue
        # mesh_name lives on the NESTED export_settings struct, not on the node
        # settings. Reading it off the node raises, which would match zero
        # export nodes and fail every retune.
        try:
            export_struct = settings.get_editor_property("export_settings")
            name = str(export_struct.get_editor_property("mesh_name"))
        except Exception:
            continue
        if name not in wanted:
            continue

        # Walk upstream through every distributor: with chained layers the
        # one nearest the export is an apex/fill layer, and the density that
        # is being retuned belongs to the MAIN distributor, the one fed by the
        # mesh builder rather than by another distributor.
        distributor = None
        frontier, guard = [node], 0
        while frontier and guard < 64:
            guard += 1
            nxt = []
            found_upstream_dist = False
            for current in frontier:
                for pin in list(current.get_editor_property("input_pins") or []):
                    for edge in list(pin.get_editor_property("edges") or []):
                        other = edge.get_editor_property("input_pin")
                        upstream = other.get_editor_property("node") if other else None
                        if upstream is None:
                            continue
                        up_settings = upstream.get_settings()
                        if type(up_settings).__name__ == "PVFoliageDistributorSettings":
                            distributor = up_settings
                            found_upstream_dist = True
                            nxt = [upstream]
                            break
                        nxt.append(upstream)
                    if found_upstream_dist:
                        break
                if found_upstream_dist:
                    break
            if distributor is not None and not found_upstream_dist:
                break
            frontier = nxt

        if distributor is None:
            missing.append("no distributor upstream of %s" % name)
            continue

        # UE Python hands back structs BY VALUE. Setting a field on one of
        # these mutates a copy, so each level has to be assigned back up the
        # chain or the change is silently discarded -- and a read-back against
        # the same copy would still report success. Re-read from the node after
        # writing, which is the only check that proves anything.
        parametric = distributor.get_editor_property("parametric_settings")
        spacing = parametric.get_editor_property("spacing_settings")
        before = spacing.get_editor_property("branch_density")
        spacing.set_editor_property("branch_density", int(wanted[name]))
        parametric.set_editor_property("spacing_settings", spacing)
        distributor.set_editor_property("parametric_settings", parametric)

        fresh = (distributor.get_editor_property("parametric_settings")
                 .get_editor_property("spacing_settings")
                 .get_editor_property("branch_density"))
        if int(fresh) != int(wanted[name]):
            missing.append("%s density did not take: wanted %s, read %s"
                           % (name, wanted[name], fresh))
            continue
        applied.append("%s %s -> %s" % (name, before, fresh))
        seen.add(name)

    for name in wanted:
        if name not in seen:
            missing.append("no export node named %s in %s" % (name, graph_path))

    eal.save_asset(graph_path, only_if_is_dirty=False)

print("")
for line in applied:
    print("retuned: %s" % line)
for line in missing:
    print("FAIL: %s" % line)
if missing:
    raise RuntimeError("%d retune problem(s) -- see above" % len(missing))
print("OK: retuned %d chain(s) in place" % len(applied))
'''


def generate_pve_retune_script(
    output_dir: Path,
    graphs: Sequence[PVEGraphSpec],
    script_name: str = "growpy_pve_retune.py",
) -> Path:
    """Write a UE script that sets densities on existing graphs, in place.

    Use this rather than re-authoring a graph whenever only a density changed.
    Re-authoring means deleting the asset, and a deleted-then-recreated PVE
    graph comes back with ``get_mutable_pcg_graph() == None``; the builder then
    retries under a ``_b`` suffix and leaves the superseded graph behind to be
    clicked by mistake.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    script_path = output_dir / script_name
    retunes = [
        {
            "graph_asset": f"{g.graph_folder}/{g.graph_name}",
            "meshes": [
                {
                    "mesh_name": c.mesh_name,
                    "branch_density": c.distributor.branch_density,
                }
                for c in g.chains
            ],
        }
        for g in graphs
    ]
    script_path.write_text(
        _RETUNE_TEMPLATE.format(retunes=retunes), encoding="utf-8"
    )
    logger.info(
        "Generated PVE retune script: %s (%d graph(s), %d chain(s))",
        script_path,
        len(graphs),
        sum(len(g.chains) for g in graphs),
    )
    return script_path


def generate_pve_graph_builder_script(
    output_dir: Path,
    graphs: list[PVEGraphSpec],
    script_name: str = "growpy_pve_graphs.py",
) -> Path:
    """Write a UE Python script that authors ``graphs`` in the open editor.

    Args:
        output_dir: Directory to write the script into; created if absent.
        graphs: Graph specifications, one asset each.
        script_name: File name for the generated script.

    Returns:
        Path to the written script, ready for ``growpy-ue-exec``.

    Raises:
        ValueError: If ``graphs`` is empty or two graphs share a name.
    """
    if not graphs:
        raise ValueError("no graphs to build")
    names = [g.graph_name for g in graphs]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise ValueError(f"duplicate graph names: {sorted(dupes)}")

    output_dir.mkdir(parents=True, exist_ok=True)
    script_path = output_dir / script_name
    payload = [_graph_payload(g) for g in graphs]
    script_path.write_text(_SCRIPT_TEMPLATE.format(graphs=payload), encoding="utf-8")
    logger.info(
        "Generated PVE graph builder script: %s (%d graph(s), %d chain(s))",
        script_path,
        len(graphs),
        sum(len(g.chains) for g in graphs),
    )
    return script_path
