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


def _tris_of(me):
    import array
    n = len(me.polygons)
    if not n:
        return 0
    lt = array.array("i", [0]) * n
    me.polygons.foreach_get("loop_total", lt)
    return sum(lt) - 2 * n


def render_visible(view_layer):
    """Objects a final render actually includes: their collection isn't excluded from the view layer, no
    collection above them is disabled for rendering, and the object itself isn't disabled for rendering."""
    out = set()

    def walk(lc, hidden):
        if lc.exclude:
            return
        hidden = hidden or lc.collection.hide_render
        if not hidden:
            for o in lc.collection.objects:
                if not o.hide_render:
                    out.add(o.name)
        for ch in lc.children:
            walk(ch, hidden)
    walk(view_layer.layer_collection, False)
    return out


def render_factor(obj):
    """How many times more triangles the RENDER makes than the viewport: subdivision / multires render levels
    above the viewport levels multiply faces by 4 per level."""
    f = 1
    for m in obj.modifiers:
        if m.type in ("SUBSURF", "MULTIRES") and m.show_render:
            vp = m.levels if m.show_viewport else 0
            f *= 4 ** max(0, m.render_levels - vp)
    return f


def instanced_geometry(depsgraph, counted, cap=2_000_000):
    """Triangles of geometry that only reaches the render through instancing (collection instances, particles,
    Geometry Nodes) — each distinct source ONCE, however many copies there are."""
    seen, tris, inst = set(counted), 0, 0
    for i, oi in enumerate(depsgraph.object_instances):
        if i >= cap:
            break
        if not oi.is_instance:
            continue
        inst += 1
        ob = oi.object
        if ob is None or ob.type != "MESH":
            continue
        key = ob.original.name
        if key in seen:
            continue
        seen.add(key)
        try:
            tris += _tris_of(ob.data) * render_factor(ob.original)
        except Exception:
            pass
    return tris, inst


def _live_nodes(tree):
    """Shader nodes the render actually compiles: those feeding the active output through unmuted links
    (Cycles/EEVEE drop everything else, so an unconnected image node loads nothing). Geometry Nodes trees: all."""
    if tree.bl_idname != "ShaderNodeTree":
        return list(tree.nodes)
    outs = [n for n in tree.nodes if n.bl_idname in ("ShaderNodeOutputMaterial", "ShaderNodeOutputWorld",
                                                      "ShaderNodeOutputLight", "NodeGroupOutput")
            and getattr(n, "is_active_output", True)]
    if not outs:
        return []
    feeds = {}
    for l in tree.links:
        if not getattr(l, "is_muted", False) and l.is_valid:
            feeds.setdefault(l.to_node.as_pointer(), []).append(l.from_node)
    live, stack = {}, list(outs)
    while stack:                                 # walk upstream (muted nodes pass their input through: keep going)
        n = stack.pop()
        if n.as_pointer() in live:
            continue
        live[n.as_pointer()] = n
        stack.extend(feeds.get(n.as_pointer(), []))
    return list(live.values())


def render_images(scene, visible):
    """Names of images a render can actually read: image nodes inside the node trees of materials on rendered
    objects and of the world (node groups followed), plus images used by modifier textures."""
    names, trees, done = set(), [], set()
    if scene.world and scene.world.node_tree:
        trees.append(scene.world.node_tree)
    for o in scene.objects:
        if o.name not in visible:
            continue
        for slot in getattr(o, "material_slots", []):
            if slot.material and slot.material.use_nodes and slot.material.node_tree:
                trees.append(slot.material.node_tree)
        for m in getattr(o, "modifiers", []):
            tex = getattr(m, "texture", None)
            if tex is not None and getattr(tex, "image", None) is not None:
                names.add(tex.image.name)
            ng = getattr(m, "node_group", None)
            if ng is not None:
                trees.append(ng)
        if getattr(o, "instance_type", "") == "COLLECTION" and o.instance_collection:
            for io in o.instance_collection.all_objects:
                for slot in getattr(io, "material_slots", []):
                    if slot.material and slot.material.node_tree:
                        trees.append(slot.material.node_tree)
    while trees:
        t = trees.pop()
        if t.as_pointer() in done:
            continue
        done.add(t.as_pointer())
        for n in _live_nodes(t):
            img = getattr(n, "image", None)
            if img is not None and isinstance(img, bpy.types.Image):
                names.add(img.name)
            sub = getattr(n, "node_tree", None)
            if sub is not None:
                trees.append(sub)
            for inp in n.inputs:                  # Geometry Nodes: images and materials passed as socket values
                v = getattr(inp, "default_value", None)
                if isinstance(v, bpy.types.Image):
                    names.add(v.name)
                elif isinstance(v, bpy.types.Material) and v.node_tree:
                    trees.append(v.node_tree)
    return names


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
    try:
        visible = render_visible(bpy.context.view_layer)
    except Exception:
        visible = {o.name for o in scene.objects if not o.hide_render}

    # ---------------- objects & geometry ----------------
    objects = []
    type_counts = {}
    mesh_users = {}
    total_tris = total_tris_eval = total_verts_eval = 0
    unique_tris, unique_names = {}, set()
    for obj in scene.objects:
        type_counts[obj.type] = type_counts.get(obj.type, 0) + 1
        entry = {"name": obj.name, "type": obj.type, "visible_render": obj.name in visible,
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
            if obj.name in visible:
                has_mods = any(m.show_render for m in obj.modifiers)
                ukey = obj.name if has_mods else "mesh:" + obj.data.name
                if ukey not in unique_tris:
                    unique_tris[ukey] = ev["tris"] * render_factor(obj)
                    unique_names.add(obj.name)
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
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import piq_dedupe
        dup_all = piq_dedupe.summary(piq_dedupe.find_all())
    except Exception:
        dup_all = {"images": [], "node_groups": [], "materials": [], "meshes": []}
    duplicate_meshes = dup_all.get("meshes", [])
    data["duplicates"] = dup_all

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
    data["totals"]["tris_unique"] = sum(unique_tris.values())
    try:
        it, ni = instanced_geometry(depsgraph, unique_names)
        data["totals"]["tris_unique"] += it
        data["totals"]["render_instances"] = ni
    except Exception:
        pass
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
    try:
        render_imgs = render_images(scene, visible)
    except Exception:
        render_imgs = {i.name for i in bpy.data.images if i.users}
    images = []
    for img in bpy.data.images:
        if img.type not in ("IMAGE",) and img.source != "FILE":
            continue
        w, h = (img.size[0], img.size[1]) if img.size else (0, 0)
        channels = _safe(lambda: img.channels, 4) or 4
        is_float = bool(_safe(lambda: img.is_float, False))
        depth = _safe(lambda: img.depth, 0) or 0              # bits per pixel as stored in the file
        mem = w * h * channels * (4 if is_float else 1)
        fp = bpy.path.abspath(img.filepath) if img.filepath else ""
        images.append({
            "name": img.name, "width": w, "height": h, "channels": channels, "float": is_float, "depth": depth,
            "render_used": img.name in render_imgs,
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
            "use_auto_tile": _safe(lambda: c.use_auto_tile, True),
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
    # Every camera the render can use: objects in the scene, the scene's active camera even when it lives outside
    # the scene's collections, and cameras switched in by timeline markers.
    marker_cams = {m.camera.name for m in scene.timeline_markers if getattr(m, "camera", None)}
    found = [o for o in scene.objects if o.type == "CAMERA"]
    if scene.camera is not None and scene.camera.type == "CAMERA" and scene.camera not in found:
        found.insert(0, scene.camera)
    for m in scene.timeline_markers:
        c = getattr(m, "camera", None)
        if c is not None and c.type == "CAMERA" and c not in found:
            found.append(c)
    cams = []
    for obj in found:
        cd = obj.data
        cams.append({"name": obj.name, "lens": _safe(lambda: cd.lens, 50), "dof": _safe(lambda: cd.dof.use_dof, False),
                     "fstop": _safe(lambda: cd.dof.aperture_fstop, 2.8), "sensor": _safe(lambda: cd.sensor_width, 36),
                     "type": _safe(lambda: cd.type, "PERSP"),
                     "active": scene.camera is not None and scene.camera.name == obj.name,
                     "marker": obj.name in marker_cams,
                     "location": list(obj.matrix_world.translation), "rotation": list(obj.rotation_euler)})
    data["cameras"] = cams
    data["active_camera"] = scene.camera.name if scene.camera is not None else None
    data["scene_cameras"] = {sc.name: (sc.camera.name if sc.camera else None) for sc in bpy.data.scenes}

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
