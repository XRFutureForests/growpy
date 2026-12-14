"""The producer's declaration beside a forest export, and its wiring into Carve."""

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from growpy.io.unreal.growth_source import GROWTH_SOURCE_FILE, GrowthSource
from growpy.io.unreal.pve_graph_plan import apply_carve, discover_growth_jsons
from growpy.tests.test_pve_carve_model import _tree, _with_dead_lateral

FIXTURE = Path(__file__).parent / "data" / GROWTH_SOURCE_FILE
# The producer's repo carries the same file and pins the same hash against its writer.
FIXTURE_SHA256 = "8985cc8eebde9c8d658202ea91888c6cd4598b0b6b3047a700dc8d5ead7b3988"


def _write_root(root: Path, tree: dict, declaration: str | None) -> None:
    path = root / "spruce" / "r07" / "Spruce_r07_h10m_full_growth_data.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(tree), encoding="utf-8")
    if declaration is not None:
        (root / GROWTH_SOURCE_FILE).write_text(declaration, encoding="utf-8")


def test_the_producers_file_loads_and_a_missing_file_declares_nothing(tmp_path):
    assert hashlib.sha256(FIXTURE.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == (
        FIXTURE_SHA256
    )
    assert GrowthSource.load(tmp_path) == GrowthSource(dead_generation=None)
    shutil.copy(FIXTURE, tmp_path / GROWTH_SOURCE_FILE)
    assert GrowthSource.load(tmp_path).dead_generation == 9


@pytest.mark.parametrize(
    "body",
    [
        "dead_generation = 0",
        'dead_generation = "9"',
        "dead_generation = true",
        "dead_generaton = 9",
    ],
)
def test_a_bad_declaration_is_an_error(tmp_path, body):
    (tmp_path / GROWTH_SOURCE_FILE).write_text(body + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="dead_generat"):
        GrowthSource.load(tmp_path)


def test_the_plan_solves_the_carve_on_live_wood_only_when_the_source_declares_it(
    tmp_path,
):
    live = apply_carve(_entry(tmp_path / "live", _tree(), None), 0.3)[1]
    declared = apply_carve(
        _entry(
            tmp_path / "declared", _with_dead_lateral(_tree()), "dead_generation = 9\n"
        ),
        0.3,
    )[1]
    silent = apply_carve(
        _entry(tmp_path / "silent", _with_dead_lateral(_tree()), None), 0.3
    )[1]
    assert live == declared == 0.015137  # the live-only value, pinned before the change
    assert (
        silent == 0.013184
    )  # without a declaration the dead lateral counts: today's value


def _entry(root: Path, tree: dict, declaration: str | None):
    _write_root(root, tree, declaration)
    (entry,) = discover_growth_jsons(root)["spruce"]
    return entry
