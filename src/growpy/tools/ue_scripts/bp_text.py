"""Blueprint graph edits as copy-paste text (editor Python, XRFFEditorScripting).

The helpers that every Blueprint build script of the two projects carried as a
copy: node text for ``import_nodes``, the pin table of ``export_nodes`` and the
checked link and default calls. A script puts this folder on ``sys.path`` and
imports the module; nothing runs at import.

The text builders and ``parse_pins`` are pure (tested without the engine). Every
editor call raises ``BlueprintEditError`` instead of returning False.
"""

from __future__ import annotations

import re
import uuid
from typing import NamedTuple

ACTOR = "/Script/CoreUObject.Class'/Script/Engine.Actor'"
MATHS = "/Script/CoreUObject.Class'/Script/Engine.KismetMathLibrary'"
SYSTEM = "/Script/CoreUObject.Class'/Script/Engine.KismetSystemLibrary'"
STATICS = "/Script/CoreUObject.Class'/Script/Engine.GameplayStatics'"
PCG_COMPONENT = "/Script/CoreUObject.Class'/Script/PCG.PCGComponent'"
PCG_PARAMETERS = "/Script/CoreUObject.Class'/Script/PCG.PCGGraphParametersHelpers'"
PCG_HELPERS = "/Script/CoreUObject.Class'/Script/PCG.PCGBlueprintHelpers'"
_MACROS = "/Engine/EditorBlueprintResources/StandardMacros.StandardMacros"
_NODE = 'Begin Object Class=/Script/BlueprintGraph.%s Name="%s"\n%s'
_NODE += "   NodePosX=%d\n   NodePosY=%d\n%sEnd Object\n"
_PIN_RE = re.compile(r"CustomProperties Pin \((.*)\)\s*$", re.M)


class BlueprintEditError(RuntimeError):
    """A graph edit the editor refused."""


class Pin(NamedTuple):
    name: str
    direction: str
    category: str
    id: str
    links: list[tuple[str, str]]  # (linked node, linked pin id)


# ---------- pure ----------
def parse_pins(text: str) -> list[Pin]:
    """The pins of one exported node. An input pin carries no Direction field."""
    out = []
    for m in _PIN_RE.finditer(text):
        t = m.group(1)

        def field(key: str, t: str = t) -> str:
            hit = re.search(key + r'=("?)([^",)]*)\1', t)
            return hit.group(2) if hit else ""

        lk = re.search(r"LinkedTo=\(([^)]*)\)", t)
        pairs = lk.group(1).split(",") if lk else []
        links = [(p.split()[0], p.split()[1]) for p in pairs if p.strip()]
        out.append(
            Pin(
                field("PinName"),
                field("Direction") or "EGPD_Input",
                field("PinCategory"),
                field("PinId"),
                links,
            )
        )
    return out


def position(text: str) -> tuple[int, int]:
    """(NodePosX, NodePosY) of one exported node; a missing field reads 0."""
    xy = [re.search(rf"NodePos{a}=(-?\d+)", text) for a in "XY"]
    return (int(xy[0].group(1)) if xy[0] else 0, int(xy[1].group(1)) if xy[1] else 0)


def _node(cls: str, name: str, body: str, x: int, y: int, tail: str = "") -> str:
    return _NODE % (cls, name, body, x, y, tail)


def _member(member: str, parent: str | None) -> str:
    if parent is None:
        return f'MemberName="{member}",bSelfContext=True'
    return f'MemberParent="{parent}",MemberName="{member}"'


def call(name: str, member: str, x: int, y: int, parent: str | None = None) -> str:
    """A function call; ``parent`` None = a function of the Blueprint itself."""
    body = f"   FunctionReference=({_member(member, parent)})\n"
    return _node("K2Node_CallFunction", name, body, x, y)


def var(
    name: str, kind: str, member: str, x: int, y: int, parent: str | None = None
) -> str:
    """A variable node; ``kind`` is Get or Set."""
    body = f"   VariableReference=({_member(member, parent)})\n"
    return _node("K2Node_Variable" + kind, name, body, x, y)


def branch(name: str, x: int, y: int) -> str:
    return _node("K2Node_IfThenElse", name, "", x, y)


def self_node(name: str, x: int, y: int) -> str:
    return _node("K2Node_Self", name, "", x, y)


def foreach(name: str, x: int, y: int) -> str:
    body = (
        "   MacroGraphReference=(MacroGraph="
        f"\"/Script/Engine.EdGraph'{_MACROS}:ForEachLoop'\""
        f",GraphBlueprint=\"/Script/Engine.Blueprint'{_MACROS}'\")\n"
    )
    return _node("K2Node_MacroInstance", name, body, x, y)


def event(name: str, member: str, x: int, y: int) -> str:
    """An actor event override (ReceiveBeginPlay ...)."""
    body = f'   EventReference=(MemberParent="{ACTOR}",MemberName="{member}")\n'
    return _node("K2Node_Event", name, body + "   bOverrideFunction=True\n", x, y)


def bound_delegate(
    dname: str,
    func: str,
    dxy: tuple[int, int],
    bname: str,
    member: str,
    bxy: tuple[int, int],
    parent: str = PCG_COMPONENT,
) -> str:
    """Create Event + Bind Event pasted already linked.

    An unlinked Create Event drops its function name when the nodes are refreshed
    (no signature to check it against), so the link must exist in the pasted text.
    The pin ids come from the node names: two pairs in one graph must not share.
    """
    a = uuid.uuid5(uuid.NAMESPACE_OID, dname).hex.upper()
    b = uuid.uuid5(uuid.NAMESPACE_OID, bname).hex.upper()
    create = _node(
        "K2Node_CreateDelegate",
        dname,
        f'   SelectedFunctionName="{func}"\n',
        *dxy,
        f'   CustomProperties Pin (PinId={a},PinName="OutputDelegate",'
        'Direction="EGPD_Output",PinType.PinCategory="delegate",'
        f"LinkedTo=({bname} {b},),)\n",
    )
    bind = _node(
        "K2Node_AddDelegate",
        bname,
        f'   DelegateReference=(MemberParent="{parent}",MemberName="{member}")\n',
        *bxy,
        f'   CustomProperties Pin (PinId={b},PinName="Delegate",'
        f'PinType.PinCategory="delegate",LinkedTo=({dname} {a},),)\n',
    )
    return create + bind


# ---------- editor ----------
def _s():
    import unreal

    return unreal.XRFFBlueprintScripting


def need(ok, what: str) -> None:
    if not ok:
        raise BlueprintEditError(what)


def pins(graph, node: str) -> list[Pin]:
    return parse_pins(_s().export_nodes(graph, [node]))


def links_of(graph, node: str, pin: str) -> list[tuple[str, str]]:
    """[(other node, other pin name)] linked to node.pin."""
    mine = [p for p in pins(graph, node) if p.name == pin]
    need(
        mine,
        f"no pin {node}.{pin} (has {[p.name for p in pins(graph, node)]})",
    )
    out = []
    for other, pin_id in mine[0].links:
        out.append((other, next(p.name for p in pins(graph, other) if p.id == pin_id)))
    return out


def all_nodes(graph) -> list[str]:
    return [x.split("|")[0] for x in _s().describe_graph(graph)]


def node_of(graph, cls: str) -> list[str]:
    """Names of the graph's nodes of one node class (K2Node_FunctionEntry ...)."""
    return [
        x.split("|")[0] for x in _s().describe_graph(graph) if x.endswith("|" + cls)
    ]


def has_exec(graph, node: str) -> bool:
    return any(p.category == "exec" for p in pins(graph, node))


def import_named(graph, bp, text: str, want: dict[str, tuple[int, int]]):
    """Paste ``text``; returns ({key: node name}, [all new names]).

    The editor renames pasted nodes, so each is found again by its position:
    ``want`` maps a key to the (x, y) its node was written with.
    """
    new = list(_s().import_nodes(graph, text, 0, 0))
    need(len(new) == len(want), f"imported {new}, wanted {sorted(want)}")
    _s().refresh_all_nodes(bp)
    got = {position(_s().export_nodes(graph, [n])): n for n in new}
    lost = set(want.values()) - set(got)
    need(not lost, f"imported positions {sorted(got)}, missing {sorted(lost)}")
    return {k: got[xy] for k, xy in want.items()}, new


def link(graph, a: str, pin_a: str, b: str, pin_b: str) -> None:
    ok = _s().link_pins(graph, a, pin_a, b, pin_b)
    if not ok:
        names = [[p.name for p in pins(graph, n)] for n in (a, b)]
        raise BlueprintEditError(
            "link {}.{} -> {}.{} (pins {} / {})".format(a, pin_a, b, pin_b, *names)
        )


def default(graph, node: str, pin: str, value) -> None:
    ok = _s().set_pin_default_value(graph, node, pin, str(value))
    need(ok, f"default {node}.{pin}")


def default_obj(graph, node: str, pin: str, obj) -> None:
    ok = _s().set_pin_default_object(graph, node, pin, obj)
    need(ok, f"default object {node}.{pin}")


def world_self(graph, nodes: list[str], x: int, y: int) -> str | None:
    """One self node into every unlinked WorldContextObject pin of ``nodes``.

    Pasted nodes keep that pin unlinked and then run with no world and write
    nothing (sandbox month wiring, 2026-12-05). Returns the self node or None.
    """
    todo = [
        n
        for n in nodes
        if any(
            p.name == "WorldContextObject"
            and p.direction == "EGPD_Input"
            and not p.links
            for p in pins(graph, n)
        )
    ]
    if not todo:
        return None
    me = list(_s().import_nodes(graph, self_node("W_Self", x, y), 0, 0))
    need(len(me) == 1, f"self node {me}")
    for n in todo:
        link(graph, me[0], "self", n, "WorldContextObject")
    return me[0]
