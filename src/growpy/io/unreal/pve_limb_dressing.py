"""Per-metre limb dressing for grower trees (E231).

Sprays along every limb, foliated compound systems on the long limbs, parts lying
flat. The rule and its numbers are ``LimbDressingSpec`` (config/pve_calibration.py,
species block ``limb_dressing``), fitted to the MegaPlants Norway spruce (lab book
E231, E235). This module turns a spec and a skeleton into the distributor layers and
predicts instances, leaf area and triangles with the offline distributor model.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from growpy.config.pve_calibration import CrownCut, LimbDressingSpec
from growpy.io.unreal.pve_carve_model import dead_branches
from growpy.io.unreal.pve_distributor_model import (
    expected_area_factor,
    simulate_placements,
)
from growpy.io.unreal.pve_graph_builder import (
    DistributorSpec,
    FoliageLayer,
    FoliageVectorSpec,
    JitterSpec,
    PaletteEntry,
)
from growpy.io.unreal.pve_growth_data_exporter import _keep_branches

# the one-per-branch floor makes counts sub-linear in density: a few passes land the cap
THIN_PASSES = 4


@dataclass(frozen=True)
class Part:
    """One palette part: mesh path, leaf area at scale 1 (m2) and source triangles."""

    mesh: str
    area_m2: float
    faces: int


@dataclass(frozen=True)
class LimbDressingLayout:
    """The spray tier (the chain's own distributor + palette) and the system tier
    (one extra layer)."""

    distributor: DistributorSpec
    palette: tuple[PaletteEntry, ...]
    layers: tuple[FoliageLayer, ...]
    spray_instances: int
    system_instances: int
    area_m2: float
    triangles: float
    thin: float
    upscale: float


def pick_parts(
    names: Sequence[str], parts: Sequence[Part], tiers: Sequence[str]
) -> tuple[Part, ...]:
    """The parts whose names end in each tier suffix; raises unless every suffix
    matches exactly one."""
    out = []
    for tier in tiers:
        hits = [p for n, p in zip(names, parts, strict=True) if n.endswith(tier)]
        if len(hits) != 1:
            raise ValueError(
                f"limb dressing tier {tier!r} matches {len(hits)} of {list(names)}"
            )
        out.append(hits[0])
    return tuple(out)


def crown_cut(data: dict, cut: CrownCut, dead_generation: int | None) -> dict:
    """The skeleton with the crown raised to its height class's fraction (E277 B3a_cut,
    owner 2026-12-19).

    H = the skeleton's height (JSON y = up, metres), f = ``cut.fraction_at(H)``. Every
    first-order limb attached below f x H (from the lowest point) goes with its subtree,
    and so does every dead first-order limb
    (``dead_generation`` on its last point, as PVE and :func:`dead_branches` read it).
    The trunk stays; higher orders follow their limb, so a twig hanging below the line
    from a kept limb stays. Parent numbers are 1-based, 0 = no parent (the trunk).
    f = 0 returns ``data`` unchanged.

    Order as built in E277: :func:`limb_dressing_layout` is solved on the uncut skeleton
    (so the cap thinning and upscale are r190's), then the graph reads the cut skeleton
    with those loop counts; L_max is the trunk, so the per-metre density holds.
    """
    pos = data["points"]["positions"]
    y0 = min(p[1] for p in pos)
    height = max(p[1] for p in pos) - y0
    fraction = cut.fraction_at(height)
    if fraction <= 0.0:
        return data
    branch_points = data["primitives"]["points"]
    parent = data["primitives"]["attributes"]["branchParentNumber"]["values"]
    cut_y = y0 + fraction * height
    dead = dead_branches(data, dead_generation)
    trunk = {b for b, p in enumerate(parent) if p == 0}

    def survives(b: int) -> bool:
        if b in trunk or parent[b] - 1 not in trunk:
            return True
        pts = branch_points[b]
        return bool(pts) and pos[pts[0]][1] >= cut_y and b not in dead

    return _keep_branches(data, survives, f"crown cut at {fraction:.2f} H + dead limbs")


def drop_outlier_limb(data: dict, below: float = 0.45, ratio: float = 10.0) -> dict:
    """The skeleton without its one outsized low limb (XRFF-536, owner 2026-12-27).

    Candidates are the first-order limbs attached below ``below`` x H (from the lowest
    point, JSON y = up). The one with the most branch length in its subtree goes, with
    that subtree, if it has more than ``ratio`` times the length of the next candidate.
    Otherwise, and with fewer than two candidates, ``data`` is returned unchanged.
    """
    pos = data["points"]["positions"]
    y0 = min(p[1] for p in pos)
    line = y0 + below * (max(p[1] for p in pos) - y0)
    branch_points = data["primitives"]["points"]
    attrs = data["primitives"]["attributes"]
    parent = attrs["branchParentNumber"]["values"]
    order = attrs["branchHierarchyNumber"]["values"]
    total = [
        sum(math.dist(pos[a], pos[b]) for a, b in zip(pts, pts[1:], strict=False))
        for pts in branch_points
    ]
    for b in sorted(range(len(parent)), key=lambda b: order[b], reverse=True):
        if parent[b]:
            total[parent[b] - 1] += total[b]
    low = sorted(
        (
            b
            for b, p in enumerate(parent)
            if p and parent[p - 1] == 0 and branch_points[b]
            and pos[branch_points[b][0]][1] < line
        ),
        key=total.__getitem__,
    )
    if len(low) < 2 or total[low[-1]] <= ratio * total[low[-2]]:
        return data
    return _keep_branches(data, lambda b: b != low[-1], "outsized low limb dropped")


def density_for(per_m: float, longest_branch_m: float) -> int:
    """PVE loop count for ``per_m`` parts per metre of branch (a branch gets
    ``int(density * L / L_max)`` loops)."""
    return max(1, round(per_m * longest_branch_m))


def system_spacing(relative_start: float) -> tuple[tuple[float, float], ...]:
    """Spacing ramp that keeps the root sample on the root (PVE drops it) and moves
    every other sample onto [relative_start, 1]."""
    return ((0.0, 0.0), (1e-3, relative_start), (1.0, 1.0))


def limb_dressing_layout(
    growth_json: Path,
    base: DistributorSpec,
    spec: LimbDressingSpec,
    longest_branch_m: float,
    sprays: Sequence[Part],
    systems: Sequence[Part],
) -> LimbDressingLayout:
    """Both tiers on ``growth_json``, thinned to ``spec.max_triangles``.

    ``base`` carries the axil angle and phyllotaxy; this function sets the orientation
    (``spec.flatten_up`` / ``face_up`` / ``roll_deg`` / ``tilt_jitter_deg``), density,
    window, generation band, scale (flat ramp, ``spec.random_scale``) and drops the picker conditions
    (uniform pick). Systems sit on limbs of at least ``spec.system_min_limb_m`` (root
    skip, see ``LimbDressingSpec``). Thinning: sprays by density (per metre x f);
    systems by uniform mask entries beside the parts (keep share n / (n + k) ~ f). Parts
    grow by 1 / sqrt(f), at most ``spec.max_upscale``.
    """
    flat = dataclasses.replace(
        base,
        scale_ramp=(1.0, 1.0),
        spacing_ramp=None,
        randomize_scale=spec.random_scale,
        conditions=None,
        aim=FoliageVectorSpec(
            kind="aim",
            vector2="AXIS_FLATTEN",
            strength=spec.flatten_up,
            affect_tip=True,
        )
        if spec.flatten_up > 0.0
        else None,
        face=FoliageVectorSpec(
            kind="face", vector2="AXIS_AIM", strength=spec.face_up, affect_tip=True
        )
        if spec.face_up > 0.0
        else None,
        jitter=(
            JitterSpec(mode="ROLL", degrees=spec.roll_deg, seed=21),
            JitterSpec(mode="PITCH", degrees=spec.tilt_jitter_deg, seed=22),
        ),
    )
    sp_faces = sum(p.faces for p in sprays) / len(sprays)
    sy_faces = sum(p.faces for p in systems) / len(systems)
    sp_area = sum(p.area_m2 for p in sprays) / len(sprays)
    sy_area = sum(p.area_m2 for p in systems) / len(systems)

    thin, up, masks = 1.0, 1.0, 0
    for _ in range(THIN_PASSES):
        spray = dataclasses.replace(
            flat,
            branch_density=density_for(spec.spray_per_m * thin, longest_branch_m),
            relative_start=spec.spray_relative_start,
            relative_end=1.0,
            base_scale=spec.spray_base_scale * up,
            generation_band=spec.spray_generations,
        )
        system = dataclasses.replace(
            flat,
            branch_density=density_for(2.0 / spec.system_min_limb_m, longest_branch_m),
            relative_start=0.0,
            spacing_ramp=system_spacing(spec.system_relative_start),
            relative_end=1.0,
            base_scale=spec.system_base_scale * up,
            generation_band=(2, 2),
        )
        masks = round(len(systems) * (1.0 / thin - 1.0))
        n_sp = len(simulate_placements(growth_json, spray))
        n_sy = len(simulate_placements(growth_json, system))
        n_sy = round(n_sy * len(systems) / (len(systems) + masks))
        tris = n_sp * sp_faces + n_sy * sy_faces
        if tris <= spec.max_triangles * 1.01:
            break
        thin *= spec.max_triangles / tris
        up = min(1.0 / math.sqrt(thin), spec.max_upscale)

    area = n_sp * sp_area * expected_area_factor(spray)
    area += n_sy * sy_area * expected_area_factor(system)
    sys_palette = tuple(PaletteEntry(mesh=p.mesh) for p in systems) + tuple(
        PaletteEntry(mesh=None, use_as_mask=True) for _ in range(masks)
    )
    layers = (FoliageLayer(distributor=system, palette=sys_palette),)
    return LimbDressingLayout(
        distributor=spray,
        palette=tuple(PaletteEntry(mesh=p.mesh) for p in sprays),
        layers=layers if n_sy else (),
        spray_instances=n_sp,
        system_instances=n_sy,
        area_m2=area,
        triangles=tris,
        thin=thin,
        upscale=up,
    )
