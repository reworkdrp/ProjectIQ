"""Hardware-aware prioritisation, slowdown predictions and render-setting recommendations.

Everything here is derived from the analysis report and the hardware profile — no rendering, no AI. Each
prediction says whether it rests on measured data or on an estimate.
"""
from __future__ import annotations

from .findings import LEVEL_WEIGHT, finding_level, fmt_bytes, fmt_num
from .hardware import primary_gpu

GB = 1024 ** 3

# which finding impacts matter most for each bottleneck
_BOOST = {"vram": {"vram": 1.9, "memory": 1.6}, "ram": {"memory": 1.8}, "compute": {"render": 1.6},
          "decode": {"playback": 1.8}, "effects": {"render": 1.5, "playback": 1.5}, "storage": {"playback": 1.7},
          "balanced": {}}


def _hw(report: dict) -> dict:
    return report.get("hardware") or {}


def prioritise(report: dict, limit: int = 8) -> list[dict]:
    """Findings ranked for this project on this PC: severity × relevance to the actual bottleneck."""
    b = report.get("bottleneck") or {}
    primary = b.get("primary", "balanced")
    boost = _BOOST.get(primary, {})
    hw = _hw(report)
    gpu = primary_gpu(hw) if hw.get("gpus") else None
    vram = (gpu or {}).get("vram_gb") or 0
    out = []
    for f in report.get("findings", []):
        if f.get("severity") == "good":
            continue
        lv = finding_level(f)
        base = LEVEL_WEIGHT.get(lv, 0) or 0.5
        factor = max([boost.get(i, 1.0) for i in f.get("impact") or []] or [1.0])
        reasons = []
        if factor > 1:
            reasons.append({"vram": "your scene is limited by GPU memory", "ram": "your scene is limited by system RAM",
                            "compute": "render time is compute-bound on this PC",
                            "decode": "playback is limited by decoding", "effects": "effects processing dominates",
                            "storage": "media is on a slow drive"}.get(primary, ""))
        if "vram" in (f.get("impact") or []) and vram and vram < 8:
            factor *= 1.3
            reasons.append(f"your GPU has {vram:.0f} GB of VRAM")
        if f.get("id") == "render.device" and gpu:
            factor *= 1.4
            reasons.append(f"{gpu['name']} is idle while rendering on the CPU")
        if lv == "critical":
            reasons.insert(0, "critical: the output is wrong or fails until this is fixed")
        if f.get("fix"):
            factor *= 1.1
            reasons.append("ProjectIQ can apply a safe fix")
        out.append({"finding": f, "level": lv, "score": round(base * factor, 2),
                    "why_first": "; ".join(r for r in reasons if r) or (
                        "critical: the output is wrong or fails until this is fixed" if lv == "critical"
                        else "highest severity among the remaining issues")})
    # critical issues (wrong output, missing files, out-of-memory) always come first
    out.sort(key=lambda x: (x["level"] != "critical", -x["score"]))
    return out[:limit]


def _risk(ratio: float, med: float, high: float) -> str:
    return "High" if ratio >= high else "Medium" if ratio >= med else "Low"


def predict_slowdowns(report: dict) -> list[dict]:
    """Where and when the user will feel slowdowns. risk: Low | Medium | High; basis: measured | estimate."""
    app = report["app"]
    s = report.get("stats") or {}
    b = report.get("bottleneck") or {}
    hw = _hw(report)
    gpu = primary_gpu(hw) if hw.get("gpus") else None
    vram = (gpu or {}).get("vram_gb") or 0
    ram = hw.get("ram_gb") or 0
    out: list[dict] = []

    def add(area, risk, when, why, basis):
        out.append({"area": area, "risk": risk, "when": when, "why": why, "basis": basis})

    if app == "blender":
        t = s.get("totals") or {}
        r = s.get("render") or {}
        vneed = b.get("vram_estimate_gb") or b.get("memory_estimate_gb") or 0
        rneed = b.get("ram_estimate_gb") or (b.get("memory_estimate_gb") or 0) * 1.6   # older reports
        if vram and r.get("device") == "GPU":
            add("GPU memory (VRAM)", _risk(vneed / vram, 0.6, 0.9), "Final renders, especially with denoising",
                f"About {vneed:.1f} GB of graphics memory needed vs {vram:.0f} GB on {gpu['name']}.", "estimate")
        if ram:
            add("System memory (RAM)", _risk(rneed / ram, 0.6, 0.85), "Opening the file, viewport and renders",
                f"About {rneed:.1f} GB of RAM needed while rendering vs {ram:.0f} GB in this PC.", "estimate")
        tris = t.get("tris_evaluated", 0)
        add("Viewport", _risk(tris, 5e6, 20e6), "Orbiting, editing and playback in the viewport",
            f"{fmt_num(tris)} triangles after modifiers.", "measured")
        uniq = min(tris, t.get("tris_unique") or tris)
        add("Scene preparation", _risk(uniq, 10e6, 30e6), "'Synchronising objects' / BVH build before each render",
            f"Acceleration structures scale with {fmt_num(uniq)} different triangles.", "measured")
        frames = max(1, (r.get("frame_end") or 1) - (r.get("frame_start") or 1) + 1)
        cost = b.get("cost_index") or 0
        level = b.get("cost_level", "")
        anim = frames > 1
        rr = cost * (frames if anim else 1)
        add("Render time", _risk(rr, 6 if not anim else 150, 20 if not anim else 600),
            f"{'Rendering the ' + str(frames) + '-frame animation' if anim else 'Final still render'}",
            f"Relative per-frame cost {cost:g} ({level}); samples {r.get('samples')}, bounces "
            f"{r.get('max_bounces', '—')}.", "estimate")
        if str(r.get("engine", "")).startswith("BLENDER_EEVEE"):
            nodes = sum(m.get("nodes", 0) for m in s.get("materials") or [])
            add("Shader compilation", _risk(nodes, 300, 900), "First viewport switch to Material/Rendered view",
                f"{nodes} shader nodes across {len(s.get('materials') or [])} materials.", "measured")
        tex = sum(i.get("memory_bytes", 0) for i in s.get("images") or [] if i.get("users"))
        if vram:
            add("Texture loading", _risk(tex / GB / vram, 0.3, 0.6), "Start of every render and material preview",
                f"{fmt_bytes(tex)} of uncompressed textures vs {vram:.0f} GB VRAM.", "estimate")
    elif app == "resolve":
        codecs = s.get("codecs") or {}
        heavy = [c for c in codecs if "Long-GOP" in c or c in ("AV1", "VP9")]
        prox = (s.get("proxies", 0) or 0) + (s.get("optimized_media", 0) or 0)
        add("Timeline playback", "High" if heavy and not prox else "Medium" if heavy else "Low",
            "Scrubbing, reverse play and multicam", f"Codecs: {', '.join(codecs) or 'unknown'}; proxies "
            f"{'found' if prox else 'not found'}.", "measured")
        fx = (s.get("noise_reduction", 0) or 0) * 3 + (s.get("fusion_comps", 0) or 0) + (s.get("ofx_effects", 0) or 0) / 4
        add("Grading and effects", _risk(fx, 6, 20), "Playback of graded and Fusion sections",
            f"{s.get('noise_reduction', 0)} noise reduction, {s.get('fusion_comps', 0)} Fusion comps, "
            f"{s.get('ofx_effects', 0)} OFX references.", "estimate")
        add("Export", "Medium" if fx >= 6 and not s.get("render_cache") else "Low", "Deliver page render",
            "Effects re-render on export unless cached." if fx >= 6 else "Light effects load.", "estimate")
        if s.get("missing_media"):
            add("Offline media", "High", "Opening the project and rendering",
                f"{len(s['missing_media'])} media file(s) are offline.", "measured")
    else:
        exp = s.get("expensive_effects") or []
        cost = sum(e.get("cost", 0) * e.get("count", 0) for e in exp)
        add("RAM preview", _risk((s.get("bit_depth") or 8) / 8 * 3840 * 2160 * 4 / GB * 200 / max(ram, 1), 0.4, 0.8),
            "Previewing compositions", f"{s.get('bit_depth') or 'unknown'} bpc project; {ram:.0f} GB RAM.", "estimate")
        add("Render", _risk(cost, 20, 60), "Render queue / Media Encoder",
            f"Expensive effects weight {cost}.", "estimate")
        add("Expressions", _risk(s.get("expressions", 0) or 0, 80, 250), "Scrubbing and multi-frame rendering",
            f"About {s.get('expressions', 0)} expressions.", "estimate")
    order = {"High": 0, "Medium": 1, "Low": 2}
    out.sort(key=lambda x: order[x["risk"]])
    return out


def render_recommendations(report: dict) -> list[dict]:
    """Blender render-setting advice for this scene and this PC: setting, current, recommended, why, fix kind."""
    if report["app"] != "blender":
        return []
    s = report.get("stats") or {}
    r = s.get("render") or {}
    hw = _hw(report)
    gpu = primary_gpu(hw) if hw.get("gpus") else None
    vram = (gpu or {}).get("vram_gb") or 0
    mats = s.get("materials") or []
    glass = any(m.get("transmission") for m in mats)
    volume = any(m.get("volume") for m in mats) or (s.get("world") or {}).get("volume")
    lights = [o for o in s.get("objects") or [] if o.get("type") == "LIGHT"]
    frames = max(1, (r.get("frame_end") or 1) - (r.get("frame_start") or 1) + 1)
    out = []

    def add(setting, current, rec, why, fix=None):
        if str(current) != str(rec):
            out.append({"setting": setting, "current": str(current), "recommended": str(rec), "why": why, "fix": fix})

    if r.get("engine") != "CYCLES":
        return out
    if gpu and (gpu.get("cuda") or gpu.get("vendor") in ("AMD", "Intel")) and r.get("device") == "CPU":
        add("Device", "CPU", "GPU Compute", f"{gpu['name']} is usually several times faster than the CPU in Cycles.")
    s_ = r.get("samples") or 0
    if s_ > 1024 or (s_ > 512 and not r.get("adaptive")):
        add("Render samples", s_, 512 if s_ > 1024 else s_, "With adaptive sampling and denoising, 256–512 samples "
            "are enough for most stills.", "render_settings")
    add("Adaptive sampling", "On" if r.get("adaptive") else "Off", "On",
        "Stops sampling pixels that are already clean.", "render_settings")
    add("Denoising", "On" if r.get("denoise") else "Off", "On",
        "OpenImageDenoise (or OptiX on NVIDIA) removes residual noise.", "render_settings")
    mb = r.get("max_bounces") or 0
    if mb > 12:
        add("Max bounces", mb, 12, "Light rarely contributes after 12 bounces.", "render_settings")
    if not glass and (r.get("transmission_bounces") or 0) > 4:
        add("Transmission bounces", r.get("transmission_bounces"), 4, "No glass or transmissive materials found.")
    if not volume and (r.get("volume_bounces") or 0) > 0:
        add("Volume bounces", r.get("volume_bounces"), 0, "No volumes in the scene.", "render_settings")
    elif volume and (r.get("volume_bounces") or 0) > 1:
        add("Volume bounces", r.get("volume_bounces"), 1, "Multi-scatter beyond 1 bounce costs a lot for little "
            "visible change.", "render_settings")
    if (r.get("caustics_reflective") or r.get("caustics_refractive")) and not glass:
        add("Caustics", "On", "Off", "No glass found, so caustics only add noise.", "render_settings")
    if len(lights) > 8 and r.get("light_tree") is False:
        add("Light tree", "Off", "On", f"{len(lights)} lights: the light tree samples the important ones.")
    if frames > 1 and not r.get("persistent_data"):
        add("Persistent data", "Off", "On", f"Keeps scene data between the {frames} frames of the animation.",
            "render_settings")
    tex_big = [i for i in s.get("images") or [] if max(i.get("width", 0), i.get("height", 0)) > 4096]
    if vram and vram <= 8 and tex_big:
        add("Simplify › Texture limit", "No limit", "4096 px", f"{len(tex_big)} texture(s) above 4K on a {vram:.0f} GB "
            "GPU.", "downscale_textures")
    return out
