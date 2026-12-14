"""Render Boost — the Blender side. Run by ProjectIQ in the background (the user's own preferences, so their GPU
settings apply; scripts in the file stay off). The .blend is never saved.

  info    <out.json>                                  frame range, size, engine, output format
  render  <out_dir> <frames> <percent> <out.json>     each frame: the real render as an OpenEXR (scene-linear) plus
                                                      motion vectors and depth (in the same file, or from a quick
                                                      extra pass when motion blur or the engine hides them)
  convert <list.json> <out.json>                      turn finished EXRs into the scene's own output format with the
                                                      scene's colour management (view transform, look, exposure)
"""
import json
import os
import sys
import time

import bpy

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
mode = argv[0]
sc = bpy.context.scene
r = sc.render


def emit(obj, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def set_exr_multilayer(im):
    """OpenEXR with every pass (Blender 4.x: OPEN_EXR_MULTILAYER; 5.x: media type + format)."""
    if hasattr(im, "media_type"):
        im.media_type = "MULTI_LAYER_IMAGE"
        try:
            im.file_format = "OPEN_EXR_MULTILAYER"
        except TypeError:
            im.file_format = "OPEN_EXR"
    else:
        im.file_format = "OPEN_EXR_MULTILAYER"
    im.color_depth = "32"
    try:
        im.exr_codec = "ZIP"
    except TypeError:
        pass


def out_format():
    im = r.image_settings
    fmt = im.file_format
    video = fmt in ("FFMPEG", "AVI_JPEG", "AVI_RAW") or getattr(im, "media_type", "") == "VIDEO"
    return {"format": fmt, "video": video, "color_depth": getattr(im, "color_depth", ""),
            "ext": r.file_extension if not video else ".png"}


if mode == "info":
    vl = bpy.context.view_layer
    emit({"start": sc.frame_start, "end": sc.frame_end, "step": sc.frame_step, "fps": r.fps / (r.fps_base or 1),
          "width": r.resolution_x, "height": r.resolution_y, "percent": r.resolution_percentage,
          "engine": r.engine, "motion_blur": bool(r.use_motion_blur), "transparent": bool(r.film_transparent),
          "camera": sc.camera.name if sc.camera else None, "view_layers": len(sc.view_layers),
          "uses_compositor": bool(getattr(r, "use_compositing", False) and (
              getattr(sc, "use_nodes", False) or getattr(sc, "compositing_node_group", None) is not None)),
          "filepath": r.filepath, "output": out_format(), "blender": bpy.app.version_string,
          "file_extension": r.file_extension, "use_file_extension": bool(r.use_file_extension),
          "layer": vl.name}, argv[1])
    sys.exit(0)


def _layer_passes(vector: bool, z: bool):
    for vl in sc.view_layers:
        vl.use_pass_vector = vector
        vl.use_pass_z = z


if mode == "render":
    out_dir, frames, percent, report = argv[1], [int(x) for x in argv[2].split(",") if x], int(argv[3]), argv[4]
    os.makedirs(os.path.join(out_dir, "keys"), exist_ok=True)
    r.resolution_percentage = max(1, min(100, round(r.resolution_percentage * percent / 100)))
    # the compositor stays on: its result is saved in the EXR ("Composite" layer) and that is what gets boosted
    try:
        r.use_sequencer = False
    except AttributeError:
        pass
    set_exr_multilayer(r.image_settings)
    try:
        r.image_settings.color_management = "FOLLOW_SCENE"
    except (AttributeError, TypeError):
        pass
    engine = r.engine
    # the real frame and the motion data in one render when nothing hides the vectors
    one_pass = engine == "CYCLES" and not r.use_motion_blur
    times, data_times = {}, {}
    for f in frames:
        sc.frame_set(f)
        _layer_passes(one_pass, one_pass)
        r.filepath = os.path.join(out_dir, "keys", f"f{f:06d}.exr")
        t0 = time.time()
        bpy.ops.render.render(write_still=True)
        times[f] = time.time() - t0
        print(f"PIQ_FRAME {f} {times[f]:.2f}", flush=True)
        if not one_pass:
            # a quick extra pass only for where every pixel moves: motion blur off, one sample, no denoise
            os.makedirs(os.path.join(out_dir, "data"), exist_ok=True)
            saved = (r.engine, r.use_motion_blur, r.film_transparent, r.use_compositing)
            cy = sc.cycles if hasattr(sc, "cycles") else None
            saved_cy = (cy.samples, cy.use_denoising, getattr(cy, "use_adaptive_sampling", False)) if cy else None
            try:
                r.engine = "CYCLES"
                r.use_motion_blur = False
                r.use_compositing = False
                if cy:
                    cy.samples = 1
                    cy.use_denoising = False
                    try:
                        cy.use_adaptive_sampling = False
                    except AttributeError:
                        pass
                _layer_passes(True, True)
                r.filepath = os.path.join(out_dir, "data", f"f{f:06d}.exr")
                t1 = time.time()
                bpy.ops.render.render(write_still=True)
                data_times[f] = time.time() - t1
            finally:
                r.engine, r.use_motion_blur, r.film_transparent, r.use_compositing = saved
                if cy and saved_cy:
                    cy.samples, cy.use_denoising = saved_cy[0], saved_cy[1]
                    try:
                        cy.use_adaptive_sampling = saved_cy[2]
                    except AttributeError:
                        pass
            print(f"PIQ_DATA {f} {data_times[f]:.2f}", flush=True)
    emit({"frames": frames, "times": times, "data_times": data_times, "one_pass": one_pass,
          "width": int(r.resolution_x * r.resolution_percentage / 100),
          "height": int(r.resolution_y * r.resolution_percentage / 100)}, report)
    sys.exit(0)


if mode == "convert":
    jobs = json.load(open(argv[1], encoding="utf-8"))
    report = argv[2]
    im = r.image_settings
    fmt = out_format()
    if fmt["video"]:                   # a video output becomes a PNG sequence (16-bit, so nothing is lost)
        if hasattr(im, "media_type"):
            im.media_type = "IMAGE"
        im.file_format = "PNG"
        im.color_depth = "16"
    done = 0
    for src, dst in jobs:
        img = bpy.data.images.load(src, check_existing=False)
        try:
            img.colorspace_settings.name = "Linear Rec.709"
        except TypeError:
            try:
                img.colorspace_settings.is_data = False
            except AttributeError:
                pass
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        img.save_render(dst, scene=sc)
        bpy.data.images.remove(img)
        done += 1
        print(f"PIQ_CONVERT {done}", flush=True)
    emit({"done": done, "ext": r.file_extension if not fmt["video"] else ".png"}, report)
    sys.exit(0)
