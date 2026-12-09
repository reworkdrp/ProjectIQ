"""Runs INSIDE Blender: renders the active camera the way the final render looks, for the before/after
look check and Scene Doctor.

blender -b --factory-startup --disable-autoexec <file> --python render_preview.py -- <out.png> [max_px] [samples]

* Uses the scene's own render engine, colour management, resolution aspect, samples and denoiser, so the image
  matches what F12 gives. Only the size is capped (max_px on the long edge, default 1600) and Cycles samples are
  capped (default 128, adaptive, denoised) so it finishes quickly.
* Uses the GPU (OptiX, CUDA, HIP, oneAPI or Metal) when the PC has one; --factory-startup alone would render on
  the CPU.
* Fixed seed: the same scene gives the same image, so before/after differences are real changes, not noise.
"""
import sys
import time

import bpy  # type: ignore

argv = sys.argv[sys.argv.index("--") + 1:]
out = argv[0]
max_px = int(argv[1]) if len(argv) > 1 else 1600
max_samples = int(argv[2]) if len(argv) > 2 else 128
force_cpu = len(argv) > 3 and argv[3] == "cpu"

scene = bpy.context.scene
r = scene.render
full_w = max(1, int(r.resolution_x * r.resolution_percentage / 100))
full_h = max(1, int(r.resolution_y * r.resolution_percentage / 100))
scale = min(1.0, max_px / max(full_w, full_h))
r.resolution_percentage = max(1, min(100, int(round(r.resolution_percentage * scale))))
r.image_settings.file_format = "PNG"
r.image_settings.color_mode = "RGB" if not r.film_transparent else "RGBA"
r.image_settings.color_depth = "8"
r.filepath = out
r.use_compositing = True
if hasattr(r, "compositor_device"):   # Blender 5.2+ defaults to the GPU compositor, which crashes on PCs
    r.compositor_device = "CPU"     # without working graphics drivers; same picture, fine at preview size
r.use_sequencer = False
try:
    r.use_persistent_data = False
except Exception:
    pass


def enable_gpu() -> str:
    """Switch Cycles to the best GPU backend available. Returns the backend name or 'CPU'."""
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
    except Exception:
        return "CPU"
    for backend in ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"):
        try:
            prefs.compute_device_type = backend
        except Exception:
            continue
        try:
            if hasattr(prefs, "refresh_devices"):
                prefs.refresh_devices()
            else:
                prefs.get_devices()
        except Exception:
            continue
        # virtual machines expose a "paravirtual" GPU that Cycles accepts but renders on extremely slowly
        gpus = [d for d in prefs.devices if d.type == backend and "paravirtual" not in d.name.lower()]
        if not gpus:
            continue
        for d in prefs.devices:
            d.use = d in gpus
        scene.cycles.device = "GPU"
        return backend
    scene.cycles.device = "CPU"
    return "CPU"


device = "CPU"
if r.engine == "CYCLES":
    c = scene.cycles
    device = "CPU" if force_cpu else enable_gpu()
    if force_cpu:
        c.device = "CPU"
    if device == "CPU":  # no GPU: half the samples; the denoiser still gives a clean, render-like image
        max_samples = max(16, max_samples // 2)
    c.samples = max(1, min(c.samples, max_samples))
    c.seed = 0
    for attr, val in (("use_animated_seed", False), ("use_adaptive_sampling", True), ("use_denoising", True)):
        try:
            setattr(c, attr, val)
        except Exception:
            pass
    try:
        c.adaptive_threshold = max(c.adaptive_threshold, 0.02) if c.adaptive_threshold > 0 else 0.02
    except Exception:
        pass
    try:  # a preview must never take forever: 90 s on the processor, 120 s on a graphics card
        cap = 90.0 if device == "CPU" else 120.0
        c.time_limit = cap if not c.time_limit else min(c.time_limit, cap)
    except Exception:
        pass
    try:
        r.threads_mode = "AUTO"
    except Exception:
        pass
elif hasattr(scene, "eevee"):
    try:
        scene.eevee.taa_render_samples = max(1, min(scene.eevee.taa_render_samples, 64))
    except Exception:
        pass

if scene.camera is None:
    cams = [o for o in scene.objects if o.type == "CAMERA"]
    if cams:
        scene.camera = cams[0]
if scene.camera is not None:
    t0 = time.time()
    bpy.ops.render.render(write_still=True)
    print(f"PIQ_PREVIEW device={device} size={int(full_w * scale)}x{int(full_h * scale)} "
          f"seconds={time.time() - t0:.1f}", flush=True)
