"""Runs INSIDE Blender: lists the node setups in a .blend that can be saved to ProjectIQ's Node Library.

blender -b --factory-startup --disable-autoexec <file> --python list_nodes.py -- <out.json>

Node groups (Geometry Nodes, shader, compositor and texture groups) and node-based materials. Read-only: the
file is never saved.
"""
import json
import sys
from collections import Counter

import bpy  # type: ignore

out = sys.argv[sys.argv.index("--") + 1]

KIND_LABEL = {"GeometryNodeTree": "Geometry Nodes", "ShaderNodeTree": "Shader node group",
              "CompositorNodeTree": "Compositor node group", "TextureNodeTree": "Texture node group",
              "Material": "Material"}


def summary(tree):
    """Node count and the most used node types, e.g. 'Set Position ×3, Noise Texture ×2'."""
    if tree is None:
        return 0, ""
    names = Counter()
    for n in tree.nodes:
        if n.type in ("FRAME", "REROUTE", "GROUP_INPUT", "GROUP_OUTPUT"):
            continue
        label = n.node_tree.name if n.type == "GROUP" and getattr(n, "node_tree", None) else (n.bl_label or n.type)
        names[label] += 1
    top = ", ".join(f"{k} ×{v}" if v > 1 else k for k, v in names.most_common(6))
    return sum(names.values()), top


items = []
try:
    for ng in bpy.data.node_groups:
        if ng.bl_idname not in KIND_LABEL:
            continue
        n, top = summary(ng)
        items.append({"kind": ng.bl_idname, "label": KIND_LABEL[ng.bl_idname], "name": ng.name, "nodes": n,
                      "summary": top, "users": ng.users, "linked": ng.library is not None,
                      "is_asset": bool(getattr(ng, "asset_data", None))})
    for m in bpy.data.materials:
        if not m.use_nodes or m.node_tree is None or m.is_grease_pencil:
            continue
        n, top = summary(m.node_tree)
        items.append({"kind": "Material", "label": "Material", "name": m.name, "nodes": n, "summary": top,
                      "users": m.users, "linked": m.library is not None,
                      "is_asset": bool(getattr(m, "asset_data", None))})
    res = {"ok": True, "items": items, "blender": bpy.app.version_string}
except Exception as exc:  # noqa: BLE001
    res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
with open(out, "w", encoding="utf-8") as fh:
    json.dump(res, fh)
