"""Runs INSIDE Blender: measures how long this scene really takes to render, and the memory it really uses.

blender -b --factory-startup --disable-autoexec <file> --python forecast.py -- <job.json> <out.json>

For each test frame:
  prep    a tiny 1-sample render: everything before the first sample (modifiers, Geometry Nodes, syncing, BVH, textures)
  render  the scene's own settings on a picture a few times smaller; the time that depends on the picture is then
          scaled to the full number of pixels. Noise threshold, denoiser, bounces and compositing are all the scene's own.
A first tiny render on the frame before is thrown away: it pays for loading kernels and shaders once.

job: {"frames": [..] or null (middle frame), "variants": [{"name", "set": {...}}] or [], "img": folder for pictures,
      "copy": {"set": {...}, "out": path}}  — "copy" only saves a copy of the project with those settings.
"""
import json
import math
import os
import re
import sys
import time
import traceback

import bpy  # type: ignore

job_path, out_path = sys.argv[sys.argv.index("--") + 1:][:2]
with open(job_path, encoding="utf-8") as fh:
    job = json.load(fh)
scene = bpy.context.scene
r = scene.render
cycles = r.engine == "CYCLES"
MEM = {"peak": 0.0}
MAX_TEST = 700            # longest side of a test render


def say(pct, text):
    print(f"PIQ_PROGRESS {pct} {text}", flush=True)


def on_stats(*args):
    """Cycles' own memory counter ('Mem: 84M', 'Mem:84.00M, Peak:90.00M', '1.2G')."""
    for m in re.finditer(r"(?:Mem|Peak):\s*([\d.,]+)\s*([KMG])", " ".join(str(a) for a in args)):
        mb = float(m.group(1).replace(",", "")) * {"K": 1 / 1024, "M": 1, "G": 1024}[m.group(2)]
        MEM["peak"] = max(MEM["peak"], mb)


def enable_gpu():
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
    except Exception:
        return "CPU"
    for backend in ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"):
        try:
            prefs.compute_device_type = backend
            prefs.refresh_devices() if hasattr(prefs, "refresh_devices") else prefs.get_devices()
        except Exception:
            continue
        gpus = [d for d in prefs.devices if d.type == backend and "paravirtual" not in d.name.lower()]
        if gpus:
            for d in prefs.devices:
                d.use = d in gpus
            scene.cycles.device = "GPU"
            return backend
    scene.cycles.device = "CPU"
    return "CPU"


def put(settings):
    """Apply settings; returns what they were."""
    was = {}
    for k, v in settings.items():
        owner = scene.cycles if cycles and hasattr(scene.cycles, k) else getattr(scene, "eevee", None)
        if owner is not None and hasattr(owner, k):
            was[k] = getattr(owner, k)
            try:
                setattr(owner, k, v)
            except Exception:
                was.pop(k, None)
    return was


def set_px(w, h):
    r.resolution_x, r.resolution_y, r.resolution_percentage = max(4, int(w)), max(4, int(h)), 100


def shoot(path=None):
    t = time.perf_counter()
    if path:
        r.filepath = path
    bpy.ops.render.render(write_still=bool(path))
    return time.perf_counter() - t


def tiny():
    """Prep time only."""
    set_px(max(8, 32 * min(1, full_w / full_h)), max(8, 32 * min(1, full_h / full_w)))
    was = put({"samples": 1} if cycles else {"taa_render_samples": 1})
    try:
        return shoot()
    finally:
        put(was)


full_w = max(4, int(r.resolution_x * r.resolution_percentage / 100))
full_h = max(4, int(r.resolution_y * r.resolution_percentage / 100))
res = {"ok": True}
try:
    if job.get("copy"):
        put(job["copy"]["set"])
        bpy.ops.wm.save_as_mainfile(filepath=job["copy"]["out"], copy=True, relative_remap=True, compress=False)
        res["out"] = job["copy"]["out"]
    else:
        if scene.camera is None:
            cams = [o for o in scene.objects if o.type == "CAMERA"]
            if not cams:
                raise RuntimeError("This scene has no camera, so there is nothing to render.")
            scene.camera = cams[0]
        if r.engine == "BLENDER_WORKBENCH":
            raise RuntimeError("This scene is set to the Workbench engine. Choose Cycles or EEVEE first.")
        wants_gpu = cycles and scene.cycles.device == "GPU"
        device = enable_gpu() if wants_gpu else "CPU" if cycles else "GPU"
        bpy.app.handlers.render_stats.append(on_stats)
        r.image_settings.file_format = "PNG"
        r.use_sequencer = False
        r.use_overwrite = True
        if hasattr(r, "compositor_device") and bpy.app.background:
            r.compositor_device = "CPU"
        start, end, step = scene.frame_start, scene.frame_end, max(1, scene.frame_step)
        frames = job.get("frames") or [start + (end - start) // 2]
        frames = [min(max(int(f), start), end) for f in frames]
        k = max(full_w, full_h) / MAX_TEST
        tw, th = (full_w, full_h) if k <= 1.4 else (round(full_w / k), round(full_h / k))
        ratio = full_w * full_h / (tw * th)
        persistent = bool(getattr(r, "use_persistent_data", False)) and end > start
        steps = 1 + len(frames) * 2 + len(job.get("variants") or [])
        n = 0

        def tick(text):
            global n
            say(int(100 * n / steps), text)
            n += 1

        tick("Loading the scene and shaders…")
        scene.frame_set(max(start, frames[0] - 1) if frames[0] > start else min(end, frames[0] + 1))
        first = tiny()
        tests = []
        for f in frames:
            tick(f"Frame {f}: preparing")
            r.use_persistent_data = persistent
            if persistent and tests:                       # the frame before, so only what moves is rebuilt
                scene.frame_set(max(start, f - 1))
                tiny()
            scene.frame_set(f)
            prep = tiny()
            base = prep
            if persistent:
                r.use_persistent_data = False
                base = tiny()
            tick(f"Frame {f}: rendering a small test")
            set_px(tw, th)
            pic = os.path.join(job["img"], f"frame_{f}.png")
            t = shoot(pic)
            tests.append({"frame": f, "prep": round(prep, 3), "test": round(t, 3), "image": pic,
                          "render": round(max(t - base, t * 0.05) * ratio, 3)})
            tests[-1]["seconds"] = round(tests[-1]["prep"] + tests[-1]["render"], 3)
        mem_test = MEM["peak"]

        variants = []
        if job.get("variants"):
            mid = max(tests, key=lambda x: x["seconds"])
            r.use_persistent_data = False
            scene.frame_set(mid["frame"])
            base = tiny()
            set_px(tw, th)
            for i, v in enumerate(job["variants"]):
                tick(f"Trying: {v['name']}")
                was = put(v["set"])
                pic = os.path.join(job["img"], f"variant_{i}.png")
                try:
                    t = shoot(pic)
                finally:
                    put(was)
                rt = max(t - base, t * 0.05) * ratio
                variants.append({**v, "image": pic, "render": round(rt, 3), "seconds": round(mid["prep"] + rt, 3)})
            res["variant_frame"] = mid["frame"]
        # what the full-size picture adds over the test picture (Cycles keeps its passes for at most one tile)
        tile = getattr(scene.cycles, "tile_size", 2048) if cycles else 0
        fb = min(full_w, tile or full_w) * min(full_h, tile or full_h) - tw * th if cycles else 0
        c = scene.cycles if cycles else None
        res.update({
            "engine": r.engine, "device": device, "wants_gpu": wants_gpu, "width": full_w, "height": full_h,
            "frame_start": start, "frame_end": end, "frame_step": step, "fps": r.fps / (r.fps_base or 1),
            "tests": tests, "variants": variants, "first": round(first, 3), "persistent": persistent,
            "memory_mb": round(mem_test + max(0, fb) * 64 / 1024 ** 2, 1) if cycles and mem_test else None,
            "settings": {"samples": c.samples, "use_adaptive_sampling": c.use_adaptive_sampling,
                         "adaptive_threshold": round(c.adaptive_threshold, 5), "use_denoising": c.use_denoising,
                         "max_bounces": c.max_bounces, "caustics_reflective": c.caustics_reflective,
                         "caustics_refractive": c.caustics_refractive} if cycles else
                        {"taa_render_samples": getattr(scene.eevee, "taa_render_samples", None)},
        })
        say(100, "Done")
except Exception as exc:
    res = {"ok": False, "error": str(exc) if isinstance(exc, RuntimeError) else traceback.format_exc(limit=3)}
with open(out_path, "w", encoding="utf-8") as fh:
    json.dump(res, fh)
