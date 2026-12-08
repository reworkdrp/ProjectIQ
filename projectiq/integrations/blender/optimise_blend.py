"""Runs INSIDE Blender on the ORIGINAL file, saves the result as a NEW file (never overwrites).

blender -b --factory-startup --disable-autoexec <src.blend> --python optimise_blend.py -- <plan.json> <result.json>

plan.json: {"output": "<path to new .blend>", "texture_dir": "<folder for resized textures>",
            "actions": [{"id": "...", "kind": "...", ...params}]}
"""
import json
import os
import sys
import traceback

import bpy  # type: ignore


def args():
    a = sys.argv[sys.argv.index("--") + 1:]
    return a[0], a[1]


def downscale_textures(p, log, tex_dir):
    max_px = int(p.get("max_size", 2048))
    names = set(p.get("images") or [])
    os.makedirs(tex_dir, exist_ok=True)
    for img in bpy.data.images:
        if names and img.name not in names:
            continue
        if img.source != "FILE" or not img.size or max(img.size) <= max_px:
            continue
        w, h = img.size
        s = max_px / max(w, h)
        nw, nh = max(1, int(w * s)), max(1, int(h * s))
        try:
            ext = ".exr" if img.is_float else ".png"
            new_path = os.path.join(tex_dir, bpy.path.clean_name(img.name) + f"_{nw}{ext}")
            img.scale(nw, nh)
            img.filepath_raw = new_path
            img.file_format = "OPEN_EXR" if img.is_float else "PNG"
            img.save()
            img.filepath = new_path
            log.append({"action": "downscale_texture", "target": img.name,
                        "before": f"{w}×{h}", "after": f"{nw}×{nh}",
                        "note": "Saved as a new file; the original texture is untouched."})
        except Exception as exc:
            log.append({"action": "downscale_texture", "target": img.name, "error": str(exc)})


def cap_subdivision(p, log):
    vp_max = int(p.get("viewport_max", 1))
    rd_max = int(p.get("render_max", 2))
    for obj in bpy.data.objects:
        for m in obj.modifiers:
            if m.type == "SUBSURF":
                before = (m.levels, m.render_levels)
                m.levels = min(m.levels, vp_max)
                m.render_levels = min(m.render_levels, rd_max)
                if before != (m.levels, m.render_levels):
                    log.append({"action": "cap_subdivision", "target": f"{obj.name} › {m.name}",
                                "before": f"viewport {before[0]}, render {before[1]}",
                                "after": f"viewport {m.levels}, render {m.render_levels}"})


def adaptive_subdiv_viewport(p, log):
    for obj in bpy.data.objects:
        for m in obj.modifiers:
            if m.type == "SUBSURF" and m.levels > 0 and m.render_levels > 0 and m.levels >= m.render_levels:
                before = m.levels
                m.levels = max(0, m.render_levels - 1)
                log.append({"action": "viewport_subdiv", "target": f"{obj.name} › {m.name}",
                            "before": f"viewport {before}", "after": f"viewport {m.levels}",
                            "note": "Render result unchanged."})


def render_settings(p, log):
    scene = bpy.context.scene
    if scene.render.engine != "CYCLES":
        return
    c = scene.cycles
    changes = {}
    if "samples" in p and c.samples > p["samples"]:
        changes["samples"] = (c.samples, p["samples"]); c.samples = p["samples"]
    if p.get("adaptive") and not c.use_adaptive_sampling:
        changes["adaptive sampling"] = (False, True); c.use_adaptive_sampling = True
    if p.get("denoise") and not c.use_denoising:
        changes["denoising"] = (False, True); c.use_denoising = True
    if "max_bounces" in p and c.max_bounces > p["max_bounces"]:
        changes["max bounces"] = (c.max_bounces, p["max_bounces"]); c.max_bounces = p["max_bounces"]
    if "volume_bounces" in p and c.volume_bounces > p["volume_bounces"]:
        changes["volume bounces"] = (c.volume_bounces, p["volume_bounces"]); c.volume_bounces = p["volume_bounces"]
    if p.get("disable_caustics"):
        if c.caustics_reflective or c.caustics_refractive:
            changes["caustics"] = ("on", "off")
            c.caustics_reflective = False; c.caustics_refractive = False
    if p.get("persistent_data") and not scene.render.use_persistent_data:
        changes["persistent data"] = (False, True); scene.render.use_persistent_data = True
    for k, (a, b) in changes.items():
        log.append({"action": "render_setting", "target": k, "before": str(a), "after": str(b)})


def volume_step(p, log):
    scene = bpy.context.scene
    if scene.render.engine == "CYCLES":
        c = scene.cycles
        target = float(p.get("step_rate", 2.0))
        if c.volume_step_rate < target:
            log.append({"action": "volume_step_rate", "target": "Cycles", "before": str(c.volume_step_rate),
                        "after": str(target)})
            c.volume_step_rate = target
    else:
        e = scene.eevee
        try:
            if e.volumetric_tile_size in ("2", "4"):
                log.append({"action": "volumetric_tile", "target": "EEVEE",
                            "before": e.volumetric_tile_size, "after": "8"})
                e.volumetric_tile_size = "8"
        except Exception:
            pass


def link_duplicates(p, log):
    groups = p.get("groups") or []
    for names in groups:
        meshes = [bpy.data.meshes.get(n) for n in names]
        meshes = [m for m in meshes if m]
        if len(meshes) < 2:
            continue
        keep = meshes[0]
        for m in meshes[1:]:
            users = [o for o in bpy.data.objects if o.data == m]
            for o in users:
                o.data = keep
            log.append({"action": "instance_duplicate", "target": m.name,
                        "before": "separate copy", "after": f"instance of {keep.name}"})


def purge_unused(p, log):
    before = sum(len(c) for c in (bpy.data.meshes, bpy.data.materials, bpy.data.images, bpy.data.node_groups))
    try:
        bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=False, do_recursive=True)
    except Exception:
        pass
    after = sum(len(c) for c in (bpy.data.meshes, bpy.data.materials, bpy.data.images, bpy.data.node_groups))
    if before != after:
        log.append({"action": "purge_unused", "target": "unused data-blocks",
                    "before": str(before), "after": str(after)})


def decimate(p, log):
    ratio = float(p.get("ratio", 0.5))
    for name in p.get("objects", []):
        obj = bpy.data.objects.get(name)
        if not obj or obj.type != "MESH":
            continue
        m = obj.modifiers.new("ProjectIQ Decimate", "DECIMATE")
        m.ratio = ratio
        m.use_collapse_triangulate = False
        log.append({"action": "decimate", "target": name, "before": "full density",
                    "after": f"Decimate modifier ratio {ratio} (non-destructive, can be removed)"})


HANDLERS = {
    "downscale_textures": None,  # needs texture dir
    "cap_subdivision": cap_subdivision,
    "viewport_subdiv": adaptive_subdiv_viewport,
    "render_settings": render_settings,
    "volume_step": volume_step,
    "link_duplicates": link_duplicates,
    "purge_unused": purge_unused,
    "decimate": decimate,
}


def main():
    plan_path, result_path = args()
    log = []
    try:
        with open(plan_path, encoding="utf-8") as fh:
            plan = json.load(fh)
        out = plan["output"]
        if os.path.abspath(out) == os.path.abspath(bpy.data.filepath):
            raise RuntimeError("Refusing to overwrite the original project.")
        for act in plan.get("actions", []):
            kind = act.get("kind")
            if kind == "downscale_textures":
                downscale_textures(act, log, plan["texture_dir"])
            elif kind in HANDLERS and HANDLERS[kind]:
                HANDLERS[kind](act, log)
        # point every external file (textures, caches, sounds) at its absolute location so the copy keeps
        # working wherever it is saved or moved on this PC
        try:
            bpy.ops.file.make_paths_absolute()
        except Exception:
            pass
        bpy.ops.wm.save_as_mainfile(filepath=out, copy=True, relative_remap=False)
        result = {"ok": True, "output": out, "changes": log}
    except Exception as exc:
        result = {"ok": False, "error": str(exc), "trace": traceback.format_exc(), "changes": log}
    with open(result_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh)


main()
