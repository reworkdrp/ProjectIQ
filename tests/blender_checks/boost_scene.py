"""Render Boost test scenes (move: a turning, moving monkey and a camera move; flicker: a light that changes every frame; blur: move with motion blur)."""
import bpy, sys, os, math
a = sys.argv[sys.argv.index("--")+1:]
out, kind = a[0], a[1]
bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
cam = bpy.data.objects.new("Cam", bpy.data.cameras.new("Cam")); sc.collection.objects.link(cam); sc.camera = cam
cam.location = (0, -9, 2); cam.rotation_euler = (math.radians(80), 0, 0)
cam.keyframe_insert("location", frame=1); cam.location = (1, -9, 2); cam.keyframe_insert("location", frame=24)
bpy.ops.mesh.primitive_plane_add(size=20, location=(0, 0, -1))
mat = bpy.data.materials.new("Checker")
try: mat.use_nodes = True
except Exception: pass
nt = mat.node_tree
tex = nt.nodes.new("ShaderNodeTexChecker"); tex.inputs["Scale"].default_value = 8
bsdf = nt.nodes.get("Principled BSDF"); nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
bpy.context.active_object.data.materials.append(mat)
bpy.ops.mesh.primitive_monkey_add(location=(-2, 0, 0.3))
m = bpy.context.active_object
m.data.materials.append(mat)
bpy.ops.object.shade_smooth()
m.keyframe_insert("location", frame=1); m.keyframe_insert("rotation_euler", frame=1)
m.location = (2, 0, 0.6); m.rotation_euler = (0, 0, math.radians(90))
m.keyframe_insert("location", frame=24); m.keyframe_insert("rotation_euler", frame=24)
sun = bpy.data.objects.new("Sun", bpy.data.lights.new("Sun", "SUN")); sc.collection.objects.link(sun)
sun.rotation_euler = (math.radians(40), math.radians(20), 0); sun.data.energy = 3
if kind == "flicker":                 # a light that changes brightness every frame: no motion explains it
    for f in range(1, 25):
        sun.data.energy = 1 + 6 * (f % 2); sun.data.keyframe_insert("energy", frame=f)
w = bpy.data.worlds.new("W"); sc.world = w
sc.frame_start, sc.frame_end = 1, 24
sc.render.engine = "CYCLES"; sc.cycles.samples = 16; sc.cycles.use_denoising = True; sc.cycles.device = "CPU"
sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = 256, 144, 100
if kind == "blur":
    sc.render.use_motion_blur = True
sc.render.image_settings.file_format = "PNG"
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, f"{kind}.blend"))
print("SAVED")
