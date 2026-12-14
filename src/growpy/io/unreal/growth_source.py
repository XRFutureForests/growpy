"""What the producer of a forest export's growth JSONs declares about them.

An export root may carry an optional ``growth_source.toml``; a missing file declares
nothing. ``dead_generation`` names the ``budDevelopment[0]`` value a source writes on
dead wood (bare limbs the twig layers skip; every point of the branch but its attach
point). It is declared per source because Grove JSONs use the same numbers on live
branches, so no value can be assumed for a JSON of unknown origin.
"""

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

GROWTH_SOURCE_FILE = "growth_source.toml"


@dataclass(frozen=True)
class GrowthSource:
    """Facts a growth-JSON producer declares; the defaults declare nothing."""

    dead_generation: int | None = None

    def __post_init__(self) -> None:
        d = self.dead_generation
        if d is not None and (isinstance(d, bool) or not isinstance(d, int) or d < 1):
            raise ValueError(f"dead_generation must be an integer >= 1, got {d!r}")

    @classmethod
    def load(cls, root: Path) -> "GrowthSource":
        """The declaration in ``root``; no file means no dead wood."""
        path = Path(root) / GROWTH_SOURCE_FILE
        if not path.is_file():
            return cls()
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        unknown = set(data) - {f.name for f in fields(cls)}
        if unknown:
            raise ValueError(f"{path}: unknown keys {sorted(unknown)}")
        return cls(**data)
