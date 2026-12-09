"""ProjectIQ helper for Blender — installed by ProjectIQ into Blender's  scripts/startup  folder, so it loads with
every Blender session (no add-on to enable, no preferences changed).

1. Tells ProjectIQ what you're working on (Modelling, Shading, Geometry Nodes…) and which file is open, by writing
   a tiny status file every few seconds to  %LOCALAPPDATA%/ProjectIQ/live/blender-<pid>.json.
   That's how ProjectIQ times your sessions per activity. Nothing is sent anywhere.
2. Node Library in every node editor: sidebar (N) › ProjectIQ — add saved node setups with one click, save the
   selected nodes to the library, and Ctrl+Shift+V pastes the item you copied in ProjectIQ.
3. Ctrl+C in a node editor still copies the nodes in Blender exactly as before, and also lets you press Ctrl+V in
   ProjectIQ's Presets & Nodes to keep them: the selection is saved as a small .blend (Node Library/Copied) and a
   short note pointing at it goes on the system clipboard.
"""
import json
import os
import sys
import time

import bpy  # type: ignore

HELPER_VERSION = 3
BEAT_SECONDS = 3.0
WORKSPACE_TASKS = (("geometry node", "Geometry Nodes"), ("shading", "Shading"), ("uv", "UV editing"),
                   ("texture", "Texturing"), ("sculpt", "Sculpting"), ("model", "Modelling"),
                   ("anim", "Animation"), ("rig", "Rigging"), ("composit", "Compositing"),
                   ("video", "Video editing"), ("script", "Scripting"), ("layout", "Layout"))


def data_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    if sys.platform == "darwin" and not os.environ.get("LOCALAPPDATA"):
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    elif sys.platform != "win32" and not os.environ.get("LOCALAPPDATA"):
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "ProjectIQ")


def library_dir():
    return os.path.join(data_dir(), "Node Library", "Blender")


# =============================================================================================== what you're doing
def _window():
    wm = bpy.context.window_manager
    if wm is None or not wm.windows:
        return None
    win = bpy.context.window
    return win if win is not None else wm.windows[0]


def current_task():
    """(task, detail) from the render state, the active object's mode and the open workspace."""
    try:
        if bpy.app.is_job_running("RENDER"):
            return "Rendering", bpy.context.scene.name
    except Exception:
        pass
    win = _window()
    if win is None:
        return None, None
    try:
        vl = win.view_layer
        ob = vl.objects.active if vl else None
    except Exception:
        ob = None
    mode = getattr(ob, "mode", "OBJECT") if ob is not None else "OBJECT"
    name = ob.name if ob is not None else None
    if mode in ("SCULPT", "SCULPT_CURVES", "SCULPT_GPENCIL", "SCULPT_GREASE_PENCIL"):
        return "Sculpting", name
    if mode in ("TEXTURE_PAINT", "VERTEX_PAINT"):
        return "Texturing", name
    if mode == "WEIGHT_PAINT" or (mode == "EDIT" and ob is not None and ob.type == "ARMATURE"):
        return "Rigging", name
    if mode == "POSE":
        return "Animation", name
    if mode == "EDIT":
        return "Modelling", name
    if mode in ("PAINT_GPENCIL", "PAINT_GREASE_PENCIL"):
        return "Animation", name
    ws = (win.workspace.name if win.workspace else "").lower()
    for key, task in WORKSPACE_TASKS:
        if key in ws:
            if task == "Shading" and ob is not None and ob.active_material is not None:
                return task, ob.active_material.name
            return task, name
    # custom workspace: the biggest editor decides
    try:
        areas = sorted(win.screen.areas, key=lambda a: -(a.width * a.height))
    except Exception:
        areas = []
    for a in areas[:2]:
        ui = getattr(a, "ui_type", a.type)
        if ui == "GeometryNodeTree":
            return "Geometry Nodes", name
        if ui == "ShaderNodeTree":
            return "Shading", name
        if ui in ("CompositorNodeTree",):
            return "Compositing", None
        if a.type == "SEQUENCE_EDITOR":
            return "Video editing", None
        if a.type in ("TEXT_EDITOR", "CONSOLE"):
            return "Scripting", None
        if ui == "UV":
            return "UV editing", name
        if a.type in ("GRAPH_EDITOR", "DOPESHEET_EDITOR", "NLA_EDITOR"):
            return "Animation", name
        if a.type == "VIEW_3D":
            break
    return "Layout", name


def write_beat():
    try:
        task, detail = current_task()
        folder = os.path.join(data_dir(), "live")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"blender-{os.getpid()}.json")
        data = {"app": "blender", "pid": os.getpid(), "file": bpy.data.filepath or None,
                "dirty": bool(bpy.data.is_dirty), "task": task, "detail": detail,
                "version": bpy.app.version_string, "helper": HELPER_VERSION, "t": time.time()}
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except Exception:
        pass
    return BEAT_SECONDS


# =============================================================================================== node library
_cache = {"mtime": None, "items": []}


def library_items():
    """[(file, kind, name, tree_type)] — every node group / material saved in ProjectIQ's library. ProjectIQ keeps an
    index with each item's editor type; without it the .blend files are read directly (cached by folder time)."""
    index = os.path.join(data_dir(), "Node Library", "blender_index.json")
    try:
        with open(index, encoding="utf-8") as fh:
            rows = json.load(fh)
        return [(r["file"], "Material" if r["kind"] == "Material" else "NodeTree", r["name"],
                 None if r["kind"] == "Material" else r["kind"]) for r in rows if os.path.exists(r.get("file", ""))]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    folder = library_dir()
    try:
        mt = max([os.path.getmtime(folder)] + [os.path.getmtime(os.path.join(folder, f))
                                                for f in os.listdir(folder) if f.endswith(".blend")])
    except OSError:
        return []
    if _cache["mtime"] == mt:
        return _cache["items"]
    out = []
    for f in sorted(os.listdir(folder)):
        if not f.endswith(".blend"):
            continue
        path = os.path.join(folder, f)
        try:
            with bpy.data.libraries.load(path, link=False, assets_only=False) as (src, _dst):
                for n in src.node_groups:
                    out.append((path, "NodeTree", n, None))
                for m in src.materials:
                    out.append((path, "Material", m, None))
        except Exception:
            continue
    _cache["mtime"], _cache["items"] = mt, out
    return out


def _tree_kind(path, name):
    """bl_idname of a library node group, without loading it twice."""
    for ng in bpy.data.node_groups:
        if ng.get("projectiq_src") == path and ng.get("projectiq_name") == name:
            return ng.bl_idname
    return None


def _append(path, kind, name):
    """The library datablock in this file (reused if it was already added once, otherwise appended)."""
    coll = bpy.data.node_groups if kind == "NodeTree" else bpy.data.materials
    for idb in coll:
        if idb.get("projectiq_src") == path and idb.get("projectiq_name") == name:
            return idb
    before = set(coll)
    with bpy.data.libraries.load(path, link=False) as (src, dst):
        if kind == "NodeTree":
            dst.node_groups = [name]
        else:
            dst.materials = [name]
    new = [i for i in coll if i not in before]
    got = next((i for i in new if i.name == name or i.name.startswith(name + ".")), new[0] if new else None)
    if got is not None:
        got["projectiq_src"], got["projectiq_name"] = path, name
        try:
            got.asset_clear()
        except Exception:
            pass
    return got


GROUP_NODE = {"GeometryNodeTree": "GeometryNodeGroup", "ShaderNodeTree": "ShaderNodeGroup",
              "CompositorNodeTree": "CompositorNodeGroup", "TextureNodeTree": "TextureNodeGroup"}


def add_to_editor(context, path, kind, name, follow_mouse=True):
    space = context.space_data
    tree = space.edit_tree if space is not None else None
    if kind == "Material":
        mat = _append(path, kind, name)
        ob = context.active_object
        if mat is None or ob is None or not hasattr(ob.data, "materials"):
            return False, "Select an object to give it this material."
        if ob.active_material_index < len(ob.material_slots) and ob.material_slots:
            ob.material_slots[ob.active_material_index].material = mat
        else:
            ob.data.materials.append(mat)
        return True, f"Material {mat.name} applied to {ob.name}"
    if tree is None:
        return False, "Open a node tree first (e.g. a material or a Geometry Nodes modifier)."
    ng = _append(path, kind, name)
    if ng is None:
        return False, "That library item couldn't be loaded."
    if ng.bl_idname != tree.bl_idname:
        return False, f"{name} is a {ng.bl_idname.replace('NodeTree', '')} node setup — open that editor to add it."
    for n in tree.nodes:
        n.select = False
    node = tree.nodes.new(GROUP_NODE.get(tree.bl_idname, "GeometryNodeGroup"))
    node.node_tree = ng
    node.location = getattr(space, "cursor_location", (0, 0))
    node.select = True
    tree.nodes.active = node
    if follow_mouse:
        try:
            bpy.ops.node.translate_attach_remove_on_cancel("INVOKE_DEFAULT")
        except Exception:
            pass
    return True, f"Added {name}"


class PIQ_OT_add(bpy.types.Operator):
    bl_idname = "projectiq.add_library_item"
    bl_label = "Add from ProjectIQ"
    bl_description = "Add this saved node setup here (it follows the mouse — click to place)"
    bl_options = {"REGISTER", "UNDO"}
    path: bpy.props.StringProperty()
    kind: bpy.props.StringProperty()
    name: bpy.props.StringProperty()

    def invoke(self, context, event):
        sp = context.space_data
        if sp is not None and sp.type == "NODE_EDITOR" and context.region and context.region.type == "WINDOW":
            sp.cursor_location_from_region(event.mouse_region_x, event.mouse_region_y)
        return self.execute(context)

    def execute(self, context):
        ok, msg = add_to_editor(context, self.path, self.kind, self.name,
                                follow_mouse=bool(context.region and context.region.type == "WINDOW"))
        self.report({"INFO" if ok else "WARNING"}, msg)
        return {"FINISHED"} if ok else {"CANCELLED"}


class PIQ_OT_paste(bpy.types.Operator):
    bl_idname = "projectiq.paste"
    bl_label = "Paste from ProjectIQ"
    bl_description = "Paste the node setup you copied in ProjectIQ"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.space_data is not None and context.space_data.type == "NODE_EDITOR"

    def invoke(self, context, event):
        # the shortcut: the pasted node lands where the mouse is and follows it until you click
        if context.region and context.region.type == "WINDOW":
            context.space_data.cursor_location_from_region(event.mouse_region_x, event.mouse_region_y)
        return self._paste(context, follow_mouse=True)

    def execute(self, context):                   # menu / F3 search / scripts
        return self._paste(context, follow_mouse=False)

    def _paste(self, context, follow_mouse):
        clip = os.path.join(data_dir(), "Node Library", "clipboard.json")
        try:
            with open(clip, encoding="utf-8") as fh:
                c = json.load(fh)
        except (OSError, ValueError):
            self.report({"WARNING"}, "Nothing copied yet — click Copy on a node setup in ProjectIQ first.")
            return {"CANCELLED"}
        kind = "Material" if c.get("kind") == "Material" else "NodeTree"
        ok, msg = add_to_editor(context, c.get("file", ""), kind, c.get("name", ""),
                                follow_mouse=follow_mouse and bool(context.region and context.region.type == "WINDOW"))
        self.report({"INFO" if ok else "WARNING"}, msg)
        return {"FINISHED"} if ok else {"CANCELLED"}


_SOCKET_TYPE = {"VALUE": "NodeSocketFloat", "INT": "NodeSocketInt", "BOOLEAN": "NodeSocketBool",
                "VECTOR": "NodeSocketVector", "RGBA": "NodeSocketColor", "SHADER": "NodeSocketShader",
                "GEOMETRY": "NodeSocketGeometry", "STRING": "NodeSocketString", "OBJECT": "NodeSocketObject",
                "MATERIAL": "NodeSocketMaterial", "COLLECTION": "NodeSocketCollection", "IMAGE": "NodeSocketImage",
                "TEXTURE": "NodeSocketTexture", "ROTATION": "NodeSocketRotation", "MATRIX": "NodeSocketMatrix",
                "MENU": "NodeSocketMenu"}


def make_group_from_selection(tree, name):
    """A new node group holding a copy of the selected nodes (every setting kept), with an input/output for each
    connection that crossed the selection's edge — like Ctrl+G, but the user's own tree is left exactly as it was."""
    sel = {n.name for n in tree.nodes if n.select and n.bl_idname not in ("NodeGroupInput", "NodeGroupOutput")}
    if not sel:
        raise RuntimeError("select the nodes to save first")
    ins = [(l.to_node.name, l.to_socket.identifier, l.from_socket) for l in tree.links
           if l.to_node.name in sel and l.from_node.name not in sel and l.is_valid]
    outs = [(l.from_node.name, l.from_socket.identifier, l.from_socket) for l in tree.links
            if l.from_node.name in sel and l.to_node.name not in sel and l.is_valid]
    ng = bpy.data.node_groups.new(name, tree.bl_idname)
    try:
        _transfer(tree, ng, sel)                     # reads the user's tree, never changes it
    except Exception:
        bpy.data.node_groups.remove(ng)
        raise
    _wire_group(ng, ins, outs)
    return ng


def _transfer(src_tree, ng, keep):
    """Recreate the kept nodes of src_tree in the new group, every setting and value copied, with the links between
    them (Blender can't move nodes between trees)."""
    # nodes and links among kept nodes
    mapping = {}
    for n in src_tree.nodes:
        if n.name not in keep:
            continue
        m = ng.nodes.new(n.bl_idname)
        _copy_node(n, m)
        mapping[n.name] = m
    for n in src_tree.nodes:                           # parents (frames) after every node exists
        if n.name in mapping and n.parent is not None and n.parent.name in mapping:
            mapping[n.name].parent = mapping[n.parent.name]
            mapping[n.name].location = n.location
    for l in src_tree.links:
        if l.from_node.name in mapping and l.to_node.name in mapping:
            a = next((o for o in mapping[l.from_node.name].outputs if o.identifier == l.from_socket.identifier), None)
            b = next((i for i in mapping[l.to_node.name].inputs if i.identifier == l.to_socket.identifier), None)
            if a is not None and b is not None:
                ng.links.new(a, b)


_SKIP_PROPS = {"rna_type", "name", "inputs", "outputs", "internal_links", "parent", "type", "bl_idname", "bl_label",
               "bl_description", "bl_icon", "bl_static_type", "bl_width_default", "bl_width_min", "bl_width_max",
               "bl_height_default", "bl_height_min", "bl_height_max", "dimensions", "is_active_output", "select",
               "location_absolute"}


def _copy_node(n, m):
    """Every editable setting of node n onto node m (same type), then the inputs' values."""
    m.name = n.name
    for prop in n.bl_rna.properties:
        pid = prop.identifier
        if pid in _SKIP_PROPS or prop.is_readonly:
            continue
        try:
            setattr(m, pid, getattr(n, pid))
        except Exception:
            pass
    if getattr(n, "color_ramp", None) is not None:              # Color Ramp stops
        a, b = n.color_ramp, m.color_ramp
        for attr in ("interpolation", "color_mode", "hue_interpolation"):
            try:
                setattr(b, attr, getattr(a, attr))
            except Exception:
                pass
        while len(b.elements) > 1:
            b.elements.remove(b.elements[-1])
        b.elements[0].position, b.elements[0].color = a.elements[0].position, a.elements[0].color
        for e in list(a.elements)[1:]:
            ne = b.elements.new(e.position)
            ne.color = e.color
    if getattr(n, "mapping", None) is not None and hasattr(n.mapping, "curves"):   # RGB / Float / Vector curves
        a, b = n.mapping, m.mapping
        for attr in ("use_clip", "clip_min_x", "clip_min_y", "clip_max_x", "clip_max_y", "extend", "tone"):
            try:
                setattr(b, attr, getattr(a, attr))
            except Exception:
                pass
        for ca, cb in zip(a.curves, b.curves):
            while len(cb.points) > len(ca.points):
                cb.points.remove(cb.points[-1])
            while len(cb.points) < len(ca.points):
                cb.points.new(0.0, 0.0)
            for pa, pb in zip(ca.points, cb.points):
                pb.location, pb.handle_type = tuple(pa.location), pa.handle_type
        try:
            b.update()
        except Exception:
            pass
    if hasattr(n, "node_tree") and getattr(n, "node_tree", None) is not None:
        try:
            m.node_tree = n.node_tree
        except Exception:
            pass
    # nodes whose sockets come from their settings (zones, capture items…) get them once the settings are copied
    for i in n.inputs:
        j = next((x for x in m.inputs if x.identifier == i.identifier), None)
        if j is None:
            continue
        j.hide = i.hide
        if hasattr(i, "default_value") and hasattr(j, "default_value"):
            try:
                j.default_value = i.default_value
            except Exception:
                try:
                    j.default_value = tuple(i.default_value)
                except Exception:
                    pass
    for o in n.outputs:
        p = next((x for x in m.outputs if x.identifier == o.identifier), None)
        if p is not None:
            p.hide = o.hide
            if hasattr(o, "default_value") and hasattr(p, "default_value"):
                try:
                    p.default_value = o.default_value
                except Exception:
                    pass


def _wire_group(ng, ins, outs):
    """Give a group made from pasted nodes its inputs and outputs: one per connection that crossed the edge of the
    selection (each outside socket shared by several links becomes one input)."""
    gin = ng.nodes.new("NodeGroupInput")
    gout = ng.nodes.new("NodeGroupOutput")
    xs = [n.location.x for n in ng.nodes if n not in (gin, gout)] or [0.0]
    gin.location, gout.location = (min(xs) - 300, 0), (max(xs) + 300, 0)
    made = {}
    for node_name, ident, sock in ins:
        node = ng.nodes.get(node_name)
        target = next((x for x in node.inputs if x.identifier == ident), None) if node else None
        if target is None:
            continue
        key = ("in", sock.node.name, sock.identifier)            # one input per outside socket
        if key not in made:
            item = ng.interface.new_socket(sock.name, in_out="INPUT",
                                           socket_type=_SOCKET_TYPE.get(sock.type, "NodeSocketFloat"))
            made[key] = item
            try:
                if hasattr(sock, "default_value") and hasattr(item, "default_value"):
                    item.default_value = sock.default_value
            except Exception:
                pass
        src = next(o for o in gin.outputs if o.identifier == made[key].identifier)
        ng.links.new(src, target)
    for node_name, ident, sock in outs:
        node = ng.nodes.get(node_name)
        source = next((x for x in node.outputs if x.identifier == ident), None) if node else None
        if source is None:
            continue
        key = ("out", node_name, ident)
        if key in made:
            continue
        item = ng.interface.new_socket(sock.name, in_out="OUTPUT",
                                       socket_type=_SOCKET_TYPE.get(sock.type, "NodeSocketFloat"))
        made[key] = item
        dst = next(i for i in gout.inputs if i.identifier == item.identifier)
        ng.links.new(source, dst)


class PIQ_OT_save(bpy.types.Operator):
    bl_idname = "projectiq.save_selected"
    bl_label = "Save selected nodes to ProjectIQ"
    bl_description = "Copy the selected nodes into ProjectIQ's Node Library as a reusable node group"
    bl_options = {"REGISTER"}
    name: bpy.props.StringProperty(name="Name", default="My nodes")

    @classmethod
    def poll(cls, context):
        sp = context.space_data
        return sp is not None and sp.type == "NODE_EDITOR" and sp.edit_tree is not None and \
            any(n.select for n in sp.edit_tree.nodes)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        sp = context.space_data
        tree = sp.edit_tree
        name = (self.name or "My nodes").strip()
        try:
            ng = make_group_from_selection(tree, name)
        except Exception as exc:
            self.report({"WARNING"}, f"Couldn't copy those nodes: {exc}")
            return {"CANCELLED"}
        os.makedirs(library_dir(), exist_ok=True)
        safe = "".join(ch if ch.isalnum() or ch in " ._-" else " " for ch in name).strip() or "Node setup"
        path = os.path.join(library_dir(), safe + ".blend")
        i = 2
        while os.path.exists(path):
            path = os.path.join(library_dir(), f"{safe} {i}.blend")
            i += 1
        try:
            ng.asset_mark()
            ng.asset_data.description = "Saved from Blender with ProjectIQ"
        except Exception:
            pass
        bpy.data.libraries.write(path, {ng}, fake_user=True, path_remap="ABSOLUTE")
        bpy.data.node_groups.remove(ng)
        inbox = os.path.join(data_dir(), "Node Library", "inbox")
        os.makedirs(inbox, exist_ok=True)
        with open(os.path.join(inbox, f"{int(time.time() * 1000)}.json"), "w", encoding="utf-8") as fh:
            json.dump({"app": "blender", "kind": tree.bl_idname, "name": name, "file": path,
                       "source": bpy.data.filepath, "nodes": sum(1 for n in tree.nodes if n.select)}, fh)
        _cache["mtime"] = None
        self.report({"INFO"}, f"Saved “{name}” to ProjectIQ")
        return {"FINISHED"}


CLIP_MARK = "ProjectIQ Blender nodes"
LAST_COPY = {"text": ""}


def _copied_dir():
    return os.path.join(data_dir(), "Node Library", "Copied")


def _prune_copied(keep=10):
    d = _copied_dir()
    try:
        files = sorted((os.path.join(d, f) for f in os.listdir(d) if f.endswith(".blend")), key=os.path.getmtime)
    except OSError:
        return
    for f in files[:-keep]:
        try:
            os.remove(f)
        except OSError:
            pass


def _suggest_name(tree, nodes):
    if len(nodes) == 1:
        n = nodes[0]
        if getattr(n, "node_tree", None) is not None:
            return n.node_tree.name
        return n.label or n.name
    owner = getattr(tree, "name", "") or "Blender"
    return f"{owner} nodes"


def copy_for_projectiq(tree, source=""):
    """Save the selected nodes of tree as a node group in its own .blend, and return the clipboard text that lets
    ProjectIQ (Ctrl+V in Presets & Nodes) keep them. The user's tree is not changed."""
    nodes = [n for n in tree.nodes if n.select and n.bl_idname not in ("NodeGroupInput", "NodeGroupOutput")]
    if not nodes:
        return None
    name = _suggest_name(tree, nodes)
    ng = make_group_from_selection(tree, name)
    block = ng.name                              # Blender adds .001 if this file already has a group of that name
    try:
        try:
            ng.asset_mark()
            ng.asset_data.description = "Copied in Blender with ProjectIQ"
        except Exception:
            pass
        d = _copied_dir()
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, f"copied-{int(time.time() * 1000)}.blend")
        bpy.data.libraries.write(path, {ng}, fake_user=True, path_remap="ABSOLUTE")
    finally:
        bpy.data.node_groups.remove(ng)
    _prune_copied()
    from collections import Counter
    c = Counter((n.label or n.bl_label or n.bl_idname) for n in nodes)
    summary = ", ".join(f"{k} ×{v}" if v > 1 else k for k, v in c.most_common(6))
    info = {"piq": "blender-nodes", "v": 1, "file": path, "kind": tree.bl_idname, "block": block, "name": name,
            "nodes": len(nodes), "summary": summary, "source": source or "Blender",
            "blender": ".".join(str(x) for x in bpy.app.version)}
    text = CLIP_MARK + " — press Ctrl+V in ProjectIQ (Presets & Nodes) to keep them\n" + json.dumps(info)
    LAST_COPY["text"] = text
    return text


class PIQ_OT_copy(bpy.types.Operator):
    """Ctrl+C: Blender's own node copy, plus ProjectIQ can paste the nodes into its library (Ctrl+V there)"""
    bl_idname = "projectiq.copy_nodes"
    bl_label = "Copy nodes (also for ProjectIQ)"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        sp = context.space_data
        return sp is not None and sp.type == "NODE_EDITOR" and sp.edit_tree is not None

    def execute(self, context):
        tree = context.space_data.edit_tree
        try:
            res = bpy.ops.node.clipboard_copy()          # Blender's own copy, exactly as before
        except Exception:
            res = {"CANCELLED"}
        try:
            text = copy_for_projectiq(tree, bpy.data.filepath)
        except Exception as exc:                          # never get in the way of a normal copy
            print("ProjectIQ: couldn't prepare the copied nodes for ProjectIQ:", exc)
            text = None
        if text:
            try:
                context.window_manager.clipboard = text
            except Exception:
                pass
        return {"FINISHED"} if (text or "FINISHED" in res) else {"CANCELLED"}


class PIQ_PT_library(bpy.types.Panel):
    bl_space_type = "NODE_EDITOR"
    bl_region_type = "UI"
    bl_category = "ProjectIQ"
    bl_label = "Node Library"

    def draw(self, context):
        lay = self.layout
        sp = context.space_data
        tree = sp.edit_tree if sp else None
        lay.operator(PIQ_OT_paste.bl_idname, icon="PASTEDOWN", text="Paste copied (Ctrl+Shift+V)")
        lay.operator(PIQ_OT_save.bl_idname, icon="EXPORT")
        items = library_items()
        shown = 0
        box = lay.box()
        for path, kind, name, tree_type in items:
            if kind == "Material":
                if tree is None or tree.bl_idname != "ShaderNodeTree":
                    continue
                icon = "MATERIAL"
            else:
                k = tree_type or _tree_kind(path, name)
                if tree is not None and k is not None and k != tree.bl_idname:
                    continue
                icon = "NODETREE"
            op = box.operator(PIQ_OT_add.bl_idname, text=name, icon=icon)
            op.path, op.kind, op.name = path, kind, name
            shown += 1
        if not shown:
            box.label(text="Nothing saved for this editor yet", icon="INFO")


CLASSES = (PIQ_OT_add, PIQ_OT_paste, PIQ_OT_save, PIQ_OT_copy, PIQ_PT_library)
_keymaps = []


def register():
    for c in CLASSES:
        try:
            bpy.utils.register_class(c)
        except Exception:
            pass
    try:
        kc = bpy.context.window_manager.keyconfigs.addon
        if kc is not None:
            km = kc.keymaps.new(name="Node Editor", space_type="NODE_EDITOR")
            kmi = km.keymap_items.new(PIQ_OT_paste.bl_idname, "V", "PRESS", ctrl=True, shift=True)
            _keymaps.append((km, kmi))
            kmi = km.keymap_items.new(PIQ_OT_copy.bl_idname, "C", "PRESS", ctrl=True)
            _keymaps.append((km, kmi))
            if sys.platform == "darwin":                  # Cmd on a Mac
                for op, key, shift in ((PIQ_OT_copy.bl_idname, "C", False), (PIQ_OT_paste.bl_idname, "V", True)):
                    kmi = km.keymap_items.new(op, key, "PRESS", oskey=True, shift=shift)
                    _keymaps.append((km, kmi))
    except Exception:
        pass
    if not bpy.app.timers.is_registered(write_beat):
        bpy.app.timers.register(write_beat, first_interval=2.0, persistent=True)


def unregister():
    for km, kmi in _keymaps:
        try:
            km.keymap_items.remove(kmi)
        except Exception:
            pass
    _keymaps.clear()
    if bpy.app.timers.is_registered(write_beat):
        bpy.app.timers.unregister(write_beat)
    for c in reversed(CLASSES):
        try:
            bpy.utils.unregister_class(c)
        except Exception:
            pass
