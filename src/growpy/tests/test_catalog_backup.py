"""growpy-catalog-backup backs up the tree library root."""

import os
from pathlib import Path

import pytest

from growpy.config.ue_layout import TREES_ROOT, content_relpath
from growpy.tools.catalog_backup import backup, long_path, sources


def _catalog_subs(project):
    return [sub for _, sub, _ in sources(project) if sub.startswith("XRFF_Twin/")]


def test_library_root_is_backed_up(tmp_path):
    (tmp_path / content_relpath(TREES_ROOT)).mkdir(parents=True)
    assert _catalog_subs(tmp_path) == ["XRFF_Twin/Content/00_XRFF/30_Forest/TreeLibrary"]


def test_no_catalog_root_is_an_error(tmp_path):
    with pytest.raises(SystemExit, match="no tree catalog"):
        sources(tmp_path)

@pytest.mark.skipif(os.name != "nt", reason="Windows path limit")
def test_a_destination_past_260_characters_is_copied(tmp_path):
    # 2026-12-21: 27 library twig files were longer than 260 characters on the share
    root = tmp_path / "src"
    root.mkdir()
    (root / ("f" * 30 + ".txt")).write_text("x")
    dst = tmp_path / ("d" * (240 - len(str(tmp_path))))  # folder fits, files not
    assert long_path(Path(r"\\host\share\x")) == Path(r"\\?\UNC\host\share\x")
    assert backup([(root, "sub", lambda r: True)], dst) == (1, 1, 1)
    assert (long_path(dst) / "sub" / ("f" * 30 + ".txt")).read_text() == "x"
