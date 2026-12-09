"""Open things where they belong: a project in its own app, and a library item straight inside the app.

open_project(path)   .blend → Blender · .aep/.aepx → After Effects · .uproject → Unreal Editor (matching engine)
                     · Resolve projects → loaded in the running DaVinci Resolve
send_to_app(item)    Blender node setup / material → Blender opens with it appended into a fresh file
                     Fusion nodes → DaVinci Resolve switches to the Fusion page, nodes on the clipboard (Ctrl+V)
                     LUT → copied into Resolve's LUT folder, LUT list refreshed, Color page opened
                     After Effects preset (.ffx) → applied to the selected layer(s) in After Effects
                     Expression → set on the selected property(ies) in After Effects
Every function returns a short message saying exactly what happened (or raises RunError saying what's missing).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .apps import detect_apps, unreal_for
from .runner import RunError

_DETACHED = (0x00000008 | 0x00000200) if sys.platform == "win32" else 0     # DETACHED_PROCESS | NEW_PROCESS_GROUP
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _launch(cmd: list[str]) -> None:
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                     creationflags=_DETACHED, close_fds=True)


def _exe(app: str) -> str:
    p = (detect_apps().get(app) or {}).get("path")
    if not p or not os.path.exists(p):
        names = {"blender": "Blender", "aftereffects": "After Effects", "unreal": "Unreal Engine",
                 "resolve": "DaVinci Resolve"}
        raise RunError(f"{names[app]} wasn't found on this PC. Set its location in Settings › Connected apps.")
    return p


def app_of(path: str) -> str | None:
    if str(path).startswith("resolve://"):
        return "resolve"
    return {".blend": "blender", ".aep": "aftereffects", ".aepx": "aftereffects", ".uproject": "unreal",
            ".drp": "resolve"}.get(Path(path).suffix.lower())


def open_project(path: str) -> str:
    app = app_of(path)
    if app is None:
        raise RunError("ProjectIQ doesn't know which app opens this file.")
    if app != "resolve" and not os.path.exists(path):
        raise RunError(f"{Path(path).name} isn't there any more — it may have been moved or deleted.")
    if app == "blender":
        _launch([_exe("blender"), path])
        return f"Opening {Path(path).name} in Blender"
    if app == "aftereffects":
        _launch([_exe("aftereffects"), path])
        return f"Opening {Path(path).name} in After Effects"
    if app == "unreal":
        exe = unreal_for(path)
        if not exe:
            _exe("unreal")
        try:                                   # the activity helper runs through the editor's Python plugin
            from .looks_apply import ensure_ue_plugins
            ensure_ue_plugins(path, ("PythonScriptPlugin",))
        except (OSError, ValueError):
            pass
        _launch([exe, path])
        return f"Opening {Path(path).name} in the Unreal Editor"
    from ..integrations.resolve import live
    r = live.connect(retry_after=0)
    if r is None:
        if (detect_apps().get("resolve") or {}).get("path"):
            _launch([_exe("resolve")])
            return "Starting DaVinci Resolve — open the project from its Project Manager"
        _exe("resolve")
    pm = r.GetProjectManager()
    if str(path).startswith("resolve://"):
        name = str(path)[len("resolve://"):]
        if not pm.LoadProject(name):
            raise RunError(f"Resolve couldn't open the project “{name}”.")
        return f"Opened {name} in DaVinci Resolve"
    if not pm.ImportProject(path):
        raise RunError("Resolve couldn't import that .drp (a project with that name may already exist).")
    pm.LoadProject(Path(path).stem)
    return f"Imported and opened {Path(path).stem} in DaVinci Resolve"


# ------------------------------------------------------------------ library items into their app
BLENDER_OPEN = """
import bpy, json, sys
job = json.loads(sys.argv[sys.argv.index('--') + 1])
path, kind, name = job['file'], job['kind'], job['name']
with bpy.data.libraries.load(path, link=False) as (src, dst):
    if kind == 'Material':
        dst.materials = [name]
    else:
        dst.node_groups = [name]
loaded = (dst.materials if kind == 'Material' else dst.node_groups)
item = loaded[0] if loaded else None          # the appended datablock (renamed by Blender if the name was taken)
if item is None:
    raise RuntimeError(name + ' is not in ' + path)
scene = bpy.context.scene
if kind == 'Material':
    bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32)
    bpy.ops.object.shade_smooth()
    bpy.context.active_object.data.materials.append(item)
    ws = 'Shading'
elif kind == 'GeometryNodeTree':
    ob = bpy.context.active_object or next((o for o in scene.objects if o.type == 'MESH'), None)
    if ob is None:
        bpy.ops.mesh.primitive_cube_add()
        ob = bpy.context.active_object
    ob.modifiers.new(item.name, 'NODES').node_group = item
    ws = 'Geometry Nodes'
elif kind == 'ShaderNodeTree':
    mat = bpy.data.materials.new(item.name)
    mat.use_nodes = True
    g = mat.node_tree.nodes.new('ShaderNodeGroup'); g.node_tree = item; g.location = (-300, 300)
    ob = next((o for o in scene.objects if o.type == 'MESH'), None)
    if ob is not None:
        ob.data.materials.append(mat)
    ws = 'Shading'
else:
    if hasattr(scene, 'compositing_node_group'):              # Blender 5: the compositor is a node group
        tree = scene.compositing_node_group
        if tree is None:
            tree = bpy.data.node_groups.new('Compositor', 'CompositorNodeTree')
            tree.interface.new_socket('Image', in_out='OUTPUT', socket_type='NodeSocketColor')
            scene.compositing_node_group = tree
            rl = tree.nodes.new('CompositorNodeRLayers'); rl.location = (-500, 0)
            out = tree.nodes.new('NodeGroupOutput'); out.location = (400, 0)
            tree.links.new(rl.outputs['Image'], out.inputs[0])
    else:
        scene.use_nodes = True
        tree = scene.node_tree
    g = tree.nodes.new('CompositorNodeGroup'); g.node_tree = item; g.location = (0, -300)
    ws = 'Compositing'
def go():
    w = bpy.data.workspaces.get(ws)
    if w is not None and bpy.context.window is not None:
        bpy.context.window.workspace = w
    return None
bpy.app.timers.register(go, first_interval=0.5)
"""

AE_APPLY = """
(function () {
    var comp = app.project.activeItem;
    function done(msg) { var f = new File(%(out)s); f.encoding = "UTF-8"; if (f.open("w")) { f.write(msg); f.close(); } }
    if (!comp || !(comp instanceof CompItem)) { done("ERR:Open a composition in After Effects first."); return; }
    app.beginUndoGroup("ProjectIQ");
    try { doApply(); } catch (e) { done("ERR:" + e.toString()); }
    app.endUndoGroup();
    function doApply() {
        if (%(kind)s === "ffx") {
            var layers = comp.selectedLayers;
            if (!layers.length) { done("ERR:Select the layer(s) to apply the preset to, then try again."); return; }
            var preset = new File(%(file)s);
            for (var i = 0; i < layers.length; i++) { layers[i].applyPreset(preset); }
            done("OK:Applied to " + layers.length + " layer(s) in " + comp.name);
        } else {
            var props = comp.selectedProperties, n = 0, code = %(code)s;
            for (var j = 0; j < props.length; j++) {
                if (props[j].canSetExpression) { props[j].expression = code; n++; }
            }
            if (!n) { done("ERR:Select the property (e.g. Position) to put the expression on, then try again."); return; }
            done("OK:Expression set on " + n + " propert" + (n === 1 ? "y" : "ies"));
        }
    }
})();
"""


def _ae_run(kind: str, file: str = "", code: str = "", timeout: float = 30.0) -> str:
    import time
    from .ae_live import PREF_HINT, ae_running
    exe = _exe("aftereffects")
    if not ae_running():
        raise RunError("Open After Effects with your composition first.")
    td = Path(tempfile.mkdtemp(prefix="piq_aeapply_"))
    out = td / "result.txt"
    script = td / "apply.jsx"
    script.write_text(AE_APPLY % {"out": json.dumps(str(out)), "kind": json.dumps(kind), "file": json.dumps(file),
                                  "code": json.dumps(code)}, encoding="utf-8")
    from .ae_live import run_script
    run_script(exe, script)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if out.exists() and out.stat().st_size:
            time.sleep(0.2)
            msg = out.read_text(encoding="utf-8")
            if msg.startswith("ERR:"):
                raise RunError(msg[4:])
            return msg[3:]
        time.sleep(0.3)
    raise RunError("After Effects didn't answer. " + PREF_HINT)


def send_to_app(item: dict) -> str:
    """Put a library item into its app (see the module docstring). Returns what happened."""
    from . import nodelib
    kind, f = item["kind"], item["file"]
    if not os.path.exists(f):
        raise RunError("The saved file is missing.")
    if item["app"] == "blender":
        job = json.dumps({"file": f, "kind": kind, "name": item.get("block") or item["name"]})
        _launch([_exe("blender"), "--python-expr", BLENDER_OPEN, "--", job])
        nodelib.used(item["id"])
        return f"Opening Blender with {item['name']} ready to use"
    if kind == "fusion":
        from PySide6.QtWidgets import QApplication
        from ..integrations.resolve import live
        QApplication.clipboard().setText(nodelib.fusion_text(item["id"]))
        r = live.connect(retry_after=0)
        if r is None:
            raise RunError("Nodes copied — press Ctrl+V in Fusion's Node Editor. (ProjectIQ couldn't switch Resolve "
                           "to the Fusion page for you: " + live.why_not_connected() + ")")
        r.OpenPage("fusion")
        return "Resolve is on the Fusion page — click the Node Editor and press Ctrl+V"
    if kind == "lut":
        dst = nodelib.install(item["id"])
        from ..integrations.resolve import live
        r = live.connect(retry_after=0)
        if r is not None:
            proj = r.GetProjectManager().GetCurrentProject()
            if proj is not None:
                proj.RefreshLUTList()
            r.OpenPage("color")
            return f"LUT added — Resolve's Color page › LUTs › ProjectIQ › {Path(dst).stem}"
        return ("LUT added to Resolve's LUT folder. In Resolve: Project Settings › Color Management › Lookup Tables › "
                "Update Lists, then find it under LUTs › ProjectIQ on the Color page.")
    if kind == "ffx":
        nodelib.used(item["id"])
        return _ae_run("ffx", file=f)
    if kind == "expression":
        nodelib.used(item["id"])
        return _ae_run("expression", code=Path(f).read_text(encoding="utf-8"))
    if kind == "uasset":
        from . import activity
        open_ue = [i["path"] for i in activity.scan_open_projects(tracking=False)["items"]
                   if i["app"] == "unreal" and i.get("path")]
        if not open_ue:
            raise RunError("Open the project you want it in with the Unreal Editor first — ProjectIQ copies the "
                           "asset into that project's Content › ProjectIQ folder.")
        why = nodelib.ue_fit(item, open_ue[0])
        if why:
            raise RunError(why)
        try:
            dst = nodelib.install_uasset(item["id"], open_ue[0])
        except FileExistsError as exc:
            raise RunError(str(exc)) from exc
        rel = Path(dst).relative_to(Path(open_ue[0]).parent / "Content")
        return f"Added to {Path(open_ue[0]).stem}: Content › {' › '.join(rel.with_suffix('').parts)}"
    if kind == "ue_nodes":
        import sys
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(nodelib.unreal_text(item["id"]))
        key = "Cmd" if sys.platform == "darwin" else "Ctrl"
        graph = (item.get("summary") or "").split(":")[0] or "matching"
        return f"Copied — in the Unreal Editor click inside a {graph} graph and press {key}+V"
    raise RunError("This item can't be opened in an app.")


def source_project(item: dict) -> str | None:
    """The project an item was saved from, when it's a real project file that still exists."""
    src = item.get("source") or ""
    if app_of(src) and (src.startswith("resolve://") or os.path.exists(src)):
        return src
    return None
