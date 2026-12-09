# ruff: noqa: E501
"""Library limb pose of PVE-grown trees, editor side (E237): run through ``python -m growpy.tools.pve_limb_pose``.

MODE ``prepare``: per tree, insert one Manual Edit node titled job["node"] after job["anchor"] (every edge that left
the anchor now leaves the new node; once per graph), save the graph, run it and dump the anchor's skeleton
-> ``<out>/dump/<tree>.json``.
MODE ``apply``: per tree, write ``<out>/offsets/<tree>.json`` into the node's RelativeOffsets (XRFFEditorScripting
``set_manual_edit_offsets``), save, run, dump the node's output -> ``<out>/check/`` and the skeleton the first mesh
builder reads -> ``<out>/mesher/``.
Both write ``<out>/<MODE>.done`` (one row per tree, ``error`` when it failed) when every tree is through.
"""

import json
import os
import time

import unreal

if not globals().get("JOB"):
    raise RuntimeError(
        "pve_limb_pose.py: no JOB; run it through python -m growpy.tools.pve_limb_pose"
    )
with open(globals()["JOB"], encoding="utf-8") as _fh:
    job = json.load(_fh)
MODE = globals().get("MODE", "")
if MODE not in ("prepare", "apply"):
    raise RuntimeError(f"pve_limb_pose.py: unknown MODE {MODE!r}")
OUT = job["out"]
NODE, ANCHOR = job["node"], job["anchor"]
LIB = unreal.XRFFPVESkeletonDump
eal = unreal.EditorAssetLibrary
RUN_TIMEOUT = 900.0
st = {"i": 0, "run": None, "t0": 0.0, "h": None, "rows": []}


def pin_label(pin):
    return str(pin.get_editor_property("properties").get_editor_property("label"))


def editable_graph(asset, inner):
    """The graph object with add_node_of_type / add_edge / remove_edge (E136 feed_build)."""
    if all(hasattr(inner, m) for m in ("add_node_of_type", "add_edge", "remove_edge")):
        return inner
    inst = unreal.new_object(
        unreal.load_class(
            None, "/Script/ProceduralVegetation.ProceduralVegetationInstance"
        )
    )
    gi = inst.get_editor_property("graph_instance")
    gi.set_editor_property("procedural_vegetation", asset)
    g2 = gi.get_mutable_pcg_graph()
    if g2 is None or not all(
        hasattr(g2, m) for m in ("add_node_of_type", "add_edge", "remove_edge")
    ):
        raise RuntimeError(
            "no graph object with add_node_of_type / add_edge / remove_edge"
        )
    return g2


def titled(nodes):
    return [n for n in nodes if str(n.get_editor_property("node_title")) == NODE]


def insert_node(asset):
    """The pose node after the anchor; returns 'inserted' or 'present'. Raises on any wiring surprise."""
    inner = unreal.find_object(asset, "ProceduralVegetationGraph")
    nodes = list(inner.get_editor_property("nodes"))
    have = titled(nodes)
    if len(have) == 1:
        return "present"
    if have:
        raise RuntimeError(f"{len(have)} nodes titled {NODE}")
    anchor = next((n for n in nodes if n.get_name() == ANCHOR), None)
    if anchor is None:
        raise RuntimeError(f"no node {ANCHOR}")
    outs = []
    for pin in anchor.get_editor_property("output_pins") or []:
        for e in pin.get_editor_property("edges") or []:
            dpin = e.get_editor_property(
                "output_pin"
            )  # PCG: the downstream pin of the edge
            outs.append(
                (pin_label(pin), dpin.get_editor_property("node"), pin_label(dpin))
            )
    if not outs or len({o[0] for o in outs}) != 1:
        raise RuntimeError(f"{ANCHOR}: wanted edges from one output pin, got {outs}")
    graph = editable_graph(asset, inner)
    node, _settings = graph.add_node_of_type(unreal.PVManualEditSettings)
    node.set_editor_property("node_title", NODE)
    if str(node.get_editor_property("node_title")) != NODE:
        raise RuntimeError("node title did not read back")
    in_label = pin_label(node.get_editor_property("input_pins")[0])
    out_label = pin_label(node.get_editor_property("output_pins")[0])
    for src, dnode, dlabel in outs:
        graph.remove_edge(anchor, src, dnode, dlabel)
        graph.add_edge(node, out_label, dnode, dlabel)
    graph.add_edge(anchor, outs[0][0], node, in_label)
    left = sum(
        len(p.get_editor_property("edges") or [])
        for p in anchor.get_editor_property("output_pins") or []
    )
    now = sum(
        len(p.get_editor_property("edges") or [])
        for p in node.get_editor_property("output_pins") or []
    )
    if left != 1 or now != len(outs):
        raise RuntimeError(
            f"rewire check: anchor edges {left} (want 1), node edges {now} (want {len(outs)})"
        )
    return "inserted"


def set_offsets(asset, tree_id):
    with open(os.path.join(OUT, "offsets", f"{tree_id}.json"), encoding="utf-8") as fh:
        table = json.load(fh)
    res = LIB.set_manual_edit_offsets(asset, NODE, [unreal.Vector(*v) for v in table])
    if not res.startswith("set "):
        raise RuntimeError(res)
    return res


def edit(tree):
    """The synchronous part of one tree: graph edit + save. Returns the row note."""
    asset = eal.load_asset(tree["graph"])
    if asset is None:
        raise RuntimeError("graph not found")
    note = (
        insert_node(asset) if MODE == "prepare" else set_offsets(asset, tree["tree_id"])
    )
    if not eal.save_asset(tree["graph"], only_if_is_dirty=False):
        raise RuntimeError("save failed")
    return asset, note


def dumps():
    """(node, sub folder) pairs to dump after the run ("" = the skeleton the first mesh builder reads)."""
    if MODE == "prepare":
        return [(ANCHOR, "dump")]
    return [(NODE, "check"), ("", "mesher")]


def finish():
    with open(os.path.join(OUT, f"{MODE}.done"), "w", encoding="utf-8") as fh:
        json.dump({"mode": MODE, "trees": st["rows"]}, fh, indent=1)
    unreal.unregister_slate_post_tick_callback(st["h"])
    unreal.log(f"PVE_LIMB_POSE_{MODE.upper()}_DONE")


def tick(_dt):
    try:
        while st["i"] < len(job["trees"]):
            tree = job["trees"][st["i"]]
            if st["run"] is None:
                st["row"] = {"tree_id": tree["tree_id"]}
                try:
                    asset, st["row"]["note"] = edit(tree)
                    st["t0"] = time.monotonic()
                    st["run"] = LIB.start_pve_run(asset)
                    if st["run"] is None:
                        raise RuntimeError("start_pve_run failed (see log)")
                except Exception as exc:  # noqa: BLE001 -- recorded per tree; the offline step fails on it
                    st["row"]["error"] = repr(exc)
                    st["rows"].append(st["row"])
                    st["i"] += 1
                    continue
            if LIB.is_pve_run_generating(st["run"]):
                if time.monotonic() - st["t0"] < RUN_TIMEOUT:
                    return
                st["row"]["error"] = f"run timeout {RUN_TIMEOUT:.0f} s"
            else:
                st["row"]["run_s"] = round(time.monotonic() - st["t0"], 1)
                errs = []
                for node, sub in dumps():
                    os.makedirs(os.path.join(OUT, sub), exist_ok=True)
                    extra = json.dumps(
                        {"tree_id": tree["tree_id"], "graph": tree["graph"]}
                    )[1:-1]
                    err = LIB.dump_pve_skeleton(
                        st["run"],
                        node,
                        os.path.join(OUT, sub, tree["tree_id"] + ".json"),
                        extra,
                    )
                    if err:
                        errs.append(f"{sub}: {err}")
                if errs:
                    st["row"]["error"] = "; ".join(errs)
            LIB.release_pve_run(st["run"])
            st["run"] = None
            st["rows"].append(st["row"])
            st["i"] += 1
    except Exception as exc:  # noqa: BLE001 -- recorded; the offline step fails on it
        st["rows"].append({"tree_id": "?", "error": repr(exc)})
    finish()


st["h"] = unreal.register_slate_post_tick_callback(tick)
print("PVE_LIMB_POSE_STARTED", MODE, len(job["trees"]))
