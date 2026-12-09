"""Runs INSIDE Blender: applies look enhancements to a COPY of a project.

blender -b --factory-startup --disable-autoexec <file> --python enhance_blend.py -- <plan.json> <out.json>

plan = {"output": "<copy.blend>", "actions": [{"kind": "glow", "strength": 0.6, ...}, ...]}

Every action is additive and labelled "ProjectIQ …" so it's easy to find and tweak afterwards in Blender
(lights are in a "ProjectIQ Enhance" collection; compositor nodes in a frame). The source file is never saved.
"""
import json
import math
import sys

import bpy  # type: ignore
from mathutils import Vector  # type: ignore

argv = sys.argv[sys.argv.index("--") + 1:]
plan = json.load(open(argv[0], encoding="utf-8"))
out = argv[1]
scene = bpy.context.scene
changes, skipped = [], []
TAG = "ProjectIQ"


def note(target, before, after, action):
    changes.append({"action": action, "target": target, "before": str(before), "after": str(after)})


def lerp(a, b, t):
    return a + (b - a) * t


# ------------------------------------------------------------------ helpers
def scene_target() -> Vector:
    """Where the camera looks: what it sees at frame centre (ray cast), else the middle of the visible objects."""
    cam = scene.camera
    if cam is not None:
        dg = bpy.context.evaluated_depsgraph_get()
        origin = cam.matrix_world.translation
        direction = (cam.matrix_world.to_quaternion() @ Vector((0, 0, -1))).normalized()
        try:
            hit, loc, *_ = scene.ray_cast(dg, origin, direction)
            if hit:
                return loc
        except Exception:
            pass
    objs = [o for o in scene.objects if o.type == "MESH" and o.visible_get()]
    if objs:
        return sum((o.matrix_world.translation for o in objs), Vector()) / len(objs)
    return Vector((0, 0, 0))


def enhance_collection():
    coll = bpy.data.collections.get(f"{TAG} Enhance")
    if coll is None:
        coll = bpy.data.collections.new(f"{TAG} Enhance")
        scene.collection.children.link(coll)
    return coll


def add_light(name, kind, loc, target, energy, size=None, color=(1, 1, 1)):
    data = bpy.data.lights.new(name, kind)
    data.energy = energy
    data.color = color
    if size is not None and hasattr(data, "size"):
        data.size = size
    if kind == "AREA":
        data.shape = "DISK"
    obj = bpy.data.objects.new(name, data)
    enhance_collection().objects.link(obj)
    obj.location = loc
    d = (target - loc).normalized()
    obj.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    return obj


def key_light():
    lights = [o for o in scene.objects if o.type == "LIGHT" and o.visible_get() and o.data.type != "SUN"]
    if not lights:
        suns = [o for o in scene.objects if o.type == "LIGHT" and o.data.type == "SUN"]
        return suns[0] if suns else None
    return max(lights, key=lambda o: o.data.energy)


def scale_of_scene(target):
    cam = scene.camera
    if cam is not None:
        return max(1.0, (cam.matrix_world.translation - target).length)
    return 6.0


# ------------------------------------------------------------------ compositor (4.x tree / 5.x node group)
def comp_tree():
    """(tree, image_socket_feeding_output, output_input_socket) with Render Layers → … → Composite wired."""
    if hasattr(scene, "compositing_node_group"):          # Blender 5.0+: compositor is a node group
        tree = scene.compositing_node_group
        if tree is None:
            tree = bpy.data.node_groups.new(f"{TAG} Compositor", "CompositorNodeTree")
            scene.compositing_node_group = tree
        out_node = next((n for n in tree.nodes if n.type == "GROUP_OUTPUT"), None)
        if out_node is None:
            if not any(s.name == "Image" for s in tree.interface.items_tree if getattr(s, "in_out", "") == "OUTPUT"):
                tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
            out_node = tree.nodes.new("NodeGroupOutput")
        dst = out_node.inputs[0]
    else:
        scene.use_nodes = True
        tree = scene.node_tree
        out_node = next((n for n in tree.nodes if n.type == "COMPOSITE"), None)
        if out_node is None:
            out_node = tree.nodes.new("CompositorNodeComposite")
        dst = out_node.inputs["Image"]
    rl = next((n for n in tree.nodes if n.type == "R_LAYERS"), None)
    if rl is None:
        rl = tree.nodes.new("CompositorNodeRLayers")
        rl.location = (out_node.location.x - 900, out_node.location.y)
    if not dst.is_linked:
        tree.links.new(rl.outputs["Image"], dst)
    src = dst.links[0].from_socket
    return tree, src, dst


def insert(tree, src, dst, node, in_name=0, out_name=0):
    """Put node between src and dst."""
    for l in list(dst.links):
        tree.links.remove(l)
    tree.links.new(src, node.inputs[in_name])
    tree.links.new(node.outputs[out_name], dst)
    node.location = (dst.node.location.x - 260, dst.node.location.y - 40 * len(changes))
    node.label = f"{TAG} {node.label or node.name}"
    return node.outputs[out_name]


def mix_node(tree, blend):
    try:
        m = tree.nodes.new("CompositorNodeMixRGB")
        m.blend_type = blend
        return m, 0, 1, 2
    except Exception:
        m = tree.nodes.new("ShaderNodeMix")                 # newer generic Mix node
        m.data_type = "RGBA"
        m.blend_type = blend
        return m, 0, 6, 7


# ------------------------------------------------------------------ actions
def a_color_management(a):
    vs = scene.view_settings
    before = f"{vs.view_transform} / {vs.look}"
    items = [i.identifier for i in vs.bl_rna.properties["view_transform"].enum_items]
    vt = "AgX" if "AgX" in items else "Filmic" if "Filmic" in items else vs.view_transform
    vs.view_transform = vt
    st = a.get("strength", 0.6)
    looks = [i.identifier for i in vs.bl_rna.properties["look"].enum_items]
    want = a.get("look") or ("High Contrast" if st > 0.75 else "Medium High Contrast" if st > 0.45 else
                             "Medium Contrast" if st > 0.2 else "Base Contrast")
    exact = [l for l in looks if l in (f"{vt} - {want}", want)]
    cand = exact or [l for l in looks if l.endswith(" " + want)]
    if a.get("look") == "Punchy":
        cand = [l for l in looks if "Punchy" in l] or cand
    if cand:
        vs.look = cand[0]
    note("Colour management", before, f"{vs.view_transform} / {vs.look}", "view_transform")


def a_exposure(a):
    vs = scene.view_settings
    delta = max(-2.0, min(2.0, float(a.get("delta", 0.0))))
    if abs(delta) < 0.02:
        skipped.append({"kind": "exposure", "why": "already well exposed"})
        return
    before = vs.exposure
    vs.exposure = round(before + delta, 3)
    note("Exposure", f"{before:+.2f}", f"{vs.exposure:+.2f}", "exposure")


def a_glow(a):
    st = a.get("strength", 0.6)
    tree, src, dst = comp_tree()
    g = tree.nodes.new("CompositorNodeGlare")
    try:
        g.glare_type = "BLOOM" if "BLOOM" in [i.identifier for i in g.bl_rna.properties["glare_type"].enum_items] \
            else "FOG_GLOW"
    except Exception:
        pass
    for attr, val in (("quality", "HIGH"), ("threshold", lerp(1.2, 0.75, st)), ("mix", lerp(-0.85, -0.45, st)),
                      ("size", 8)):
        try:
            setattr(g, attr, val)
        except Exception:
            pass
    for name, val in (("Threshold", lerp(1.2, 0.75, st)), ("Strength", lerp(0.15, 0.6, st)), ("Size", 0.6)):
        if name in g.inputs:                                # 4.4+: options became inputs
            try:
                g.inputs[name].default_value = val
            except Exception:
                pass
    g.label = "Glow"
    insert(tree, src, dst, g)
    note("Compositor", "—", f"Glow (strength {st:.1f})", "glow")


def a_vignette(a):
    st = a.get("strength", 0.6)
    tree, src, dst = comp_tree()
    ell = tree.nodes.new("CompositorNodeEllipseMask")
    for attr, val in (("width", 0.95), ("height", 0.95)):
        try:
            setattr(ell, attr, val)
        except Exception:
            pass
    for name, val in (("Size", (0.95, 0.95)),):
        if name in ell.inputs:
            try:
                ell.inputs[name].default_value = val
            except Exception:
                pass
    blur = tree.nodes.new("CompositorNodeBlur")
    try:
        blur.use_relative = True
        blur.factor_x = blur.factor_y = 30
        blur.filter_type = "FAST_GAUSS"
    except Exception:
        pass
    if "Size" in blur.inputs and not hasattr(blur, "factor_x"):
        try:
            blur.inputs["Size"].default_value = (300, 300)
        except Exception:
            pass
    tree.links.new(ell.outputs[0], blur.inputs[0])
    m, fac, a_in, b_in = mix_node(tree, "MULTIPLY")
    m.inputs[fac].default_value = lerp(0.12, 0.38, st)
    for l in list(dst.links):
        tree.links.remove(l)
    tree.links.new(src, m.inputs[a_in])
    tree.links.new(blur.outputs[0], m.inputs[b_in])
    out_sock = m.outputs[0] if m.bl_idname == "CompositorNodeMixRGB" else m.outputs[2]
    tree.links.new(out_sock, dst)
    for i, n in enumerate((ell, blur, m)):
        n.location = (dst.node.location.x - 520 + 180 * i, dst.node.location.y - 260)
        n.label = f"{TAG} Vignette"
    note("Compositor", "—", f"Vignette ({int(m.inputs[fac].default_value * 100)}%)", "vignette")


GRADES = {  # (lift, gamma, gain) offsets per channel at full strength
    "teal_orange": ((-0.03, 0.0, 0.035), (0.0, 0.0, 0.0), (0.06, 0.02, -0.05)),
    "warm": ((0.01, 0.0, -0.015), (0.02, 0.005, -0.02), (0.05, 0.02, -0.04)),
    "cool": ((-0.015, 0.0, 0.02), (-0.02, 0.0, 0.025), (-0.03, 0.0, 0.04)),
    "golden": ((0.015, 0.005, -0.02), (0.035, 0.015, -0.03), (0.08, 0.04, -0.06)),
    "neutral": ((0, 0, 0), (0, 0, 0), (0, 0, 0)),
}


def set_color_balance(cb, lgg):
    """Lift/gamma/gain on a Color Balance node. Blender 4.x keeps them as node properties; Blender 5.x made them
    inputs ("Color Lift"…), chosen with a Type menu input."""
    sockets = {i.identifier: i for i in cb.inputs}
    if "Color Lift" in sockets and not hasattr(cb, "lift"):
        if "Type" in sockets:
            sockets["Type"].default_value = "Lift/Gamma/Gain"
        for ident, vals in zip(("Color Lift", "Color Gamma", "Color Gain"), lgg):
            sockets[ident].default_value = list(vals) + [1.0]
        return
    cb.correction_method = "LIFT_GAMMA_GAIN"
    cb.lift = list(lgg[0]) + ([1] if len(cb.lift) == 4 else [])
    cb.gamma = list(lgg[1]) + ([1] if len(cb.gamma) == 4 else [])
    cb.gain = list(lgg[2]) + ([1] if len(cb.gain) == 4 else [])


def a_color_grade(a):
    st = a.get("strength", 0.6)
    style = a.get("style", "teal_orange")
    lift, gamma, gain = GRADES.get(style, GRADES["teal_orange"])
    tree, src, dst = comp_tree()
    cb = tree.nodes.new("CompositorNodeColorBalance")
    set_color_balance(cb, [[1 + v * st for v in vals] for vals in (lift, gamma, gain)])
    cb.label = "Grade"
    insert(tree, src, dst, cb, in_name="Image", out_name=0)
    note("Compositor", "—", f"Colour grade: {style.replace('_', ' ')} ({st:.1f})", "color_grade")


def a_fill_light(a):
    st = a.get("strength", 0.6)
    tgt = scene_target()
    dist = scale_of_scene(tgt)
    key = key_light()
    cam = scene.camera
    if key is not None:
        kdir = (key.matrix_world.translation - tgt)
        kdir.z = 0
        side = -kdir.normalized() if kdir.length > 1e-4 else Vector((1, 0, 0))
        energy = (key.data.energy if key.data.type != "SUN" else 1000.0) * lerp(0.12, 0.35, st)
    else:
        side = Vector((1, 0, 0))
        energy = 400.0 * lerp(0.6, 1.4, st) * (dist / 6) ** 2
    if cam is not None:
        to_cam = cam.matrix_world.translation - tgt
        to_cam.z = 0
        if to_cam.length > 1e-4:
            side = (side + to_cam.normalized() * 0.6).normalized()
    loc = tgt + side * dist * 0.8 + Vector((0, 0, dist * 0.35))
    add_light(f"{TAG} Fill", "AREA", loc, tgt, energy, size=dist * 0.6, color=(0.92, 0.96, 1.0))
    note("Lighting", "—", f"Soft fill light ({energy:.0f} W)", "fill_light")


def a_rim_light(a):
    st = a.get("strength", 0.6)
    tgt = scene_target()
    dist = scale_of_scene(tgt)
    cam = scene.camera
    back = Vector((0, 1, 0))
    if cam is not None:
        back = tgt - cam.matrix_world.translation
        back.z = 0
        back = back.normalized() if back.length > 1e-4 else Vector((0, 1, 0))
    loc = tgt + back * dist * 0.7 + Vector((0, 0, dist * 0.45))
    key = key_light()
    base = key.data.energy if key is not None and key.data.type != "SUN" else 600.0 * (dist / 6) ** 2
    add_light(f"{TAG} Rim", "AREA", loc, tgt, base * lerp(0.4, 0.9, st), size=dist * 0.25,
              color=(1.0, 0.95, 0.88))
    note("Lighting", "—", "Rim light behind the subject", "rim_light")


def a_world_light(a):
    st = a.get("strength", 0.6)
    w = scene.world
    if w is None:
        w = bpy.data.worlds.new(f"{TAG} World")
        scene.world = w
    w.use_nodes = True
    nt = w.node_tree
    bg = next((n for n in nt.nodes if n.type == "BACKGROUND"), None)
    if bg is None:
        bg = nt.nodes.new("ShaderNodeBackground")
        out_n = next((n for n in nt.nodes if n.type == "OUTPUT_WORLD"), None) or nt.nodes.new("ShaderNodeOutputWorld")
        nt.links.new(bg.outputs[0], out_n.inputs[0])
    col_in = bg.inputs["Color"]
    if col_in.is_linked:
        before = bg.inputs["Strength"].default_value
        bg.inputs["Strength"].default_value = before * lerp(1.1, 1.5, st)
        note("World", f"strength {before:.2f}", f"strength {bg.inputs['Strength'].default_value:.2f}", "world_light")
        return
    before_col = tuple(round(v, 3) for v in col_in.default_value[:3])
    col_in.default_value = (0.42, 0.48, 0.58, 1.0)
    bg.inputs["Strength"].default_value = lerp(0.35, 0.9, st)
    note("World", f"colour {before_col}", "soft sky-blue ambient light", "world_light")


def a_dof(a):
    st = a.get("strength", 0.6)
    cam = scene.camera
    if cam is None or cam.type != "CAMERA":
        skipped.append({"kind": "dof", "why": "no camera"})
        return
    tgt = scene_target()
    d = (cam.matrix_world.translation - tgt).length
    dof = cam.data.dof
    before = f"{'on' if dof.use_dof else 'off'}"
    dof.use_dof = True
    dof.focus_object = None
    dof.focus_distance = max(0.05, d)
    dof.aperture_fstop = round(lerp(8.0, 2.0, st), 1)
    note("Camera", f"depth of field {before}", f"focus {d:.2f} m, f/{dof.aperture_fstop}", "dof")


def a_ambient_occlusion(a):
    ee = getattr(scene, "eevee", None)
    if scene.render.engine in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT") and ee is not None:
        if hasattr(ee, "use_gtao"):
            before = ee.use_gtao
            ee.use_gtao = True
            ee.gtao_distance = lerp(0.3, 1.2, a.get("strength", 0.6))
            note("Eevee", f"ambient occlusion {'on' if before else 'off'}", "ambient occlusion on", "ambient_occlusion")
            return
        if hasattr(ee, "use_fast_gi"):                       # EEVEE in Blender 4.2+ / 5.x: Fast GI approximation
            before = ee.use_fast_gi
            ee.use_fast_gi = True
            if hasattr(ee, "fast_gi_distance"):
                ee.fast_gi_distance = lerp(0.3, 1.2, a.get("strength", 0.6))
            note("Eevee", f"fast GI {'on' if before else 'off'}", f"fast GI on (distance "
                 f"{getattr(ee, 'fast_gi_distance', 0):.2f} m)", "ambient_occlusion")
            return
    skipped.append({"kind": "ambient_occlusion", "why": "only changes Eevee renders"})


ACTIONS = {"color_management": a_color_management, "exposure": a_exposure, "glow": a_glow, "vignette": a_vignette,
           "color_grade": a_color_grade, "fill_light": a_fill_light, "rim_light": a_rim_light,
           "world_light": a_world_light, "dof": a_dof, "ambient_occlusion": a_ambient_occlusion}

res = {"ok": True}
try:
    for act in plan["actions"]:
        fn = ACTIONS.get(act.get("kind"))
        if fn is None:
            skipped.append({"kind": act.get("kind"), "why": "unknown"})
            continue
        try:
            fn(act)
        except Exception as exc:  # noqa: BLE001 — one action failing never spoils the rest
            skipped.append({"kind": act.get("kind"), "why": f"{type(exc).__name__}: {exc}"})
    try:
        bpy.ops.file.make_paths_absolute()
    except Exception:
        pass
    bpy.ops.wm.save_as_mainfile(filepath=plan["output"], copy=True, relative_remap=False)
    res.update(output=plan["output"], changes=changes, skipped=skipped)
except Exception as exc:  # noqa: BLE001
    res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
with open(out, "w", encoding="utf-8") as fh:
    json.dump(res, fh)
