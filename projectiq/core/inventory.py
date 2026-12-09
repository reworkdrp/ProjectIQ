"""Turns raw analysis statistics into readable inventory tables (shown in Analyse and in exported reports).

Pure functions with no Qt dependency, so they are unit-tested and reused by the HTML export.
Every section is {"key", "title", "subtitle", "headers", "rows", "total"} where rows are lists of strings and
"total" is the number of items before the display cap.
"""
from __future__ import annotations

from .findings import fmt_bytes, fmt_num

ROW_CAP = 400


def _section(key: str, title: str, subtitle: str, headers: list[str], rows: list[list], total: int | None = None):
    return {"key": key, "title": title, "subtitle": subtitle, "headers": headers,
            "rows": [[("" if c is None else str(c)) for c in r] for r in rows[:ROW_CAP]],
            "total": len(rows) if total is None else total}


def _yes(v) -> str:
    return "Yes" if v else "No"


def shader_complexity(m: dict) -> str:
    """Low / Medium / High / Very high, from node count and expensive features."""
    score = m.get("nodes", 0)
    if m.get("volume"):
        score += 25
    if m.get("displacement"):
        score += 20
    if m.get("transmission"):
        score += 8
    score += 4 * len(m.get("images") or [])
    if score >= 90:
        return "Very high"
    if score >= 45:
        return "High"
    if score >= 18:
        return "Medium"
    return "Low"


def _modifier_detail(m: dict) -> str:
    t = m.get("type")
    if t in ("SUBSURF", "MULTIRES"):
        return f"Viewport {m.get('levels', '?')} · Render {m.get('render_levels', '?')}"
    if t == "ARRAY":
        return f"Count {m.get('count', '?')}"
    if t == "NODES":
        return f"{m.get('node_group') or 'No node group'} · {m.get('node_count', 0)} nodes"
    if t == "PARTICLE_SYSTEM":
        return f"{fmt_num(m.get('particles', 0))} particles · {str(m.get('render_type', '')).title()}"
    return ""


MOD_NAMES = {"SUBSURF": "Subdivision", "MULTIRES": "Multiresolution", "NODES": "Geometry Nodes",
             "PARTICLE_SYSTEM": "Particles", "ARRAY": "Array", "MIRROR": "Mirror", "BEVEL": "Bevel",
             "SOLIDIFY": "Solidify", "BOOLEAN": "Boolean", "DECIMATE": "Decimate", "DISPLACE": "Displace",
             "REMESH": "Remesh", "ARMATURE": "Armature", "WEIGHTED_NORMAL": "Weighted Normal"}


def blender_inventory(d: dict) -> list[dict]:
    secs: list[dict] = []
    objs = d.get("objects") or []

    # objects
    rows = []
    for o in sorted(objs, key=lambda o: -((o.get("evaluated") or {}).get("tris", 0))):
        base = (o.get("base") or {}).get("tris")
        ev = (o.get("evaluated") or {}).get("tris")
        rows.append([o["name"], o["type"].title(), fmt_num(base) if base is not None else "—",
                     fmt_num(ev) if ev is not None else "—", len(o.get("modifiers") or []),
                     ", ".join(o.get("materials") or []) or "—", _yes(o.get("visible_render", True))])
    secs.append(_section("objects", "Objects", "Sorted by triangles after modifiers",
                         ["Name", "Type", "Base tris", "Evaluated tris", "Modifiers", "Materials", "Renders"], rows))

    # modifiers
    rows = []
    for o in objs:
        for m in o.get("modifiers") or []:
            rows.append([o["name"], m.get("name", ""), MOD_NAMES.get(m.get("type"), str(m.get("type", "")).title()),
                         _modifier_detail(m), _yes(m.get("show_viewport", True)), _yes(m.get("show_render", True))])
    secs.append(_section("modifiers", "Modifiers", "Every modifier stack, including subdivision levels and "
                         "Geometry Nodes", ["Object", "Modifier", "Type", "Settings", "Viewport", "Render"], rows))

    # materials
    rows = []
    for m in sorted(d.get("materials") or [], key=lambda m: -m.get("nodes", 0)):
        feats = [n for n, k in (("Volume", "volume"), ("Transmission", "transmission"),
                                ("Displacement", "displacement")) if m.get(k)]
        rows.append([m["name"], m.get("users", 0), m.get("nodes", 0), shader_complexity(m),
                     len(m.get("images") or []), ", ".join(feats) or "—"])
    secs.append(_section("materials", "Materials", "Shader networks and expensive shading features",
                         ["Material", "Users", "Nodes", "Complexity", "Image textures", "Features"], rows))

    # textures
    rows = []
    for i in sorted(d.get("images") or [], key=lambda i: -i.get("memory_bytes", 0)):
        status = ("Unused" if not i.get("users") else "Packed" if i.get("packed")
                  else "OK" if i.get("exists") else "Missing")
        depth = "32-bit float" if i.get("float") else "8-bit"
        rows.append([i["name"], f"{i.get('width', 0)}×{i.get('height', 0)}", f"{i.get('channels', 4)} ch · {depth}",
                     fmt_bytes(i.get("memory_bytes", 0)),
                     fmt_bytes(i["file_size"]) if i.get("file_size") else "—", status])
    secs.append(_section("textures", "Textures", "Memory is the uncompressed size used while rendering",
                         ["Image", "Resolution", "Format", "Memory", "On disk", "Status"], rows))

    # lights
    rows = []
    for o in objs:
        L = o.get("light")
        if not L:
            continue
        extra = (f"Size {L['size']:.2f} m" if L.get("size") is not None else
                 f"Cone {L['spot_size_deg']}°" if L.get("spot_size_deg") is not None else "")
        unit = "" if L.get("type") == "SUN" else " W"
        rows.append([o["name"], str(L.get("type", "")).title(), f"{L.get('energy', 0):g}{unit}",
                     _yes(L.get("shadow", True)), f"{L.get('shadow_soft_size', 0):.2f}", extra or "—"])
    secs.append(_section("lights", "Lights & shadows", "Sun strength is in W/m²; others in watts",
                         ["Light", "Type", "Power", "Shadows", "Radius", "Shape"], rows))

    # render & world
    r = d.get("render") or {}
    w = d.get("world") or {}
    t = d.get("totals") or {}
    pct = r.get("res_pct", 100) or 100
    rows = [["Engine", {"CYCLES": "Cycles", "BLENDER_EEVEE_NEXT": "EEVEE", "BLENDER_EEVEE": "EEVEE (Legacy)",
                        "BLENDER_WORKBENCH": "Workbench"}.get(r.get("engine"), r.get("engine", "—"))]]
    if r.get("device"):
        rows.append(["Device", r["device"]])
    rows += [["Resolution", f"{r.get('res_x', 0)}×{r.get('res_y', 0)} at {pct}%  →  "
                            f"{int(r.get('res_x', 0) * pct / 100)}×{int(r.get('res_y', 0) * pct / 100)}"],
             ["Frame range", f"{r.get('frame_start', 1)}–{r.get('frame_end', 1)} at {r.get('fps', '?')} fps"]]
    for key, lbl in (("samples", "Render samples"), ("preview_samples", "Viewport samples"),
                     ("adaptive", "Adaptive sampling"), ("adaptive_threshold", "Noise threshold"),
                     ("denoise", "Denoising"), ("denoiser", "Denoiser"), ("max_bounces", "Max light bounces"),
                     ("diffuse_bounces", "Diffuse bounces"), ("glossy_bounces", "Glossy bounces"),
                     ("transmission_bounces", "Transmission bounces"), ("volume_bounces", "Volume bounces"),
                     ("transparent_bounces", "Transparent bounces"), ("caustics_reflective", "Reflective caustics"),
                     ("caustics_refractive", "Refractive caustics"), ("light_tree", "Light tree"),
                     ("persistent_data", "Persistent data"), ("tile_size", "Tile size"),
                     ("raytracing", "Ray tracing"), ("shadows", "Shadows"),
                     ("volumetric_samples", "Volumetric samples"), ("motion_blur", "Motion blur"),
                     ("film_transparent", "Transparent film"), ("view_transform", "View transform"),
                     ("look", "Look"), ("exposure", "Exposure"), ("output_format", "Output format")):
        v = r.get(key)
        if v is None:
            continue
        rows.append([lbl, _yes(v) if isinstance(v, bool) else f"{v:g}" if isinstance(v, float) else v])
    rows.append(["World", w.get("name") or "None"])
    if w.get("hdri"):
        res = w.get("hdri_res")
        rows.append(["HDRI", w["hdri"] + (f" ({res[0]}×{res[1]})" if res else "")])
    if w.get("strength") is not None:
        rows.append(["World strength", f"{w['strength']:g}"])
    rows.append(["World volume", _yes(w.get("volume"))])
    if t.get("instances") is not None:
        rows.append(["Render-time instances", fmt_num(t.get("instances", 0))])
    rows.append(["Shared meshes (instanced)", str(t.get("instanced_meshes", 0))])
    rows.append(["Node groups", str(t.get("node_groups", 0))])
    rows.append(["Collections", str(t.get("collections", 0))])
    if d.get("blender_version"):
        rows.append(["Saved with Blender", d["blender_version"]])
    secs.append(_section("render", "Render & world", "Scene-level settings that drive render time",
                         ["Setting", "Value"], rows))

    # dependencies
    rows = [[x.get("type", "").title(), x.get("path", ""), "OK" if x.get("exists") else "Missing"]
            for x in sorted(d.get("dependencies") or [], key=lambda x: (bool(x.get("exists")), x.get("type", "")))]
    secs.append(_section("dependencies", "Dependencies", "External files this project needs",
                         ["Type", "Path", "Status"], rows))
    return secs


def _media_section(paths: list[str], missing: list[str], title: str) -> dict:
    miss = set(missing or [])
    rows = sorted(([p.rsplit("\\", 1)[-1].rsplit("/", 1)[-1], p, "Missing" if p in miss else "Linked"]
                   for p in (paths or [])), key=lambda r: (r[2] != "Missing", r[0].lower()))
    return _section("media", title, "Missing files are listed first", ["File", "Path", "Status"], rows)


def _counter_rows(d: dict) -> list[list]:
    return [[k, str(v)] for k, v in sorted((d or {}).items(), key=lambda kv: -kv[1])]


def resolve_inventory(d: dict) -> list[dict]:
    rows = [[lbl, str(d.get(k, 0) or 0)] for k, lbl in (
        ("timelines", "Timelines"), ("video_tracks", "Video tracks"), ("video_clips", "Video clips"),
        ("audio_clips", "Audio clips"), ("transitions", "Transitions"), ("fusion_comps", "Fusion compositions"),
        ("ofx_effects", "OpenFX effects"), ("color_nodes", "Colour nodes"), ("compound_clips", "Compound clips"),
        ("nested_timelines", "Nested timelines"), ("speed_changes", "Speed changes"),
        ("noise_reduction", "Noise reduction instances"), ("optimized_media", "Optimised media references"),
        ("proxies", "Proxy references"), ("render_cache", "Render cache references"),
        ("video_files", "Video files"), ("audio_files", "Audio files")) if k in d]
    secs = [_section("contents", "Project contents", "Counted from the project file", ["Item", "Count"], rows)]
    if d.get("codecs"):
        secs.append(_section("codecs", "Codecs", "Clips per source codec", ["Codec", "Clips"],
                             _counter_rows(d["codecs"])))
    if d.get("resolutions"):
        secs.append(_section("resolutions", "Resolutions", "Clips per source resolution", ["Resolution", "Clips"],
                             _counter_rows(d["resolutions"])))
    secs.append(_media_section(d.get("media_files"), d.get("missing_media"), "Media"))
    return secs


def aftereffects_inventory(d: dict) -> list[dict]:
    secs = [_section("comps", "Compositions", "Compositions found in the project",
                     ["Composition", "Details"],
                     [[c.get("name", "?"), " · ".join(f"{k.replace('_', ' ')} {v}" for k, v in c.items()
                                                       if k != "name" and v not in (None, ""))]
                      for c in d.get("compositions") or []], d.get("comp_count"))]
    exp = d.get("expensive_effects") or []
    if exp:
        secs.append(_section("expensive", "Expensive effects", "Effects that dominate preview and render time",
                             ["Effect", "Instances", "Relative cost"],
                             [[e.get("label", e.get("match_name")), e.get("count", 0), e.get("cost", "")]
                              for e in exp]))
    if d.get("effects"):
        secs.append(_section("effects", "All effects", "By plug-in match name", ["Effect", "Instances"],
                             _counter_rows(d["effects"])))
    secs.append(_media_section(d.get("footage"), d.get("missing_footage"), "Footage"))
    return secs


def unreal_inventory(d: dict) -> list[dict]:
    from .findings import fmt_bytes
    c = d.get("content") or {}
    rs = d.get("renderer") or {}
    secs = [_section("project", "Project", "From the .uproject and Config", ["Item", "Value"],
                     [["Engine", d.get("engine") or "—"], ["C++ project", "Yes" if d.get("cpp") else "No"],
                      ["Graphics API", d.get("rhi") or "Default"], ["Maps", str(c.get("maps", 0))],
                      ["Assets", str(c.get("assets", 0))], ["Content size", fmt_bytes(c.get("bytes", 0))],
                      ["Level Sequences", str(len(d.get("sequences") or []))],
                      ["Movie Render Queue presets", str(len(d.get("mrq_presets") or []))]])]
    secs.append(_section("renderer", "Rendering settings", "Values set in Config/DefaultEngine.ini (blank = engine "
                         "default)", ["Setting", "Value"], [[k, v] for k, v in rs.items() if v not in (None, "")]))
    if c.get("folders"):
        secs.append(_section("folders", "Largest Content folders", "Size on disk", ["Folder", "Size"],
                             [[k, fmt_bytes(v)] for k, v in c["folders"].items()]))
    if c.get("big_assets"):
        secs.append(_section("big", "Very large assets", "Over 150 MB", ["Asset", "Size"],
                             [[b["path"], fmt_bytes(b["bytes"])] for b in c["big_assets"]]))
    if d.get("caches"):
        secs.append(_section("caches", "Cache folders", "Rebuilt by the editor when deleted", ["Folder", "Size"],
                             [[k, fmt_bytes(v)] for k, v in d["caches"].items()]))
    if d.get("plugins_enabled"):
        secs.append(_section("plugins", "Enabled plugins", "From the .uproject", ["Plugin"],
                             [[p] for p in d["plugins_enabled"]]))
    return secs


def inventory(app: str, d: dict) -> list[dict]:
    try:
        fn = {"blender": blender_inventory, "resolve": resolve_inventory,
              "aftereffects": aftereffects_inventory, "unreal": unreal_inventory}.get(app)
        return fn(d) if fn else []
    except Exception:  # an unexpected shape in old reports must never break the report view
        return []
