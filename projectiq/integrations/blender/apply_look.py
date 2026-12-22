"""Runs INSIDE Blender on the ORIGINAL file: writes one graded COPY of the project per colour look (the original is
never saved).

blender -b --factory-startup --disable-autoexec <src.blend> --python apply_look.py -- <plan.json> <result.json>
plan = {"looks": [{"name", "slope": [r,g,b], "offset": [...], "power": [...], "sat": s, "output": "C:/…/x.blend",
                   "fit": {slope, offset, power} or none, "curves": {"tone": points or null, "toning": points or null}}]}

The grade is added in the compositor, right before the output, so every render of the copy has the look:
  image → (to display colours, exactly as the scene's view transform shows them) → footage fit → ASC-CDL Color
  Balance → RGB Curves → saturation around Rec.709 luma → (back to linear) → output, with the view transform set to Standard.
This matches ProjectIQ's preview. If the scene uses a view Look, exposure or gamma that can't be reproduced that way,
the grade is applied to the linear image instead (close, not exact) and the result says so.
"""
import json
import sys
import traceback

import bpy  # type: ignore

argv = sys.argv[sys.argv.index("--") + 1:]
plan = json.load(open(argv[0], encoding="utf-8"))
result_path = argv[1]

VIEW_SPACE = {"Standard": "sRGB", "AgX": "AgX Base sRGB", "Filmic": "Filmic sRGB",
              "Khronos PBR Neutral": "Khronos PBR Neutral sRGB"}
TAG = "ProjectIQ look"


def colorspaces():
    try:
        return {i.identifier for i in bpy.types.CompositorNodeConvertColorSpace.bl_rna.properties["from_color_space"]
                .enum_items}
    except Exception:
        return set()


def linear_name(spaces):
    for n in ("Linear Rec.709", "Linear", "Linear CIE-XYZ D65"):
        if n in spaces:
            return n
    return None


def compositor(scene):
    """(tree, output socket feeder) for Blender 4.x (scene.node_tree + Composite) and 5.x (compositing group)."""
    if hasattr(scene, "compositing_node_group"):          # Blender 5
        tree = scene.compositing_node_group
        if tree is None:
            tree = bpy.data.node_groups.new("Compositor", "CompositorNodeTree")
            scene.compositing_node_group = tree
        out = next((n for n in tree.nodes if n.bl_idname == "NodeGroupOutput"), None)
        if out is None or not any(n.bl_idname == "CompositorNodeRLayers" for n in tree.nodes):
            rl = next((n for n in tree.nodes if n.bl_idname == "CompositorNodeRLayers"), None) or \
                tree.nodes.new("CompositorNodeRLayers")
            if out is None:
                try:
                    tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
                except Exception:
                    pass
                out = tree.nodes.new("NodeGroupOutput")
            if not out.inputs[0].is_linked:
                tree.links.new(rl.outputs["Image"], out.inputs[0])
        return tree, [out.inputs[0]]
    scene.use_nodes = True
    tree = scene.node_tree
    outs = [n for n in tree.nodes if n.bl_idname == "CompositorNodeComposite"]
    if not outs:
        rl = next((n for n in tree.nodes if n.bl_idname == "CompositorNodeRLayers"), None) or \
            tree.nodes.new("CompositorNodeRLayers")
        comp = tree.nodes.new("CompositorNodeComposite")
        tree.links.new(rl.outputs["Image"], comp.inputs["Image"])
        outs = [comp]
    viewers = [n for n in tree.nodes if n.bl_idname == "CompositorNodeViewer"]
    return tree, [n.inputs["Image"] for n in outs + viewers]


def set_cdl(cb, slope, offset, power):
    """ASC-CDL on a Color Balance node. Blender 4.x: node properties. Blender 5.x: Type menu + "Color Slope"…
    inputs, where colour inputs can't go below 0 — a negative offset is split into Base Offset (any sign) plus a
    non-negative Color Offset, which Blender adds together (checked against renders)."""
    sockets = {i.identifier: i for i in cb.inputs}
    if hasattr(cb, "correction_method"):
        cb.correction_method = "OFFSET_POWER_SLOPE"
        cb.slope, cb.power, cb.offset = list(slope), list(power), list(offset)
        try:
            cb.offset_basis = 0.0
        except (AttributeError, TypeError):
            pass
        return
    sockets["Type"].default_value = "Offset/Power/Slope (ASC-CDL)"
    base = min(0.0, min(offset))
    sockets["Color Slope"].default_value = list(slope) + [1.0]
    sockets["Color Power"].default_value = list(power) + [1.0]
    sockets["Base Offset"].default_value = base
    sockets["Color Offset"].default_value = [v - base for v in offset] + [1.0]
    for ident in ("Base Slope", "Base Power"):
        sockets[ident].default_value = 1.0


def mix(node, blend, x, y):
    """A colour Mix node that works in the compositor of every Blender: (node, A input, B input, output)."""
    if hasattr(bpy.types, "CompositorNodeMixRGB"):            # Blender 4.x
        n = node("CompositorNodeMixRGB", x, y)
        n.blend_type, n.use_clamp = blend, blend == "ADD"
        n.inputs[0].default_value = 1.0
        return n, n.inputs[1], n.inputs[2], n.outputs[0]
    n = node("ShaderNodeMix", x, y)                            # Blender 5.x
    n.data_type, n.blend_type = "RGBA", blend
    n.clamp_result = blend == "ADD"
    n.clamp_factor = True
    ins = {i.identifier: i for i in n.inputs}
    outs = {o.identifier: o for o in n.outputs}
    ins["Factor_Float"].default_value = 1.0
    return n, ins["A_Color"], ins["B_Color"], outs["Result_Color"]


def set_curves(n, points):
    """Points per channel (R, G, B) with straight segments between them, so Blender's curve is exactly ours."""
    m = n.mapping
    m.use_clip = True
    m.clip_min_x = m.clip_min_y = 0.0
    m.clip_max_x = m.clip_max_y = 1.0
    for ch in range(3):
        c = m.curves[ch]
        c.points[0].location = points[ch][0]
        c.points[-1].location = points[ch][-1]
        for x, y in points[ch][1:-1]:
            c.points.new(x, y)
        for p in c.points:
            p.handle_type = "VECTOR"
    m.update()


def add_grade(scene, look):
    vs = scene.view_settings
    tree, inputs = compositor(scene)
    spaces = colorspaces()
    lin = linear_name(spaces)
    view_space = VIEW_SPACE.get(vs.view_transform)
    exact = bool(lin and view_space in spaces and "sRGB" in spaces and vs.look in ("None", "") and
                 abs(vs.gamma - 1.0) < 1e-6 and scene.display_settings.display_device == "sRGB")
    created = []
    quality = "exact" if exact else "approximate"

    def node(kind, x, y):
        n = tree.nodes.new(kind)
        n.location = (x, y)
        n.label = TAG
        created.append(n)
        return n

    feed_socket = inputs[0].links[0].from_socket if inputs[0].is_linked else None
    if feed_socket is None:
        return False, "nothing feeds the compositor output"
    base = inputs[0].node.location
    x, y = base.x - 1400, base.y - 260
    cur = feed_socket
    if exact:
        if abs(vs.exposure) > 1e-6:
            ex = node("CompositorNodeExposure", x, y)
            ex.inputs["Exposure"].default_value = vs.exposure
            tree.links.new(cur, ex.inputs["Image"])
            cur = ex.outputs["Image"]
            x += 200
        to_disp = node("CompositorNodeConvertColorSpace", x, y)
        to_disp.from_color_space, to_disp.to_color_space = lin, view_space
        tree.links.new(cur, to_disp.inputs["Image"])
        cur = to_disp.outputs["Image"]
        x += 200
    def curves(points):
        cv = node("CompositorNodeCurveRGB", x, y)
        set_curves(cv, points)
        tree.links.new(cur, cv.inputs["Image"])
        return cv.outputs["Image"]

    for g in ([look["fit"]] if look.get("fit") else []) + [look]:
        cb = node("CompositorNodeColorBalance", x, y)
        set_cdl(cb, g["slope"], g["offset"], g["power"])
        tree.links.new(cur, cb.inputs["Image"])
        cur = cb.outputs["Image"]
        x += 220
    cv_points = look.get("curves") or {}
    if cv_points.get("tone"):
        cur = curves(cv_points["tone"])
        x += 280
    if abs(look["sat"] - 1.0) > 1e-4:
        # saturation around luminance: grey + (colour − grey) × sat — exact in every Blender
        bw = node("CompositorNodeRGBToBW", x, y - 160)
        tree.links.new(cur, bw.inputs["Image"])
        sub = mix(node, "SUBTRACT", x + 180, y)
        tree.links.new(cur, sub[1])
        tree.links.new(bw.outputs[0], sub[2])
        mul = mix(node, "MULTIPLY", x + 360, y)
        tree.links.new(sub[3], mul[1])
        mul[2].default_value = (look["sat"], look["sat"], look["sat"], 1.0)
        add = mix(node, "ADD", x + 540, y)
        tree.links.new(mul[3], add[1])
        tree.links.new(bw.outputs[0], add[2])
        cur = add[3]
        x += 740
    if cv_points.get("toning"):
        cur = curves(cv_points["toning"])
        x += 280
    if exact:
        back = node("CompositorNodeConvertColorSpace", x, y)
        back.from_color_space, back.to_color_space = "sRGB", lin
        tree.links.new(cur, back.inputs["Image"])
        cur = back.outputs["Image"]
        vs.view_transform = "Standard"
        vs.exposure = 0.0
    for inp in inputs:
        tree.links.new(cur, inp)
    frame = tree.nodes.new("NodeFrame")
    frame.label = f"{TAG}: {look['name']}"
    for n in created:
        n.parent = frame
    created.append(frame)
    return True, quality


saved, errors = [], []
try:
    scene = bpy.context.scene
    for look in plan["looks"]:
        try:
            ok, how = add_grade(scene, look)
            if not ok:
                errors.append({"look": look["name"], "error": how})
                continue
            bpy.ops.wm.save_as_mainfile(filepath=look["output"], copy=True, relative_remap=True)
            saved.append({"look": look["name"], "output": look["output"], "match": how})
        except Exception as exc:
            errors.append({"look": look.get("name"), "error": f"{type(exc).__name__}: {exc}"})
        finally:
            bpy.ops.wm.revert_mainfile()          # back to the untouched original for the next look
            scene = bpy.context.scene
    result = {"ok": bool(saved), "saved": saved, "errors": errors}
except Exception as exc:
    result = {"ok": False, "error": str(exc), "trace": traceback.format_exc(), "saved": saved, "errors": errors}
with open(result_path, "w", encoding="utf-8") as fh:
    json.dump(result, fh)
