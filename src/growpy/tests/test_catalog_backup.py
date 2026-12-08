"""growpy-catalog-backup backs up the tree library root."""

import pytest

from growpy.config.ue_layout import TREES_ROOT, content_relpath
from growpy.tools.catalog_backup import sources


def _catalog_subs(project):
    return [sub for _, sub, _ in sources(project) if sub.startswith("XRFF_Twin/")]


def test_library_root_is_backed_up(tmp_path):
    (tmp_path / content_relpath(TREES_ROOT)).mkdir(parents=True)
    assert _catalog_subs(tmp_path) == ["XRFF_Twin/Content/00_XRFF/30_Forest/TreeLibrary"]


def test_no_catalog_root_is_an_error(tmp_path):
    with pytest.raises(SystemExit, match="no tree catalog"):
        sources(tmp_path)
