"""Plot binding of the library season driver (E282 stage 2b, way (a)).

Editor Python; put this folder on ``sys.path``, then::

    import season_driver_build
    season_driver_build.build(unreal.load_asset(season_driver_build.DRIVER), log)

``BP_XRFF_SeasonDriver`` is the one writer of the season state (design D1). After
``build`` it also carries its day into every tree generation:

- ``OnPlotGenerating(PCGComponent)``: counts, then ``StampSeasonDay``. Bound to
  ``OnPCGGraphStartGeneratingExternal``, which the engine broadcasts inside
  ``Generate`` before the graph executes. The plot's owner still regenerates.
- ``WatchPlots``: binds it on the PCG component of every ``PlotClass`` actor (bind
  is AddUnique). ``SetDayOfYear`` ends with it, so the binding exists before the
  regeneration its caller starts next.
- ``PlotGenerationCount``: how often it ran, for checks.

The surround is not the driver's (owner 12-21, way (a)): the scenario manager sets
its day before the plot regenerates and refreshes it after. Moved to the driver, the
day came after the plot generation and surround cells rebuilt by the plot kept the
old day (E282 stage 2b run 3).

Idempotent: a graph that exists is left alone. ``build`` neither compiles for the
verdict nor saves; the caller does both with its own compile check.
"""

import re

import bp_text as T
import unreal as u

DRIVER = "/Game/00_XRFF/30_Forest/TreeLibrary/Materials/Season/BP_XRFF_SeasonDriver"
PARAM = "SeasonDay"
GRAPHS = ("OnPlotGenerating", "WatchPlots")
# (delegate of the PCG component, function of the driver)
BINDING = ("OnPCGGraphStartGeneratingExternal", "OnPlotGenerating")
TIPS = {
    "PlotGenerationCount": "How often a PlotClass component started generating "
    "since BeginPlay (OnPlotGenerating). Read by the season checks.",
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
    if "PlotGenerationCount" not in have:
        kind = BEL.get_basic_type_by_name("int")
        T.need(BEL.add_member_variable(bp, "PlotGenerationCount", kind), "add variable")
        say("variable PlotGenerationCount added")
    BEL.set_blueprint_variable_instance_editable(bp, "PlotClass", True)
    for name, tip in TIPS.items():
        T.need(S.set_variable_tooltip(bp, name, tip), "tooltip " + name)


def on_plot_generating(bp, say):
    g, entry = _function(bp, "OnPlotGenerating", component_param=True)
    if not g:
        return
    count, new = _counter(g, bp, "PlotGenerationCount", 300, 0)
    want = {"stamp": (900, 0)}
    n, more = T.import_named(g, bp, T.call("O_Stamp", "StampSeasonDay", 900, 0), want)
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
    }
    text = (
        T.var("W_Cls", "Get", "PlotClass", *want["cls"])
        + T.call("W_All", "GetAllActorsOfClass", *want["all"], T.STATICS)
        + T.foreach("W_Loop", *want["loop"])
        + T.call("W_Comp", "GetComponentByClass", *want["comp"], T.ACTOR)
        + T.call("W_Valid", "IsValid", *want["valid"], T.SYSTEM)
        + T.branch("W_Br", *want["br"])
    )
    member, func = BINDING
    text += T.bound_delegate(
        "W_Del0", func, want["del0"], "W_Bind0", member, want["bind0"]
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
        (entry, "then", n["all"], "execute"),
        (n["all"], "then", n["loop"], "Exec"),
        (n["br"], "then", n["bind0"], "execute"),
    ):
        T.link(g, a, pa, b, pb)
    _loop_body(g, n["loop"], n["comp"], n["br"])
    S.refresh_all_nodes(bp)
    me = T.world_self(g, [n["all"]], 300, 500)
    _comment(
        g,
        new + ([me] if me else []),
        "every PlotClass PCG component calls OnPlotGenerating when it starts "
        "generating (bind is AddUnique)",
    )
    S.set_function_description(
        bp,
        "WatchPlots",
        "Binds OnPlotGenerating to the PCG component of every PlotClass actor. "
        "Called at the end of SetDayOfYear.",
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
    member, func = BINDING
    T.need(f'MemberName="{member}"' in text, "WatchPlots does not bind " + member)
    named = re.search(rf'SelectedFunctionName="?{func}\b', text)
    T.need(named, "a Create Event lost its function name " + func)
    day = S.export_nodes(BEL.find_graph(bp, "SetDayOfYear"), [])
    T.need('"WatchPlots"' in day, "SetDayOfYear does not call WatchPlots")


def build(bp, say=print):
    """Add the plot binding to the driver Blueprint."""
    T.need(BEL.find_graph(bp, "StampSeasonDay"), "driver has no StampSeasonDay")
    variables(bp, say)
    on_plot_generating(bp, say)
    watch_plots(bp, say)
    day_calls_watch(bp, say)
    S.refresh_all_nodes(bp)
    check(bp)
