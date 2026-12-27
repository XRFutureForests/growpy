"""
Growth Data JSON exporter for PVE's Growth Data JSON Importer node (UE 5.8).

Bypasses the deprecated Preset Loader and the full Megaplants-style recipe
(``pve_grove_mapper.generate_pve_from_grove``) entirely, and feeds
``UPVGrowthDataJsonImporterSettings`` -- which reads a growth JSON straight from
a file path, needs no data asset and no ``Update Data Asset`` button, and is
fully Python-drivable. Export is then the only manual click in the whole route.

VALIDATED END TO END 2026-09-09 against a live UE 5.8 editor (this is the
validation the previous docstring said was still outstanding). Height survives
to +0.4 % and the trunk radius passes through the mesher untouched.

--------------------------------------------------------------------------
WHAT THE IMPORTER ACTUALLY REQUIRES
--------------------------------------------------------------------------
``PVJSONHelper::LoadGrowthDataJsonToCollection()`` validates only six paths, but
that list is badly misleading: ``PV::Utilities::IsValidGrowthData`` -- the gate
that rejects bad data on the *data-asset* path -- is NOT applied by the importer
node. So a file that satisfies the six paths and nothing else is not rejected;
it reaches the mesher and **crashes the editor on an assert**. Six editor
crashes were paid for establishing the real contract. Everything emitted below
is required by ``FPointFacade::IsValid`` / ``FBranchFacade::IsValid``, by a
checked ``GetAttribute()`` call site, or by a hard width assert.

Descriptor rules, all three of which cost a crash:

* ``size`` is the TUPLE WIDTH, not the array length. ``FillAttributes`` branches
  only on 1 and 3; any other value silently drops the attribute. ``values`` is a
  flat list of numbers either way -- ``size`` only sets the stride.
* ``isArray`` must match the C++ type. ``parents``/``children``/``Points`` are
  ``TArray<int32>``, so ``parents`` needs ``isArray: true`` even though a branch
  has exactly one parent.
* Fixed-width structured attributes are read through a CONST view, and
  ``TFixedSizeArrayHelper``'s const overload does NOT pad a short array -- it
  discards it and returns all-zero DefaultData. A short ``budLateralMeristem``
  is therefore not "partly filled", it is ZERO RADIUS.

--------------------------------------------------------------------------
UP AXIS -- Grove is Z-up, the JSON must be Y-up, so we DO pre-swap
--------------------------------------------------------------------------
The loader does ``FVector3f(P[0], P[2], P[1]) * 100``, i.e.

    UE X = json[0]      UE Y = json[2]      UE Z (UP) = json[1]

so the height must sit at json index **1**. Grove is Z-up and puts height at
index 2, so writing Grove's native order unconverted lands the height in UE's Y
and the tree falls on its side. This module's previous docstring claimed the
opposite and left positions unconverted; that was wrong. Every size-3 attribute
gets the same swap on load, so ``budDirection`` is pre-swapped too.

Positions are in METRES (the ``* 100`` is the m->cm conversion).

--------------------------------------------------------------------------
RADIUS, AND WHY IT IS DIVIDED BY A PROFILE MEAN
--------------------------------------------------------------------------
``Scale[i] = budLateralMeristem[i][0] * 100`` -- element 0 is the point radius
in metres -- and with the four BranchRadius knobs at their defaults
(``DaVinciRuleStrength`` 0, ``MinRadius`` 0, empty ``GenerationRamps`` and
``GenerationScales``) it reaches the mesh untouched.

But it becomes the cross-section's MAXIMUM radius, not its mean. A PVE trunk
profile is 100 radial multipliers that always peak at exactly 1.0 and carve
inward from there, so a tape-measured DBH on the export reads
``mean(profile)`` times the radius asked for. Measured on two independent
skeletons: 0.775 (synthetic trunk) and 0.784-0.793 (Epic's Beech_01), against
``plantProfile_2``'s own mean of 0.7795.

``profile_mean`` divides that out, so the exported trunk carries the measured
DBH whatever profile is chosen and profile choice stays purely cosmetic.
Epic's ten profiles have means 0.599-0.822 -- a 37 % swing, larger than any
other knob found -- so this is not optional if DBH is to mean anything.
Pass 1.0 to disable.

--------------------------------------------------------------------------
DECIMATION -- why the raw skeleton is unusable here
--------------------------------------------------------------------------
Grove's skeleton is far denser than anything PVE is meant to consume. A
26-cycle beech gives **275,818 points across 46,515 branches** (a 394 MB JSON),
against Epic's own Beech_01 at 5,145 points / 195 branches. The point SPACING is
fine -- 0.067 m along the trunk, finer than Beech_01's 0.072 m -- the problem is
branch COUNT: ~5.9 points per branch means most are twig-scale stubs.

That matters beyond file size. Foliage density is set per branch
(``BranchDensity``), so 46,515 branches against a Forrester target of ~13,400
instances would need a density below 1, which the knob cannot express.

``min_branch_radius_fraction`` drops every branch whose thickest point is below
that fraction of the TRUNK'S BASE RADIUS, together with its whole subtree, then
renumbers the hierarchy. It is a PVE-route concern only and touches neither the
USD route nor Grove's config, so the calibration Path A owns is unaffected.

The threshold is relative for a reason. An absolute one is applied in emitted
units, i.e. after ``radial_scale``, so it means different things on different
trees: 0.030 m is 16 % of an uncalibrated trunk but 45 % of a calibrated one,
and on a calibrated h15m beech it left **62 branches over 2 generations** where
Epic's reference tree has 6 -- the entire crown hierarchy gone.

Measured across 9 beeches (3 surround radii x 3 height stages), fraction 0.06
holds **5-6 generations on every one**, at 321-1,978 branches:

    r05  h05 321 br / 5 gen    h10 755 / 5    h15  791 / 5
    r10  h05 376 br / 5 gen    h10 1102 / 5   h15 1426 / 5
    r20  h05 379 br / 6 gen    h10 1120 / 6   h15 1978 / 6

Note growpy's branch counts are not comparable to Epic's: Grove splits branches
much more finely (~10 points per branch at full resolution against Beech_01's
26.4), so a Grove "branch" is a shorter segment. Generations preserved is the
meaningful measure, not branch count.
"""

import json
import logging
import math
from pathlib import Path
from typing import Any

from .pve_grove_mapper import (
    _calculate_branch_parents_from_skeleton,
    _calculate_bud_directions,
)
from .pve_hierarchy_builder import build_hierarchy_arrays

logger = logging.getLogger(__name__)

# Widths of the fixed-size structured point attributes. A value shorter than
# these is discarded wholesale by the const view, not padded.
_BUD_DIRECTION_FLOATS = 18  # 6 vectors: Apical Axillary LightOptimal
#                             LightSubOptimal GuideCurve UpVector
_MERISTEM_FLOATS = 7  # LateralMeristem Multiplier Inactive Davinci
#                       ParentDot RootDistance Degredation
_HORMONE_FLOATS = 6  # Apical Axillary AxillaryInhibition Radical
#                      Ethylene Cytokinin
_LIGHT_FLOATS = 4  # Availible Resource Branch Collision
_DEVELOPMENT_INTS = 6  # Generation BudAge BranchAge AgeSenescense
#                        LightSenescense RelativeBudAge
_STATUS_INTS = 10  # ApicalMeristem Codominant Axillary Seed Dormant Triggered
#                    NumTriggered Inactive BrokenTip Broken


def _attr(type_: str, size: int, is_array: bool, values: list) -> dict:
    return {"isArray": is_array, "size": size, "type": type_, "values": values}


def _swap_zup_to_yup(vec: list[float]) -> list[float]:
    """Grove (x, y, z_up) -> JSON (x, z_up, y), so the loader lands height in UE Z."""
    return [vec[0], vec[2], vec[1]]


def _swap_flat_vectors(flat: list[float]) -> list[float]:
    """Apply the Z-up->Y-up swap to every 3-tuple in a flattened vector list."""
    out: list[float] = []
    for i in range(0, len(flat) - 2, 3):
        out.extend((flat[i], flat[i + 2], flat[i + 1]))
    return out


def _empty_growth_data() -> dict:
    """Same shape as a populated file, so downstream schema checks still hold."""
    return {
        "points": {
            "positions": [],
            "attributes": {
                "budDirection": _attr("float", 3, True, []),
                "budLateralMeristem": _attr("float", 1, True, []),
                "budHormoneLevels": _attr("float", 1, True, []),
                "budLightDetected": _attr("float", 1, True, []),
                "budDevelopment": _attr("int", 1, True, []),
                "budStatus": _attr("int", 1, True, []),
                "budNumber": _attr("int", 1, False, []),
                "plantGradient": _attr("float", 1, False, []),
                "LOD_hullGradient": _attr("float", 1, False, []),
                "LOD_mainTrunkGradient": _attr("float", 1, False, []),
                "LOD_groundGradient": _attr("float", 1, False, []),
                "LOD_totalPscaleGradient": _attr("float", 1, False, []),
            },
        },
        "primitives": {
            "points": [],
            "attributes": {
                "parents": _attr("int", 1, True, []),
                "children": _attr("int", 1, True, []),
                "branchNumber": _attr("int", 1, False, []),
                "branchSourceBudNumber": _attr("int", 1, False, []),
                "branchParentNumber": _attr("int", 1, False, []),
                "branchHierarchyNumber": _attr("int", 1, False, []),
                "plantNumber": _attr("int", 1, False, []),
            },
        },
    }


def _ancestor_chains(
    parent_of: list[int], num_branches: int
) -> list[list[int]]:
    """``parents`` is the ancestor CHAIN of branchNumbers starting at 0.

    Beech_01 has ``[0]`` for the trunk and ``[0, 1]`` for a child of it -- not
    the immediate parent, which is what this module used to emit.
    ``branchParentNumber`` carries the immediate parent instead.
    """
    chains: list[list[int]] = []
    for b in range(num_branches):
        chain: list[int] = []
        seen: set[int] = set()
        cur = b
        # Grove marks a root by self-reference; stop there and on any cycle.
        while cur not in seen:
            seen.add(cur)
            nxt = parent_of[cur] if cur < len(parent_of) else cur
            if nxt == cur or nxt < 0 or nxt >= num_branches:
                break
            chain.append(nxt + 1)  # branchNumber is 1-based
            cur = nxt
        chains.append([0] + list(reversed(chain)))
    return chains


def _length_from_root(
    positions: list[list[float]],
    branch_points: list[list[int]],
    parent_of: list[int],
    hierarchy: list[int],
) -> list[float]:
    """Cumulative PATH length from the tree base to each point, in metres.

    This lands in ``budLateralMeristem[5]`` (RootDistance), which
    ``AddGrowthMissingData`` copies into ``lengthFromRoot`` -- and PVE derives
    BRANCH LENGTH from that attribute, not from geometry:

        ComputeBranchLengths(PointLengthFromRootAttribute, BranchPointsAttribute)

    So it also decides how many foliage instances a branch gets
    (``LoopNumber = BranchDensity * branchLength / maxBranchLength``) and, via
    ``FindPointByNormalizedLengthFromRoot``, WHERE along the branch they sit.

    Writing the point's HEIGHT here instead -- as this exporter first did --
    makes every horizontal branch read as near-zero length, so it floors to one
    instance. Measured: 506 instances against a predicted 1,521 on a beech.
    """
    n = len(positions)
    lfr = [0.0] * n
    done = [False] * n

    def dist(a: int, b: int) -> float:
        pa, pb = positions[a], positions[b]
        return (
            (pa[0] - pb[0]) ** 2 + (pa[1] - pb[1]) ** 2 + (pa[2] - pb[2]) ** 2
        ) ** 0.5

    # Root-first, so a parent's values exist before its children need them.
    for bi in sorted(range(len(branch_points)), key=lambda b: hierarchy[b]):
        pts = branch_points[bi]
        if not pts:
            continue
        start = 0.0
        first = pts[0]
        if done[first]:
            # Shared junction point: continue from the value already assigned.
            start = lfr[first]
        else:
            par = parent_of[bi] if bi < len(parent_of) else bi
            if par != bi and 0 <= par < len(branch_points) and branch_points[par]:
                # Branch does not share the junction, so attach to the nearest
                # parent point that already has a value.
                best, best_d = None, None
                for q in branch_points[par]:
                    if not done[q]:
                        continue
                    dq = dist(first, q)
                    if best_d is None or dq < best_d:
                        best, best_d = q, dq
                if best is not None:
                    start = lfr[best] + best_d
        lfr[first] = start
        done[first] = True
        for prev, cur in zip(pts, pts[1:]):
            lfr[cur] = lfr[prev] + dist(prev, cur)
            done[cur] = True
    return lfr


def _trunk_base_radius(data: dict) -> float:
    """Thickest emitted radius on the trunk (branch 0). 0.0 if unavailable."""
    prims = data["primitives"]["points"]
    if not prims:
        return 0.0
    blm = data["points"]["attributes"]["budLateralMeristem"]["values"]
    best = 0.0
    for pi in prims[0]:
        if 0 <= pi < len(blm) and blm[pi]:
            best = max(best, float(blm[pi][0]))
    return best


def _decimate_growth_data(data: dict, min_branch_radius: float) -> dict:
    """Drop branches thinner than ``min_branch_radius`` and renumber.

    Operates on the finished JSON rather than on the skeleton, so every derived
    attribute (bud directions, ancestor chains, gradients) is already computed
    and this stays pure filter-and-renumber -- far harder to get subtly wrong
    than recomputing the hierarchy on a mutated skeleton.

    A branch survives only if its thickest point reaches the threshold AND every
    ancestor survives, so what remains is always connected. The trunk is kept
    unconditionally.
    """
    prims = data["primitives"]
    pts = data["points"]
    branch_points = prims["points"]
    num_branches = len(branch_points)
    if num_branches == 0 or min_branch_radius <= 0.0:
        return data

    blm = pts["attributes"]["budLateralMeristem"]["values"]

    def thickest(bi):
        best = 0.0
        for pi in branch_points[bi]:
            if 0 <= pi < len(blm) and blm[pi]:
                best = max(best, float(blm[pi][0]))
        return best

    return _keep_branches(
        data,
        lambda bi: thickest(bi) >= min_branch_radius,
        f"decimated at min_branch_radius={min_branch_radius:.4f} m",
    )


def _prune_below_height(data: dict, cut_height_m: float) -> dict:
    """Drop every side branch attached below ``cut_height_m`` (XRFF-476).

    Grove's Surround shell self-prunes a conifer's lower crown but leaves the
    short dead branches in the skeleton; PVE's distributor has no height gate
    and foliates every one of them, so 20-35 % of a spruce's or pine's
    instances sat below the crown base the USD twigs measure. The height is
    the branch's ATTACHMENT (its first point, JSON y = up, metres); a branch
    that starts below the cut goes with its whole subtree, the trunk never
    does. A pure post-process like :func:`_decimate_growth_data`, so it can
    be re-applied to an emitted JSON without a regrow.
    """
    prims = data["primitives"]
    branch_points = prims["points"]
    if not branch_points or cut_height_m <= 0.0:
        return data
    positions = data["points"]["positions"]
    parent_no = prims["attributes"]["branchParentNumber"]["values"]

    def attached_above(bi):
        pts = branch_points[bi]
        if parent_no[bi] == 0 or not pts:
            return True
        return positions[pts[0]][1] >= cut_height_m

    return _keep_branches(
        data, attached_above, f"pruned below {cut_height_m:.2f} m"
    )


def prune_subtrees_below_height(data: dict, cut_height_m: float) -> dict:
    """Drop every side branch whose WHOLE subtree lies below ``cut_height_m``.

    The attachment rule of :func:`_prune_below_height` is wrong for a forking
    species: Grove hands a beech's entire crown to "side branches" that attach
    to the trunk at 1.4-5 m and reach the top, so cutting by attachment height
    takes the crown with the stubs (r07_h15m would lose 56 % of its points at
    0.4 x height). This keeps any branch that reaches above the line and
    removes only what stays under it -- the epicormic stubs and low forks a
    stand-grown tree has shed. The trunk never goes. Same filter-and-renumber
    post-process, so an emitted JSON can be pruned without a regrow; the plan
    applies it beside a species' ``crown_floor`` so the skeleton and the
    foliage gate draw the same line.
    """
    prims = data["primitives"]
    branch_points = prims["points"]
    if not branch_points or cut_height_m <= 0.0:
        return data
    positions = data["points"]["positions"]
    parent_no = prims["attributes"]["branchParentNumber"]["values"]
    children: dict[int, list[int]] = {}
    for bi, par in enumerate(parent_no):
        if par:
            children.setdefault(par - 1, []).append(bi)

    top: dict[int, float] = {}

    def subtree_top(bi):
        if bi in top:
            return top[bi]
        # Iterative: a beech skeleton nests deeper than the recursion limit.
        stack = [bi]
        order = []
        while stack:
            b = stack.pop()
            order.append(b)
            stack.extend(children.get(b, []))
        for b in reversed(order):
            own = max((positions[p][1] for p in branch_points[b]), default=-math.inf)
            top[b] = max([own] + [top[c] for c in children.get(b, [])])
        return top[bi]

    def reaches_above(bi):
        if parent_no[bi] == 0:
            return True
        return subtree_top(bi) >= cut_height_m

    return _keep_branches(
        data, reaches_above, f"pruned subtrees below {cut_height_m:.2f} m"
    )


def _keep_branches(data: dict, survives, why: str) -> dict:
    """Filter-and-renumber: keep the branches ``survives(bi)`` accepts whose
    ancestors all survived, then rebuild the point arrays and the hierarchy
    attributes so what remains is connected."""
    prims = data["primitives"]
    pts = data["points"]
    branch_points = prims["points"]
    num_branches = len(branch_points)
    parent_no = prims["attributes"]["branchParentNumber"]["values"]
    hier = prims["attributes"]["branchHierarchyNumber"]["values"]

    # Root-first, so an ancestor's verdict is always already known.
    keep = [False] * num_branches
    for bi in sorted(range(num_branches), key=lambda b: hier[b]):
        if not survives(bi):
            continue
        par = parent_no[bi]            # 1-based; 0 means no parent (trunk)
        keep[bi] = True if par == 0 else keep[par - 1]
    if not any(keep):
        keep[0] = True                 # never return an empty tree

    kept = [b for b in range(num_branches) if keep[b]]
    new_of_branch = {b: i for i, b in enumerate(kept)}

    seen = set()
    kept_points = []
    for b in kept:
        for pi in branch_points[b]:
            if pi not in seen:
                seen.add(pi)
                kept_points.append(pi)
    new_of_point = {pi: i for i, pi in enumerate(kept_points)}

    def take(seq, idx):
        return [seq[i] for i in idx]

    out_points = {
        "positions": take(pts["positions"], kept_points),
        "attributes": {
            k: dict(v, values=take(v["values"], kept_points))
            for k, v in pts["attributes"].items()
        },
    }

    def renumber(old_1based):
        """Old 1-based branchNumber -> new one; 0 if that branch was dropped."""
        if old_1based <= 0:
            return 0
        ob = old_1based - 1
        return new_of_branch[ob] + 1 if ob in new_of_branch else 0

    new_parents, new_children, new_parent_no, new_hier = [], [], [], []
    for b in kept:
        chain = [c for c in (renumber(x) for x in prims["attributes"]["parents"]["values"][b]) if c]
        new_parents.append([0] + chain)
        new_children.append(
            [c for c in (renumber(x) for x in prims["attributes"]["children"]["values"][b]) if c]
        )
        new_parent_no.append(renumber(parent_no[b]))
        new_hier.append(len(new_parents[-1]))

    n = len(kept)
    out_prims = {
        "points": [[new_of_point[pi] for pi in branch_points[b]] for b in kept],
        "attributes": {
            "parents": _attr("int", 1, True, new_parents),
            "children": _attr("int", 1, True, new_children),
            "branchNumber": _attr("int", 1, False, list(range(1, n + 1))),
            "branchSourceBudNumber": _attr("int", 1, False, [0] * n),
            "branchParentNumber": _attr("int", 1, False, new_parent_no),
            "branchHierarchyNumber": _attr("int", 1, False, new_hier),
            "plantNumber": _attr("int", 1, False, [1] * n),
        },
    }

    logger.info(
        "%s: %d -> %d branches, %d -> %d points",
        why, num_branches, n, len(pts["positions"]), len(kept_points),
    )
    return {"points": out_points, "primitives": out_prims}


def _resample_growth_data(data: dict, min_point_spacing: float) -> dict:
    """Thin the points ALONG every branch to at least ``min_point_spacing``.

    Points in this JSON become bones in the skeletal mesh PVE exports, and
    Grove samples a node every internode -- 0.063 m on a beech, 0.11 m on an
    oak -- so a beech carries 2-3x the bones of an oak with the same branch
    count (beech r16_h15m at fraction 0.02: 6,866 branches, 82,408 points; UE
    would not open it, XRFF-471). Branch COUNT is the look and is set by the
    decimation above; point count is only the weight, and this is the knob
    for it. ``skeleton_length`` in quality.toml is NOT: that tags bones for
    the USD skeletal mesh (``tag_bone_id``) and never touches
    ``skeleton.points``, which is what this file is built from.

    Pure post-process on the finished JSON, like the decimation: no branch is
    dropped and no attribute is recomputed, points are filtered and
    renumbered. Every branch keeps its root and its tip, and every point a
    child branch attaches to (a child's first point is shared with the
    parent's list) is kept so no child is left hanging off a chord. Between
    those, an interior point is kept once the path length since the last kept
    point reaches the spacing. ``lengthFromRoot`` keeps the original arc
    length, which PVE reads as branch length.
    """
    prims = data["primitives"]
    pts = data["points"]
    branch_points = prims["points"]
    if not branch_points or min_point_spacing <= 0.0:
        return data

    positions = pts["positions"]
    parent_no = prims["attributes"]["branchParentNumber"]["values"]
    anchors = {
        bp[0] for b, bp in enumerate(branch_points) if bp and parent_no[b] != 0
    }

    def dist(a, b):
        return sum((x - y) ** 2 for x, y in zip(a, b, strict=True)) ** 0.5

    thinned = []
    for bp in branch_points:
        if len(bp) <= 2:
            thinned.append(list(bp))
            continue
        kept = [bp[0]]
        since_kept = 0.0
        for i in range(1, len(bp) - 1):
            since_kept += dist(positions[bp[i - 1]], positions[bp[i]])
            if bp[i] in anchors or since_kept >= min_point_spacing:
                kept.append(bp[i])
                since_kept = 0.0
        kept.append(bp[-1])
        thinned.append(kept)

    seen = set()
    kept_points = []
    for bp in thinned:
        for pi in bp:
            if pi not in seen:
                seen.add(pi)
                kept_points.append(pi)
    if len(kept_points) == len(positions):
        return data
    new_of_point = {pi: i for i, pi in enumerate(kept_points)}

    def take(seq, idx):
        return [seq[i] for i in idx]

    out_points = {
        "positions": take(positions, kept_points),
        "attributes": {
            k: dict(v, values=take(v["values"], kept_points))
            for k, v in pts["attributes"].items()
        },
    }
    out_prims = {
        "points": [[new_of_point[pi] for pi in bp] for bp in thinned],
        "attributes": prims["attributes"],
    }
    logger.info(
        "resampled at min_point_spacing=%.3f m: %d -> %d points on %d branches",
        min_point_spacing, len(positions), len(kept_points), len(branch_points),
    )
    return {"points": out_points, "primitives": out_prims}


def _densify_trunk_base(data: dict, heights: list[float], tol: float = 0.03) -> dict:
    """Insert trunk points at ``heights`` (m above the trunk base) it lacks (in place).

    Each new point sits on the trunk segment that spans its height, every
    per-point attribute interpolated from the segment's ends (floats linearly,
    ints from the lower end). It is placed right after the lower end, and every
    primitive's point indices are shifted, so each branch's points stay
    contiguous and in order. Only ``primitives.points`` holds point indices.
    """
    prims = data["primitives"]["points"]
    pos = data["points"]["positions"]
    trunk = prims[0]
    base = pos[trunk[0]][1]
    th = [pos[i][1] - base for i in trunk]
    inserts: dict[int, list[tuple[float, int]]] = {}  # lower end -> [(t, upper end)]
    for h in heights:
        if any(abs(x - h) < tol for x in th):
            continue
        for k in range(len(trunk) - 1):
            if th[k] < h < th[k + 1]:
                t = (h - th[k]) / (th[k + 1] - th[k])
                inserts.setdefault(trunk[k], []).append((t, trunk[k + 1]))
                break
    if not inserts:
        return data
    attrs = data["points"]["attributes"]

    def lerp(a, b, t, is_int):
        if isinstance(a, list):
            return [lerp(x, y, t, is_int) for x, y in zip(a, b, strict=True)]
        # by the attribute's declared type: JSON writes a whole float (0.0) as an int
        return a if is_int else a + (b - a) * t

    new_index, positions = {}, []
    values = {name: [] for name in attrs}
    for i in range(len(pos)):
        new_index[i] = len(positions)
        positions.append(pos[i])
        for name, a in attrs.items():
            values[name].append(a["values"][i])
        for t, j in sorted(inserts.get(i, [])):
            positions.append(lerp(pos[i], pos[j], t, False))
            for name, a in attrs.items():
                v = a["values"]
                values[name].append(lerp(v[i], v[j], t, a.get("type") == "int"))
    data["points"]["positions"] = positions
    for name, a in attrs.items():
        a["values"] = values[name]
    for p, line in enumerate(prims):
        out = []
        for i in line:
            out.append(new_index[i])
            if p == 0:  # new points join the trunk right after their lower end
                out += [new_index[i] + 1 + n for n in range(len(inserts.get(i, [])))]
        prims[p] = out
    return data


def _apply_base_flare(
    data: dict, rows: list[tuple[float, float, float]], profile_mean: float
) -> dict:
    """Widen the trunk below 1.3 m by the species' butt swell (in place).

    ``rows`` are ``(dbh_cm, h_m, ratio)``: d(h)/DBH from the TapeS taper models
    (``config/base_flare_targets.csv``). The tree's own DBH, read off the trunk
    as ``tree_stats`` does, picks the curve, linearly between tabled DBHs and
    clamped at the ends. Grove's skeleton carries no flare (0 m reads 1.004 x
    the 1.3 m radius, E147), and PVE meshes one radius per point, so this is
    the only flare the PVE path gets.

    Runs on the finished JSON, after decimation and resampling: the decimation
    cut is a fraction of the trunk base radius, so flaring first would drop
    branches. The last trunk point at or below 1.3 m keeps its radius, so the
    mesh segment that crosses 1.3 m, and with it the DBH, is unchanged. The
    trunk usually keeps only 0 m and ~1 m below 1.3 m, so a flare on those two
    points meshes as a straight cone (E147 board 2026-11-30); trunk points are
    first inserted at the table's knot heights (:func:`_densify_trunk_base`).
    """
    import numpy as np

    trunk = data["primitives"]["points"][0] if data["primitives"]["points"] else []
    if len(trunk) < 2 or not rows:
        return data
    _densify_trunk_base(data, sorted({hh for _, hh, _ in rows if 0.0 < hh < 1.3}))
    trunk = data["primitives"]["points"][0]
    pos = data["points"]["positions"]
    meristem = data["points"]["attributes"]["budLateralMeristem"]["values"]
    by_h = sorted(trunk, key=lambda i: pos[i][1])
    base = pos[by_h[0]][1]
    h = [pos[i][1] - base for i in by_h]
    r = [meristem[i][0] for i in by_h]
    dbh_cm = 2.0 * float(np.interp(1.3, h, r)) * profile_mean * 100.0

    dbhs = sorted({d for d, _, _ in rows})
    curves = []
    for d in dbhs:
        knots = sorted((hh, rr) for dd, hh, rr in rows if dd == d)
        curves.append(([k[0] for k in knots], [k[1] for k in knots]))

    below = [i for i, hi in zip(by_h, h, strict=True) if hi <= 1.3]
    for i in below[:-1]:
        hi = pos[i][1] - base
        at_dbh = [float(np.interp(hi, hk, rk)) for hk, rk in curves]
        meristem[i][0] *= float(np.interp(dbh_cm, dbhs, at_dbh))
    return data


def straighten_trunk_base(data: dict, height_m: float) -> dict:
    """Stand the trunk upright below ``height_m`` (in place, E321 / OD-151).

    Every point of the tree moves sideways by the trunk's offset from its own
    base at that point's height, held constant above ``height_m``, so the crown
    keeps its shape. A labelled fallback: the silver birch stem bends under its
    own twig load in Grove's first growth, and that cause stays in the growth.
    """
    import numpy as np

    pos = data["points"]["positions"]
    trunk = []
    for i in data["primitives"]["points"][0]:
        if not trunk or pos[i][1] > pos[trunk[-1]][1]:  # np.interp needs rising y
            trunk.append(i)
    y = [pos[i][1] for i in trunk]
    at = np.minimum([p[1] for p in pos], height_m)
    dx, dz = (np.interp(at, y, [pos[i][k] - pos[trunk[0]][k] for i in trunk]) for k in (0, 2))
    data["points"]["positions"] = [
        [p[0] - float(a), p[1], p[2] - float(b)]
        for p, a, b in zip(pos, dx, dz, strict=True)
    ]
    return data


def derive_engine_attributes(data: dict) -> dict:
    """Fill the per-point attributes PVE's hormone-based distributors read, as the
    engine computes them (in place; returns ``data``).

    ``build_growth_data_json`` writes ``budHormoneLevels`` / ``budLightDetected`` /
    ``budDevelopment`` / ``budStatus`` / ``plantGradient`` as constants, which suits
    the parametric distributors but starves the hormone-based ones:
    ``PVHormoneDistributionHelper`` keeps only points whose ``Ethylene <=
    threshold`` and normalises the plant / branch gradient over them, so with
    Ethylene = 1 everywhere nothing is placed (E136 step 2: Epic's spruce tail
    placed 0 ``Branch_`` and 0 ``Branch_Hanging`` on an imported Grove skeleton,
    against 10 / 71 on the native tree at h10). The JSON importer never recomputes
    these (``AddGrowthMissingData`` fills only scales, lengths and hierarchy
    numbers), so this does what
    ``PV::AttributesHelper::RecomputeAllGrowthDataAttributes`` does on the branch-
    hierarchy import path, from the same formulas (UE 5.8
    ``PVAttributesHelper.cpp``):

    * ``plantGradient`` (ComputePointPlantGradient): trunk base 1; along every
      branch a straight lerp to 0 at its tip; a side branch starts from the gradient
      of its attach point;

    * ``budHormoneLevels`` (ComputeBudHormoneLevels), order Apical, Axillary,
      AxillaryInhibition, Radical, Ethylene, Cytokinin: ``[1, 0.35 + 0.65 * (1 - g),
      0, 0, g, 0]``;

    * ``budDevelopment`` (ComputeBudDevelopment), order Generation, BudAge,
      BranchAge, AgeSenescence, LightSenescence, RelativeBudAge: BudAge = round(1 +
      g * (longest branch in points - 1)), BranchAge = the BudAge of the branch's
      first own point; Generation is kept;

    * ``budStatus`` (ComputeBudStatus): tip = apical meristem, dormant; plant root =
      axillary seed; a point with child branches = axillary with ``NumTriggered`` =
      child count; everything else triggered + inactive;

    * ``budLightDetected`` order Availible, Resource, Branch, Collision: a PROXY
      (the engine's estimate needs hull and ground gradients): Availible rises with
      height from 0.3 to 1.0, Branch = mean of the branch's points. No tail
      distributor of the spruce graph activates the light condition.

    Apply it to the FINAL skeleton, after decimation and resampling: the gradient
    lerps over the points a branch has left.
    """
    from .pve_distributor_model import _walk_order

    def flat(v):
        return v[0] if isinstance(v, list) else v

    pts_attr = data["points"]["attributes"]
    positions = data["points"]["positions"]
    n = len(positions)
    prim = data["primitives"]
    branches = prim["points"]
    number = [flat(v) for v in prim["attributes"]["branchNumber"]["values"]]
    parent = [flat(v) for v in prim["attributes"]["branchParentNumber"]["values"]]
    order, roots = _walk_order(parent, number)
    root_set = set(roots)

    g = [0.0] * n
    for b in order:
        pts = branches[b]
        if not pts:
            continue
        base = 1.0 if b in root_set else g[pts[0]]
        for i in range(0 if b in root_set else 1, len(pts)):
            alpha = i / (len(pts) - 1) if len(pts) > 1 else 0.0
            g[pts[i]] = base * (1.0 - alpha)

    max_age = max((len(p) for p in branches), default=1)
    age = [1] * n
    old_dev = pts_attr.get("budDevelopment", {}).get("values")
    gen = [row[0] for row in old_dev] if old_dev else [1] * n
    children_at: dict[tuple[int, int], int] = {}
    num_to_idx = {v: i for i, v in enumerate(number)}
    for b, par in enumerate(parent):
        pi = num_to_idx.get(par, -1)
        if b not in root_set and pi >= 0 and branches[b]:
            key = (pi, branches[b][0])
            children_at[key] = children_at.get(key, 0) + 1

    development = [[gen[i], 1, 1, 0, 0, 1] for i in range(n)]
    status = [[0, 0, 0, 0, 0, 1, 1, 1, 0, 0] for _ in range(n)]
    hormones = [[1.0, 1.0, 0.0, 0.0, 1.0, 0.0] for _ in range(n)]
    ys = [p[1] for p in positions]
    y0, y1 = min(ys), max(ys)
    span = (y1 - y0) or 1.0
    light_pt = [0.3 + 0.7 * (y - y0) / span for y in ys]
    light = [[light_pt[i], 0.0, 0.0, 0.0] for i in range(n)]
    for b in order:
        pts = branches[b]
        if not pts:
            continue
        own = pts if b in root_set else pts[1:]
        for p in own:
            age[p] = int(1 + g[p] * (max_age - 1) + 0.5)
            hormones[p] = [1.0, 0.35 + 0.65 * (1.0 - g[p]), 0.0, 0.0, g[p], 0.0]
        if own:
            branch_age = age[pts[0]] if b in root_set else age[pts[1]]
            for p in own:
                development[p][1:] = [age[p], branch_age, 0, 0, age[p]]
        for k, p in enumerate(pts):
            if k == 0 and b not in root_set:
                continue  # the attach point is the parent's
            if k == len(pts) - 1:
                status[p] = [1, 0, 0, 0, 1, 0, 0, 0, 0, 0]
            elif k == 0:
                status[p] = [0, 0, 1, 1, 1, 0, 0, 1, 0, 0]
            elif children_at.get((b, p)):
                status[p][2], status[p][6] = 1, children_at[(b, p)]
        mean_light = sum(light_pt[p] for p in own) / len(own) if own else 0.0
        for p in own:
            light[p][2] = mean_light

    def put(name, values):
        entry = pts_attr[name]
        entry["values"] = values

    put("plantGradient", g)
    put("budHormoneLevels", hormones)
    put("budDevelopment", development)
    put("budStatus", status)
    put("budLightDetected", light)
    return data


def build_growth_data_json(
    skeleton: Any,
    profile_mean: float = 1.0,
    radial_scale: float = 1.0,
    min_branch_radius: float = 0.0,
    min_branch_radius_fraction: float = 0.0,
    min_point_spacing: float = 0.0,
    crown_base_cut_m: float | None = None,
    max_branch_cut_radius: float | None = None,
    derive_bud_attributes: bool = False,
    base_flare: list[tuple[float, float, float]] | None = None,
) -> dict:
    """
    Build the growth-data JSON for PVE's Growth Data JSON Importer.

    Args:
        skeleton: Grove skeleton object (``points`` + ``poly_lines``),
            pre-built by the export phase -- same object passed to
            ``map_grove_to_pve()``.
        profile_mean: Mean radial multiplier of the PVE trunk profile this tree
            will be meshed with. Emitted radii are divided by it so the exported
            trunk carries the measured DBH; see the module docstring. 1.0
            disables the correction.
        radial_scale: ``target_dbh_m / grove_dbh`` for this tree. **Not
            optional in practice.** Grove's raw ``point_attribute_radius`` is
            NOT the calibrated diameter -- growpy realises DBH at export from
            the yield-table height-DBH allometry, and the USD path applies this
            factor (``forest_stages.compute_radial_scale``). Passing 1.0 here
            emits Grove's uncalibrated geometry: measured on an 11.4 m beech
            that is a 0.30 m base radius, i.e. DBH 0.60 m. 1.0 is the right
            value only for a skeleton whose radii are already calibrated.
        min_branch_radius: Absolute threshold in metres. Prefer
            ``min_branch_radius_fraction``: an absolute value is applied in
            emitted units and so does not survive ``radial_scale`` (see the
            module docstring). Kept for cases where an exact metre cutoff is
            genuinely wanted. Whichever of the two is LARGER wins.
        min_branch_radius_fraction: Drop branches whose thickest point is below
            this fraction of the trunk's base radius, with their subtrees. 0.06
            holds 5-6 branch generations across every measured beech. 0.0 keeps
            everything, which for a real Grove skeleton means ~46k branches.
        min_point_spacing: Thin the points along every surviving branch to
            at least this path length apart (root, tip and every attach point
            are always kept). Points are the exported bones; see
            ``_resample_growth_data``. 0.0 keeps Grove's every node.
        crown_base_cut_m: Drop every side branch attached below this height
            (metres, with its subtree) before resampling -- the measured crown
            base of the tree's own twig assembly, so a conifer's self-pruned
            stubs carry no foliage (XRFF-476). None keeps every branch.
        max_branch_cut_radius: Upper bound in metres on the fraction's cut, so a
            big tree is not cut above the largest compound part that replaces
            what is removed (beech: 0.07 x base radius, at most 12.5 mm, i.e. a
            25 mm cut diameter; owner 2026-11-16). None: no bound.

        derive_bud_attributes: Fill the hormone, development, status, light and
            plant-gradient attributes with the engine's own formulas
            (:func:`derive_engine_attributes`) instead of constants. Off by
            default: the catalog's parametric distributors do not need them.
        base_flare: ``(dbh_cm, h_m, ratio)`` rows of the species' butt swell;
            widens the trunk below 1.3 m and leaves DBH untouched
            (:func:`_apply_base_flare`). None: no flare.

    Returns:
        Dict matching the validated contract (see module docstring).
    """
    if not 0.0 < profile_mean <= 1.0:
        raise ValueError(
            "profile_mean must be in (0, 1]; PVE profiles peak at 1.0 so their "
            f"mean cannot exceed it (got {profile_mean!r})"
        )
    if radial_scale <= 0.0:
        raise ValueError(f"radial_scale must be > 0 (got {radial_scale!r})")

    skeleton_points = skeleton.points
    num_points = len(skeleton_points)
    poly_lines = skeleton.poly_lines
    num_branches = len(poly_lines)

    if num_points == 0 or num_branches == 0:
        return _empty_growth_data()

    # Local positions, Grove Z-up swapped to the Y-up the loader expects.
    origin = skeleton_points[0]
    positions = [
        _swap_zup_to_yup(
            [p[0] - origin[0], p[1] - origin[1], p[2] - origin[2]]
        )
        for p in skeleton_points
    ]

    # 18 floats/point already; swap each 3-tuple to match the positions.
    bud_directions = [
        _swap_flat_vectors(list(d)) for d in _calculate_bud_directions(skeleton)
    ]

    # Radius -> budLateralMeristem[0], in metres, corrected for the profile.
    radii = list(getattr(skeleton, "point_attribute_radius", []) or [])
    if len(radii) < num_points:
        radii = radii + [0.0] * (num_points - len(radii))
    meristem = [
        [
            # radius (m): Grove raw -> calibrated; trunk profile fix-up below
            float(radii[i]) * radial_scale,  # 0 LateralMeristem
            1.0,  # 1 Multiplier
            0.0,  # 2 Inactive
            0.0,  # 3 Davinci
            1.0,  # 4 ParentDot
            0.0,  # 5 RootDistance -- overwritten below
            0.0,  # 6 Degredation
        ]
        for i in range(num_points)
    ]

    # RootDistance -> lengthFromRoot, which PVE uses as BRANCH LENGTH. It must
    # be cumulative path length from the root, NOT height: height makes every
    # horizontal branch zero-length. Metre-scale, matching Epic's own data.

    hormones = [[1.0, 0.0, 0.0, 0.0, 1.0, 0.0] for _ in range(num_points)]
    light = [[1.0, 0.0, 1.0, 0.0] for _ in range(num_points)]
    development = [[1, 40, 40, 0, 0, 40] for _ in range(num_points)]
    # (0,0,1,0,1,0,0,0,0,0) is the commonest budStatus in Beech_01. The width is
    # hard-asserted at PVUtilities.cpp:331, check(BudStatus.Num() == 10).
    status = [[0, 0, 1, 0, 1, 0, 0, 0, 0, 0] for _ in range(num_points)]
    # budNumber must EXIST -- ComputeBudNumbers uses FindAttribute, not
    # AddAttribute, so it only overwrites a value that is already there.
    bud_number = [1] * num_points
    gradient = [1.0] * num_points

    # Rebase poly_line point indices to 0 (Grove uses global indices across
    # all skeletons in a grove; this skeleton's points array is 0-indexed).
    all_indices = [idx for pl in poly_lines for idx in pl]
    index_offset = min(all_indices) if all_indices else 0
    primitive_points = [[idx - index_offset for idx in pl] for pl in poly_lines]

    # PVE applies its trunk profile to the trunk only (bApplyToBranches false), so
    # only trunk points carry the profile correction; branches mesh at face value.
    for i in primitive_points[0]:
        meristem[i][0] /= profile_mean

    hierarchy = build_hierarchy_arrays(None, num_branches, skeleton)
    children_immediate = hierarchy["children"]["values"]
    # NOT hierarchy["parents"]: that is growpy's own chain convention,
    # self-first back to the root in 0-based indices ([[0], [1, 0], [2, 1, 0]]).
    # Epic's is the mirror image -- root-first in 1-based branchNumbers with a
    # virtual 0 at the head -- so build it from the immediate parents instead.
    parent_of = _calculate_branch_parents_from_skeleton(skeleton, num_branches)

    # branchNumber is 1-based, and children/parents are expressed in it.
    branch_numbers = list(range(1, num_branches + 1))
    parents = _ancestor_chains(parent_of, num_branches)
    children = [[c + 1 for c in kids] for kids in children_immediate]
    branch_parent_number = [
        (parent_of[b] + 1) if (b < len(parent_of) and parent_of[b] != b) else 0
        for b in range(num_branches)
    ]
    branch_hierarchy = [len(chain) for chain in parents]

    lfr = _length_from_root(
        positions, primitive_points, parent_of, branch_hierarchy
    )
    for i in range(num_points):
        meristem[i][5] = lfr[i]

    # budDevelopment[0] is Generation, and PVE reads it for StartGeneration /
    # EndGeneration and for the Generation condition influence -- the mechanism
    # Epic uses to put different foliage palettes on different branch orders.
    # It used to ship as a hardcoded 1 on every point of every species, which
    # made all of that silently select nothing (XRFF-431).
    #
    # The real depth is already computed one line up as `branch_hierarchy`, per
    # BRANCH; the points just never received it. Broadcast it. Trunk is 1, its
    # children 2, and so on, matching the 1-based `branchNumber` convention
    # used for parents/children.
    #
    # A child's FIRST point is its attach point on the parent, shared with the
    # parent's point list. PVE gives a shared point to the branch it is
    # interior to -- ForEachUniquePointOnBranches skips index 0 of every
    # non-trunk branch -- and the distributor reads a branch's generation off
    # its LAST point (GetBranchGeneration, PVAttributesHelper.cpp:185-227).
    # Writing the attach point from the child therefore stamped the child's
    # generation onto the parent's tip wherever a child hung there: 93 of 1,015
    # fir and 197 of 1,624 beech branches read one generation too deep, and a
    # child dropped by decimation left its generation behind on the parent.
    # Skip the attach point; the loader never recomputes budDevelopment
    # (AddGrowthMissingData fills only pscale, lengths and hierarchy numbers),
    # so what is written here is what the gate reads. Verified 2026-09-15 with
    # two distributors on disjoint generation bands.
    for _b, _pts in enumerate(primitive_points):
        _gen = branch_hierarchy[_b] if _b < len(branch_hierarchy) else 1
        _first = 0 if branch_parent_number[_b] == 0 else 1
        for _p in _pts[_first:]:
            if 0 <= _p < num_points:
                development[_p][0] = int(_gen)

    built = {
        "points": {
            "positions": positions,
            "attributes": {
                "budDirection": _attr("float", 3, True, bud_directions),
                "budLateralMeristem": _attr("float", 1, True, meristem),
                "budHormoneLevels": _attr("float", 1, True, hormones),
                "budLightDetected": _attr("float", 1, True, light),
                "budDevelopment": _attr("int", 1, True, development),
                "budStatus": _attr("int", 1, True, status),
                "budNumber": _attr("int", 1, False, bud_number),
                "plantGradient": _attr("float", 1, False, gradient),
                "LOD_hullGradient": _attr("float", 1, False, gradient),
                "LOD_mainTrunkGradient": _attr("float", 1, False, gradient),
                "LOD_groundGradient": _attr("float", 1, False, gradient),
                "LOD_totalPscaleGradient": _attr("float", 1, False, gradient),
            },
        },
        "primitives": {
            "points": primitive_points,
            "attributes": {
                "parents": _attr("int", 1, True, parents),
                "children": _attr("int", 1, True, children),
                "branchNumber": _attr("int", 1, False, branch_numbers),
                "branchSourceBudNumber": _attr("int", 1, False, [0] * num_branches),
                "branchParentNumber": _attr("int", 1, False, branch_parent_number),
                "branchHierarchyNumber": _attr("int", 1, False, branch_hierarchy),
                "plantNumber": _attr("int", 1, False, [1] * num_branches),
            },
        },
    }
    threshold = min_branch_radius
    if min_branch_radius_fraction > 0.0:
        # trunk radii carry 1/profile_mean, branch radii do not: undo it so the
        # cut stays a fraction of the calibrated trunk base radius
        cut = _trunk_base_radius(built) * profile_mean * min_branch_radius_fraction
        if max_branch_cut_radius is not None:
            cut = min(cut, max_branch_cut_radius)
        threshold = max(threshold, cut)
    built = _decimate_growth_data(built, threshold)
    if crown_base_cut_m is not None:
        built = _prune_below_height(built, crown_base_cut_m)
    built = _resample_growth_data(built, min_point_spacing)
    if base_flare:
        built = _apply_base_flare(built, base_flare, profile_mean)
    return derive_engine_attributes(built) if derive_bud_attributes else built


def generate_growth_data_from_grove(
    grove: Any,
    output_path: Path,
    tree_index: int = 0,
    skeleton: Any | None = None,
    verbose: bool = True,
    profile_mean: float = 1.0,
    radial_scale: float = 1.0,
    min_branch_radius: float = 0.0,
    min_branch_radius_fraction: float = 0.0,
    min_point_spacing: float = 0.0,
    crown_base_cut_m: float | None = None,
    max_branch_cut_radius: float | None = None,
    base_flare: list[tuple[float, float, float]] | None = None,
) -> dict:
    """
    Build the growth-data JSON from a Grove simulation and write it to disk.

    Args:
        grove: Grove object after simulation.
        output_path: Path to save the generated JSON.
        tree_index: Index of tree in grove (used only if skeleton not given).
        skeleton: Pre-built skeleton from the export phase. If None, builds
            one from ``grove`` (matches ``map_grove_to_pve``'s fallback).
        verbose: Whether to log progress.
        profile_mean: Mean radial multiplier of the trunk profile this tree will
            be meshed with; emitted radii are divided by it. See the module
            docstring.
        radial_scale: ``target_dbh_m / grove_dbh``. Grove's raw radii are not
            the calibrated diameter -- see ``build_growth_data_json``.
        min_branch_radius: Absolute threshold in metres; prefer the fraction.
        min_branch_radius_fraction: Drop branches thinner than this fraction of
            the trunk's base radius. See ``build_growth_data_json``.
        min_point_spacing: Thin the points along every branch to at least
            this path length apart. See ``build_growth_data_json``.
        crown_base_cut_m: Drop side branches attached below this height. See
            ``build_growth_data_json``.
        max_branch_cut_radius: Upper bound on the fraction's cut, metres. See
            ``build_growth_data_json``.
        base_flare: Butt-swell rows below 1.3 m. See ``build_growth_data_json``.

    Returns:
        The generated growth-data dictionary.
    """
    if skeleton is None:
        skeletons = grove.build_skeletons(True)
        if tree_index < len(skeletons):
            skeleton = skeletons[tree_index]

    data = build_growth_data_json(
        skeleton,
        profile_mean=profile_mean,
        radial_scale=radial_scale,
        min_branch_radius=min_branch_radius,
        min_branch_radius_fraction=min_branch_radius_fraction,
        min_point_spacing=min_point_spacing,
        crown_base_cut_m=crown_base_cut_m,
        max_branch_cut_radius=max_branch_cut_radius,
        base_flare=base_flare,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(data, f, indent=2)

    if verbose:
        logger.info(
            "[OK] Growth Data JSON: %s (radial_scale %.4f, profile_mean %.4f)",
            output_path.name,
            radial_scale,
            profile_mean,
        )
    return data
