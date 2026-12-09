"""Runs INSIDE Blender on a Node Library item (.blend holding one node group or material): renders what it does
on a small sample scene, so ProjectIQ (and its AI) can see the output.

blender -b --factory-startup --disable-autoexec <item.blend> --python preview_node_item.py -- <json> <out.json>
json = {"kind": "Material" | "ShaderNodeTree" | "GeometryNodeTree" | "CompositorNodeTree", "name": ..., "out": png}

  Material / shader group  on a smooth sphere on a ground plane, soft studio light
  Geometry Nodes           applied to a subdivided cube (or on its own if the group makes geometry from nothing)
  Compositor group         applied to a sample picture
The item file is never saved.
"""
import json
import math
import sys
import traceback

import bpy  # type: ignore

argv = sys.argv[sys.argv.index("--") + 1:]
job = json.loads(argv[0])
result_path = argv[1]
SIZE = int(job.get("size", 320))


def setup(scene):
    r = scene.render
    r.engine = "CYCLES"
    scene.cycles.samples = 24
    scene.cycles.use_denoising = True
    scene.cycles.device = "CPU"
    r.resolution_x = r.resolution_y = SIZE
    r.resolution_percentage = 100
    r.film_transparent = False
    r.image_settings.file_format = "PNG"
    r.filepath = job["out"]
    scene.view_settings.view_transform = "Standard" if "AgX" not in [i.identifier for i in
        scene.view_settings.bl_rna.properties["view_transform"].enum_items] else "AgX"
    world = bpy.data.worlds.new("PIQ World")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.18, 0.18, 0.21, 1)
    bg.inputs["Strength"].default_value = 0.6
    scene.world = world
    cam = bpy.data.objects.new("PIQ Cam", bpy.data.cameras.new("PIQ Cam"))
    scene.collection.objects.link(cam)
    scene.camera = cam
    key = bpy.data.objects.new("PIQ Key", bpy.data.lights.new("PIQ Key", "AREA"))
    key.data.energy, key.data.size = 650, 4
    key.location, key.rotation_euler = (3.5, -3.5, 5), (math.radians(50), 0, math.radians(45))
    scene.collection.objects.link(key)
    rim = bpy.data.objects.new("PIQ Rim", bpy.data.lights.new("PIQ Rim", "AREA"))
    rim.data.energy, rim.data.size = 300, 3
    rim.location, rim.rotation_euler = (-4, 3, 3), (math.radians(60), 0, math.radians(-135))
    scene.collection.objects.link(rim)
    return cam


def frame(cam, objs, scene):
    import mathutils
    pts = []
    dg = bpy.context.evaluated_depsgraph_get()
    for o in objs:
        oe = o.evaluated_get(dg)
        pts += [oe.matrix_world @ mathutils.Vector(c) for c in oe.bound_box]
    if not pts:
        pts = [mathutils.Vector((0, 0, 0))]
    lo = mathutils.Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = mathutils.Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    centre, radius = (lo + hi) / 2, max(0.5, (hi - lo).length / 2)
    direction = mathutils.Vector((0.65, -1.0, 0.55)).normalized()
    cam.location = centre + direction * radius * 3.2
    cam.rotation_euler = (centre - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.lens = 50
    cam.data.clip_end = radius * 20


def ground(scene, z):
    bpy.ops.mesh.primitive_plane_add(size=40, location=(0, 0, z))
    g = bpy.context.active_object
    m = bpy.data.materials.new("PIQ Ground")
    m.use_nodes = True
    m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.32, 0.32, 0.35, 1)
    g.data.materials.append(m)
    return g


def material_preview(scene, mat):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32, radius=1, location=(0, 0, 0))
    sph = bpy.context.active_object
    bpy.ops.object.shade_smooth()
    sph.data.materials.append(mat)
    ground(scene, -1)
    return [sph]


def shader_group_preview(scene, ng):
    mat = bpy.data.materials.new("PIQ Group Preview")
    mat.use_nodes = True
    nt = mat.node_tree
    out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
    bsdf = nt.nodes.get("Principled BSDF")
    grp = nt.nodes.new("ShaderNodeGroup")
    grp.node_tree = ng
    texco = nt.nodes.new("ShaderNodeTexCoord")
    for s in grp.inputs:                                  # feed vector inputs with object coordinates
        if s.type == "VECTOR" and not s.is_linked:
            nt.links.new(texco.outputs["Object"], s)
    shader = next((s for s in grp.outputs if s.type == "SHADER"), None)
    if shader is not None:
        nt.links.new(shader, out.inputs["Surface"])
    else:
        col = next((s for s in grp.outputs if s.type in ("RGBA", "VECTOR")), None)
        val = next((s for s in grp.outputs if s.type == "VALUE"), None)
        if col is not None:
            nt.links.new(col, bsdf.inputs["Base Color"])
        elif val is not None:
            nt.links.new(val, bsdf.inputs["Base Color"])
    return material_preview(scene, mat)


def geometry_preview(scene, ng):
    has_geo_in = any(getattr(i, "socket_type", "") == "NodeSocketGeometry" for i in
                     getattr(ng, "interface", None).items_tree if getattr(i, "in_out", "") == "INPUT") \
        if getattr(ng, "interface", None) else True
    if has_geo_in:
        bpy.ops.mesh.primitive_cube_add(size=1.6, location=(0, 0, 0))
        ob = bpy.context.active_object
        sub = ob.modifiers.new("PIQ Subdiv", "SUBSURF")
        sub.levels = sub.render_levels = 2
        bpy.ops.object.modifier_apply(modifier=sub.name)
    else:
        ob = bpy.data.objects.new("PIQ GN", bpy.data.meshes.new("PIQ GN"))
        scene.collection.objects.link(ob)
    mod = ob.modifiers.new("PIQ", "NODES")
    mod.node_group = ng
    m = bpy.data.materials.new("PIQ Clay")
    m.use_nodes = True
    m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.75, 0.62, 0.48, 1)
    if not ob.data.materials:
        ob.data.materials.append(m)
    dg = bpy.context.evaluated_depsgraph_get()
    oe = ob.evaluated_get(dg)
    zmin = min((oe.matrix_world @ __import__("mathutils").Vector(c)).z for c in oe.bound_box) if oe.bound_box else -1
    ground(scene, zmin - 0.001)
    return [ob]


def compositor_preview(scene, ng):
    import numpy as np  # bundled with Blender
    w, h = SIZE, int(SIZE * 9 / 16)
    img = bpy.data.images.new("PIQ Sample", w, h, float_buffer=True)
    x, y = np.meshgrid(np.linspace(0, 1, w), np.linspace(1, 0, h))
    px = np.stack([0.2 + 0.6 * x, 0.25 + 0.5 * y, 0.6 - 0.3 * x, np.ones_like(x)], -1)
    px[int(h * 0.35):int(h * 0.65), int(w * 0.4):int(w * 0.6)] = (0.95, 0.9, 0.85, 1)
    img.pixels.foreach_set(px.astype(np.float32).ravel())
    scene.render.resolution_x, scene.render.resolution_y = w, h
    if hasattr(scene, "compositing_node_group"):              # Blender 5.x: the compositor is a node group
        nt = bpy.data.node_groups.new("PIQ Preview Compositor", "CompositorNodeTree")
        nt.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        scene.compositing_node_group = nt
        comp_in = nt.nodes.new("NodeGroupOutput").inputs[0]
    else:                                                     # Blender 4.x
        scene.use_nodes = True
        nt = scene.node_tree
        for n in list(nt.nodes):
            nt.nodes.remove(n)
        comp_in = nt.nodes.new("CompositorNodeComposite").inputs["Image"]
    src = nt.nodes.new("CompositorNodeImage")
    src.image = img
    grp = nt.nodes.new("CompositorNodeGroup")
    grp.node_tree = ng
    inp = next((s for s in grp.inputs if s.type == "RGBA"), None)
    outp = next((s for s in grp.outputs if s.type == "RGBA"), None)
    if inp is None or outp is None:
        return None
    nt.links.new(src.outputs["Image"], inp)
    nt.links.new(outp, comp_in)
    scene.render.use_compositing = True
    if hasattr(scene.render, "compositor_device"):   # Blender 5.2+ defaults to the GPU compositor, which crashes on PCs
        scene.render.compositor_device = "CPU"     # without working graphics drivers; same picture, fine at preview size
    return []


res = {"ok": False}
try:
    kind, name = job["kind"], job["name"]
    scene = bpy.context.scene
    for o in list(scene.objects):
        bpy.data.objects.remove(o)
    cam = setup(scene)
    objs = None
    if kind == "Material":
        mat = bpy.data.materials.get(name) or next(iter(bpy.data.materials), None)
        objs = material_preview(scene, mat) if mat else None
    else:
        ng = bpy.data.node_groups.get(name) or next((g for g in bpy.data.node_groups if g.bl_idname == kind), None)
        if ng is None:
            raise RuntimeError(f"{name} isn't in the file")
        if ng.bl_idname == "ShaderNodeTree":
            objs = shader_group_preview(scene, ng)
        elif ng.bl_idname == "GeometryNodeTree":
            objs = geometry_preview(scene, ng)
        elif ng.bl_idname == "CompositorNodeTree":
            objs = compositor_preview(scene, ng)
    if objs is None:
        raise RuntimeError("nothing to show for this kind of node setup")
    if objs:
        frame(cam, objs, scene)
    bpy.ops.render.render(write_still=True)
    res = {"ok": True, "out": job["out"]}
except Exception as exc:
    res = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()}
with open(result_path, "w", encoding="utf-8") as fh:
    json.dump(res, fh)
