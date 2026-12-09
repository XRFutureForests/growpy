# ruff: noqa: E501
"""Limb rule (E236, combination candidate C3): target insertion angle and maximum limb length of a
first-order limb by its relative depth in the crown, per species, from ``config/limb_rules.toml``.

This is the one place the rule lives. Two callers use it: the post-growth pass on a growth JSON
(``growpy.tools.limb_pose``, any skeleton: Grove, PVE dump, other growers) and, planned, the growth
step of the internal grower, which would read the same function instead of its own curves.

Relative depth = (tree height - limb attach height) / crown length: 0 at the apex, 1 at the crown
base (crown base = p10 of the attach heights of first-order limbs >= 0.5 m, as tree-structure's
``trunk_branches_of``). Angle = insertion angle of the limb's first 0.3 m to the stem [deg].
Maximum length = arc length of the limb axis [m] = ``length_coef(depth) * height_m **
length_exponent``, with the height held inside ``length_height_m`` (the tree heights the
length source covers; outside it the cap of the nearest covered height applies, so a fitted
exponent is never extrapolated). Both curves are knots, linearly interpolated and held flat
outside the knots.
Every species entry names its sources; values without a source say ``assumed``.

A species with a ``[limb_rules.<species>.library]`` table is posed in the tree library path (owner
2026-12-09, E236: the angle part for Douglas fir and Norway spruce, no length cap); the table holds
the pass's other settings (``LibraryPose``). Species without it keep the pose they grow with.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

import numpy as np

__all__ = ["LibraryPose", "LimbRule", "limb_targets", "load_limb_rules"]


def _increasing_unit(name: str, xs: tuple[float, ...]) -> None:
    if not xs:
        raise ValueError(f"{name}: needs at least one knot")
    if any(not 0.0 <= x <= 1.0 for x in xs):
        raise ValueError(f"{name}: relative depths must lie in [0, 1], got {xs}")
    if any(b <= a for a, b in zip(xs, xs[1:], strict=False)):
        raise ValueError(f"{name}: relative depths must increase strictly, got {xs}")


@dataclass(frozen=True)
class LibraryPose:
    """How the library path poses a species: per-limb jitter on or off and a limb length factor.
    The turn share is the rule's own; the length cap is never applied in the library (owner 2026-12-09)."""

    jitter: bool
    length_scale: float
    source: str

    def __post_init__(self) -> None:
        if not 0.5 <= self.length_scale <= 1.5:
            raise ValueError(f"library length_scale must lie in [0.5, 1.5], got {self.length_scale}")
        if not self.source.strip():
            raise ValueError("library source is empty (write 'assumed' if it has none)")


@dataclass(frozen=True)
class LimbRule:
    """Angle and length-cap curves of one species. Checked on construction."""

    species: str
    angle_depth: tuple[float, ...]
    angle_deg: tuple[float, ...]
    angle_source: str
    length_depth: tuple[float, ...]
    length_coef: tuple[float, ...]
    length_exponent: float
    length_height_m: tuple[float, float]
    length_source: str
    turn_share: float = 1.0
    turn_share_source: str = "assumed (full turn)"
    library: LibraryPose | None = None

    def __post_init__(self) -> None:
        if not self.species:
            raise ValueError("species must be named")
        _increasing_unit(f"{self.species}.angle_depth", self.angle_depth)
        _increasing_unit(f"{self.species}.length_depth", self.length_depth)
        if len(self.angle_deg) != len(self.angle_depth):
            raise ValueError(
                f"{self.species}: angle_deg and angle_depth differ in length"
            )
        if len(self.length_coef) != len(self.length_depth):
            raise ValueError(
                f"{self.species}: length_coef and length_depth differ in length"
            )
        if any(not 0.0 < a < 180.0 for a in self.angle_deg):
            raise ValueError(
                f"{self.species}: angles must lie in (0, 180) deg, got {self.angle_deg}"
            )
        if any(c <= 0.0 for c in self.length_coef):
            raise ValueError(
                f"{self.species}: length_coef must be > 0, got {self.length_coef}"
            )
        if not 0.0 < self.length_exponent <= 2.0:
            raise ValueError(
                f"{self.species}: length_exponent must lie in (0, 2], got {self.length_exponent}"
            )
        lo, hi = self.length_height_m
        if not 0.0 < lo < hi:
            raise ValueError(
                f"{self.species}: length_height_m must be (low, high) with 0 < low < high, got {self.length_height_m}"
            )
        if not 0.0 <= self.turn_share <= 1.0:
            raise ValueError(
                f"{self.species}: turn_share must lie in [0, 1], got {self.turn_share}"
            )
        for name in ("angle_source", "length_source", "turn_share_source"):
            if not getattr(self, name).strip():
                raise ValueError(
                    f"{self.species}: {name} is empty (write 'assumed' if it has none)"
                )


def limb_targets(
    rule: LimbRule, rel_depth, height_m: float
) -> tuple[np.ndarray, np.ndarray]:
    """Target insertion angle [deg] and maximum limb length [m] at ``rel_depth`` (scalar or array)
    in a tree ``height_m`` tall."""
    if not height_m > 0:
        raise ValueError(f"height_m must be > 0, got {height_m}")
    d = np.asarray(rel_depth, dtype=float)
    angle = np.interp(d, rule.angle_depth, rule.angle_deg)
    h = min(max(height_m, rule.length_height_m[0]), rule.length_height_m[1])
    cap = np.interp(d, rule.length_depth, rule.length_coef) * h**rule.length_exponent
    return angle, cap


def _default_path() -> Path:
    from growpy.config.core import _find_config_dir

    cfg_dir = _find_config_dir()
    if cfg_dir is None:
        raise FileNotFoundError(
            "no config directory found -- set GROWPY_CONFIG, or run from a directory containing config/"
        )
    return cfg_dir / "limb_rules.toml"


def _library(e: dict | None) -> LibraryPose | None:
    if e is None:
        return None
    return LibraryPose(jitter=bool(e["jitter"]), length_scale=float(e["length_scale"]), source=str(e["source"]))


def load_limb_rules(path: Path | str | None = None) -> dict[str, LimbRule]:
    """Every species entry of ``[limb_rules.<species>]``; raises on a missing file or a bad entry."""
    toml_path = Path(path) if path is not None else _default_path()
    with open(toml_path, "rb") as fh:
        raw = tomllib.load(fh).get("limb_rules")
    if not raw:
        raise ValueError(f"{toml_path} has no [limb_rules] section")
    rules = {}
    for species, e in raw.items():
        rules[species] = LimbRule(
            species=species,
            angle_depth=tuple(float(x) for x in e["angle_depth"]),
            angle_deg=tuple(float(x) for x in e["angle_deg"]),
            angle_source=str(e["angle_source"]),
            length_depth=tuple(float(x) for x in e["length_depth"]),
            length_coef=tuple(float(x) for x in e["length_coef"]),
            length_exponent=float(e["length_exponent"]),
            length_height_m=(
                float(e["length_height_m"][0]),
                float(e["length_height_m"][1]),
            ),
            length_source=str(e["length_source"]),
            turn_share=float(e.get("turn_share", 1.0)),
            turn_share_source=str(e.get("turn_share_source", "assumed (full turn)")),
            library=_library(e.get("library")),
        )
    return rules
