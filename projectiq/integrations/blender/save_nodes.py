"""Runs INSIDE Blender: saves chosen node groups / materials into ProjectIQ's Node Library.

blender -b --factory-startup --disable-autoexec <file> --python save_nodes.py -- <plan.json> <out.json>

plan = {"items": [{"kind": "GeometryNodeTree", "name": "Scatter", "file": "C:/.../Scatter.blend"}, ...]}

Each item becomes its own small .blend that holds just that node setup (plus the node groups and images it
uses, images packed inside so it works anywhere). It is marked as an asset, so Blender's Asset Browser shows it
and it can be dragged straight into a node editor or onto an object. The source project is never saved.
"""
import json
import os
import sys

import bpy  # type: ignore

argv = sys.argv[sys.argv.index("--") + 1:]
plan = json.load(open(argv[0], encoding="utf-8"))
out = argv[1]
MAX_PACK = 300 * 1024 * 1024   # images bigger than this stay linked by path instead of being packed


def find(kind, name):
    if kind == "Material":
        return bpy.data.materials.get(name)
    ng = bpy.data.node_groups.get(name)
    return ng if ng is not None and ng.bl_idname == kind else None


def images_of(tree, seen=None, imgs=None):
    seen = set() if seen is None else seen
    imgs = set() if imgs is None else imgs
    if tree is None or tree.name in seen:
        return imgs
    seen.add(tree.name)
    for n in tree.nodes:
        img = getattr(n, "image", None)
        if img is not None:
            imgs.add(img)
        for s in n.inputs:
            v = getattr(s, "default_value", None) if s.type == "IMAGE" else None
            if v is not None:
                imgs.add(v)
        sub = getattr(n, "node_tree", None)
        if n.type == "GROUP" and sub is not None:
            images_of(sub, seen, imgs)
    return imgs


def pack(images):
    packed, linked = [], []
    for img in images:
        if img.packed_file is not None or img.source in ("GENERATED", "VIEWER"):
            continue
        path = bpy.path.abspath(img.filepath)
        try:
            if os.path.isfile(path) and os.path.getsize(path) <= MAX_PACK:
                img.pack()
                packed.append(img.name)
            else:
                linked.append(img.name)
        except Exception:  # noqa: BLE001
            linked.append(img.name)
    return packed, linked


saved, errors = [], []
for it in plan["items"]:
    db = find(it["kind"], it["name"])
    if db is None:
        errors.append({"name": it["name"], "error": "not found in this file"})
        continue
    try:
        if db.library is not None:          # linked from another file: make a local copy to save
            db = db.make_local()
        tree = db.node_tree if it["kind"] == "Material" else db
        packed, linked = pack(images_of(tree))
        try:
            db.asset_mark()
            db.asset_data.description = it.get("description") or "Saved with ProjectIQ"
            if "ProjectIQ" not in [t.name for t in db.asset_data.tags]:
                db.asset_data.tags.new("ProjectIQ")
        except Exception:  # noqa: BLE001 — very old Blender without assets: still a normal library file
            pass
        os.makedirs(os.path.dirname(it["file"]), exist_ok=True)
        bpy.data.libraries.write(it["file"], {db}, fake_user=True, path_remap="ABSOLUTE", compress=True)
        saved.append({"kind": it["kind"], "name": db.name, "file": it["file"], "packed": packed, "linked": linked})
    except Exception as exc:  # noqa: BLE001
        errors.append({"name": it["name"], "error": f"{type(exc).__name__}: {exc}"})

with open(out, "w", encoding="utf-8") as fh:
    json.dump({"ok": bool(saved) or not errors, "saved": saved, "errors": errors,
               "error": "; ".join(f"{e['name']}: {e['error']}" for e in errors) if errors and not saved else ""}, fh)
