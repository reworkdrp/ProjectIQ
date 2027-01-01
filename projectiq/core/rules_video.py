"""Rule engines for DaVinci Resolve and After Effects data."""
from __future__ import annotations

from .findings import Finding, fmt_bytes, fmt_num
from .hardware import drive_for, is_slow_drive, primary_gpu

GB = 1024 ** 3
LONG_GOP = ("Long-GOP H.264", "Long-GOP H.265/HEVC", "AV1", "VP9")
RAW = ("RED RAW", "Blackmagic RAW", "ARRIRAW")


def _max_res(resolutions: dict) -> tuple[int, int]:
    best = (0, 0)
    for k in resolutions:
        try:
            w, h = (int(x) for x in k.replace("x", "×").split("×")[:2])
        except ValueError:
            continue
        if w * h > best[0] * best[1]:
            best = (w, h)
    return best


def storage_check(paths: list[str], missing: list[str], hw: dict, fid: str, what: str) -> Finding | None:
    """Flags media that lives on a hard disk or USB drive (only when the drive type is known)."""
    miss = set(missing or [])
    present = [p for p in paths or [] if p not in miss]
    if not present:
        return None
    slow = [p for p in present if is_slow_drive(drive_for(hw, p))]
    if len(slow) < max(1, len(present) * 0.3):
        return None
    drives = sorted({drive_for(hw, p)["mount"] for p in slow})
    kinds = sorted({"USB drive" if str(drive_for(hw, p).get("bus", "")).upper() == "USB" else "hard disk"
                    for p in slow})
    return Finding(fid, "Storage", "warning", f"{what} on a slow drive",
                   f"{len(slow)} of {len(present)} {what.lower()} file(s) are on {' and '.join(kinds)} "
                   f"{', '.join(drives)}.",
                   "Hard disks and USB drives read far slower than SSDs. With several streams or high-bitrate "
                   "media, playback waits for the disk rather than the CPU or GPU.",
                   "Move active media to an SSD, or generate proxies/optimised media on an SSD and link them.",
                   ["playback"], len(slow))


# =========================================================== DaVinci Resolve
def analyse_resolve(d: dict, hw: dict) -> tuple[list[Finding], dict, list[dict]]:
    F: list[Finding] = []
    gpu = primary_gpu(hw)
    vram = (gpu or {}).get("vram_gb") or 0
    codecs = d.get("codecs", {})
    w, h = _max_res(d.get("resolutions", {}))
    heavy_codecs = [c for c in codecs if c in LONG_GOP]
    raw_codecs = [c for c in codecs if c in RAW]
    has_proxy = (d.get("proxies", 0) + d.get("optimized_media", 0)) > 0

    if heavy_codecs and not has_proxy:
        F.append(Finding("rv.longgop", "Media", "critical" if w >= 3840 else "warning",
                         "Long-GOP footage without proxies",
                         f"Timeline media uses {', '.join(heavy_codecs)} and no proxy or optimised media was found.",
                         "H.264/H.265 store most frames as differences from other frames, so every scrub, "
                         "reverse play or cut forces the CPU/GPU to decode many frames. This is the #1 cause of "
                         "stuttering playback in Resolve.",
                         "Generate proxies (ProRes Proxy or DNxHR LB). ProjectIQ can create them without "
                         "touching your originals; Resolve then links them with 'Link Proxy Media'.",
                         ["playback"], len(heavy_codecs),
                         fix={"kind": "make_proxies", "label": "Generate edit-friendly proxies (originals untouched)",
                              "params": {"codec": "prores_proxy", "max_height": 1080},
                              "preserves": "Proxies are only used for editing; final renders still use "
                                           "the original media.", "default": True}))
    if raw_codecs:
        F.append(Finding("rv.raw", "Media", "warning" if not has_proxy else "info", "Camera RAW media",
                         f"RAW formats in use: {', '.join(raw_codecs)}.",
                         "RAW debayering is GPU-heavy; at 4K+ it can saturate mid-range GPUs.",
                         "Lower RAW decode quality to Half/Quarter for playback (Project Settings › Camera RAW) "
                         "or generate optimised media inside Resolve.", ["playback"], len(raw_codecs)))
    if w >= 5000 or (w >= 3840 and vram and vram < 8):
        F.append(Finding("rv.res", "Media", "warning", f"High-resolution source media ({w}×{h})",
                         f"Largest clip resolution is {w}×{h}" + (f"; your GPU has {vram:.0f} GB VRAM." if vram else "."),
                         "Resolve processes at timeline resolution, but decode and caching scale with source size. "
                         "Below 8 GB VRAM, 4K grading with noise reduction often hits GPU memory errors.",
                         "Edit on a 1080p timeline and switch to UHD for delivery, or use proxies.",
                         ["playback", "vram"], w))
    nr = d.get("noise_reduction", 0)
    if nr:
        F.append(Finding("rv.nr", "Effects", "warning", "Noise reduction in grades",
                         f"{nr} temporal/spatial noise-reduction instance(s) found.",
                         "Temporal NR analyses neighbouring frames and is one of the most expensive operations "
                         "in Resolve.",
                         "Place NR on the first node and enable Render Cache › Smart, or cache that node "
                         "(Node Cache) so it renders once.", ["playback", "vram"], nr,
                         fix={"kind": "resolve_checklist", "label": "Add cache steps to the optimisation guide",
                              "params": {"items": ["node_cache_nr"]}, "preserves": "Same grade, cached.",
                              "default": True}))
    fus = d.get("fusion_comps", 0)
    if fus >= 5:
        F.append(Finding("rv.fusion", "Effects", "warning" if fus > 20 else "info", "Many Fusion compositions",
                         f"{fus} Fusion composition element(s) on the timeline.",
                         "Fusion comps render on the fly during playback and are rarely real-time.",
                         "Right-click › Render in Place for finished comps, or enable Smart cache.",
                         ["playback"], fus))
    ofx = d.get("ofx_effects", 0)
    if ofx > 20:
        F.append(Finding("rv.ofx", "Effects", "info", "Heavy use of OpenFX/effects",
                         f"About {ofx} effect references found.",
                         "Blurs, glows, film grain and lens effects add per-frame GPU cost.",
                         "Cache clips with stacked effects or disable them while editing (Bypass color grades "
                         "and Fusion effects).", ["playback"], ofx))
    nodes = d.get("color_nodes", 0)
    clips = max(1, d.get("video_clips", 0))
    if nodes / clips > 12:
        F.append(Finding("rv.nodes", "Grading", "info", "Deep node trees",
                         f"{'' if d.get('source') == 'live' else 'About '}{nodes / clips:.0f} colour nodes per clip on average.",
                         "Every node is evaluated per frame; deep trees reduce real-time playback.",
                         "Consolidate correction nodes and use shared nodes or group grades.", ["playback"], nodes))
    comp = d.get("compound_clips", 0) + d.get("nested_timelines", 0)
    if comp > 10:
        F.append(Finding("rv.nested", "Timeline", "info", "Many compound clips / nested timelines",
                         f"{comp} compound or nested elements.",
                         "Nested items are re-rendered as a whole and complicate caching.",
                         "Decompose finished compound clips or render them in place.", ["playback"], comp))
    if d.get("speed_changes", 0) > 10:
        F.append(Finding("rv.retime", "Timeline", "info", "Retimed clips",
                         f"{d['speed_changes']} retime/speed elements.",
                         "Optical Flow retiming is very expensive during playback.",
                         "Use Frame Blend while editing and switch to Optical Flow for export.",
                         ["playback"], d["speed_changes"]))
    if not d.get("render_cache"):
        F.append(Finding("rv.cache", "Caching", "info", "Render cache not detected",
                         "No Smart/User render-cache configuration was detected in the project.",
                         "Smart cache automatically pre-renders effects-heavy sections in the background.",
                         "Playback › Render Cache › Smart, with the cache on a fast SSD.", ["playback"], None,
                         fix={"kind": "resolve_checklist", "label": "Add Smart Cache setup to the optimisation guide",
                              "params": {"items": ["smart_cache"]}, "preserves": "No visual change.",
                              "default": True}))
    missing = d.get("missing_media") or []
    slow = storage_check(d.get("media_files") or [], missing, hw, "rv.storage", "Media")
    if slow:
        F.append(slow)
    if missing:
        F.append(Finding("rv.missing", "Dependencies", "critical", f"{len(missing)} media file(s) offline",
                         "Offline: " + ", ".join(m.replace("\\", "/").split("/")[-1] for m in missing[:6]) + ".",
                         "Offline clips show as red frames and will render as such.",
                         "Relink media (Media Pool › Relink Selected Clips) or locate them with the Library tab.",
                         ["quality"], len(missing)))
    if not [f for f in F if f.severity in ("critical", "warning")]:
        F.append(Finding("ok", "Summary", "good", "No major playback problems found",
                         "Media formats and effects look manageable for your hardware.", "", "", []))

    primary = ("decode" if heavy_codecs and not has_proxy else
               "vram" if (w >= 3840 and vram and vram < 8 and (nr or fus)) else
               "effects" if (nr or fus > 5 or ofx > 20) else
               "storage" if slow else "balanced")
    verdicts = {
        "storage": ["Playback is likely limited by storage speed: much of the media is on a hard disk or USB "
                    "drive. Moving it, or its proxies, to an SSD is the most effective fix."],
        "decode": ["Playback is likely limited by decoding compressed Long-GOP footage, not by your GPU's "
                   "grading power. Proxies typically restore real-time playback."],
        "vram": [f"High-resolution grading with heavy effects is likely to exceed your {vram:.0f} GB VRAM."],
        "effects": ["Playback is likely limited by effects processing (noise reduction, Fusion, OFX). Caching "
                    "is the most effective fix."],
        "balanced": ["No dominant bottleneck detected."],
    }[primary]
    bottleneck = {"primary": primary, "verdicts": verdicts, "gpu": (gpu or {}).get("name"), "vram_gb": vram,
                  "ram_gb": hw.get("ram_gb"), "cost_level": {"decode": "High", "vram": "High", "storage": "Moderate",
                                                              "effects": "Moderate", "balanced": "Low"}[primary],
                  "note": "Estimates from project structure and your hardware profile — not a benchmark."}
    summary = [
        {"label": "Timelines", "value": str(d.get("timelines", 0))},
        {"label": "Video clips", "value": fmt_num(d.get("video_clips", 0))},
        {"label": "Audio clips", "value": fmt_num(d.get("audio_clips", 0))},
        {"label": "Media files", "value": str(d.get("video_files", 0) + d.get("audio_files", 0))},
        {"label": "Max resolution", "value": f"{w}×{h}" if w else "—"},
        {"label": "Fusion comps", "value": str(fus)},
        {"label": "Colour nodes", "value": fmt_num(nodes)},
        {"label": "Project size", "value": fmt_bytes(d.get("file_size", 0))},
    ]
    return F, bottleneck, summary


def enhance_resolve(d: dict) -> list[Finding]:
    E = []

    def add(i, cat, title, detail, why, rec, sev="info"):
        E.append(Finding(i, cat, sev, title, detail, why, rec, ["quality"], workspace="enhance"))

    live = d.get("source") == "live"
    graded = sum(t.get("graded_clips", 0) for t in d.get("timeline_detail") or []) if live else d.get("color_nodes", 0)
    if not graded and d.get("video_clips", 0) > 0 and not (live and not d.get("color_nodes")):
        add("rv.e.grade", "Colour", "Footage appears ungraded",
            "No clip has a grade yet." if live else "No colour-correction nodes were found.",
            "Log or flat camera profiles look washed out without a conversion and balance.",
            "Start with a Color Space Transform to your delivery space, then balance exposure and white "
            "balance per shot before creative looks.", "warning")
    res = d.get("resolutions", {})
    if len(res) > 2:
        add("rv.e.mixres", "Consistency", "Mixed source resolutions",
            f"{len(res)} different resolutions: {', '.join(list(res)[:4])}.",
            "Mixed sources can produce inconsistent sharpness between shots.",
            "Use 'Scale entire image to fit' consistently and add matching sharpening per source.")
    if d.get("transitions", 0) > max(10, d.get("video_clips", 0) * 0.5):
        add("rv.e.trans", "Editing", "Transition-heavy edit",
            f"{d.get('transitions')} transitions for {d.get('video_clips')} clips.",
            "Frequent dissolves/wipes feel dated and slow pacing.",
            "Prefer straight cuts; reserve transitions for time or location changes.")
    return E


# =========================================================== After Effects
def analyse_ae(d: dict, hw: dict) -> tuple[list[Finding], dict, list[dict]]:
    F: list[Finding] = []
    gpu = primary_gpu(hw)
    ram = hw.get("ram_gb") or 0
    exp = d.get("expensive_effects", [])
    comps = d.get("compositions", [])
    big_comps = [c for c in comps if c.get("width", 0) * c.get("height", 0) > 3840 * 2160 * 1.05]
    bpc = d.get("bit_depth")

    if exp:
        top = exp[:6]
        cost = sum(e["cost"] * e["count"] for e in exp)
        F.append(Finding("ae.fx", "Effects", "critical" if cost > 60 else "warning",
                         "Computationally expensive effects",
                         "; ".join(f"{e['label']} ×{e['count']}" for e in top) + ".",
                         "These effects process many pixels per frame or sample over time (Timewarp, Pixel Motion "
                         "Blur, Roto Brush) and dominate RAM preview and render time.",
                         "Pre-render finished effect layers (Composition › Pre-render), use Draft 3D / adaptive "
                         "resolution while working, and replace Gaussian with Fast Box Blur where acceptable.",
                         ["render", "playback"], cost,
                         fix={"kind": "ae_proxy_heavy", "label": "Create a copy with proxies for heavy footage & "
                                                                  "purge unused items",
                              "params": {}, "preserves": "Renders use full-resolution originals unless you choose "
                                                         "'Use proxies' in render settings.", "default": True}))
    if d.get("effect_instances", 0) > 300:
        F.append(Finding("ae.fxcount", "Effects", "info", "Large number of effect instances",
                         f"{d['effect_instances']} effect instances across the project.",
                         "Even cheap effects add up across layers and comps.",
                         "Use adjustment layers to apply shared effects once.", ["render"], d["effect_instances"]))
    if d.get("expressions", 0) > 150:
        F.append(Finding("ae.expr", "Expressions", "warning", "Heavy expression use",
                         f"About {d['expressions']} expressions.",
                         "Expressions evaluate every frame and some (valueAtTime, sampleImage, loops over layers) "
                         "are very slow. They also block multi-frame rendering optimisations.",
                         "Convert finished expressions to keyframes (Animation › Keyframe Assistant › Convert "
                         "Expression to Keyframes).", ["playback", "render"], d["expressions"]))
    if big_comps:
        F.append(Finding("ae.res", "Compositions", "warning", "Compositions above 4K",
                         f"{len(big_comps)} comp(s) exceed UHD, e.g. {big_comps[0]['name']} "
                         f"({big_comps[0].get('width')}×{big_comps[0].get('height')}).",
                         "Memory per frame grows with pixel count; RAM preview length collapses.",
                         "Work at Half/Quarter preview resolution and only render final at full size.",
                         ["memory", "playback"], len(big_comps)))
    if bpc == 32:
        F.append(Finding("ae.32bpc", "Project", "warning", "32-bit float project",
                         "Project colour depth is 32 bpc.",
                         "32 bpc uses 4× the memory of 8 bpc and many effects run slower or aren't 32-bit native.",
                         "Use 16 bpc unless you need HDR compositing or linear workflows.", ["memory", "render"], 32))
    if bpc and ram:
        per_frame = 3840 * 2160 * 4 * (bpc / 8)
        frames = ram * 0.6 * GB / per_frame
        if frames < 200:
            F.append(Finding("ae.ram", "Memory", "info", "Short RAM preview capacity (estimate)",
                             f"At UHD and {bpc} bpc, about {frames:.0f} frames fit in ~60% of your {ram:.0f} GB RAM.",
                             "Limited RAM preview means frequent re-renders while reviewing.",
                             "Preview at Half resolution (4× more frames) and enable Disk Cache on an SSD.",
                             ["memory"], frames))
    if d.get("motion_blur_comps", 0):
        F.append(Finding("ae.mb", "Render", "info", "Motion blur enabled",
                         f"Motion blur is on in {d['motion_blur_comps']} comp(s).",
                         "Motion blur multiplies render samples per frame.",
                         "Turn off the comp motion-blur switch while previewing; enable for final render.",
                         ["playback"], d["motion_blur_comps"]))
    missing = d.get("missing_footage") or []
    slow = storage_check(d.get("footage") or [], missing, hw, "ae.storage", "Footage")
    if slow:
        F.append(slow)
    if missing:
        F.append(Finding("ae.missing", "Dependencies", "critical", f"{len(missing)} missing footage file(s)",
                         "Missing: " + ", ".join(m.replace("\\", "/").split("/")[-1] for m in missing[:6]) + ".",
                         "Missing footage renders as colour bars.",
                         "Use File › Dependencies › Find Missing Footage or the Library tab to locate files.",
                         ["quality"], len(missing)))
    if len(comps) > 150:
        F.append(Finding("ae.comps", "Project", "info", "Very large project",
                         f"{len(comps)} compositions.", "Large projects slow saving and autosave.",
                         "Use File › Dependencies › Reduce Project before archiving.", ["memory"], len(comps)))
    if not [f for f in F if f.severity in ("critical", "warning")]:
        F.append(Finding("ok", "Summary", "good", "No major performance problems found",
                         "Effects, compositions and footage look reasonable.", "", "", []))
    primary = "effects" if exp else ("ram" if bpc == 32 else "storage" if slow else "balanced")
    bottleneck = {"primary": primary, "gpu": (gpu or {}).get("name"), "ram_gb": ram,
                  "verdicts": {"effects": ["Preview and render time are likely dominated by a few expensive effects."],
                               "ram": ["Memory per frame (32 bpc) is likely the limiting factor for previews."],
                               "storage": ["Footage is mostly on a hard disk or USB drive; previews are likely "
                                           "limited by read speed."],
                               "balanced": ["No dominant bottleneck detected."]}[primary],
                  "cost_level": "High" if exp and exp[0]["cost"] >= 4 else "Moderate" if exp else "Low",
                  "note": "Estimates from project structure and your hardware profile — not a benchmark."}
    summary = [
        {"label": "Compositions", "value": str(len(comps))},
        {"label": "Layers", "value": fmt_num(d.get("layer_count", 0))},
        {"label": "Effects", "value": fmt_num(d.get("effect_instances", 0))},
        {"label": "Expensive FX", "value": str(sum(e["count"] for e in exp))},
        {"label": "Expressions", "value": fmt_num(d.get("expressions", 0))},
        {"label": "Footage", "value": str(d.get("footage_count", 0))},
        {"label": "Bit depth", "value": f"{bpc} bpc" if bpc else "—"},
        {"label": "Project size", "value": fmt_bytes(d.get("file_size", 0))},
    ]
    return F, bottleneck, summary


def enhance_ae(d: dict) -> list[Finding]:
    E = []

    def add(i, cat, title, detail, why, rec, sev="info"):
        E.append(Finding(i, cat, sev, title, detail, why, rec, ["quality"], workspace="enhance"))

    eff = d.get("effects", {})
    glows = sum(n for k, n in eff.items() if "Glo" in k or "Glow" in k)
    if d.get("bit_depth") == 8 and (glows or any("Gradient" in k or "Ramp" in k for k in eff)):
        add("ae.e.banding", "Colour", "Banding risk at 8 bpc",
            "Glows/gradients are used in an 8-bit project.",
            "8 bpc has only 256 steps per channel, causing visible banding in soft gradients and glows.",
            "Switch to 16 bpc for final render and add subtle noise/grain.", "warning")
    if not d.get("motion_blur_comps") and d.get("layer_count", 0) > 20:
        add("ae.e.mb", "Motion", "No motion blur on animation",
            "None of the compositions have motion blur enabled (or it couldn't be detected).",
            "Fast motion without blur looks stroboscopic and digital.",
            "Enable motion blur on animated layers with a 180° shutter.")
    fps = {c.get("fps") for c in d.get("compositions", []) if c.get("fps")}
    if len(fps) > 1:
        add("ae.e.fps", "Consistency", "Mixed frame rates",
            f"Compositions use {', '.join(str(f) for f in sorted(fps))} fps.",
            "Nesting comps with different frame rates causes stutter.",
            "Conform nested comps to the master comp's frame rate.")
    return E
