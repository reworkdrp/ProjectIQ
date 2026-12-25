"""Rule engine for Blender scene data → findings, bottleneck classification, enhance advice."""
from __future__ import annotations

from .findings import Finding, fmt_bytes, fmt_num
from .hardware import primary_gpu

GB = 1024 ** 3
MB = 1024 ** 2
BYTES_PER_TRI = 110       # Cycles: mesh + BVH, rough average
BYTES_PER_TRI_EEVEE = 64


RAM_BYTES_PER_TRI = 90     # Blender's own mesh data per triangle (positions, corners, UVs, normals)
GPU_OVERHEAD = 600 * MB    # CUDA/OptiX/HIP context, kernels and Cycles' fixed device buffers
VRAM_OVER = 1.15           # estimates carry ~±15% error: only call it "over" when clearly above the card
RAM_OVERHEAD = 1536 * MB   # Blender itself, the UI, undo and add-ons


def _image_bytes(i: dict, on_gpu: bool) -> int:
    """Memory for one image as Cycles stores it: 8-bit images as 4 bytes/pixel (RGB/RGBA) or 1 (greyscale);
    half-float images (most EXRs) as 8 or 2; full 32-bit float as 16 or 4. RGB is padded to RGBA."""
    w, h = i.get("width") or 0, i.get("height") or 0
    ch = i.get("channels") or 4
    if i.get("float"):
        bits = (i.get("depth") or 0) / max(1, ch)
        per_ch = 2 if 0 < bits <= 16 else 4
    else:
        per_ch = 1
    return w * h * per_ch * (4 if ch > 1 else 1)


def render_images(d: dict) -> list[dict]:
    """Images the render really loads (reports from before v1.8 don't know, so every image with users counts)."""
    imgs = [i for i in d["images"] if i.get("users", 0) > 0]
    if any("render_used" in i for i in imgs):
        imgs = [i for i in imgs if i.get("render_used")]
    return imgs


def geometry_counts(d: dict) -> dict:
    """Triangles by what they cost. Objects that share one mesh (Alt+D copies, instances) keep ONE copy in memory,
    however many there are; a modifier gives its object a result of its own.
    base — each distinct mesh once; modified — results of objects with active modifiers; unique — what the render
    engine stores; scene — every copy added up (what the Statistics overlay in Blender shows)."""
    t = d["totals"]
    scene = t["tris_evaluated"]
    unique = min(t.get("tris_unique", scene), max(scene, t.get("tris_unique", 0)))
    meshes: dict[str, int] = {}
    modified, known = 0, False
    for o in d.get("objects") or []:
        if not o.get("base") or not o.get("mesh"):
            continue
        known = True
        meshes[o["mesh"]] = max(meshes.get(o["mesh"], 0), o["base"].get("tris", 0))
        if o.get("evaluated") and any(m.get("show_render", True) or m.get("show_viewport", True)
                                      for m in o.get("modifiers") or []):
            modified += o["evaluated"].get("tris", 0)
    if not known or "tris_unique" not in t:                 # reports from before v1.8
        return {"base": t.get("tris_base", scene), "modified": scene / 2, "unique": unique, "scene": scene}
    return {"base": sum(meshes.values()), "modified": modified, "unique": unique, "scene": scene}


def estimate_memory(d: dict) -> dict:
    """Two separate estimates, because they live in different places:
    * gpu — what a GPU render has to fit in the graphics card's own memory (VRAM);
    * ram — what Blender holds in system memory for this scene while rendering (its own copy of the scene, the
      render engine's copy, the render result and Blender itself).
    Geometry is counted ONCE per distinct mesh (instances and linked duplicates share it on the GPU), textures only
    when a rendered material or the world actually uses them, and render buffers per tile."""
    t = d["totals"]
    n = geometry_counts(d)
    tris_gpu = n["unique"]
    engine = d["render"]["engine"]
    tex = sum(_image_bytes(i, True) for i in render_images(d))
    geo = tris_gpu * (BYTES_PER_TRI if engine == "CYCLES" else BYTES_PER_TRI_EEVEE) + t.get("render_instances", 0) * 160
    rx = d["render"]["res_x"] * d["render"]["res_pct"] / 100
    ry = d["render"]["res_y"] * d["render"]["res_pct"] / 100
    if engine == "CYCLES":
        tile = d["render"].get("tile_size") or 2048
        tiled = d["render"].get("use_auto_tile", True) is not False
        bx, by = (min(rx, tile), min(ry, tile)) if tiled else (rx, ry)
        fb = bx * by * 16 * 4                                   # combined + denoising passes on the device
    else:
        fb = rx * ry * 16 * 3
    vol = 300 * MB if (any(m["volume"] for m in d["materials"]) or d["world"].get("volume")) else 0
    gpu = {"textures": tex, "geometry": geo, "framebuffers": fb, "volumes": vol, "overhead": GPU_OVERHEAD}
    mesh_ram = (n["base"] + 2 * n["modified"]) * RAM_BYTES_PER_TRI   # originals + modifier results (viewport, render)
    render_copy = geo + vol                                    # the render engine builds its own copy of the scene
    ram = {"textures": tex, "meshes": mesh_ram, "render_copy": render_copy, "render_result": rx * ry * 16 * 6,
           "overhead": RAM_OVERHEAD}
    return {**gpu, "total": sum(gpu.values()), "gpu": gpu, "gpu_total": sum(gpu.values()),
            "ram": ram, "ram_total": sum(ram.values())}


def compute_cost(d: dict) -> float:
    """Relative render cost index (dimensionless; 1.0 ≈ 1080p, 128 spp, 8 bounces, 1M tris)."""
    r = d["render"]
    px = (r["res_x"] * r["res_pct"] / 100) * (r["res_y"] * r["res_pct"] / 100) / (1920 * 1080)
    if r["engine"] == "CYCLES":
        spp = (r.get("samples") or 128) / 128
        if r.get("adaptive"):
            spp *= 0.6
        bounces = max(1, r.get("max_bounces") or 8) / 8
        vol = 2.5 if (any(m["volume"] for m in d["materials"]) or d["world"].get("volume")) else 1
        tris = max(0.3, (d["totals"]["tris_evaluated"] / 1e6) ** 0.3)
        return round(px * spp * (0.5 + 0.5 * bounces) * vol * tris, 2)
    spp = (r.get("samples") or 64) / 64
    return round(px * spp * 0.08 * max(0.5, (d["totals"]["tris_evaluated"] / 1e6) ** 0.3), 3)


def classify_bottleneck(d: dict, mem: dict, hw: dict) -> dict:
    gpu = primary_gpu(hw)
    vram = (gpu or {}).get("vram_gb") or 0
    ram = hw.get("ram_gb") or 0
    vram_need = mem["gpu_total"] / GB
    ram_need = mem["ram_total"] / GB
    device = (d["render"].get("device") or "CPU") if d["render"]["engine"] == "CYCLES" else "GPU"
    cost = compute_cost(d)
    verdicts = []
    primary = "balanced"
    vram_state = "fits"
    if device == "GPU" and vram:
        if vram_need > vram * VRAM_OVER:
            vram_state = "over"
            primary = "vram"
            verdicts.append(f"GPU memory (VRAM): a GPU render of this scene is estimated at about {vram_need:.1f} GB "
                            f"and your {gpu['name']} has {vram:.0f} GB. Cycles can still render by keeping the "
                            "overflow in system memory, but it renders slower; on cards or drivers without that "
                            "fallback it stops with 'Out of GPU memory'.")
        elif vram_need > vram * 0.85:
            vram_state = "tight"
            verdicts.append(f"GPU memory (VRAM): about {vram_need:.1f} GB of your {vram:.0f} GB — it should fit, "
                            "with little room for other apps using the GPU at the same time.")
    if ram and ram_need > ram * 0.85:
        primary = "ram" if primary == "balanced" else primary
        verdicts.append(f"System memory (RAM): Blender needs about {ram_need:.1f} GB of RAM for this scene while "
                        f"rendering, and this PC has {ram:.0f} GB. Expect swapping and viewport stalls.")
    if primary == "balanced" and cost > 3:
        primary = "compute"
        verdicts.append(("Memory is close to the limit but fits" if vram_state == "tight" else "Memory fits comfortably")
                        + " — render time is driven by compute: samples, light bounces, resolution and shading "
                          "complexity.")
    if primary == "balanced":
        verdicts.append("No hard limit detected. Memory fits your hardware and render cost is moderate.")
    level = ("Low" if cost < 0.6 else "Moderate" if cost < 2 else "High" if cost < 6 else "Very high")
    return {"primary": primary, "verdicts": verdicts,
            "memory_estimate_gb": round(vram_need, 2),           # GPU render memory (kept for older reports)
            "vram_estimate_gb": round(vram_need, 2), "ram_estimate_gb": round(ram_need, 2),
            "vram_gb": vram, "ram_gb": ram, "device": device, "gpu": (gpu or {}).get("name"),
            "vram_state": vram_state,
            "cost_index": cost, "cost_level": level,
            "breakdown": {k: round(v / GB, 3) for k, v in mem["gpu"].items()},
            "ram_breakdown": {k: round(v / GB, 3) for k, v in mem["ram"].items()},
            "note": "Estimates based on scene statistics and your hardware profile — not a benchmark."}


def analyse(d: dict, hw: dict) -> tuple[list[Finding], dict, list[dict]]:
    F: list[Finding] = []
    t = d["totals"]
    r = d["render"]
    engine = r["engine"]
    cycles = engine == "CYCLES"
    gpu = primary_gpu(hw)
    vram = (gpu or {}).get("vram_gb") or 0

    # ---------------- geometry ----------------
    geo = geometry_counts(d)
    tris = geo["unique"]                                     # what costs memory: copies of one mesh count once
    if tris > 20e6:
        sev = "critical" if tris > 60e6 else "warning"
        F.append(Finding("geo.total", "Geometry", sev, "Very high scene triangle count",
                         f"The scene holds {fmt_num(tris)} different triangles after modifiers"
                         + (f" ({fmt_num(geo['scene'])} with all copies)." if geo["scene"] > tris * 1.2 else "."),
                         "Every triangle costs memory (≈110 bytes in Cycles incl. BVH) and slows viewport "
                         "drawing, BVH builds and scene sync before each frame.",
                         "Use instancing for repeated objects, reduce subdivision render levels on distant "
                         "objects, or decimate background assets.",
                         ["memory", "viewport", "render"], tris))
    heavy = []
    for o in d["objects"]:
        ev = o.get("evaluated")
        if not ev:
            continue
        if ev["tris"] > max(2e6, tris * 0.25) and ev["tris"] > 500_000:
            heavy.append((o["name"], ev["tris"], o["base"]["tris"]))
    for name, ev_tris, base_tris in sorted(heavy, key=lambda x: -x[1])[:6]:
        mult = ev_tris / max(1, base_tris)
        F.append(Finding(f"geo.heavy.{name}", "Geometry", "warning", f"Dense object: {name}",
                         f"{name} evaluates to {fmt_num(ev_tris)} triangles"
                         + (f" ({mult:.0f}× its base mesh because of modifiers)." if mult > 2 else "."),
                         "A single object holding a large share of the scene's geometry dominates memory "
                         "and viewport performance.",
                         "If this object is not in close-up, add a Decimate modifier (non-destructive) or "
                         "lower its subdivision level.",
                         ["memory", "viewport"], ev_tris,
                         fix={"kind": "decimate", "label": f"Add non-destructive Decimate (50%) to {name}",
                              "params": {"objects": [name], "ratio": 0.5},
                              "preserves": "Silhouette mostly preserved; fine surface detail is reduced. "
                                           "The modifier can be removed at any time.",
                              "premium": False, "default": False}))

    # subdivision
    subs = []
    for o in d["objects"]:
        for m in o["modifiers"]:
            if m["type"] == "SUBSURF":
                subs.append((o["name"], m))
    high_vp = [(n, m) for n, m in subs if m.get("levels", 0) >= 3]
    high_rd = [(n, m) for n, m in subs if m.get("render_levels", 0) >= 4]
    vp_eq = [(n, m) for n, m in subs if m.get("levels", 0) >= 2 and m.get("levels", 0) >= m.get("render_levels", 0)]
    if high_vp or vp_eq:
        names = ", ".join(n for n, _ in (high_vp or vp_eq)[:5])
        F.append(Finding("geo.subsurf_vp", "Modifiers", "warning",
                         "Viewport subdivision as high as render",
                         f"{len(high_vp or vp_eq)} Subdivision modifier(s) use high viewport levels ({names}).",
                         "Each subdivision level multiplies face count by 4. High viewport levels make the "
                         "viewport sluggish without improving the final render.",
                         "Set viewport levels one below render levels. Renders are unchanged.",
                         ["viewport"], len(high_vp or vp_eq),
                         fix={"kind": "viewport_subdiv", "label": "Lower viewport subdivision (render unchanged)",
                              "params": {}, "preserves": "Final renders are identical.", "default": True}))
    if high_rd:
        names = ", ".join(n for n, _ in high_rd[:5])
        F.append(Finding("geo.subsurf_rd", "Modifiers", "warning", "Excessive render subdivision",
                         f"{len(high_rd)} object(s) render at subdivision level 4 or higher ({names}).",
                         "Level 4 is 256 faces per original face; level 5 is 1,024. Beyond level 3 the visual "
                         "difference is rarely visible unless the camera is very close.",
                         "Cap render levels at 3 (or use Adaptive Subdivision in Cycles experimental).",
                         ["memory", "render"], len(high_rd),
                         fix={"kind": "cap_subdivision", "label": "Cap render subdivision at level 3",
                              "params": {"viewport_max": 2, "render_max": 3},
                              "preserves": "Visually identical at normal viewing distances.", "default": True}))

    # geometry nodes & particles
    gn = [(o["name"], m) for o in d["objects"] for m in o["modifiers"] if m["type"] == "NODES"]
    if gn:
        big = [x for x in gn if x[1].get("node_count", 0) > 80]
        F.append(Finding("geo.nodes", "Modifiers", "warning" if big else "info",
                         f"{len(gn)} Geometry Nodes modifier(s)",
                         f"Geometry Nodes on {', '.join(n for n, _ in gn[:5])}"
                         + (f"; {len(big)} tree(s) have more than 80 nodes." if big else "."),
                         "Geometry Nodes re-evaluate on every change and every frame when animated. Large "
                         "trees can be the main cause of viewport lag.",
                         "Realize Instances only when needed, bake static node results, and keep instances "
                         "as instances for rendering.", ["viewport"], len(gn)))
    parts = [(o["name"], m) for o in d["objects"] for m in o["modifiers"] if m["type"] == "PARTICLE_SYSTEM"]
    hair = sum(m.get("particles", 0) for _, m in parts)
    if hair > 500_000:
        F.append(Finding("geo.particles", "Modifiers", "warning", "Heavy particle systems",
                         f"{len(parts)} particle system(s) with {fmt_num(hair)} particles total.",
                         "Large particle counts increase memory and scene sync time.",
                         "Lower viewport display percentage and use children/instancing.", ["memory", "viewport"], hair))

    # exact duplicates (meshes, materials, node groups, images) → one shared copy each
    dd = d.get("duplicates") or {"meshes": d.get("duplicate_meshes") or []}
    per = {k: sum(len(g) - 1 for g in (dd.get(k) or [])) for k in ("meshes", "materials", "node_groups", "images")}
    copies = sum(per.values())
    if copies:
        names = {"meshes": "mesh", "materials": "material", "node_groups": "node group", "images": "image"}
        parts = [f"{n} {names[k]}{'es' if k == 'meshes' and n != 1 else ('s' if n != 1 and k != 'meshes' else '')}"
                 for k, n in per.items() if n]
        first = next((g for k in ("meshes", "materials", "node_groups", "images") for g in (dd.get(k) or [])), [])
        F.append(Finding("geo.duplicates", "Geometry", "warning" if copies >= 5 else "info",
                         "Identical copies stored separately",
                         f"{', '.join(parts)} are exact copies of another one (e.g. {', '.join(first[:3])}).",
                         "Each copy is stored, loaded and uploaded separately. Instanced (shared) data is stored "
                         "once, so the file is smaller and loads, syncs and renders with less memory.",
                         "Turn the copies into instances of one shared data-block. Objects keep their own position, "
                         "modifiers and materials, so the render is identical.",
                         ["memory"], copies,
                         fix={"kind": "link_duplicates", "label": f"Turn {copies} identical copies into instances",
                              "params": {"groups": dd.get("meshes") or []},
                              "preserves": "Pixel-identical render — only exact, bit-for-bit copies are shared. "
                                           "Editing one instance's mesh afterwards edits all of them.",
                              "default": True}))

    # ---------------- textures ----------------
    imgs = [i for i in d["images"] if i["users"] > 0 and i["width"]]
    tex_mem = sum(i["memory_bytes"] for i in imgs)
    big = [i for i in imgs if max(i["width"], i["height"]) > 4096]
    if big:
        saved = sum(i["memory_bytes"] - i["memory_bytes"] * (4096 / max(i["width"], i["height"])) ** 2 for i in big)
        F.append(Finding("tex.oversized", "Textures", "critical" if len(big) > 4 or saved > 2 * GB else "warning",
                         f"{len(big)} texture(s) larger than 4K",
                         "Largest: " + ", ".join(f"{i['name']} ({i['width']}×{i['height']})" for i in
                                                 sorted(big, key=lambda x: -x["memory_bytes"])[:4]) + ".",
                         "Textures are stored uncompressed in render memory. An 8K RGBA texture uses ~256 MB "
                         "(1 GB if float). Above 4K rarely adds visible detail unless in extreme close-up.",
                         f"Downscale to 4K and save as new files. Estimated saving: {fmt_bytes(saved)}.",
                         ["memory", "vram"], len(big),
                         fix={"kind": "downscale_textures", "label": "Downscale textures above 4K to 4096 px",
                              "params": {"max_size": 4096, "images": [i["name"] for i in big]},
                              "preserves": "Resized copies are written next to the optimised project; your "
                                           "original image files are never modified.", "default": True}))
    mid = [i for i in imgs if 2048 < max(i["width"], i["height"]) <= 4096]
    gpu_tex = sum(_image_bytes(i, True) for i in render_images(d))
    gpu_render = (d["render"].get("device") == "GPU") if cycles else True
    if vram and gpu_render and gpu_tex > vram * GB * 0.6 and mid:
        F.append(Finding("tex.vram", "Textures", "warning", "Texture memory is large for your GPU",
                         f"The textures this render uses need about {fmt_bytes(gpu_tex)} on the GPU — over 60% of "
                         f"your {vram:.0f} GB VRAM.",
                         "Leaves little room for geometry and render buffers on the GPU.",
                         "Downscale secondary textures (roughness, normal, AO of background objects) to 2K.",
                         ["vram"], tex_mem,
                         fix={"kind": "downscale_textures", "label": "Downscale textures above 2K to 2048 px",
                              "params": {"max_size": 2048, "images": [i["name"] for i in mid + big]},
                              "preserves": "Slight softening on close-ups only.", "default": False}))
    floats = [i for i in imgs if i["float"] and "hdr" not in i["name"].lower() and not i["name"].lower().endswith((".hdr", ".exr"))]
    if floats:
        F.append(Finding("tex.float", "Textures", "info", "Float (32-bit) textures in use",
                         f"{len(floats)} image(s) load as 32-bit float, using 4× the memory of 8-bit.",
                         "Only HDRIs and displacement usually need float precision.",
                         "Convert colour/roughness maps to 8-bit or 16-bit PNG.", ["memory"], len(floats)))
    missing = [x for x in d["dependencies"] if not x["exists"]]
    if missing:
        F.append(Finding("dep.missing", "Dependencies", "critical", f"{len(missing)} missing external file(s)",
                         "Missing: " + ", ".join(x["path"].replace("\\", "/").split("/")[-1] for x in missing[:6]) + ".",
                         "Missing textures render pink/black; missing libraries remove linked objects.",
                         "Relink with File › External Data › Find Missing Files, or check the Library tab.",
                         ["quality"], len(missing)))
    unused = [i for i in d["images"] if i["users"] == 0]
    if unused or d["totals"]["materials"] > len(d["materials"]):
        F.append(Finding("data.orphans", "Data", "info", "Unused data-blocks in file",
                         f"{len(unused)} unused image(s) and "
                         f"{max(0, d['totals']['materials'] - len(d['materials']))} unused material(s).",
                         "Orphan data bloats file size and save/load time.",
                         "Purge unused data.", ["memory"], len(unused),
                         fix={"kind": "purge_unused", "label": "Purge unused data-blocks", "params": {},
                              "preserves": "Only removes data that nothing references.", "default": True}))
    if d.get("texts"):
        F.append(Finding("sec.scripts", "Security", "info", "Embedded scripts found (not executed)",
                         f"The file contains {len(d['texts'])} text block(s): {', '.join(d['texts'][:4])}.",
                         "Scripts in .blend files can run code if auto-run is enabled. ProjectIQ opens files "
                         "with auto-run disabled.",
                         "Review these scripts before enabling Auto Run in Blender.", [], len(d["texts"])))

    # ---------------- materials / shading ----------------
    vol_mats = [m for m in d["materials"] if m["volume"]]
    world_vol = d["world"].get("volume")
    if vol_mats or world_vol:
        where = ", ".join(m["name"] for m in vol_mats[:4]) + (" + World volume" if world_vol else "")
        F.append(Finding("mat.volume", "Shading", "warning", "Volumetric shading in scene",
                         f"Volumes found: {where.strip(', ')}.",
                         "Volumes are among the most expensive effects in Cycles: every ray marches through "
                         "the volume in many steps. World volumes affect every pixel.",
                         "Increase volume step rate (2–4), lower volume bounces to 0–1, or use a mist pass "
                         "for distant atmosphere.", ["render"], len(vol_mats) + int(bool(world_vol)),
                         fix={"kind": "volume_step", "label": "Raise volume step rate to 2.0",
                              "params": {"step_rate": 2.0},
                              "preserves": "Atmosphere and density look the same; very fine volume detail "
                                           "may soften slightly.", "default": True}))
    heavy_mats = [m for m in d["materials"] if m["nodes"] > 60]
    if heavy_mats:
        F.append(Finding("mat.complex", "Shading", "info", "Complex shader networks",
                         f"{len(heavy_mats)} material(s) exceed 60 nodes "
                         f"(e.g. {heavy_mats[0]['name']}: {heavy_mats[0]['nodes']} nodes).",
                         "Large node trees increase shader compile time (EEVEE) and per-sample cost (Cycles).",
                         "Bake procedural textures that don't animate.", ["render"], len(heavy_mats)))
    disp = [m for m in d["materials"] if m["displacement"]]
    if disp and cycles:
        F.append(Finding("mat.disp", "Shading", "info", "True displacement in materials",
                         f"{len(disp)} material(s) use displacement nodes.",
                         "With 'Displacement and Bump', geometry must be dense enough, raising triangle counts.",
                         "Use Bump Only for objects far from camera.", ["memory"], len(disp)))

    # ---------------- lights ----------------
    lights = [o for o in d["objects"] if o["type"] == "LIGHT"]
    if len(lights) > 64 and cycles and not r.get("light_tree"):
        F.append(Finding("light.many", "Lighting", "warning", "Many lights without Light Tree",
                         f"{len(lights)} lights in a Cycles scene with Light Tree disabled.",
                         "Without Light Tree, Cycles samples lights uniformly — noise rises with light count.",
                         "Enable Light Tree (Render › Sampling › Lights).", ["render", "quality"], len(lights)))
    if not cycles:
        shadowed = [o for o in lights if (o.get("light") or {}).get("shadow")]
        if len(shadowed) > 16:
            F.append(Finding("light.shadows", "Lighting", "info", "Many shadow-casting lights (EEVEE)",
                             f"{len(shadowed)} lights cast shadows.",
                             "Each shadow-casting light adds shadow map updates every frame.",
                             "Disable shadows on fill and practical lights that don't need them.",
                             ["viewport", "render"], len(shadowed)))

    # ---------------- render settings ----------------
    if cycles:
        s = r.get("samples") or 0
        if s > 1024 or (s > 256 and not r.get("adaptive")):
            target = 256 if r.get("denoise") else 512
            F.append(Finding("render.samples", "Render", "warning" if s > 1024 else "info",
                             "High sample count", f"Cycles renders with {s} samples"
                             + ("" if r.get("adaptive") else " and adaptive sampling is off") + ".",
                             "Render time scales roughly linearly with samples. With denoising, the visible "
                             "benefit beyond 256–512 samples is usually small.",
                             f"Use adaptive sampling with a noise threshold of 0.01 and around {target} samples, "
                             "with denoising on.", ["render"], s,
                             fix={"kind": "render_settings", "label": f"Samples {s} → {target}, adaptive + denoise on",
                                  "params": {"samples": target, "adaptive": True, "denoise": True},
                                  "preserves": "Noise level stays similar thanks to denoising; compare "
                                               "previews before committing.", "default": True}))
        if not r.get("denoise"):
            F.append(Finding("render.denoise", "Render", "info", "Denoising is off",
                             "Final renders are not denoised.",
                             "Without denoising you need far more samples for a clean image.",
                             "Enable OpenImageDenoise (or OptiX on NVIDIA).", ["render", "quality"], None,
                             fix={"kind": "render_settings", "label": "Enable denoising",
                                  "params": {"denoise": True}, "preserves": "Removes noise; may soften very fine "
                                                                             "texture.", "default": False}))
        mb = r.get("max_bounces") or 0
        if mb > 16:
            F.append(Finding("render.bounces", "Render", "warning", "Very high light-bounce limit",
                             f"Max bounces is {mb}.",
                             "Beyond ~12 bounces, extra paths contribute almost nothing visible but cost time.",
                             "Set max bounces to 12.", ["render"], mb,
                             fix={"kind": "render_settings", "label": f"Max bounces {mb} → 12",
                                  "params": {"max_bounces": 12}, "preserves": "Visually identical in almost "
                                                                               "all scenes.", "default": True}))
        if (vol_mats or world_vol) and (r.get("volume_bounces") or 0) > 1:
            F.append(Finding("render.volbounce", "Render", "info", "Multiple volume bounces",
                             f"Volume bounces set to {r['volume_bounces']}.",
                             "Each volume bounce multiplies volume cost.", "Use 0 or 1 volume bounce.", ["render"],
                             r["volume_bounces"],
                             fix={"kind": "render_settings", "label": "Volume bounces → 1",
                                  "params": {"volume_bounces": 1}, "preserves": "Slightly less multi-scattering "
                                                                                 "in thick fog.", "default": False}))
        if r.get("caustics_reflective") or r.get("caustics_refractive"):
            if not any(m["transmission"] for m in d["materials"]):
                F.append(Finding("render.caustics", "Render", "info", "Caustics enabled with no glass",
                                 "Reflective/refractive caustics are on, but no transmissive materials were found.",
                                 "Caustics are a major source of fireflies and noise.",
                                 "Disable caustics.", ["render", "quality"], None,
                                 fix={"kind": "render_settings", "label": "Disable caustics",
                                      "params": {"disable_caustics": True}, "preserves": "No visible change "
                                                                                         "without glass/water.",
                                      "default": True}))
        if (r.get("device") or "CPU") == "CPU" and gpu and gpu.get("vendor") in ("NVIDIA", "AMD"):
            F.append(Finding("render.device", "Render", "warning", "Rendering on CPU with a capable GPU available",
                             f"Cycles device is CPU, but this PC has a {gpu['name']}.",
                             "GPU rendering is typically 3–10× faster than CPU for Cycles.",
                             "Set Preferences › System › Cycles Render Devices to OptiX/CUDA/HIP, then Render "
                             "Device to GPU Compute.", ["render"], None))
        anim = r["frame_end"] - r["frame_start"] + 1
        if anim > 1 and not r.get("persistent_data"):
            F.append(Finding("render.persist", "Render", "info", "Persistent Data off for an animation",
                             f"{anim}-frame animation without Persistent Data.",
                             "Cycles rebuilds the whole scene for every frame.",
                             "Enable Persistent Data (costs extra RAM).", ["render"], anim,
                             fix={"kind": "render_settings", "label": "Enable Persistent Data",
                                  "params": {"persistent_data": True}, "preserves": "Identical output.",
                                  "default": False}))
    else:
        if (r.get("volumetric_tile_size") in ("2",)) and (vol_mats or world_vol):
            F.append(Finding("render.eevee_vol", "Render", "info", "Fine volumetric tile size",
                             "EEVEE volumetric tile size is 2 px.",
                             "Very small tiles multiply volumetric cost.",
                             "Use 8 px unless thin light shafts need detail.", ["render"], None))
    pct = r.get("res_pct", 100)
    if r["res_x"] * pct / 100 > 3840 * 1.05:
        F.append(Finding("render.res", "Render", "info", "Output above 4K",
                         f"Output resolution is {int(r['res_x'] * pct / 100)}×{int(r['res_y'] * pct / 100)}.",
                         "Render time and buffers scale with pixel count.",
                         "Render at 4K unless the destination needs more.", ["render", "memory"], None))
    if len(d["objects"]) > 5000:
        F.append(Finding("scene.objects", "Scene", "warning", "Very many objects",
                         f"{len(d['objects']):,} objects in the scene.",
                         "Object count slows the outliner, depsgraph and scene sync even for simple meshes.",
                         "Merge static objects or use collection instances.", ["viewport"], len(d["objects"])))
    cams = d.get("cameras") or []
    if not cams and not any(o["type"] == "CAMERA" for o in d["objects"]):
        F.append(Finding("scene.nocam", "Scene", "warning", "No camera in scene",
                         f"The scene “{d.get('scene', '')}” has no camera.", "Renders will fail.",
                         "Add a camera and set it as active.", ["quality"], None))
    elif cams and not d.get("active_camera", "x") and not any(c.get("active") or c.get("marker") for c in cams):
        F.append(Finding("scene.camunset", "Scene", "info", "No camera is set as the active camera",
                         f"The scene has {len(cams)} camera(s) but none is set as the scene camera.",
                         "F12 renders need a scene camera.",
                         "Select the camera and press Ctrl+Numpad 0 (or set it in Scene Properties › Camera).",
                         ["quality"], None))

    if not [f for f in F if f.severity in ("critical", "warning")]:
        F.append(Finding("ok", "Summary", "good", "No major performance problems found",
                         "Geometry, textures and render settings are within sensible limits for your hardware.",
                         "", "", [], None))

    mem = estimate_memory(d)
    bottleneck = classify_bottleneck(d, mem, hw)
    if bottleneck["primary"] == "vram":
        F.insert(0, Finding("hw.vram", "Hardware", "warning", "Scene may not fit entirely in GPU memory (VRAM)",
                            f"Estimated GPU render memory: about {bottleneck['vram_estimate_gb']:.1f} GB "
                            f"(textures the render uses, each distinct mesh once, render buffers); "
                            f"{bottleneck['gpu']} has {bottleneck['vram_gb']:.0f} GB.",
                            "Whatever doesn't fit is kept in system memory, which makes GPU renders slower. It's an "
                            "estimate from the scene data, so if your renders are running fine you can ignore it.",
                            "Apply the texture and geometry fixes below to make renders faster and safer.",
                            ["vram", "render"], bottleneck["memory_estimate_gb"]))
    elif bottleneck["primary"] == "ram":
        F.insert(0, Finding("hw.ram", "Hardware", "warning", "Scene is large for system memory (RAM)",
                            f"Blender needs about {bottleneck['ram_estimate_gb']:.1f} GB of RAM for this scene while "
                            f"rendering; this PC has {bottleneck['ram_gb']:.0f} GB.",
                            "Swapping to disk makes the viewport and renders stall.",
                            "Reduce geometry and textures, close other applications, or add RAM.",
                            ["memory"], bottleneck["ram_estimate_gb"]))
    F = [f for f in F if f.id != "ok"] if any(f.severity in ("critical", "warning") for f in F) else F
    summary = [
        {"label": "Objects", "value": fmt_num(t["objects"]),
         "sub": f"{len(lights)} light{'' if len(lights) == 1 else 's'}"},
        {"label": "Triangles", "value": fmt_num(tris),
         "sub": f"{fmt_num(geo['scene'])} with all copies" if geo["scene"] > tris * 1.2 else ""},
        {"label": "Materials", "value": str(len(d["materials"]))},
        {"label": "Textures", "value": str(len(imgs)), "sub": fmt_bytes(tex_mem)},
        {"label": "Engine", "value": "Cycles" if cycles else "EEVEE" if "EEVEE" in engine else engine.title(),
         "sub": f"{r.get('samples')} spp" if r.get("samples") else ""},
        {"label": "Resolution", "value": f"{int(r['res_x'] * pct / 100)}×{int(r['res_y'] * pct / 100)}"},
        {"label": "Graphics memory (VRAM)", "value": f"{mem['gpu_total'] / GB:.1f} GB",
         "sub": f"needed, of your {bottleneck['vram_gb']:.0f} GB" if bottleneck.get("vram_gb") else "needed (estimate)"},
        {"label": "PC memory (RAM)", "value": f"{mem['ram_total'] / GB:.1f} GB",
         "sub": f"needed, of your {bottleneck['ram_gb']:.0f} GB" if bottleneck.get("ram_gb") else "needed (estimate)"},
    ]
    return F, bottleneck, summary


def enhance(d: dict, preview_stats: dict | None = None) -> list[Finding]:
    E: list[Finding] = []
    r = d["render"]
    lights = [o for o in d["objects"] if o["type"] == "LIGHT"]
    cams = d.get("cameras") or []
    active = next((c for c in cams if c["active"]), cams[0] if cams else None)

    def add(i, cat, title, detail, why, rec, sev="info"):
        E.append(Finding(i, cat, sev, title, detail, why, rec, ["quality"], workspace="enhance"))

    vt = (r.get("view_transform") or "")
    if vt == "Standard":
        add("cm.standard", "Colour", "Standard view transform clips highlights",
            "Colour management uses the 'Standard' view transform.",
            "Standard maps scene light linearly to the display, so bright areas clip to flat white and "
            "saturated lights skew in hue. Filmic/AgX roll highlights off like film.",
            "Switch to AgX (Blender 4+) or Filmic, then adjust exposure to taste.", "warning")
    if not lights and not d["world"].get("hdri"):
        add("light.none", "Lighting", "No dedicated lighting",
            "The scene has no lights and no HDRI environment.",
            "Lighting from a flat world colour produces low contrast, shapeless images.",
            "Add an HDRI or a three-point setup: key, fill (about a quarter of the key's power) and a rim light behind the subject.", "warning")
    elif len(lights) == 1 and not d["world"].get("hdri"):
        add("light.single", "Lighting", "Single light source",
            "Only one light illuminates the scene.",
            "A single light gives strong shape but leaves shadow sides fully black, which can feel harsh.",
            "Add a soft fill opposite the key at 20–35% of its power, or a rim light to separate the subject.")
    if len(lights) >= 2:
        energies = sorted([(o["light"]["energy"], o["name"]) for o in lights if o.get("light")], reverse=True)
        if energies and energies[0][0] > 0 and len(energies) > 1 and energies[1][0] / energies[0][0] > 0.85:
            add("light.flat", "Lighting", "Lights are nearly equal in power",
                f"{energies[0][1]} and {energies[1][1]} have almost the same strength.",
                "Equal key and fill flatten form; cinematic lighting relies on a clear key-to-fill ratio.",
                "Lower the fill so the ratio is around 3:1 to 4:1 for drama, 2:1 for soft looks.")
        hard = [o for o in lights if o.get("light") and o["light"]["type"] in ("POINT", "SPOT", "AREA")
                and (o["light"]["shadow_soft_size"] or 0) < 0.05]
        if len(hard) >= 2:
            add("light.hard", "Lighting", "Very hard shadows",
                f"{len(hard)} lights have a radius/size near zero.",
                "Tiny light sources make razor-sharp shadows, which look CG unless intentional.",
                "Increase light radius/size for softer, more natural shadow falloff.")
    if active:
        if active["lens"] < 20:
            add("cam.wide", "Camera", "Ultra-wide lens distortion",
                f"Active camera uses a {active['lens']:.0f} mm lens.",
                "Below ~20 mm, perspective stretches objects near the frame edges.",
                "Use 24–35 mm for environments and 50–85 mm for subjects/products.")
        elif active["lens"] > 150:
            add("cam.tele", "Camera", "Very long lens",
                f"Active camera uses a {active['lens']:.0f} mm lens.",
                "Extreme telephoto flattens depth and can make scenes feel distant.",
                "Confirm this compression is intentional.")
        if not active["dof"] and 35 <= active["lens"] <= 135:
            add("cam.dof", "Camera", "Depth of field is off",
                "The camera renders everything in perfect focus.",
                "Subtle depth of field directs attention and adds a photographic, cinematic quality.",
                "Enable DOF with a focus object on your subject and f/2.8–f/5.6.")
        roll = abs(active["rotation"][1]) if len(active["rotation"]) > 1 else 0
        if 0.01 < roll < 0.05:
            add("cam.roll", "Composition", "Slight unintended camera roll",
                f"The camera is rolled by {roll * 57.3:.1f}°.",
                "A small tilt reads as a mistake; a deliberate Dutch angle is usually 10°+.",
                "Level the horizon or commit to a clear tilt.")
    elif not any(o["type"] == "CAMERA" for o in d["objects"]):
        add("cam.none", "Camera", "No camera to frame the shot", "There is no camera.",
            "Composition can't be evaluated without a framing camera.", "Add and frame a camera.", "warning")
    if not d["world"].get("volume") and not any(m["volume"] for m in d["materials"]) and len(d["objects"]) > 30:
        add("atmo.none", "Atmosphere", "No atmospheric depth",
            "No volumetrics or mist were detected in a fairly large scene.",
            "Aerial perspective separates foreground from background and adds depth.",
            "Try a mist pass in the compositor (cheap) or a low-density volume (expensive).")
    if r["engine"] == "CYCLES" and not r.get("denoise") and (r.get("samples") or 0) < 256:
        add("q.noise", "Quality", "Likely visible noise",
            f"{r.get('samples')} samples without denoising.", "Noise reads as low quality.",
            "Enable denoising.")
    if r.get("exposure", 0) and abs(r["exposure"]) > 2:
        add("cm.exposure", "Colour", "Large exposure compensation",
            f"Exposure is set to {r['exposure']:+.1f} stops.",
            "Strong exposure offsets often hide unbalanced light intensities.",
            "Fix light strengths instead and keep exposure near 0.")

    if preview_stats:
        E.extend(preview_findings(preview_stats))
    return E


def preview_findings(p: dict) -> list[Finding]:
    """Visual inspection of a rendered preview (Scene Doctor)."""
    out = []

    def add(i, cat, title, detail, why, rec, sev="info"):
        out.append(Finding(i, cat, sev, title, detail, why, rec, ["quality"], workspace="enhance"))

    if p["clip_high"] > 0.04:
        add("pv.clip_hi", "Exposure", "Blown highlights",
            f"{p['clip_high'] * 100:.1f}% of pixels are pure white.",
            "Clipped areas lose all detail and look digital.",
            "Lower key light strength or exposure, or use AgX/Filmic.", "warning")
    if p["clip_low"] > 0.15:
        add("pv.clip_lo", "Exposure", "Crushed shadows",
            f"{p['clip_low'] * 100:.1f}% of pixels are pure black.",
            "Large areas of pure black hide form and texture.",
            "Add fill or bounce light, or lift the world strength slightly.")
    if p["mean"] < 0.18:
        add("pv.dark", "Exposure", "Image reads very dark",
            f"Average brightness is {p['mean'] * 100:.0f}%.", "Moody is fine, but subjects may get lost.",
            "Check that the subject has enough key light.")
    if p["mean"] > 0.72:
        add("pv.bright", "Exposure", "Image reads very bright",
            f"Average brightness is {p['mean'] * 100:.0f}%.", "Bright, low-contrast images look washed out.",
            "Reduce exposure or world strength.")
    if p["contrast"] < 0.14:
        add("pv.flat", "Contrast", "Low contrast",
            f"Tonal spread is narrow (σ = {p['contrast']:.2f}).",
            "Flat tonality weakens depth and visual hierarchy.",
            "Strengthen the key-to-fill ratio or apply a 'High Contrast' look.", "warning")
    if p["cast_strength"] > 0.08:
        add("pv.cast", "Colour", f"Overall {p['cast']} colour cast",
            f"The image is biased towards {p['cast']}.",
            "An unintended cast makes whites and skin look off.",
            "Neutralise the world colour or balance warm and cool lights deliberately.")
    if p["saturation"] < 0.08:
        add("pv.desat", "Colour", "Very low saturation", "Colours are close to greyscale.",
            "Unless stylised, low saturation can feel lifeless.", "Introduce a colour accent in lights or materials.")
    if p["center_weight"] > 0.62:
        add("pv.center", "Composition", "Detail concentrated in the centre",
            "Most visual detail sits in the centre of the frame.",
            "Centred compositions are stable but static.",
            "Try placing the subject on a rule-of-thirds intersection.")
    if p["thirds_weight"] > 0.45:
        add("pv.thirds", "Composition", "Strong thirds composition",
            "Visual detail aligns with rule-of-thirds intersections.", "", "Keep it.", "good")
    return out
