"""Plot binding and surround refresh of the library season driver (E282 stage 2b).

Editor Python; put this folder on ``sys.path``, then::

    import season_driver_build
    season_driver_build.build(unreal.load_asset(season_driver_build.DRIVER), log)

``BP_XRFF_SeasonDriver`` is the one writer of the season state (design D1). After
``build`` it also carries its day into every tree generation and the surround:

- ``OnPlotGenerating(PCGComponent)``: counts, then ``StampSeasonDay``. Bound to
  ``OnPCGGraphStartGeneratingExternal``, which the engine broadcasts inside
  ``Generate`` before the graph executes. The plot's owner still regenerates.
- ``OnPlotGenerated(PCGComponent)``: starts ``RefreshSurround`` 1 s later (bound to
  ``OnPCGGraphGeneratedExternal``; a new call restarts the timer).
- ``RefreshSurround``: every PCG volume that runs ``SurroundGraph`` gets the day
  (``StampSeasonDay``) and a full runtime refresh. ``SurroundGraph`` is set on the
  level instance, so the library names no project graph; unset = nothing happens.
- ``WatchPlots``: binds the two functions on the PCG component of every
  ``PlotClass`` actor (bind is AddUnique). ``SetDayOfYear`` ends with it, so the
  binding exists before the regeneration its caller starts next.
- ``PlotGenerationCount`` / ``SurroundRefreshCount``: how often each ran, for checks.

Idempotent: a graph that exists is left alone. ``build`` neither compiles for the
verdict nor saves; the caller does both with its own compile check.
"""

import re

import bp_text as T
import unreal as u

DRIVER = "/Game/00_XRFF/30_Forest/TreeLibrary/Materials/Season/BP_XRFF_SeasonDriver"
PARAM = "SeasonDay"
DELAY_S = 1.0
GRAPHS = ("OnPlotGenerating", "OnPlotGenerated", "RefreshSurround", "WatchPlots")
BINDINGS = (  # (delegate of the PCG component, function of the driver)
    ("OnPCGGraphStartGeneratingExternal", "OnPlotGenerating"),
    ("OnPCGGraphGeneratedExternal", "OnPlotGenerated"),
)
TIPS = {
    "SurroundGraph": "The PCG graph of the surrounding forest. Set it on the level "
    "instance: the library names no project graph. RefreshSurround gives every "
    "PCG volume that runs it the day and rebuilds it. Not set: no surround refresh.",
    "PlotGenerationCount": "How often a PlotClass component started generating "
    "since BeginPlay (OnPlotGenerating). Read by the season checks.",
    "SurroundRefreshCount": "How often RefreshSurround ran with a SurroundGraph "
    "since BeginPlay. Read by the season checks.",
    "PlotClass": "Actors whose PCG component draws the trees. Set it on the level "
    "instance. Their graph needs the int32 parameter SeasonDay and "
    "PCGSub_XRFF_LeafOff before the mesh spawner. Their owner regenerates them; "
    "WatchPlots binds OnPlotGenerating, which feeds the day into each generation.",
}
S = u.XRFFBlueprintScripting
BEL = u.BlueprintEditorLibrary
GREEN = u.LinearColor(0.2, 0.5, 0.3, 1.0)


def _comment(graph, nodes, text):
    S.add_comment_around_nodes(graph, nodes, "Season (E282 D1): " + text, GREEN, 40.0)


def _function(bp, name, component_param=False):
    """A new function graph (None if it exists) and its entry node."""
    if BEL.find_graph(bp, name):
        return None, None
    graph = BEL.add_function_graph(bp, name)
    T.need(graph, "add function " + name)
    if component_param:
        kind = BEL.get_object_reference_type(u.PCGComponent.static_class())
        ok = S.add_parameter(bp, name, "PCGComponent", kind, False)
        T.need(ok, name + ": parameter PCGComponent not added")
    S.refresh_all_nodes(bp)
    entry = T.node_of(graph, "K2Node_FunctionEntry")
    T.need(len(entry) == 1, f"{name} entry nodes: {entry}")
    return graph, entry[0]


def _counter(graph, bp, member, x, y):
    """member = member + 1; returns (the Set node, the new nodes)."""
    want = {"get": (x, y + 200), "add": (x, y + 350), "set": (x + 300, y)}
    text = (
        T.var("C_Get", "Get", member, *want["get"])
        + T.call("C_Add", "Add_IntInt", *want["add"], T.MATHS)
        + T.var("C_Set", "Set", member, *want["set"])
    )
    n, new = T.import_named(graph, bp, text, want)
    T.default(graph, n["add"], "B", 1)
    T.link(graph, n["get"], member, n["add"], "A")
    T.link(graph, n["add"], "ReturnValue", n["set"], member)
    return n["set"], new


def variables(bp, say):
    have = {x.split("|")[0] for x in S.describe_variables(bp)}
    T.need("PlotClass" in have and "DayOfYear" in have, f"driver variables: {have}")
    kinds = {
        "SurroundGraph": BEL.get_object_reference_type(u.PCGGraph.static_class()),
        "PlotGenerationCount": BEL.get_basic_type_by_name("int"),
        "SurroundRefreshCount": BEL.get_basic_type_by_name("int"),
    }
    for name, kind in kinds.items():
        if name not in have:
            T.need(BEL.add_member_variable(bp, name, kind), "add variable " + name)
            say(f"variable {name} added")
    for name in ("SurroundGraph", "PlotClass"):
        BEL.set_blueprint_variable_instance_editable(bp, name, True)
    for name, tip in TIPS.items():
        T.need(S.set_variable_tooltip(bp, name, tip), "tooltip " + name)


def on_plot_generating(bp, say):
    g, entry = _function(bp, "OnPlotGenerating", component_param=True)
    if not g:
        return
    count, new = _counter(g, bp, "PlotGenerationCount", 300, 0)
    n, more = T.import_named(
        g, bp, T.call("O_Stamp", "StampSeasonDay", 900, 0), {"stamp": (900, 0)}
    )
    T.link(g, entry, "then", count, "execute")
    T.link(g, count, "then", n["stamp"], "execute")
    T.link(g, entry, "PCGComponent", n["stamp"], "PCGComponent")
    _comment(g, new + more, "a plot starts generating -> the day into that generation")
    S.set_function_description(
        bp,
        "OnPlotGenerating",
        "Bound by WatchPlots to OnPCGGraphStartGeneratingExternal of a plot: counts "
        "the generation and stamps DayOfYear into it (StampSeasonDay).",
        "Season",
    )
    say("OnPlotGenerating built")


def on_plot_generated(bp, say):
    g, entry = _function(bp, "OnPlotGenerated", component_param=True)
    if not g:
        return
    text = T.call("G_Timer", "K2_SetTimer", 300, 0, T.SYSTEM)
    n, new = T.import_named(g, bp, text, {"timer": (300, 0)})
    T.default(g, n["timer"], "FunctionName", "RefreshSurround")
    T.default(g, n["timer"], "Time", DELAY_S)
    T.link(g, entry, "then", n["timer"], "execute")
    _comment(g, new, f"the plot has generated -> the surround {DELAY_S:.0f} s later")
    S.set_function_description(
        bp,
        "OnPlotGenerated",
        "Bound by WatchPlots to OnPCGGraphGeneratedExternal of a plot: starts "
        f"RefreshSurround {DELAY_S:.0f} s later; a new call restarts the timer. "
        "Surround cells built while the plot was empty stayed empty (XRFF-803).",
        "Season",
    )
    say("OnPlotGenerated built")


def refresh_surround(bp, say):
    g, entry = _function(bp, "RefreshSurround")
    if not g:
        return
    count, counted = _counter(g, bp, "SurroundRefreshCount", 600, 0)
    want = {
        "sur": (300, 400),
        "valid": (300, 250),
        "br0": (300, 0),
        "all": (1200, 0),
        "loop": (1500, 0),
        "comp": (1800, 0),
        "graph": (1800, 300),
        "eq": (2100, 300),
        "br": (2100, 0),
        "stamp": (2400, 0),
        "ref": (2700, 0),
    }
    text = (
        T.var("R_Sur", "Get", "SurroundGraph", *want["sur"])
        + T.call("R_Valid", "IsValid", *want["valid"], T.SYSTEM)
        + T.branch("R_Br0", *want["br0"])
        + T.call("R_All", "GetAllActorsOfClass", *want["all"], T.STATICS)
        + T.foreach("R_Loop", *want["loop"])
        + T.call("R_Comp", "GetComponentByClass", *want["comp"], T.ACTOR)
        + T.call("R_Graph", "GetGraph", *want["graph"], T.PCG_COMPONENT)
        + T.call("R_Eq", "EqualEqual_ObjectObject", *want["eq"], T.MATHS)
        + T.branch("R_Br", *want["br"])
        + T.call("R_Stamp", "StampSeasonDay", *want["stamp"])
        + T.call("R_Ref", "RefreshPCGRuntimeComponent", *want["ref"], T.PCG_HELPERS)
    )
    n, new = T.import_named(g, bp, text, want)
    T.default_obj(g, n["all"], "ActorClass", u.PCGVolume.static_class())
    T.default_obj(g, n["comp"], "ComponentClass", u.PCGComponent.static_class())
    S.refresh_all_nodes(bp)
    for a, pa, b, pb in (
        (n["sur"], "SurroundGraph", n["valid"], "Object"),
        (n["valid"], "ReturnValue", n["br0"], "Condition"),
        (n["all"], "OutActors", n["loop"], "Array"),
        (n["loop"], "Array Element", n["comp"], "self"),
        (n["comp"], "ReturnValue", n["graph"], "self"),
        (n["graph"], "ReturnValue", n["eq"], "A"),
        (n["sur"], "SurroundGraph", n["eq"], "B"),
        (n["eq"], "ReturnValue", n["br"], "Condition"),
        (n["comp"], "ReturnValue", n["stamp"], "PCGComponent"),
        (n["comp"], "ReturnValue", n["ref"], "InComponent"),
        (entry, "then", n["br0"], "execute"),
        (n["br0"], "then", count, "execute"),
        (count, "then", n["all"], "execute"),
        (n["all"], "then", n["loop"], "Exec"),  # macro tunnel pin name
        (n["br"], "then", n["stamp"], "execute"),
        (n["stamp"], "then", n["ref"], "execute"),
    ):
        T.link(g, a, pa, b, pb)
    _loop_body(g, n["loop"], n["comp"], n["br"])
    me = T.world_self(g, [n["all"]], 1200, 400)
    _comment(
        g,
        counted + new + ([me] if me else []),
        "the day into every PCG volume that runs SurroundGraph, then rebuild it",
    )
    S.set_function_description(
        bp,
        "RefreshSurround",
        "Stamps DayOfYear into every PCGVolume whose graph is SurroundGraph and "
        "refreshes it (Refresh PCG Runtime Component: full cleanup and "
        "regeneration). Started by OnPlotGenerated through a timer.",
        "Season",
    )
    say("RefreshSurround built")


def _loop_body(graph, loop, comp, then):
    """ForEach body -> comp (if it has exec pins) -> then."""
    if T.has_exec(graph, comp):
        T.link(graph, loop, "LoopBody", comp, "execute")
        T.link(graph, comp, "then", then, "execute")
    else:
        T.link(graph, loop, "LoopBody", then, "execute")


def watch_plots(bp, say):
    # Create Event resolves the bound functions in the compiled class
    BEL.compile_blueprint(bp)
    g, entry = _function(bp, "WatchPlots")
    if not g:
        return
    want = {
        "cls": (300, 300),
        "all": (300, 0),
        "loop": (600, 0),
        "comp": (900, 0),
        "valid": (900, 300),
        "br": (1200, 0),
        "del0": (1200, 300),
        "bind0": (1500, 0),
        "del1": (1500, 600),
        "bind1": (1800, 0),
    }
    text = (
        T.var("W_Cls", "Get", "PlotClass", *want["cls"])
        + T.call("W_All", "GetAllActorsOfClass", *want["all"], T.STATICS)
        + T.foreach("W_Loop", *want["loop"])
        + T.call("W_Comp", "GetComponentByClass", *want["comp"], T.ACTOR)
        + T.call("W_Valid", "IsValid", *want["valid"], T.SYSTEM)
        + T.branch("W_Br", *want["br"])
    )
    for i, (member, func) in enumerate(BINDINGS):
        text += T.bound_delegate(
            f"W_Del{i}", func, want[f"del{i}"], f"W_Bind{i}", member, want[f"bind{i}"]
        )
    n, new = T.import_named(g, bp, text, want)
    T.default_obj(g, n["comp"], "ComponentClass", u.PCGComponent.static_class())
    S.refresh_all_nodes(bp)
    for a, pa, b, pb in (
        (n["cls"], "PlotClass", n["all"], "ActorClass"),
        (n["all"], "OutActors", n["loop"], "Array"),
        (n["loop"], "Array Element", n["comp"], "self"),
        (n["comp"], "ReturnValue", n["valid"], "Object"),
        (n["valid"], "ReturnValue", n["br"], "Condition"),
        (n["comp"], "ReturnValue", n["bind0"], "self"),
        (n["comp"], "ReturnValue", n["bind1"], "self"),
        (entry, "then", n["all"], "execute"),
        (n["all"], "then", n["loop"], "Exec"),
        (n["br"], "then", n["bind0"], "execute"),
        (n["bind0"], "then", n["bind1"], "execute"),
    ):
        T.link(g, a, pa, b, pb)
    _loop_body(g, n["loop"], n["comp"], n["br"])
    S.refresh_all_nodes(bp)
    me = T.world_self(g, [n["all"]], 300, 500)
    _comment(
        g,
        new + ([me] if me else []),
        "every PlotClass PCG component calls OnPlotGenerating when it starts "
        "generating and OnPlotGenerated when it is done (bind is AddUnique)",
    )
    S.set_function_description(
        bp,
        "WatchPlots",
        "Binds OnPlotGenerating and OnPlotGenerated to the PCG component of every "
        "PlotClass actor. Called at the end of SetDayOfYear.",
        "Season",
    )
    say("WatchPlots built")


def day_calls_watch(bp, say):
    g = BEL.find_graph(bp, "SetDayOfYear")
    T.need(g, "driver has no SetDayOfYear")
    if '"WatchPlots"' in S.export_nodes(g, []):
        return
    writes = [
        x
        for x in T.node_of(g, "K2Node_CallFunction")
        if 'MemberName="SetScalarParameterValue"' in S.export_nodes(g, [x])
    ]
    T.need(len(writes) == 1, f"SetDayOfYear collection writes: {writes}")
    after = T.links_of(g, writes[0], "then")
    T.need(not after, f"SetDayOfYear: the write is already followed by {after}")
    n, _ = T.import_named(
        g, bp, T.call("D_Watch", "WatchPlots", 850, 0), {"watch": (850, 0)}
    )
    T.link(g, writes[0], "then", n["watch"], "execute")
    S.set_function_description(
        bp,
        "SetDayOfYear",
        "The season function's day of year (lab book E240): sets DayOfYear and the "
        "season collection's 'Day Of Year' (leaf colour), then WatchPlots. "
        "Regenerates nothing: the plot's owner does, and each generation takes the "
        "day through OnPlotGenerating.",
        "Season",
    )
    say("SetDayOfYear ends with WatchPlots")


def check(bp):
    """Raise unless the built graphs are there and both bindings kept their names."""
    for name in GRAPHS:
        T.need(BEL.find_graph(bp, name), "driver lacks " + name)
    text = S.export_nodes(BEL.find_graph(bp, "WatchPlots"), [])
    for member, func in BINDINGS:
        T.need(
            f'MemberName="{member}"' in text,
            "WatchPlots does not bind " + member,
        )
        named = re.search(rf'SelectedFunctionName="?{func}\b', text)
        T.need(named, "a Create Event lost its function name " + func)
    day = S.export_nodes(BEL.find_graph(bp, "SetDayOfYear"), [])
    T.need('"WatchPlots"' in day, "SetDayOfYear does not call WatchPlots")


def build(bp, say=print):
    """Add the plot binding and the surround refresh to the driver Blueprint."""
    T.need(BEL.find_graph(bp, "StampSeasonDay"), "driver has no StampSeasonDay")
    variables(bp, say)
    on_plot_generating(bp, say)
    on_plot_generated(bp, say)
    refresh_surround(bp, say)
    watch_plots(bp, say)
    day_calls_watch(bp, say)
    S.refresh_all_nodes(bp)
    check(bp)
