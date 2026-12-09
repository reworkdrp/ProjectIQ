"""Rule engine for Unreal Engine 5 projects (data from integrations/unreal/analyze_uproject.py)."""
from __future__ import annotations

from .findings import Finding, fmt_bytes, fmt_num
from .hardware import primary_gpu

GB = 1024 ** 3
RENDERER = "/Script/Engine.RendererSettings"


def _on(v) -> bool | None:
    if v is None:
        return None
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def lumen_on(rs: dict) -> bool:
    # UE5 default for new projects is Lumen (1); an unset value on a 5.x project means Lumen
    return str(rs.get("r.DynamicGlobalIlluminationMethod") or "1").strip() == "1"


def pool_target(vram_gb: float) -> int:
    """A texture streaming pool that fits the card: about half of VRAM, leaving room for Lumen, VSM and Nanite."""
    if vram_gb <= 0:
        return 1000
    return int(max(800, min(8000, vram_gb * 1024 * 0.45)) // 100 * 100)


def analyse(d: dict, hw: dict) -> tuple[list[Finding], dict, list[dict]]:
    F: list[Finding] = []
    gpu = primary_gpu(hw) or {}
    vram = float(gpu.get("vram_gb") or 0)
    ram = float(hw.get("ram_gb") or 0)
    rs = d.get("renderer") or {}
    c = d.get("content") or {}
    caches = d.get("caches") or {}
    log = (d.get("log") or {}).get("hits") or {}
    lumen = lumen_on(rs)
    hwrt = _on(rs.get("r.Lumen.HardwareRayTracing")) and _on(rs.get("r.RayTracing"))
    vsm = _on(rs.get("r.Shadow.Virtual.Enable"))
    vsm = True if vsm is None else vsm

    # ---- texture streaming pool
    pool = rs.get("r.Streaming.PoolSize")
    target = pool_target(vram)
    pool_val = int(float(pool)) if pool not in (None, "") else None
    if log.get("streaming_pool") or (pool_val is not None and vram and pool_val > vram * 1024 * 0.7):
        F.append(Finding("ue.pool", "Textures", "warning", "Texture streaming pool doesn't fit your GPU",
                         ("The editor log reports the texture streaming pool going over budget. " if
                          log.get("streaming_pool") else "") +
                         (f"Pool is set to {pool_val} MB" if pool_val is not None else "The pool uses the default") +
                         (f" on a {vram:.0f} GB card." if vram else "."),
                         "When the pool is over budget, textures drop to blurry mips; when it's too large for the "
                         "card, VRAM runs out and the editor stutters or crashes.",
                         f"Set r.Streaming.PoolSize to {target} MB (about 45% of your VRAM).",
                         ["vram", "quality"], pool_val,
                         fix={"kind": "ue_cvars", "label": f"Texture streaming pool → {target} MB",
                              "params": {"cvars": {"r.Streaming.PoolSize": str(target)}},
                              "preserves": "Textures stay full quality; only how much VRAM they may use changes.",
                              "default": True}))

    # ---- Lumen needs distance fields (software tracing)
    df = _on(rs.get("r.GenerateMeshDistanceFields"))
    if lumen and df is False and not hwrt:
        F.append(Finding("ue.df", "Lighting", "critical", "Lumen is on but mesh distance fields are off",
                         "r.GenerateMeshDistanceFields is disabled while software Lumen is used.",
                         "Software Lumen traces mesh distance fields. Without them indirect light and reflections "
                         "fall back to the coarse global field and look blotchy or leak.",
                         "Enable Generate Mesh Distance Fields (Project Settings › Rendering › Software Ray "
                         "Tracing).", ["quality"], None,
                         fix={"kind": "ue_cvars", "label": "Enable mesh distance fields for Lumen",
                              "params": {"cvars": {"r.GenerateMeshDistanceFields": "True"}},
                              "preserves": "Fixes Lumen lighting; the editor rebuilds distance fields once.",
                              "default": True}))

    # ---- hardware RT on small cards
    if hwrt and vram and vram < 8:
        F.append(Finding("ue.hwrt", "Lighting", "warning", "Hardware ray-traced Lumen on a small GPU",
                         f"Lumen uses hardware ray tracing on a {vram:.0f} GB {gpu.get('name', 'GPU')}.",
                         "Hardware Lumen needs ray-tracing acceleration structures in VRAM; below 8 GB it often "
                         "drops frames or runs out of memory.",
                         "Use software Lumen (r.Lumen.HardwareRayTracing 0). Quality is close for most scenes.",
                         ["vram", "viewport"], vram,
                         fix={"kind": "ue_cvars", "label": "Use software Lumen (keeps Lumen GI & reflections)",
                              "params": {"cvars": {"r.Lumen.HardwareRayTracing": "False",
                                                   "r.GenerateMeshDistanceFields": "True"}},
                              "preserves": "Lumen stays on; reflections may be slightly less sharp on mirrors.",
                              "default": False}))
    if vsm and vram and vram < 6:
        F.append(Finding("ue.vsm", "Lighting", "warning", "Virtual Shadow Maps on a small GPU",
                         f"Virtual Shadow Maps are on with {vram:.0f} GB of VRAM.",
                         "VSM keeps a large page pool in VRAM; on 4–6 GB cards it competes with textures.",
                         "Keep VSM for final renders; for editing, lower r.Shadow.Virtual.MaxPhysicalPages or use "
                         "shadow maps.", ["vram"], vram))

    # ---- caches
    ddc = caches.get("DerivedDataCache", 0)
    inter = caches.get("Intermediate", 0)
    saved = d.get("saved") or {}
    junk = ddc + inter + saved.get("Crashes", 0) + saved.get("ShaderDebugInfo", 0) + saved.get("StagedBuilds", 0)
    if junk > 4 * GB:
        F.append(Finding("ue.caches", "Storage", "warning" if junk > 15 * GB else "info",
                         f"{fmt_bytes(junk)} of regenerable cache in the project",
                         ", ".join(f"{k} {fmt_bytes(v)}" for k, v in
                                   (("DerivedDataCache", ddc), ("Intermediate", inter),
                                    ("Crashes", saved.get("Crashes", 0)),
                                    ("ShaderDebugInfo", saved.get("ShaderDebugInfo", 0)),
                                    ("StagedBuilds", saved.get("StagedBuilds", 0))) if v) + ".",
                         "These folders are rebuilt by the editor. A bloated or corrupt DDC slows loading, and they "
                         "make backups and sharing huge.",
                         "Delete them (the next editor start recompiles shaders once).", ["memory"], junk,
                         fix={"kind": "ue_clean", "label": f"Clear {fmt_bytes(junk)} of regenerable caches",
                              "params": {"dirs": ["DerivedDataCache", "Intermediate", "Saved/Crashes",
                                                  "Saved/ShaderDebugInfo", "Saved/StagedBuilds"]},
                              "preserves": "No assets, maps or settings are touched. The first editor start "
                                           "afterwards compiles shaders again.",
                              "default": False}))

    # ---- raw source files inside Content
    if c.get("raw_count", 0) >= 5:
        F.append(Finding("ue.raw", "Content", "warning" if c.get("raw_bytes", 0) > 2 * GB else "info",
                         f"{c['raw_count']} raw source files inside Content",
                         f"{fmt_bytes(c.get('raw_bytes', 0))} of FBX/PNG/PSD/WAV/… files sit in Content (e.g. "
                         f"{', '.join(r['path'] for r in c.get('raw_files', [])[:3])}).",
                         "Unreal only uses imported .uasset files. Raw sources in Content get scanned by the asset "
                         "registry, bloat source control and can be imported twice by accident.",
                         "Move source files to a folder outside Content (e.g. <Project>/SourceArt).",
                         ["memory"], c["raw_count"],
                         fix={"kind": "ue_move_raw", "label": "Move raw source files to SourceArt (outside Content)",
                              "params": {"files": [r["path"] for r in c.get("raw_files", [])]},
                              "preserves": "Imported assets don't reference these files; reimport paths still "
                                           "work from the new folder.",
                              "default": False}))

    # ---- huge assets
    big = c.get("big_assets") or []
    if big:
        F.append(Finding("ue.big", "Content", "warning", f"{len(big)} very large asset(s)",
                         ", ".join(f"{b['path']} ({fmt_bytes(b['bytes'])})" for b in big[:4]) + ".",
                         "Assets over 150 MB are usually uncompressed textures or meshes without Nanite; they load "
                         "slowly and use lots of memory.",
                         "Enable Nanite on large static meshes and set texture Maximum Texture Size / compression.",
                         ["memory", "vram"], len(big)))

    # ---- shaders / crashes from the log
    if log.get("out_of_memory"):
        F.append(Finding("ue.oom", "Stability", "critical", "The editor ran out of memory",
                         f"The latest log has {log['out_of_memory']} out-of-memory / device-removed error(s).",
                         "Usually VRAM: too many high-res textures, VSM and hardware ray tracing at once.",
                         "Apply the streaming-pool fix, use software Lumen, and close other GPU apps.", ["vram"],
                         log["out_of_memory"]))
    if log.get("missing_asset", 0) >= 5:
        F.append(Finding("ue.missing", "Dependencies", "warning", "Assets failed to load",
                         f"{log['missing_asset']} load failures in the latest log.",
                         "Missing references render as default materials or empty actors.",
                         "Right-click Content › Fix Up Redirectors in Folder, then resave the affected maps.",
                         ["quality"], log["missing_asset"]))
    heavy = d.get("heavy_plugins") or []
    if len(heavy) >= 4:
        F.append(Finding("ue.plugins", "Project", "info", f"{len(heavy)} heavy plugins enabled",
                         ", ".join(heavy) + ".",
                         "Each plugin adds load time, shaders and memory even when unused.",
                         "Disable the ones this project doesn't use (Edit › Plugins).", ["memory"], len(heavy)))
    if ram and ram < 32 and c.get("bytes", 0) > 50 * GB:
        F.append(Finding("ue.ram", "Hardware", "warning", "Large project for your RAM",
                         f"{fmt_bytes(c['bytes'])} of content with {ram:.0f} GB RAM.",
                         "Opening big levels with World Partition off can exceed RAM and swap to disk.",
                         "Use World Partition / level streaming and unload unused cells.", ["memory"], ram))
    if not [f for f in F if f.severity in ("critical", "warning")]:
        F.append(Finding("ok", "Summary", "good", "No major performance problems found",
                         "Rendering settings, caches and content look reasonable for your PC.", "", "", []))

    primary = ("vram" if any(f.id in ("ue.pool", "ue.hwrt", "ue.vsm", "ue.oom") for f in F) else
               "storage" if any(f.id in ("ue.caches", "ue.raw", "ue.big") for f in F) else "balanced")
    bottleneck = {"primary": primary, "gpu": gpu.get("name"), "vram_gb": vram, "ram_gb": ram,
                  "verdicts": {"vram": ["GPU memory is the likely limiter (textures, Lumen and shadows)."],
                               "storage": ["Project size and caches are the main drag on loading and sharing."],
                               "balanced": ["No dominant bottleneck detected."]}[primary],
                  "note": "From project settings, content and the latest editor log — not a benchmark."}
    summary = [
        {"label": "Engine", "value": d.get("engine") or "—"},
        {"label": "Maps", "value": str(c.get("maps", 0))},
        {"label": "Assets", "value": fmt_num(c.get("assets", 0))},
        {"label": "Content", "value": fmt_bytes(c.get("bytes", 0))},
        {"label": "GI", "value": "Lumen" + (" (HW RT)" if hwrt else "") if lumen else "Baked / none"},
        {"label": "Shadows", "value": "Virtual Shadow Maps" if vsm else "Shadow maps"},
        {"label": "Caches", "value": fmt_bytes(sum(caches.values()))},
        {"label": "Plugins", "value": str(len(d.get("plugins_enabled") or []))},
    ]
    return F, bottleneck, summary


def enhance(d: dict) -> list[Finding]:
    E = []
    rs = d.get("renderer") or {}

    def add(i, cat, title, detail, why, rec, sev="info", fix=None):
        E.append(Finding(i, cat, sev, title, detail, why, rec, ["quality"], workspace="enhance", fix=fix))

    if not lumen_on(rs):
        add("ue.e.lumen", "Lighting", "Dynamic GI is off",
            "The project doesn't use Lumen global illumination.",
            "Without GI, light doesn't bounce: interiors look flat and dark unless lighting is baked.",
            "Project Settings › Rendering › Dynamic Global Illumination Method › Lumen (or bake with GPU Lightmass).")
    aa = str(rs.get("r.AntiAliasingMethod") or "4")
    if aa in ("0", "1"):
        add("ue.e.aa", "Image", "Weak anti-aliasing",
            "Anti-aliasing is off or FXAA.", "Edges shimmer and fine detail crawls in motion.",
            "Use TSR (r.AntiAliasingMethod 4) for the cleanest image.",
            fix={"kind": "ue_cvars", "label": "Use TSR anti-aliasing", "params": {"cvars": {"r.AntiAliasingMethod": "4"}}})
    if _on(rs.get("r.DefaultFeature.MotionBlur")) is False:
        add("ue.e.mb", "Motion", "Motion blur is off by default",
            "r.DefaultFeature.MotionBlur is disabled.", "Camera moves in cinematics look stroboscopic.",
            "Enable it for cinematics (or per post-process volume).")
    if _on(rs.get("r.DefaultFeature.AutoExposure")) is not False:
        add("ue.e.exposure", "Exposure", "Auto exposure drifts between shots",
            "Auto exposure is on (the default).",
            "Eye adaptation changes brightness as the camera moves, which breaks shot-to-shot consistency.",
            "In your post-process volume use Manual metering with a fixed Exposure Compensation for cinematics.")
    if not d.get("sequences"):
        add("ue.e.seq", "Cinematics", "No Level Sequences found",
            "ProjectIQ didn't find any Level Sequence assets.", "Renders and the render queue need a sequence.",
            "Cinematics › Add Level Sequence, then add your camera.")
    return E
