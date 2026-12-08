"""Runs INSIDE Blender: renders a small, fast preview of the active camera for Scene Doctor.

blender -b --factory-startup --disable-autoexec <file> --python render_preview.py -- <out.png>
"""
import sys

import bpy  # type: ignore

out = sys.argv[sys.argv.index("--") + 1]
scene = bpy.context.scene
r = scene.render
r.resolution_percentage = max(10, int(100 * min(1.0, 640 / max(1, r.resolution_x))))
r.image_settings.file_format = "PNG"
r.filepath = out
if r.engine == "CYCLES":
    scene.cycles.samples = min(scene.cycles.samples, 32)
    scene.cycles.seed = 0                      # identical noise pattern for before/after comparisons
    try:
        scene.cycles.use_animated_seed = False
        scene.cycles.use_adaptive_sampling = False
    except Exception:
        pass
    try:
        scene.cycles.use_denoising = True
    except Exception:
        pass
elif hasattr(scene, "eevee"):
    try:
        scene.eevee.taa_render_samples = min(scene.eevee.taa_render_samples, 16)
    except Exception:
        pass
if scene.camera is None:
    cams = [o for o in scene.objects if o.type == "CAMERA"]
    if cams:
        scene.camera = cams[0]
if scene.camera is not None:
    bpy.ops.render.render(write_still=True)
