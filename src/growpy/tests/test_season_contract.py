"""Season name contract and plugin drift (E282): fake packages and plugin folders."""

from pathlib import Path

from growpy.tools import plugin_drift, season_contract

SEA = "00_XRFF/30_Forest/TreeLibrary/Materials/Season"


def pkg(content: Path, rel: str, *strings: str) -> None:
    f = content / (rel + ".uasset")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"\x00\x01".join(s.encode() for s in strings) + b"\x00")


def good_project(content: Path) -> None:
    pkg(content, SEA + "/MPC_XRFF_Season", "Day Of Year", "Snow Amount", "Snow Color")
    pkg(content, SEA + "/PCGSub_XRFF_LeafOff", "SeasonDay")
    pkg(content, "00_XRFF/30_Forest/PCG/Trees/PCG_Trees", "SeasonDay")
    pkg(content, "00_XRFF/30_Forest/PCG/Forest/PCG_ForestStatic", "SeasonDay")
    pkg(
        content,
        SEA + "/BP_XRFF_SeasonDriver",
        "MPC_XRFF_Season",
        "SetScalarParameterValue",
    )
    # a reader: names the collection, writes nothing
    pkg(content, SEA + "/MF_XRFF_TwoSided_Leaves", "MPC_XRFF_Season", "Day Of Year")


def test_contract_holds(tmp_path):
    good_project(tmp_path)
    assert season_contract.check(tmp_path) == []


def test_second_writer_and_missing_slot(tmp_path):
    good_project(tmp_path)
    pkg(tmp_path, SEA + "/MPC_XRFF_Season", "Day Of Year")
    pkg(
        tmp_path,
        "00_XRFF/10_Levels/BP_TwinClock",
        "MPC_XRFF_Season",
        "SetScalarParameterValue",
    )
    pkg(tmp_path, "00_XRFF/30_Forest/PCG/Trees/PCG_Trees", "Sw_d")
    problems = season_contract.check(tmp_path)
    assert "MPC_XRFF_Season lacks slot 'Snow Amount'" in problems
    assert "MPC_XRFF_Season lacks slot 'Snow Color'" in problems
    assert "second season writer: /Game/00_XRFF/10_Levels/BP_TwinClock" in problems
    assert (
        "/Game/00_XRFF/30_Forest/PCG/Trees/PCG_Trees does not name SeasonDay"
        in problems
    )
    assert len(problems) == 4


def test_no_driver(tmp_path):
    good_project(tmp_path)
    (tmp_path / (SEA + "/BP_XRFF_SeasonDriver.uasset")).unlink()
    assert season_contract.check(tmp_path) == [
        f"{season_contract.DRIVER} writes no season slot (or is missing)"
    ]


def plugin(root: Path, cpp: bytes) -> Path:
    src = root / "Source" / "XRFFEditorScripting" / "Private"
    src.mkdir(parents=True)
    (src / "A.cpp").write_bytes(cpp)
    (root / "XRFFEditorScripting.uplugin").write_bytes(b'{\n"v": 1\n}\n')
    return root


def test_drift_ignores_line_ends_and_binaries(tmp_path):
    a = plugin(tmp_path / "a", b"int x;\nint y;\n")
    b = plugin(tmp_path / "b", b"int x;\r\nint y;\r\n")
    (b / "Binaries").mkdir()
    (b / "Binaries" / "x.dll").write_bytes(b"\x00")
    assert plugin_drift.drift(a, b) == []


def test_drift_lists_each_file(tmp_path):
    a = plugin(tmp_path / "a", b"int x;\n")
    b = plugin(tmp_path / "b", b"int z;\n")
    (a / "Config").mkdir()
    (a / "Config" / "FilterPlugin.ini").write_bytes(b"[x]\n")
    (b / "Source" / "XRFFEditorScripting" / "B.h").write_bytes(b"\n")
    assert plugin_drift.drift(a, b) == [
        "differs: Source/XRFFEditorScripting/Private/A.cpp",
        "missing: Config/FilterPlugin.ini",
        "extra: Source/XRFFEditorScripting/B.h",
    ]


def test_canonical_is_the_repo_copy():
    assert (plugin_drift.CANONICAL / "XRFFEditorScripting.uplugin").is_file()
