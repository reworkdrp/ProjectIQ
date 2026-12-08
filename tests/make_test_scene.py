"""Run inside Blender: builds a deliberately heavy scene for end-to-end tests.
blender -b --factory-startup --python make_test_scene.py -- out.blend
"""
import os
import sys

import bpy

out = sys.argv[sys.argv.index("--") + 1]
tex_dir = os.path.join(os.path.dirname(out), "test_textures")
os.makedirs(tex_dir, exist_ok=True)

scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 4096
scene.cycles.use_adaptive_sampling = False
scene.cycles.use_denoising = False
scene.cycles.max_bounces = 32
scene.cycles.volume_bounces = 4
scene.cycles.caustics_reflective = True
scene.cycles.caustics_refractive = True
scene.view_settings.view_transform = "Standard"
scene.render.resolution_x, scene.render.resolution_y = 640, 360
scene.render.resolution_percentage = 100

# dense hero mesh: subdivision viewport 3 / render 5
bpy.ops.mesh.primitive_monkey_add(location=(0, 0, 1))
hero = bpy.context.active_object
hero.name = "Hero"
m = hero.modifiers.new("Subdivision", "SUBSURF")
m.levels, m.render_levels = 3, 5

# duplicated (non-instanced) rocks
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, location=(3, 0, 0))
rock = bpy.context.active_object
rock.name = "Rock"
for i in range(6):
    c = rock.copy()
    c.data = rock.data.copy()
    c.location.x = -3 - i
    scene.collection.objects.link(c)

# oversized 8K texture (generated, saved to disk)
gen = bpy.data.images.new("huge_8k_gen", 8192, 8192)
gen.generated_type = "UV_GRID"
gen.filepath_raw = os.path.join(tex_dir, "huge_8k.png")
gen.file_format = "PNG"
gen.save()
bpy.data.images.remove(gen)
img = bpy.data.images.load(os.path.join(tex_dir, "huge_8k.png"))   # a real file texture, like user projects
mat = bpy.data.materials.new("HeroMat")
mat.use_nodes = True
nt = mat.node_tree
tex = nt.nodes.new("ShaderNodeTexImage")
tex.image = img
nt.links.new(tex.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
hero.data.materials.append(mat)

# volume fog material on a cube
bpy.ops.mesh.primitive_cube_add(size=10)
fog = bpy.context.active_object
fog.name = "FogVolume"
fm = bpy.data.materials.new("Fog")
fm.use_nodes = True
fnt = fm.node_tree
fnt.nodes.remove(fnt.nodes["Principled BSDF"])
vol = fnt.nodes.new("ShaderNodeVolumePrincipled")
vol.inputs["Density"].default_value = 0.02
fnt.links.new(vol.outputs[0], fnt.nodes["Material Output"].inputs["Volume"])
fog.data.materials.append(fm)

# two equal hard lights, camera with ultra-wide lens
for name, loc in (("Key", (4, -4, 6)), ("Fill", (-4, -4, 6))):
    ld = bpy.data.lights.new(name, "POINT")
    ld.energy = 1000
    ld.shadow_soft_size = 0.0
    lo = bpy.data.objects.new(name, ld)
    lo.location = loc
    scene.collection.objects.link(lo)
cd = bpy.data.cameras.new("Camera")
cd.lens = 14
co = bpy.data.objects.new("Camera", cd)
co.location = (0, -8, 2)
co.rotation_euler = (1.45, 0.0, 0.0)
scene.collection.objects.link(co)
scene.camera = co

# a missing external texture
missing = bpy.data.images.new("missing_tex", 64, 64)
missing.source = "FILE"
missing.filepath = os.path.join(tex_dir, "does_not_exist.png")
mat2 = bpy.data.materials.new("MissingMat")
mat2.use_nodes = True
t2 = mat2.node_tree.nodes.new("ShaderNodeTexImage")
t2.image = missing
rock.data.materials.append(mat2)

# embedded script (must be reported, never executed)
txt = bpy.data.texts.new("autorun_check.py")
txt.write("raise SystemExit('ProjectIQ must never execute embedded scripts')\n")
txt.use_module = True

bpy.ops.wm.save_as_mainfile(filepath=out)
print("TEST SCENE WRITTEN", out)
