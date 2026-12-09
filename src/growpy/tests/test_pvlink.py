"""PVE link strip (XRFF-757): the editor-side function and the save script that carries it."""

from types import SimpleNamespace

import pytest

from growpy.io.unreal.pvlink import LINK_CLASS, STRIP_SOURCE
from growpy.tools import pve_export


class _Data:
    def __init__(self, name):
        self._name = name

    def get_class(self):
        return SimpleNamespace(get_name=lambda: self._name)


class _Asset:
    def __init__(self, names, sticky=False):
        self.data = [_Data(n) for n in names]
        self.sticky = sticky  # a set that does not take (read-back must catch it)

    def get_editor_property(self, key):
        assert key == "asset_user_data"
        return self.data

    def set_editor_property(self, key, value, mode):
        if not self.sticky:
            self.data = value

    def modify(self):
        pass

    def get_path_name(self):
        return "/Game/x"


def _strip():
    ns = {"unreal": SimpleNamespace(PropertyAccessChangeNotifyMode=SimpleNamespace(NEVER=0))}
    exec(STRIP_SOURCE, ns)
    return ns["strip_pvlink"]


def test_strip_removes_link_keeps_other_user_data():
    asset = _Asset(["DynamicWindSkeletalData", LINK_CLASS])
    assert _strip()(asset) is True
    assert [d.get_class().get_name() for d in asset.data] == ["DynamicWindSkeletalData"]


def test_strip_without_link_is_noop():
    asset = _Asset(["DynamicWindSkeletalData"])
    assert _strip()(asset) is False


def test_strip_fails_loudly_when_link_stays():
    with pytest.raises(RuntimeError):
        _strip()(_Asset([LINK_CLASS], sticky=True))


def test_save_script_carries_the_strip_and_compiles():
    src = pve_export.UE_SAVE_SCRIPT.format(strip=STRIP_SOURCE, folders=["/Game/a/b/c"], assets=[])
    assert "def strip_pvlink" in src and "strip_pvlink(asset)" in src
    compile(src, "<save>", "exec")
