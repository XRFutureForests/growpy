"""The season driver build (ue_scripts/season_driver_build.py) on a fake editor.

Spec (lab book E282, design D1; round 3 rule 12-21): a plot generation is counted
and stamped with the driver's day, and the surround gets the same day at that moment;
a finished plot starts the surround refresh, which only refreshes (a stamp and a
refresh in one tick left mixed days, run 3); ``SetDayOfYear`` ends with
``WatchPlots``, which binds both on every plot component; a second run adds nothing."""

import importlib.util
import re
import sys
import types

import pytest

from growpy.tools.ue_compare import UE_SCRIPTS

ENTRY = (
    'Begin Object Class=/Script/BlueprintGraph.K2Node_FunctionEntry Name="Entry"\n'
    '   CustomProperties Pin (PinId=E1,PinName="then",Direction="EGPD_Output",'
    'PinType.PinCategory="exec",)\nEnd Object\n'
)
# SetDayOfYear as the sandbox driver has it (r236): the collection write is last
DAY_WRITE = (
    'Begin Object Class=/Script/BlueprintGraph.K2Node_CallFunction Name="D_Mpc"\n'
    "   FunctionReference=(MemberParent=\"/Script/CoreUObject.Class'/Script/Engine."
    'KismetMaterialLibrary\'",MemberName="SetScalarParameterValue")\n'
    '   CustomProperties Pin (PinId=A1,PinName="execute",'
    'PinType.PinCategory="exec",)\n'
    '   CustomProperties Pin (PinId=A2,PinName="then",Direction="EGPD_Output",'
    'PinType.PinCategory="exec",)\nEnd Object\n'
)
BLOCK = re.compile(r'Begin Object Class=\S+\.(\w+) Name="([^"]+)".*?End Object\n', re.S)


class Graph:
    def __init__(self, text):
        self.nodes, self.links = {}, []
        self.paste(text)

    def paste(self, text):
        new = [(m.group(2), m.group(0)) for m in BLOCK.finditer(text)]
        assert not {n for n, _ in new} & set(self.nodes), "node name pasted twice"
        self.nodes.update(new)
        return [n for n, _ in new]


class Blueprint:
    def __init__(self):
        self.vars = ["PlotClass", "DayOfYear", "WeatherCollection"]
        self.graphs = {
            "StampSeasonDay": Graph(ENTRY),
            "SetDayOfYear": Graph(ENTRY + DAY_WRITE),
        }


class Scripting:
    @staticmethod
    def describe_variables(bp):
        return [v + "|Default|int||" for v in bp.vars]

    @staticmethod
    def describe_graph(g):
        return [f"{n}|t|0|0|0|0|{BLOCK.match(t).group(1)}" for n, t in g.nodes.items()]

    @staticmethod
    def export_nodes(g, names):
        return "".join(g.nodes[n] for n in (names or g.nodes))

    @staticmethod
    def import_nodes(g, text, _x, _y):
        return g.paste(text)

    @staticmethod
    def link_pins(g, a, pin_a, b, pin_b):
        assert a in g.nodes and b in g.nodes
        g.links.append((a, pin_a, b, pin_b))
        return True

    @staticmethod
    def add_parameter(bp, func, name, _kind, _output):
        return func in bp.graphs and name == "PCGComponent"


class Library:
    @staticmethod
    def find_graph(bp, name):
        return bp.graphs.get(name)

    @staticmethod
    def add_function_graph(bp, name):
        assert name not in bp.graphs
        bp.graphs[name] = Graph(ENTRY)
        return bp.graphs[name]

    @staticmethod
    def add_member_variable(bp, name, _kind):
        bp.vars.append(name)
        return True


@pytest.fixture
def build(monkeypatch):
    fake = types.SimpleNamespace(
        XRFFBlueprintScripting=Scripting,
        BlueprintEditorLibrary=Library,
        LinearColor=lambda *a: a,
    )
    yes = staticmethod(lambda *a, **k: True)
    for name in (
        "set_pin_default_value",
        "set_pin_default_object",
        "refresh_all_nodes",
        "set_variable_tooltip",
        "set_function_description",
        "add_comment_around_nodes",
    ):
        setattr(Scripting, name, yes)
    for name in (
        "get_object_reference_type",
        "get_basic_type_by_name",
        "set_blueprint_variable_instance_editable",
        "compile_blueprint",
    ):
        setattr(Library, name, yes)
    for cls in ("PCGComponent", "PCGGraph", "PCGVolume"):
        setattr(fake, cls, types.SimpleNamespace(static_class=lambda cls=cls: cls))
    monkeypatch.setitem(sys.modules, "unreal", fake)
    monkeypatch.syspath_prepend(str(UE_SCRIPTS))
    spec = importlib.util.spec_from_file_location(
        "season_driver_build_under_test", UE_SCRIPTS / "season_driver_build.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_build_wires_the_design_and_is_idempotent(build):
    bp, log = Blueprint(), []
    build.build(bp, log.append)

    assert set(build.GRAPHS) <= set(bp.graphs)
    new = ("SurroundGraph", "PlotGenerationCount", "SurroundRefreshCount")
    assert bp.vars[3:] == list(new)
    gen = bp.graphs["OnPlotGenerating"].links
    assert ("Entry", "then", "C_Set", "execute") in gen  # count first
    assert ("C_Set", "then", "O_Stamp", "execute") in gen  # then stamp
    assert ("Entry", "PCGComponent", "O_Stamp", "PCGComponent") in gen
    assert ("O_Stamp", "then", "O_Sur", "execute") in gen  # then the surround's day
    assert 'MemberName="StampSurround"' in bp.graphs["OnPlotGenerating"].nodes["O_Sur"]
    done = bp.graphs["OnPlotGenerated"]
    assert ("Entry", "then", "G_Timer", "execute") in done.links
    stamp = bp.graphs["StampSurround"]
    for link in (
        ("Entry", "then", "U_Br0", "execute"),  # nothing without a SurroundGraph
        ("U_Br0", "then", "U_All", "execute"),  # not counted
        ("U_Sur", "SurroundGraph", "U_Eq", "B"),
        ("U_Br", "then", "U_Act", "execute"),  # only volumes running that graph
        ("U_Comp", "ReturnValue", "U_Act", "PCGComponent"),
    ):
        assert link in stamp.links
    assert 'MemberName="StampSeasonDay"' in stamp.nodes["U_Act"]
    ring = bp.graphs["RefreshSurround"]
    for link in (
        ("Entry", "then", "R_Br0", "execute"),
        ("R_Br0", "then", "C_Set", "execute"),  # counted
        ("C_Set", "then", "R_All", "execute"),
        ("R_Br", "then", "R_Act", "execute"),
        ("R_Comp", "ReturnValue", "R_Act", "InComponent"),
    ):
        assert link in ring.links
    assert 'MemberName="RefreshPCGRuntimeComponent"' in ring.nodes["R_Act"]
    assert not any("StampSeasonDay" in t for t in ring.nodes.values())  # refresh only
    watch = bp.graphs["WatchPlots"]
    assert ("W_Br", "then", "W_Bind0", "execute") in watch.links
    assert ("W_Bind0", "then", "W_Bind1", "execute") in watch.links
    for i, (member, func) in enumerate(build.BINDINGS):
        assert f'MemberName="{member}"' in watch.nodes[f"W_Bind{i}"]
        assert f'SelectedFunctionName="{func}"' in watch.nodes[f"W_Del{i}"]
    day = bp.graphs["SetDayOfYear"]
    assert day.links == [("D_Mpc", "then", "D_Watch", "execute")]

    sizes = {k: (len(g.nodes), len(g.links)) for k, g in bp.graphs.items()}
    build.build(bp, log.append)
    assert sizes == {k: (len(g.nodes), len(g.links)) for k, g in bp.graphs.items()}
    assert len(bp.vars) == 6 and len(log) == 9


def test_build_stops_on_a_driver_without_the_stamp(build):
    bp = Blueprint()
    del bp.graphs["StampSeasonDay"]
    with pytest.raises(RuntimeError, match="StampSeasonDay"):
        build.build(bp)
    assert list(bp.graphs) == ["SetDayOfYear"]
