"""Strip the PVE graph link from exported assets (XRFF-757).

PVE export attaches a ``ProceduralVegetationLink`` asset user data to every exported mesh, skeleton and
physics asset. It is a hard reference to the source graph, so each loaded tree also loads its whole graph
(about 37 MB of decoded displacement data per tree, 3 to 4 GB in a twin level). The graphs stay in the
project; growpy reads the graph from the manifest, never back from a mesh.

The editor-side function lives here as source text, because editor scripts are generated strings
(``pve_export.UE_SAVE_SCRIPT``) and the sandbox library strip script ``exec``s the same text: one rule,
one function.
"""

LINK_CLASS = "ProceduralVegetationLink"

STRIP_SOURCE = f'''
def strip_pvlink(asset):
    """Remove the PVE link from a mesh, skeleton or physics asset; True if one was removed. Raises if one stays."""
    data = list(asset.get_editor_property("asset_user_data") or [])
    keep = [d for d in data if d is not None and d.get_class().get_name() != {LINK_CLASS!r}]
    if len(keep) == len(data):
        return False
    asset.set_editor_property("asset_user_data", keep, unreal.PropertyAccessChangeNotifyMode.NEVER)
    asset.modify()
    left = [d for d in (asset.get_editor_property("asset_user_data") or []) if d.get_class().get_name() == {LINK_CLASS!r}]
    if left:
        raise RuntimeError("PVE link still on " + asset.get_path_name())
    return True
'''
