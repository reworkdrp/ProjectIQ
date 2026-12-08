"""Runs INSIDE Blender:  blender -b --factory-startup --disable-autoexec <file> --python analyze_blend.py -- <out.json>

Collects scene statistics without executing any scripts embedded in the .blend file.
Only reads data; never saves.
"""
import json
import os
import sys
import traceback

import bpy  # type: ignore


def _out_path():
    argv = sys.argv
    return argv[argv.index("--") + 1] if "--" in argv else None


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def mesh_stats(obj, depsgraph):
    me = obj.data
    base = {"verts": len(me.vertices), "faces": len(me.polygons),
            "tris": sum(len(p.vertices) - 2 for p in me.polygons)}
    evaluated = base.copy()
    try:
        ev = obj.evaluated_get(depsgraph)
        m2 = ev.to_mesh()
        if m2 is not None:
            m2.calc_loop_triangles()
            evaluated = {"verts": len(m2.vertices), "faces": len(m2.polygons),
                         "tris": len(m2.loop_triangles)}
            ev.to_mesh_clear()
    except Exception:
        pass
    return base, evaluated


def mesh_signature(me):
    """Exact content fingerprint of a mesh (coordinates rounded to 0.01 mm)."""
    import array
    import hashlib
    try:
        h = hashlib.sha1()
        h.update(f"{len(me.vertices)}/{len(me.edges)}/{len(me.polygons)}/{len(me.loops)}".encode())
        co = array.array("f", [0.0]) * (len(me.vertices) * 3)
        me.vertices.foreach_get("co", co)
        h.update(array.array("l", (int(round(c * 100000)) for c in co)).tobytes())
        lv = array.array("i", [0]) * len(me.loops)
        me.loops.foreach_get("vertex_index", lv)
        h.update(lv.tobytes())
        ps = array.array("i", [0]) * len(me.polygons)
        me.polygons.foreach_get("loop_start", ps)
        h.update(ps.tobytes())
        mi = array.array("i", [0]) * len(me.polygons)
        me.polygons.foreach_get("material_index", mi)
        h.update(mi.tobytes())
        h.update("|".join(m.name if m else "-" for m in me.materials).encode())
        for uv in me.uv_layers:
            uvd = array.array("f", [0.0]) * (len(me.loops) * 2)
            uv.data.foreach_get("uv", uvd)
            h.update(uv.name.encode())
            h.update(array.array("l", (int(round(c * 100000)) for c in uvd)).tobytes())
        h.update(",".join(sorted(a.name for a in me.attributes)).encode())
        return h.hexdigest()
    except Exception:
        return None


def count_instances(depsgraph, cap=5_000_000):
    """Instances generated at render time (collection instances, particles, Geometry Nodes)."""
    n = 0
    for inst in depsgraph.object_instances:
        if inst.is_instance:
            n += 1
            if n >= cap:
                break
    return n


def analyse():
    depsgraph = bpy.context.evaluated_depsgraph_get()
    scene = bpy.context.scene
    r = scene.render
    data = {"file": bpy.data.filepath, "blender_version": bpy.app.version_string,
            "scene": scene.name, "scenes": len(bpy.data.scenes)}

    # ---------------- objects & geometry ----------------
    objects = []
    type_counts = {}
    mesh_users = {}
    total_tris = total_tris_eval = total_verts_eval = 0
    for obj in scene.objects:
        type_counts[obj.type] = type_counts.get(obj.type, 0) + 1
        entry = {"name": obj.name, "type": obj.type, "visible_render": not obj.hide_render,
                 "modifiers": [], "instancer": obj.instance_type}
        for m in obj.modifiers:
            mod = {"name": m.name, "type": m.type, "show_viewport": m.show_viewport,
                   "show_render": m.show_render}
            if m.type == "SUBSURF":
                mod["levels"] = m.levels
                mod["render_levels"] = m.render_levels
            elif m.type == "MULTIRES":
                mod["levels"] = m.levels
                mod["render_levels"] = m.render_levels
            elif m.type == "ARRAY":
                mod["count"] = _safe(lambda: m.count)
            elif m.type == "NODES":
                ng = m.node_group
                mod["node_group"] = ng.name if ng else None
                mod["node_count"] = len(ng.nodes) if ng else 0
            elif m.type == "PARTICLE_SYSTEM":
                ps = m.particle_system.settings
                mod["particles"] = ps.count
                mod["render_type"] = ps.render_type
            entry["modifiers"].append(mod)
        if obj.type == "MESH" and obj.data:
            base, ev = mesh_stats(obj, depsgraph)
            entry["mesh"] = obj.data.name
            entry["base"] = base
            entry["evaluated"] = ev
            mesh_users.setdefault(obj.data.name, []).append(obj.name)
            if not obj.hide_render:
                total_tris += base["tris"]
                total_tris_eval += ev["tris"]
                total_verts_eval += ev["verts"]
            entry["materials"] = [s.material.name for s in obj.material_slots if s.material]
        if obj.type == "LIGHT":
            L = obj.data
            entry["light"] = {"type": L.type, "energy": L.energy,
                              "shadow": _safe(lambda: L.use_shadow, True),
                              "shadow_soft_size": _safe(lambda: L.shadow_soft_size, 0),
                              "color": _safe(lambda: [round(c, 3) for c in L.color]),
                              "size": _safe(lambda: L.size) if L.type == "AREA" else None,
                              "spot_size_deg": _safe(lambda: round(L.spot_size * 57.2958, 1))
                              if L.type == "SPOT" else None}
        objects.append(entry)

    # Duplicate geometry: separate mesh data-blocks that are EXACT copies (positions, topology, UVs,
    # materials). Only these can be safely linked without changing the look.
    sig = {}
    for me in bpy.data.meshes:
        if me.users == 0 or not me.polygons or me.shape_keys is not None or me.library is not None:
            continue
        key = mesh_signature(me)
        if key:
            sig.setdefault(key, []).append(me.name)
    duplicate_meshes = [names for names in sig.values() if len(names) > 1]

    data["objects"] = objects
    data["object_types"] = type_counts
    data["totals"] = {
        "objects": len(scene.objects), "meshes": len(bpy.data.meshes),
        "tris_base": total_tris, "tris_evaluated": total_tris_eval, "verts_evaluated": total_verts_eval,
        "materials": len(bpy.data.materials), "images": len(bpy.data.images),
        "node_groups": len(bpy.data.node_groups), "collections": len(bpy.data.collections),
        "instanced_meshes": sum(1 for u in mesh_users.values() if len(u) > 1),
        "instances": _safe(lambda: count_instances(depsgraph), 0),
    }
    data["duplicate_meshes"] = duplicate_meshes[:50]

    # ---------------- materials ----------------
    materials = []
    for mat in bpy.data.materials:
        if mat.users == 0:
            continue
        m = {"name": mat.name, "users": mat.users, "use_nodes": mat.use_nodes, "nodes": 0,
             "node_types": {}, "volume": False, "transmission": False, "displacement": False,
             "images": [], "groups": 0}
        if mat.use_nodes and mat.node_tree:
            for n in mat.node_tree.nodes:
                m["nodes"] += 1
                if n.bl_idname == "ShaderNodeTexImage" and getattr(n, "image", None) is not None:
                    if n.image.name not in m["images"]:
                        m["images"].append(n.image.name)
                if n.bl_idname == "ShaderNodeGroup" and getattr(n, "node_tree", None) is not None:
                    m["groups"] += 1
                    m["nodes"] += len(n.node_tree.nodes)
                m["node_types"][n.bl_idname] = m["node_types"].get(n.bl_idname, 0) + 1
                if n.bl_idname in ("ShaderNodeVolumePrincipled", "ShaderNodeVolumeScatter",
                                   "ShaderNodeVolumeAbsorption"):
                    m["volume"] = True
                if n.bl_idname == "ShaderNodeBsdfPrincipled":
                    tw = n.inputs.get("Transmission Weight") or n.inputs.get("Transmission")
                    if tw is not None and not tw.is_linked and _safe(lambda: tw.default_value, 0) > 0.01:
                        m["transmission"] = True
                if n.bl_idname == "ShaderNodeBsdfGlass":
                    m["transmission"] = True
                if n.bl_idname in ("ShaderNodeDisplacement", "ShaderNodeVectorDisplacement"):
                    m["displacement"] = True
            out = next((n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial"), None)
            if out and out.inputs.get("Volume") and out.inputs["Volume"].is_linked:
                m["volume"] = True
        materials.append(m)
    data["materials"] = materials

    # ---------------- images / textures ----------------
    images = []
    for img in bpy.data.images:
        if img.type not in ("IMAGE",) and img.source != "FILE":
            continue
        w, h = (img.size[0], img.size[1]) if img.size else (0, 0)
        channels = _safe(lambda: img.channels, 4) or 4
        is_float = bool(_safe(lambda: img.is_float, False))
        mem = w * h * channels * (4 if is_float else 1)
        fp = bpy.path.abspath(img.filepath) if img.filepath else ""
        images.append({
            "name": img.name, "width": w, "height": h, "channels": channels, "float": is_float,
            "memory_bytes": mem, "filepath": fp, "packed": img.packed_file is not None,
            "exists": bool(img.packed_file) or (os.path.exists(fp) if fp else False),
            "users": img.users, "source": img.source,
            "file_size": os.path.getsize(fp) if fp and os.path.exists(fp) else 0,
        })
    data["images"] = images

    # ---------------- world ----------------
    world = scene.world
    wd = {"name": world.name if world else None, "volume": False, "hdri": None, "strength": None,
          "hdri_res": None, "nodes": 0}
    if world and world.use_nodes and world.node_tree:
        wd["nodes"] = len(world.node_tree.nodes)
        for n in world.node_tree.nodes:
            if n.bl_idname == "ShaderNodeTexEnvironment" and n.image:
                wd["hdri"] = n.image.name
                wd["hdri_res"] = _safe(lambda: [n.image.size[0], n.image.size[1]])
            if n.bl_idname == "ShaderNodeBackground" and wd["strength"] is None:
                wd["strength"] = _safe(lambda: round(float(n.inputs["Strength"].default_value), 3))
        out = next((n for n in world.node_tree.nodes if n.bl_idname == "ShaderNodeOutputWorld"), None)
        if out and out.inputs.get("Volume") and out.inputs["Volume"].is_linked:
            wd["volume"] = True
    data["world"] = wd

    # ---------------- render settings ----------------
    rs = {"engine": r.engine, "res_x": r.resolution_x, "res_y": r.resolution_y,
          "res_pct": r.resolution_percentage, "fps": r.fps,
          "frame_start": scene.frame_start, "frame_end": scene.frame_end,
          "motion_blur": r.use_motion_blur, "film_transparent": r.film_transparent,
          "output_format": r.image_settings.file_format}
    if r.engine == "CYCLES":
        c = scene.cycles
        rs.update({
            "device": _safe(lambda: c.device), "samples": c.samples,
            "preview_samples": c.preview_samples,
            "adaptive": _safe(lambda: c.use_adaptive_sampling, False),
            "adaptive_threshold": _safe(lambda: c.adaptive_threshold),
            "denoise": _safe(lambda: c.use_denoising, False),
            "denoiser": _safe(lambda: c.denoiser),
            "max_bounces": c.max_bounces, "diffuse_bounces": c.diffuse_bounces,
            "glossy_bounces": c.glossy_bounces, "transmission_bounces": c.transmission_bounces,
            "volume_bounces": c.volume_bounces, "transparent_bounces": c.transparent_max_bounces,
            "caustics_reflective": _safe(lambda: c.caustics_reflective),
            "caustics_refractive": _safe(lambda: c.caustics_refractive),
            "volume_step_rate": _safe(lambda: c.volume_step_rate),
            "light_tree": _safe(lambda: c.use_light_tree),
            "persistent_data": _safe(lambda: r.use_persistent_data, False),
            "tile_size": _safe(lambda: c.tile_size),
        })
    elif r.engine.startswith("BLENDER_EEVEE"):
        e = scene.eevee
        rs.update({
            "samples": _safe(lambda: e.taa_render_samples), "preview_samples": _safe(lambda: e.taa_samples),
            "raytracing": _safe(lambda: e.use_raytracing), "shadows": _safe(lambda: e.use_shadows),
            "volumetric_tile_size": _safe(lambda: e.volumetric_tile_size),
            "volumetric_samples": _safe(lambda: e.volumetric_samples),
            "shadow_resolution_scale": _safe(lambda: e.shadow_resolution_scale),
            "bloom": _safe(lambda: e.use_bloom), "ssr": _safe(lambda: e.use_ssr),
            "gtao": _safe(lambda: e.use_gtao),
        })
    vs = scene.view_settings
    rs["view_transform"] = _safe(lambda: vs.view_transform)
    rs["look"] = _safe(lambda: vs.look)
    rs["exposure"] = _safe(lambda: vs.exposure, 0)
    rs["gamma"] = _safe(lambda: vs.gamma, 1)
    data["render"] = rs

    # ---------------- cameras ----------------
    cams = []
    for obj in scene.objects:
        if obj.type == "CAMERA":
            cd = obj.data
            cams.append({"name": obj.name, "lens": cd.lens, "dof": cd.dof.use_dof,
                         "fstop": cd.dof.aperture_fstop, "sensor": cd.sensor_width,
                         "active": scene.camera == obj,
                         "location": list(obj.location), "rotation": list(obj.rotation_euler)})
    data["cameras"] = cams

    # ---------------- external dependencies ----------------
    deps = []
    for lib in bpy.data.libraries:
        p = bpy.path.abspath(lib.filepath)
        deps.append({"type": "library", "path": p, "exists": os.path.exists(p)})
    for img in images:
        if img["filepath"] and not img["packed"]:
            deps.append({"type": "image", "path": img["filepath"], "exists": img["exists"]})
    for cf in bpy.data.cache_files:
        p = bpy.path.abspath(cf.filepath)
        deps.append({"type": "cache", "path": p, "exists": os.path.exists(p)})
    for snd in bpy.data.sounds:
        p = bpy.path.abspath(snd.filepath)
        deps.append({"type": "sound", "path": p, "exists": os.path.exists(p) or snd.packed_file is not None})
    for vol in getattr(bpy.data, "volumes", []):
        p = bpy.path.abspath(vol.filepath)
        deps.append({"type": "vdb", "path": p, "exists": os.path.exists(p)})
    data["dependencies"] = deps
    data["texts"] = [t.name for t in bpy.data.texts]  # reported, never executed
    data["file_size"] = os.path.getsize(bpy.data.filepath) if bpy.data.filepath else 0
    return data


def main():
    out = _out_path()
    try:
        result = {"ok": True, "data": analyse()}
    except Exception as exc:  # report the error instead of crashing
        result = {"ok": False, "error": str(exc), "trace": traceback.format_exc()}
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh)


main()
