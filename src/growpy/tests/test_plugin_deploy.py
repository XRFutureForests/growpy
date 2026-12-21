"""Plugin deploy (E282 stage 2b) on fake plugin folders, and the Blueprint text
helpers of ``ue_scripts/bp_text.py`` against text the editor exported."""

import re
import sys
from pathlib import Path

import pytest

from growpy.tools import plugin_deploy, plugin_drift
from growpy.tools.ue_compare import UE_SCRIPTS

sys.path.insert(0, str(UE_SCRIPTS))
import bp_text  # noqa: E402  (an editor-side script folder, not a package)

P = plugin_drift.PLUGIN
DLL = f"UnrealEditor-{P}.dll"


def plugin(root: Path, cpp: bytes = b"int a;\n") -> Path:
    (root / "Source" / P / "Private").mkdir(parents=True)
    (root / f"{P}.uplugin").write_bytes(b"{}\n")
    (root / "Source" / P / "Private" / "A.cpp").write_bytes(cpp)
    return root


def staged(root: Path) -> Path:
    (root / "Binaries" / "Win64").mkdir(parents=True)
    (root / "Binaries" / "Win64" / DLL).write_bytes(b"new dll")
    (root / "Binaries" / "Win64" / "UnrealEditor.modules").write_bytes(b"{new}")
    (root / "Binaries" / "Win64" / f"UnrealEditor-{P}.pdb").write_bytes(b"pdb")
    return root


def test_sync_copies_only_what_differs(tmp_path):
    canon = plugin(tmp_path / "canon", b"int a;\nint b;\n")
    (canon / "Source" / P / "B.h").write_bytes(b"x\n")
    copy = plugin(tmp_path / "copy", b"int a;\r\n")
    (copy / "Binaries").mkdir()
    (copy / "Binaries" / "old.dll").write_bytes(b"old")
    uplugin_before = (copy / f"{P}.uplugin").stat().st_mtime_ns

    rels = [f"Source/{P}/Private/A.cpp", f"Source/{P}/B.h"]
    assert plugin_deploy.sync(canon, copy, dry_run=True) == rels
    assert (copy / rels[0]).read_bytes() == b"int a;\r\n"  # dry run wrote nothing
    assert plugin_deploy.sync(canon, copy) == rels
    assert (copy / rels[0]).read_bytes() == b"int a;\nint b;\n"
    assert (copy / rels[1]).read_bytes() == b"x\n"
    assert (copy / f"{P}.uplugin").stat().st_mtime_ns == uplugin_before
    assert (copy / "Binaries" / "old.dll").read_bytes() == b"old"
    assert plugin_drift.drift(canon, copy) == []
    assert plugin_deploy.sync(canon, copy) == []


def test_sync_refuses_a_file_growpy_lacks(tmp_path):
    canon, copy = plugin(tmp_path / "canon"), plugin(tmp_path / "copy")
    (copy / "Source" / P / "Own.cpp").write_bytes(b"x")
    with pytest.raises(plugin_deploy.DeployError, match="Own.cpp"):
        plugin_deploy.sync(canon, copy)
    assert (copy / "Source" / P / "Own.cpp").exists()


def test_build_command_is_the_readme_line(tmp_path):
    # tools/ue_plugins/XRFFEditorScripting/README.md, "Build", step 2
    cmd = plugin_deploy.build_command(Path("E:/UE"), Path("C:/src/p"), Path("D:/pkg"))
    assert Path(cmd[0]) == Path("E:/UE/Engine/Build/BatchFiles/RunUAT.bat")
    assert cmd[1] == "BuildPlugin"
    assert cmd[2] == f"-Plugin={Path('C:/src/p') / (P + '.uplugin')}"
    assert cmd[3:] == [f"-Package={Path('D:/pkg')}", "-TargetPlatforms=Win64"]


def test_install_copies_the_module_and_not_the_pdb(tmp_path):
    copy = plugin(tmp_path / "copy")
    written = plugin_deploy.install(staged(tmp_path / "pkg"), copy)
    target = copy / "Binaries" / "Win64"
    assert sorted(f.name for f in written) == sorted(plugin_deploy.BINARIES)
    assert (target / DLL).read_bytes() == b"new dll"
    assert sorted(f.name for f in target.iterdir()) == sorted(plugin_deploy.BINARIES)


def test_install_fails_when_the_build_left_no_module(tmp_path):
    pkg = staged(tmp_path / "pkg")
    (pkg / "Binaries" / "Win64" / DLL).unlink()
    with pytest.raises(plugin_deploy.DeployError, match="left no"):
        plugin_deploy.install(pkg, plugin(tmp_path / "copy"))


def test_build_failure_is_an_error(tmp_path):
    pkg = staged(tmp_path / "pkg")
    with pytest.raises(plugin_deploy.DeployError, match="exit 3"):
        plugin_deploy.build(
            [sys.executable, "-c", "import sys; print('x'); sys.exit(3)"],
            pkg,
            tmp_path / "b.log",
        )
    assert not pkg.exists()  # an older build must not pass for this one
    assert (tmp_path / "b.log").read_text().strip() == "x"


def test_dry_run_changes_nothing(tmp_path, capsys):
    canon = plugin(tmp_path / "canon", b"int b;\n")
    project = tmp_path / "proj"
    copy = plugin(project / "Plugins" / P)
    bat = tmp_path / "ue" / "Engine" / "Build" / "BatchFiles" / "RunUAT.bat"
    bat.parent.mkdir(parents=True)
    bat.write_text("exit 9")
    args = ["--project", str(project), "--staging", str(tmp_path / "pkg")]
    args += ["--engine", str(tmp_path / "ue"), "--canonical", str(canon), "--dry-run"]
    assert plugin_deploy.main(args) == 0
    out = capsys.readouterr().out
    assert f"sync: Source/{P}/Private/A.cpp" in out and "build: " in out
    assert (copy / "Source" / P / "Private" / "A.cpp").read_bytes() == b"int a;\n"
    assert not (tmp_path / "pkg").exists() and not (copy / "Binaries").exists()
    assert plugin_deploy.main(["--project", str(tmp_path), *args[2:]]) == 1


def test_build_on_one_machine_install_on_another(tmp_path, capsys):
    canon = plugin(tmp_path / "canon", b"int b;\n")
    copy = plugin(tmp_path / "proj" / "Plugins" / P)
    common = ["--canonical", str(canon), "--engine", str(tmp_path / "no_engine")]
    project = ["--project", str(tmp_path / "proj")]

    # the build machine needs the engine and no project
    build_only = ["--staging", str(tmp_path / "pkg"), *common, "--build-only"]
    assert plugin_deploy.main(build_only) == 1
    assert "RunUAT.bat" in capsys.readouterr().err

    # the other machine needs no engine; without the module nothing is synced
    prebuilt = [*project, "--staging", str(tmp_path / "pkg"), *common, "--prebuilt"]
    assert plugin_deploy.main(prebuilt) == 1
    assert (copy / "Source" / P / "Private" / "A.cpp").read_bytes() == b"int a;\n"

    staged(tmp_path / "pkg")
    assert plugin_deploy.main(prebuilt) == 0
    assert "build:" not in capsys.readouterr().out
    assert (copy / "Source" / P / "Private" / "A.cpp").read_bytes() == b"int b;\n"
    assert (copy / "Binaries" / "Win64" / DLL).read_bytes() == b"new dll"
    assert plugin_deploy.main(["--staging", str(tmp_path / "pkg"), *common]) == 1


def test_graph_parameter_functions_pass_the_bag_type_of_their_value():
    # UE StructUtils: EPropertyBagPropertyType::Int32 holds an int32, ::Double a double.
    # A wrapper that mixes them compiles, but its parameter does not read back.
    source = plugin_drift.CANONICAL / "Source" / P
    header = (source / "Public" / "XRFFBlueprintScripting.h").read_text("utf-8")
    cpp = (source / "Private" / "XRFFBlueprintScripting.cpp").read_text("utf-8")
    declared = re.findall(
        r"static FString AddPCGGraph(\w+)Parameter\(.*?, (\w+) DefaultValue\);", header
    )
    assert declared == [("Int", "int32"), ("Double", "double")]
    for name, cpp_type in declared:
        body = cpp.split(f"::AddPCGGraph{name}Parameter(")[1].split("\n}")[0]
        call = re.search(r"<(\w+)>\(.*EPropertyBagPropertyType::(\w+)", body)
        bag_type = {"int32": "Int32", "double": "Double"}[cpp_type]
        assert call.groups() == (cpp_type, bag_type)


# One node as the editor exported it (sandbox BP_XRFF_SeasonDriver.StampSeasonDay,
# 2026-12-21; pin type fields shortened). NodePosY is absent when it is 0.
EXPORTED = """Begin Object Class=/Script/BlueprintGraph.K2Node_IfThenElse Name="T_Br"
   NodePosX=900
   NodeGuid=A6AAB934455FB1327B0E38880C2310E5
   CustomProperties Pin (PinId=BAE382FB495AEF1971654CBD5B797D13,PinName="execute",PinType.PinCategory="exec",PinType.PinSubCategory="",LinkedTo=(T_Get 7EBA51CC46BA26A3AF9F95973E566D52,),bHidden=False,)
   CustomProperties Pin (PinId=7A586B7148E07A05053F66BFE73BDBDE,PinName="Condition",PinType.PinCategory="bool",DefaultValue="true",LinkedTo=(T_Neq 233091C34AEF47729157E1AE469AB492,),bHidden=False,)
   CustomProperties Pin (PinId=1907F9814A67EFB0685E7B8BE58EADA8,PinName="then",PinFriendlyName=NSLOCTEXT("K2Node", "true", "true"),Direction="EGPD_Output",PinType.PinCategory="exec",LinkedTo=(T_Set 5D5822014639FB6B539C60A731EE6035,),bHidden=False,)
   CustomProperties Pin (PinId=5DA9B9CF4962F92DCC532399D601571D,PinName="else",PinFriendlyName=NSLOCTEXT("K2Node", "false", "false"),Direction="EGPD_Output",PinType.PinCategory="exec",bHidden=False,)
End Object
"""  # noqa: E501


def test_parse_pins_reads_an_exported_node():
    pins = bp_text.parse_pins(EXPORTED)
    assert [(p.name, p.direction, p.category) for p in pins] == [
        ("execute", "EGPD_Input", "exec"),
        ("Condition", "EGPD_Input", "bool"),
        ("then", "EGPD_Output", "exec"),
        ("else", "EGPD_Output", "exec"),
    ]
    assert pins[0].id == "BAE382FB495AEF1971654CBD5B797D13"
    assert pins[0].links == [("T_Get", "7EBA51CC46BA26A3AF9F95973E566D52")]
    assert pins[3].links == []
    assert bp_text.position(EXPORTED) == (900, 0)


def test_node_text_is_what_the_r53_build_pasted():
    # the strings 2026-12-11_xrfftwin_fix/f_fix.py pasted into XRFFTwin r53
    assert bp_text.call(
        "T_Get", "GetInt32Parameter", 600, 0, bp_text.PCG_PARAMETERS
    ) == (
        'Begin Object Class=/Script/BlueprintGraph.K2Node_CallFunction Name="T_Get"\n'
        "   FunctionReference=(MemberParent=\"/Script/CoreUObject.Class'/Script/PCG."
        'PCGGraphParametersHelpers\'",MemberName="GetInt32Parameter")\n'
        "   NodePosX=600\n   NodePosY=0\nEnd Object\n"
    )
    assert bp_text.var("T_Day", "Get", "DayOfYear", 300, 350) == (
        'Begin Object Class=/Script/BlueprintGraph.K2Node_VariableGet Name="T_Day"\n'
        '   VariableReference=(MemberName="DayOfYear",bSelfContext=True)\n'
        "   NodePosX=300\n   NodePosY=350\nEnd Object\n"
    )
    macros = "/Engine/EditorBlueprintResources/StandardMacros.StandardMacros"
    assert bp_text.foreach("W_Loop", 600, 0) == (
        'Begin Object Class=/Script/BlueprintGraph.K2Node_MacroInstance Name="W_Loop"\n'
        f"   MacroGraphReference=(MacroGraph=\"/Script/Engine.EdGraph'{macros}"
        f":ForEachLoop'\",GraphBlueprint=\"/Script/Engine.Blueprint'{macros}'\")\n"
        "   NodePosX=600\n   NodePosY=0\nEnd Object\n"
    )


def test_bound_delegate_is_pasted_linked_and_pairs_do_not_share_pin_ids():
    one = bp_text.bound_delegate(
        "W_Del0", "OnPlotGenerating", (1, 2), "W_Bind0", "OnStart", (3, 4)
    )
    two = bp_text.bound_delegate(
        "W_Del1", "OnPlotGenerated", (5, 6), "W_Bind1", "OnDone", (7, 8)
    )
    create, bind = (bp_text.parse_pins(x) for x in one.split("End Object\n")[:2])
    assert 'SelectedFunctionName="OnPlotGenerating"' in one
    assert f'MemberParent="{bp_text.PCG_COMPONENT}",MemberName="OnStart"' in one
    assert create[0].links == [("W_Bind0", bind[0].id)]
    assert bind[0].links == [("W_Del0", create[0].id)]
    ids = {p.id for x in (one, two) for p in bp_text.parse_pins(x)}
    assert len(ids) == 4
