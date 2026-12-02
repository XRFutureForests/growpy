# ruff: noqa: E501 -- the HLSL source is kept line for line as it runs in the material
"""Season function per species: day keys, tints, per-tree staggering (XRFF-724, XRFF-689; E200).

The foliage material evaluates one Custom HLSL node (:data:`SEASON_HLSL`) on the leaf base colour:

    d = Day Of Year - tree offset - cluster offset
    c = base -> lerp to base * Tint A by wA (flush) -> base * Tint B by wB (autumn 1 / conifer winter)
             -> base * Tint C by wC (autumn 2)

with smoothstep weights from per-material day keys (:func:`keys`). Tints are linear ratios
``target / leaf mean`` (:func:`tints`), so the texture keeps its detail and the target means what it
says. The tree offset is a PCG hash of the actor position (:func:`tree_hash`), the same number the
leaf-off swap uses (:func:`leaf_off_day`): a tree that colours early also drops early. The cluster
offset is value noise of the world position, so clusters inside one crown turn apart.

Dates and target colours with their sources and stand-ins: ``config/season.toml``.
``python -m growpy.tools.season`` prints the per-species table.
"""

from __future__ import annotations

import math
import re
import tomllib
from pathlib import Path

from growpy.utils.color import srgb_to_linear

DEFAULT_TABLE = Path("config/season.toml")
U32 = 0xFFFFFFFF


def load_table(path: Path | None = None) -> dict:
    """``config/season.toml`` (or ``path``); follows the config directory like the twig audit."""
    candidates = [path] if path else []
    try:
        from growpy.config.core import _find_config_dir

        config_dir = _find_config_dir()
        if config_dir is not None:
            candidates.append(Path(config_dir) / "season.toml")
    except Exception:  # noqa: BLE001 -- fall back to the repo-relative default
        pass
    candidates.append(DEFAULT_TABLE)
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return tomllib.loads(Path(candidate).read_text(encoding="utf-8"))["season"]
    raise FileNotFoundError("config/season.toml not found")


def keys(species: str, table: dict) -> dict[str, float]:
    """Material day keys for one species (mapping rule in config/season.toml)."""
    sp = table["species"][species]
    f = sp["flush"]
    if sp["habit"] == "conifer":
        ws, wf, we, wr = table["winter_keys"]
        return {
            "Flush Start": f - 3,
            "Flush Peak": f + 12,
            "Flush End": f + 42,
            "Conifer": 1.0,
            "Winter Start": ws,
            "Winter Full": wf,
            "Winter End": we,
            "Winter Recovered": wr,
            "Colour Start": 400.0,
            "Colour Full": 401.0,
            "Brown Full": 402.0,
        }
    return {
        "Flush Start": f - 4,
        "Flush Peak": f + 3,
        "Flush End": f + 23,
        "Conifer": 0.0,
        "Colour Start": sp["colouring"] - 8,
        "Colour Full": sp["colouring"] + 6,
        "Brown Full": sp["leaf_fall"] - 3,
        "Winter Start": 400.0,
        "Winter Full": 401.0,
        "Winter End": -2.0,
        "Winter Recovered": -1.0,
    }


def _smoothstep(a: float, b: float, x: float) -> float:
    t = min(max((x - a) / (b - a), 0.0), 1.0)
    return t * t * (3.0 - 2.0 * t)


def weights(k: dict[str, float], d: float) -> tuple[float, float, float]:
    """(wA, wB, wC) at shifted day ``d``: the Python mirror of :data:`SEASON_HLSL`."""
    wa = _smoothstep(k["Flush Start"], k["Flush Peak"], d) * (
        1.0 - _smoothstep(k["Flush Peak"], k["Flush End"], d)
    )
    autumn = _smoothstep(k["Colour Start"], k["Colour Full"], d)
    winter = max(
        _smoothstep(k["Winter Start"], k["Winter Full"], d),
        1.0 - _smoothstep(k["Winter End"], k["Winter Recovered"], d),
    )
    wb = winter if k["Conifer"] > 0.5 else autumn
    wc = (
        0.0 if k["Conifer"] > 0.5 else _smoothstep(k["Colour Full"], k["Brown Full"], d)
    )
    return wa, wb, wc


def pcg(v: int) -> int:
    """PCG hash (Jarzynski and Olano 2020) on uint32, bit for bit as in the HLSL."""
    state = (v * 747796405 + 2891336453) & U32
    word = (((state >> ((state >> 28) + 4)) ^ state) * 277803737) & U32
    return ((word >> 22) ^ word) & U32


def tree_hash(x_cm: float, y_cm: float) -> float:
    """[0, 1) per tree from its actor position, on 1 m cells (stable under float noise inside a cell)."""
    ix, iy = math.floor(x_cm / 100.0) & U32, math.floor(y_cm / 100.0) & U32
    return pcg((ix + pcg(iy)) & U32) / 4294967296.0


def tree_offset(x_cm: float, y_cm: float, spread: float) -> float:
    """Days this tree runs late (+) or early (-): uniform in +-spread."""
    return spread * (2.0 * tree_hash(x_cm, y_cm) - 1.0)


def leaf_off_day(species: str, table: dict, x_cm: float, y_cm: float) -> float | None:
    """The day this tree swaps to its leaf-off variant (XRFF-689); None for conifers."""
    sp = table["species"][species]
    if sp["habit"] == "conifer":
        return None
    return sp["leaf_fall"] + tree_offset(x_cm, y_cm, table["tree_spread_days"])


def leaf_on_day(species: str, table: dict, x_cm: float, y_cm: float) -> float | None:
    """The day this tree swaps back to leaves in spring: its flush start."""
    sp = table["species"][species]
    if sp["habit"] == "conifer":
        return None
    return keys(species, table)["Flush Start"] + tree_offset(
        x_cm, y_cm, table["tree_spread_days"]
    )


def _linear(rgb255) -> list[float]:
    return [srgb_to_linear(c / 255.0) for c in rgb255]


def tints(species: str, table: dict, leaf_mean: list[float]) -> dict[str, list[float]]:
    """Tint A/B/C as linear ratios target / leaf mean. Conifer winter: the mean, 25 % desaturated, x0.82."""
    sp = table["species"][species]
    mean = [max(m, 1e-4) for m in leaf_mean]

    def ratio(target):
        return [round(min(t / m, 30.0), 4) for t, m in zip(target, mean, strict=True)]

    a = ratio(_linear(sp["spring"]))
    if sp["habit"] == "conifer":
        lum = 0.2126 * mean[0] + 0.7152 * mean[1] + 0.0722 * mean[2]
        winter = [0.82 * (0.75 * m + 0.25 * lum) for m in mean]
        return {"Tint A": a, "Tint B": ratio(winter), "Tint C": [1.0, 1.0, 1.0]}
    return {
        "Tint A": a,
        "Tint B": ratio(_linear(sp["autumn1"])),
        "Tint C": ratio(_linear(sp["autumn2"])),
    }


def mi_parameters(species: str, table: dict, leaf_mean: list[float]) -> dict:
    """Scalar and vector parameters one foliage MI carries (names as in the material, group XRFF Season)."""
    scalars = {f"XRFF {k}": float(v) for k, v in keys(species, table).items()}
    scalars["XRFF Tree Spread"] = float(table["tree_spread_days"])
    scalars["XRFF Cluster Spread"] = float(table["cluster_spread_days"])
    scalars["XRFF Cluster Size"] = float(table["cluster_size_cm"])
    vectors = {f"XRFF {k}": v for k, v in tints(species, table, leaf_mean).items()}
    return {"scalars": scalars, "vectors": vectors}


# Custom node inputs, in order; the material feeds each from a parameter of the same name (XRFF <name>),
# Day from the MPC, ObjPos from Object Position, WPos from Absolute World Position, Base from the leaf colour,
# LeafMask from the plugin branch mask (1 = leaf texel; wood keeps its colour).
HLSL_INPUTS = [
    "Base",
    "LeafMask",
    "Day",
    "ObjPos",
    "WPos",
    "FlushStart",
    "FlushPeak",
    "FlushEnd",
    "ColourStart",
    "ColourFull",
    "BrownFull",
    "Conifer",
    "WinterStart",
    "WinterFull",
    "WinterEnd",
    "WinterRecovered",
    "TreeSpread",
    "ClusterSpread",
    "ClusterSize",
    "TintA",
    "TintB",
    "TintC",
]
# input -> MI parameter name ("FlushStart" -> "XRFF Flush Start"); the first five are wired, not parameters
HLSL_PARAMS = {n: "XRFF " + re.sub(r"(?<!^)(?=[A-Z])", " ", n) for n in HLSL_INPUTS[5:]}

SEASON_HLSL = """
struct XRFFSeason {
  uint pcg(uint v) { uint s = v * 747796405u + 2891336453u; uint w = ((s >> ((s >> 28u) + 4u)) ^ s) * 277803737u; return (w >> 22u) ^ w; }
  float h3(int3 c) { return pcg(asuint(c.x) + pcg(asuint(c.y) + pcg(asuint(c.z)))) / 4294967296.0; }
};
XRFFSeason S;
float tree = S.pcg(asuint((int)floor(ObjPos.x / 100.0)) + S.pcg(asuint((int)floor(ObjPos.y / 100.0)))) / 4294967296.0;
float3 p = WPos / max(ClusterSize, 1.0);
int3 c = (int3)floor(p);
float3 f = p - floor(p);
f = f * f * (3.0 - 2.0 * f);
float n = lerp(lerp(lerp(S.h3(c), S.h3(c + int3(1,0,0)), f.x), lerp(S.h3(c + int3(0,1,0)), S.h3(c + int3(1,1,0)), f.x), f.y),
               lerp(lerp(S.h3(c + int3(0,0,1)), S.h3(c + int3(1,0,1)), f.x), lerp(S.h3(c + int3(0,1,1)), S.h3(c + int3(1,1,1)), f.x), f.y), f.z);
float d = Day - TreeSpread * (2.0 * tree - 1.0) - ClusterSpread * (2.0 * n - 1.0);
float wA = smoothstep(FlushStart, FlushPeak, d) * (1.0 - smoothstep(FlushPeak, FlushEnd, d));
float winter = max(smoothstep(WinterStart, WinterFull, d), 1.0 - smoothstep(WinterEnd, WinterRecovered, d));
float wB = lerp(smoothstep(ColourStart, ColourFull, d), winter, Conifer);
float wC = (1.0 - Conifer) * smoothstep(ColourFull, BrownFull, d);
float3 col = lerp(Base, Base * TintA.rgb, wA);
col = lerp(col, Base * TintB.rgb, wB);
col = lerp(col, Base * TintC.rgb, wC);
return saturate(lerp(Base, col, LeafMask));
"""


def main() -> int:
    table = load_table()
    print(
        "species               flush  colour  leaf fall  leaf-off spread   sources / stand-ins"
    )
    for name, sp in table["species"].items():
        stand = (
            "; ".join(
                f"{k[:-9]}: {v}" for k, v in sp.items() if k.endswith("_stand_in")
            )
            or "DWD direct"
        )
        spread = table["tree_spread_days"]
        if sp["habit"] == "conifer":
            print(
                f"{name:21s} {sp['flush']:6.1f}  (conifer: flush + winter)                  {stand}"
            )
        else:
            print(
                f"{name:21s} {sp['flush']:6.1f}  {sp['colouring']:6.1f}  {sp['leaf_fall']:6.1f}"
                f"     {sp['leaf_fall'] - spread:.0f}-{sp['leaf_fall'] + spread:.0f}   {stand}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
