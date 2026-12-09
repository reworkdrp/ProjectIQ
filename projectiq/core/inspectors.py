"""Inspectors for DaVinci Resolve and After Effects reports.

Each inspector returns {"key", "title", "summary", "columns", "rows", "issues": [(level, text)], "needs": str|None}.
"needs" explains what would unlock more detail (live Resolve connection / ProjectIQ export from After Effects).

Resolve: Timeline Inspector, Media Health, Fusion Complexity, Proxy Manager (+ the Colour Assistant tab, Pro).
After Effects: Composition Inspector, Expression Debugger, Memory check, Precomp map, Render Queue check.
"""
from __future__ import annotations

import math
import os
import re
from collections import Counter
from pathlib import Path

RESOLVE_NEEDS = ("Per-timeline, per-clip and per-Fusion-node detail comes from a live connection: open the project "
                 "in DaVinci Resolve and use Analyse › DaVinci Resolve.")
AE_NEEDS = ("Layer, expression, precomp and render-queue detail comes from After Effects itself: with the project open "
            "in After Effects, use Analyse › After Effects (ProjectIQ reads it for you).")

HEAVY_CODEC_HINTS = ("h.264", "h264", "avc", "h.265", "hevc", "h265", "long gop", "xavc l", "mpeg", "av1", "vp9")
RAW_HINTS = ("raw", "r3d", "braw", "arriraw", "cinemadng", "prores raw")
EDIT_CODECS = ("prores", "dnxhr", "dnxhd", "cineform", "uncompressed")

# Fusion tools by cost (1 cheap … 5 very heavy)
FUSION_COST = {"Blur": 2, "DirectionalBlur": 3, "Defocus": 4, "VectorMotionBlur": 4, "Glow": 3, "SoftGlow": 3,
               "pRender": 5, "pEmitter": 4, "Renderer3D": 5, "Shape3D": 3, "FBXMesh3D": 4, "Text3D": 4,
               "Merge3D": 2, "OpticalFlow": 5, "Tracker": 3, "PlanarTracker": 4, "SurfaceTracker": 5,
               "Dent": 2, "Displace": 2, "Volume": 4, "uRenderer": 5, "Fog3D": 4, "Denoise": 4, "Mask": 1,
               "Background": 1, "Merge": 1, "Transform": 1, "ColorCorrector": 1, "MediaIn": 1, "MediaOut": 1,
               "TextPlus": 2}


def _codec_kind(codec: str) -> str:
    c = (codec or "").lower()
    if any(h in c for h in RAW_HINTS):
        return "raw"
    if any(h in c for h in EDIT_CODECS):
        return "edit"
    if any(h in c for h in HEAVY_CODEC_HINTS):
        return "heavy"
    return "other"


def _res_pixels(res: str | None) -> int:
    m = re.match(r"\s*(\d+)\s*[x×]\s*(\d+)", str(res or ""))
    return int(m.group(1)) * int(m.group(2)) if m else 0


def _sec(key, title, summary, columns=None, rows=None, issues=None, needs=None, pro=False):
    return {"key": key, "title": title, "summary": summary, "columns": columns or [], "rows": rows or [],
            "issues": issues or [], "needs": needs, "pro": pro}


# ============================================================================ DaVinci Resolve
def resolve_sections(d: dict) -> list[dict]:
    live = d.get("source") == "live"
    return [resolve_timeline(d, live), resolve_media(d, live), resolve_fusion(d, live), resolve_proxies(d, live)]


def resolve_timeline(d: dict, live: bool) -> dict:
    issues, rows = [], []
    tds = d.get("timeline_detail") or []
    for t in tds:
        rows.append([t["name"], f"{t['video_tracks']} V / {t['audio_tracks']} A",
                     str(t["video_clips"]), str(t["audio_clips"]), str(t["fusion_comps"]),
                     f"{t['graded_clips']} (max {t['max_nodes']} nodes)", str(t.get("resolution") or "—"),
                     str(t.get("fps") or "—")])
        if t["video_tracks"] > 12:
            issues.append(("warning", f"“{t['name']}” has {t['video_tracks']} video tracks — stacking that many "
                                      "makes playback composite every layer. Flatten finished sections or use "
                                      "compound clips + Render in Place."))
        if t["max_nodes"] >= 12:
            issues.append(("info", f"“{t['name']}” has a clip with {t['max_nodes']} colour nodes; heavy node trees "
                                   "are the usual cause of Color-page stutter. Cache the node output (right-click › "
                                   "Node Cache: On)."))
    clips = d.get("clips") or []
    tl_fps = {t["name"]: str(t.get("fps") or "") for t in tds}
    mism = Counter()
    for c in clips:
        f, tf = str(c.get("fps") or ""), tl_fps.get(c.get("timeline"), "")
        try:
            if f and tf and abs(float(f) - float(tf)) > 0.01:
                mism[(c["timeline"], f, tf)] += 1
        except ValueError:
            pass
    for (tl, f, tf), n in mism.most_common(4):
        issues.append(("warning", f"{n} clip(s) in “{tl}” are {f} fps on a {tf} fps timeline — Resolve has to "
                                  "retime them (judder or frame blending). Conform them or set Retime process "
                                  "deliberately."))
    totals = (f"{d.get('timelines', 0)} timelines · {d.get('video_tracks', 0)} video tracks · "
              f"{d.get('video_clips', 0)} video clips · {d.get('audio_clips', 0)} audio clips · "
              f"{d.get('transitions', 0) if not live else '—'} transitions · {d.get('fusion_comps', 0)} Fusion comps")
    if not live:
        extra = []
        if d.get("speed_changes"):
            extra.append(f"{d['speed_changes']} speed changes")
        if d.get("compound_clips"):
            extra.append(f"{d['compound_clips']} compound clips")
        if d.get("nested_timelines"):
            extra.append(f"{d['nested_timelines']} nested timelines")
        if d.get("ofx_effects"):
            extra.append(f"{d['ofx_effects']} OpenFX effects")
        if extra:
            totals += " · " + " · ".join(extra)
        if (d.get("speed_changes") or 0) > 20:
            issues.append(("info", "Lots of speed changes: Optical Flow retiming is expensive — use Frame Blend "
                                   "while editing and switch to Optical Flow only for the export."))
    return _sec("timeline", "Timeline Inspector", totals,
                ["Timeline", "Tracks", "Video clips", "Audio clips", "Fusion", "Graded clips", "Resolution", "FPS"],
                rows, issues, None if live else RESOLVE_NEEDS)


def resolve_media(d: dict, live: bool) -> dict:
    issues, rows = [], []
    missing = d.get("missing_media") or []
    for m in missing[:200]:
        rows.append(["Offline / missing", Path(m).name, str(Path(m).parent)])
    if missing:
        issues.append(("critical", f"{len(missing)} media file(s) are offline — they render as red 'Media Offline' "
                                   "frames. Relink them in the Media Pool (right-click › Relink Selected Clips)."))
    codecs = d.get("codecs") or {}
    heavy = {k: v for k, v in codecs.items() if _codec_kind(k) == "heavy"}
    raw = {k: v for k, v in codecs.items() if _codec_kind(k) == "raw"}
    for k, v in heavy.items():
        rows.append(["Hard-to-edit codec", f"{k} ({v} clip{'s' if v != 1 else ''})",
                     "Long-GOP: every frame is rebuilt from others — slow to scrub"])
    for k, v in raw.items():
        rows.append(["RAW", f"{k} ({v})", "Debayering costs GPU on every frame"])
    if heavy:
        issues.append(("warning", f"{sum(heavy.values())} clip(s) use long-GOP codecs ({', '.join(heavy)}). Make "
                                  "optimised media or proxies for smooth editing."))
    clips = d.get("clips") or []
    vfr = [c for c in clips if str(c.get("fps") or "").count(".") and str(c.get("fps")).split(".")[1] not in
           ("0", "00", "976", "97", "94", "940", "98")]
    if vfr:
        issues.append(("info", f"{len(vfr)} clip(s) have unusual frame rates (often phone footage recorded at a "
                               "variable frame rate) — these drift out of sync. Convert them to a constant rate "
                               "first."))
    res = d.get("resolutions") or {}
    big = sum(v for k, v in res.items() if _res_pixels(k) > 3840 * 2160)
    if big:
        issues.append(("info", f"{big} clip(s) are larger than UHD; proxies at half resolution make them feel "
                               "like HD."))
    summary = (f"{d.get('video_files', 0)} media files · {len(missing)} offline · "
               f"{sum(heavy.values())} hard-to-edit · {sum(raw.values())} RAW")
    if not issues:
        issues.append(("good", "All media is online and in edit-friendly formats."))
    return _sec("media", "Media Health", summary, ["Problem", "Media", "Detail"], rows, issues,
                None if live else "Codec and offline checks here come from the project file; a live connection "
                                  "also checks every clip's frame rate.")


def resolve_fusion(d: dict, live: bool) -> dict:
    comps = d.get("fusion") or []
    rows, issues = [], []
    scored = []
    for c in comps:
        cost = sum(FUSION_COST.get(t, 2) * n for t, n in (c.get("tools") or {}).items())
        heavy = sorted(((FUSION_COST.get(t, 2), t, n) for t, n in (c.get("tools") or {}).items()), reverse=True)[:3]
        scored.append((cost, c, heavy))
    for cost, c, heavy in sorted(scored, key=lambda x: -x[0])[:60]:
        level = "Very heavy" if cost >= 40 else "Heavy" if cost >= 20 else "Moderate" if cost >= 8 else "Light"
        rows.append([c["clip"] or "—", c["timeline"], str(c.get("tool_count", 0)), level,
                     ", ".join(f"{t} ×{n}" if n > 1 else t for _, t, n in heavy)])
    hv = [s for s in scored if s[0] >= 20]
    if hv:
        issues.append(("warning", f"{len(hv)} Fusion composition(s) are heavy (3D renders, particles, optical flow "
                                  "or big blurs). Right-click the clip › Render in Place, or set Fusion Cache to "
                                  "On, so it's computed once instead of on every playback."))
    if not live:
        n = d.get("fusion_comps", 0)
        summary = f"{n} Fusion composition(s) in the project file"
    else:
        summary = f"{len(comps)} Fusion composition(s) · {sum(c.get('tool_count', 0) for c in comps)} nodes in total"
    if not comps and live:
        issues.append(("good", "No Fusion compositions on the timelines."))
    return _sec("fusion", "Fusion Complexity", summary, ["Clip", "Timeline", "Nodes", "Cost", "Heaviest nodes"], rows,
                issues, None if live else RESOLVE_NEEDS)


def resolve_proxies(d: dict, live: bool) -> dict:
    clips = d.get("clips") or []
    rows, issues = [], []
    need = []
    for c in clips:
        kind = _codec_kind(c.get("codec") or "")
        px = _res_pixels(c.get("resolution"))
        has = bool(c.get("proxy_path"))
        if (kind in ("heavy", "raw") or px > 3840 * 2160) and not has:
            need.append(c)
    seen = set()
    for c in need:
        if c.get("path") in seen:
            continue
        seen.add(c.get("path"))
        rows.append([c.get("name") or Path(c.get("path") or "").name, c.get("codec") or "—", c.get("resolution") or "—",
                     "Half" if _res_pixels(c.get("resolution")) <= 3840 * 2160 else "Quarter"])
    if live:
        summary = f"{len(seen)} clip(s) would benefit from proxies · {d.get('proxies_linked', 0)} already have one"
        if seen:
            issues.append(("info", "Generate them in Resolve: select the clips in the Media Pool › right-click › "
                                   "Generate Proxy Media. ProjectIQ Pro's Smart Optimizer can also make them for you "
                                   "(Pro › Smart Optimizer › Make proxies)."))
        else:
            issues.append(("good", "Every hard-to-edit clip already has a proxy (or none need one)."))
    else:
        heavy = sum(v for k, v in (d.get("codecs") or {}).items() if _codec_kind(k) in ("heavy", "raw"))
        summary = f"{heavy} clip(s) in hard-to-edit formats · {d.get('proxies', 0)} proxy references in the project"
    return _sec("proxies", "Proxy Manager", summary, ["Clip", "Codec", "Resolution", "Suggested proxy"], rows, issues,
                None if live else RESOLVE_NEEDS)


# ============================================================================ After Effects
def ae_sections(d: dict, hw: dict | None = None) -> list[dict]:
    detail = bool(d.get("comp_detail"))
    return [ae_compositions(d, detail), ae_expressions(d, detail), ae_memory(d, hw or {}, detail),
            ae_precomps(d, detail), ae_render_queue(d, hw or {}, detail)]


def ae_compositions(d: dict, detail: bool) -> dict:
    comps = d.get("comp_detail") or d.get("compositions") or []
    rows, issues = [], []
    for c in sorted(comps, key=lambda c: -(c.get("effects", 0) * 3 + c.get("layers", 0)))[:150]:
        rows.append([c.get("name", "?"), f"{c.get('width', '?')}×{c.get('height', '?')}",
                     f"{float(c.get('fps') or 0):g}", f"{float(c.get('duration') or 0):.1f}s", str(c.get("layers", 0)),
                     str(c.get("effects", "—")), str(c.get("expressions", "—")), str(c.get("precomps", "—")),
                     ("3D " if c.get("three_d") else "") + ("MB" if c.get("motionBlur") else "")])
        if c.get("layers", 0) > 150:
            issues.append(("warning", f"“{c['name']}” has {c['layers']} layers — split it into precomps so After "
                                      "Effects can cache finished parts."))
        if (c.get("effects") or 0) > 60:
            issues.append(("warning", f"“{c['name']}” runs {c['effects']} effects — pre-render static parts "
                                      "(Composition › Pre-render) to stop recalculating them every frame."))
        if c.get("motionBlur") and (c.get("layers") or 0) > 40:
            issues.append(("info", f"“{c['name']}” renders motion blur on many layers; turn the comp switch off "
                                   "while you work and on for the final render."))
        if c.get("hidden", 0) > 20:
            issues.append(("info", f"“{c['name']}” has {c['hidden']} switched-off layers — delete them if they're "
                                   "not needed, they still cost memory."))
    summary = (f"{len(comps)} compositions · {d.get('layer_count', 0)} layers · {d.get('effect_instances', 0)} "
               f"effects · {d.get('expressions', 0)} expressions")
    return _sec("comps", "Composition Inspector", summary,
                ["Composition", "Size", "FPS", "Length", "Layers", "Effects", "Expressions", "Precomps", "Flags"],
                rows, issues, None if detail else AE_NEEDS)


# expression rules: (regex, level, why)
EXPR_RULES = [
    (r"\bfor\s*\(.*(numLayers|thisComp\.layer)", "warning",
     "Loops over every layer each frame — very slow in big comps. Cache the result with a slider or limit the loop."),
    (r"\bsampleImage\s*\(", "warning", "sampleImage() reads pixels every frame — one of the slowest expression "
                                       "calls. Sample a small area, or bake it (Animation › Keyframe Assistant › "
                                       "Convert Expression to Keyframes)."),
    (r"\bvalueAtTime\s*\(.*\bfor\b|\bfor\b.*valueAtTime", "warning",
     "valueAtTime() inside a loop recalculates the property many times per frame."),
    (r"\bwiggle\s*\(", "info", "wiggle() is fine, but without seedRandom() copies of this layer all wiggle the same."),
    (r"\bposterizeTime\s*\(", "info", "posterizeTime() disables After Effects' caching for this property."),
    (r"thisComp\.layer\(\s*\"[^\"]+\"\s*\)", "info",
     "Refers to a layer by name — renaming that layer breaks the expression. Prefer a layer index or a pick-whip "
     "from an Expression Controls effect."),
    (r"\beval\s*\(", "warning", "eval() is slow and fragile; write the code directly."),
    (r"\$\.|\bapp\.", "critical", "Uses scripting objects ($ / app) that expressions can't access."),
]


def ae_expressions(d: dict, detail: bool) -> dict:
    exprs = d.get("expression_list") or []
    comp_layers = {c["name"]: {ld["name"] for ld in c.get("layer_detail", [])} for c in (d.get("comp_detail") or [])}
    rows, issues, flagged = [], [], []
    for e in exprs:
        code = e.get("code") or ""
        found = []
        if e.get("error"):
            found.append(("critical", f"After Effects reports: {e['error']}"))
        if e.get("enabled") is False:
            found.append(("info", "Disabled expression (ignored when rendering)."))
        for pat, lvl, why in EXPR_RULES:
            if re.search(pat, code, re.S):
                found.append((lvl, why))
        for name in re.findall(r"thisComp\.layer\(\s*\"([^\"]+)\"\s*\)", code):
            if comp_layers.get(e.get("comp")) and name not in comp_layers[e["comp"]]:
                found.append(("critical", f"Points at a layer called “{name}” that doesn't exist in this comp."))
        if found:
            worst = "critical" if any(l == "critical" for l, _ in found) else \
                "warning" if any(l == "warning" for l, _ in found) else "info"
            rows.append([worst.title(), e.get("comp", ""), f"{e.get('layer', '')} › {e.get('property', '')}",
                         found[0][1]])
            flagged.append({**e, "issues": [t for _, t in found], "level": worst})
    errs = sum(1 for f in flagged if f["level"] == "critical")
    slow = sum(1 for f in flagged if f["level"] == "warning")
    if errs:
        issues.append(("critical", f"{errs} expression(s) are broken or will break — they render with the property's "
                                   "plain value (or stop the render)."))
    if slow:
        issues.append(("warning", f"{slow} expression(s) are slow — they run on every frame and are a common hidden "
                                  "cause of slow previews."))
    if exprs and not flagged:
        issues.append(("good", f"All {len(exprs)} expressions look healthy."))
    summary = (f"{d.get('expressions', 0)} expressions · {len(flagged)} flagged" if detail else
               f"{d.get('expressions', 0)} expressions found in the project file")
    sec = _sec("expressions", "Expression Debugger", summary, ["Level", "Composition", "Layer › property", "Problem"],
               rows, issues, None if detail else AE_NEEDS)
    sec["flagged"] = flagged
    return sec


def comp_memory(c: dict, bpc: int) -> float:
    """Bytes for one frame of a composition and its layers at full resolution (what RAM preview caches)."""
    bytes_px = {8: 4, 16: 8, 32: 16}.get(int(bpc or 8), 4)
    w, h = int(c.get("width") or 1920), int(c.get("height") or 1080)
    frame = w * h * bytes_px
    layers = max(1, int(c.get("layers") or 1))
    fx = int(c.get("effects") or 0)
    # each layer holds at least one buffer; effects typically need 1–2 more while rendering
    return frame * (1 + min(layers, 64) * 0.35 + min(fx, 200) * 0.25)


def ae_memory(d: dict, hw: dict, detail: bool) -> dict:
    comps = d.get("comp_detail") or d.get("compositions") or []
    bpc = int(d.get("bit_depth") or 8)
    ram = float((hw or {}).get("ram_gb") or 16) * 1024 ** 3
    rows, issues = [], []
    est = []
    for c in comps:
        per_frame = comp_memory(c, bpc)
        fps = float(c.get("fps") or 25)
        cacheable = (ram * 0.6) / max(1.0, c.get("width", 1920) * c.get("height", 1080) * {8: 4, 16: 8, 32: 16}.get(bpc, 4))
        est.append((per_frame, c, cacheable / max(1.0, fps)))
    for per, c, secs in sorted(est, key=lambda x: -x[0])[:80]:
        rows.append([c.get("name", "?"), f"{c.get('width')}×{c.get('height')}", f"{bpc}-bit",
                     f"{per / 1024 ** 2:.0f} MB", f"~{secs:.0f}s"])
    if bpc == 32:
        issues.append(("warning", "The project is 32-bit float: every frame takes 4× the memory of 8-bit and "
                                  "renders slower. Use 16-bit unless you need HDR / linear compositing."))
    big = [c for _, c, _s in est if int(c.get("width") or 0) * int(c.get("height") or 0) > 3840 * 2160]
    if big:
        issues.append(("info", f"{len(big)} composition(s) are larger than UHD — preview them at Half or Quarter "
                               "resolution while working."))
    short = [c for _, c, s in est if s < 5]
    if short:
        issues.append(("warning", f"{len(short)} composition(s) can only cache a few seconds of RAM preview on this "
                                  "PC. Lower preview resolution, use 16-bit, or pre-render heavy layers."))
    summary = f"{bpc}-bit project · {len(comps)} compositions · estimates for this PC's {ram / 1024 ** 3:.0f} GB RAM"
    return _sec("memory", "Memory Optimizer", summary,
                ["Composition", "Size", "Depth", "Memory per frame", "RAM preview length"], rows, issues,
                None if detail else "Estimates use composition sizes; the export from After Effects adds layer and "
                                    "effect counts for sharper numbers.")


def precomp_graph(d: dict) -> dict:
    """{nodes: [{id, name, layers}], edges: [(from, to)], roots: [...], depth: {id: n}}"""
    comps = {c.get("id", c.get("name")): c for c in (d.get("comp_detail") or [])}
    edges = [(e["from"], e["to"]) for e in d.get("edges") or [] if e.get("from") in comps and e.get("to") in comps]
    edges = list(dict.fromkeys(edges))
    children = {k: [] for k in comps}
    parents = {k: 0 for k in comps}
    for a, b in edges:
        children[a].append(b)
        parents[b] += 1
    roots = [k for k in comps if parents[k] == 0] or list(comps)[:1]
    depth = {}

    def walk(k, dpt, stack):
        if k in stack:
            return
        depth[k] = max(depth.get(k, 0), dpt)
        for ch in children.get(k, []):
            walk(ch, dpt + 1, stack | {k})
    for r in roots:
        walk(r, 0, frozenset())
    nodes = [{"id": k, "name": c.get("name"), "layers": c.get("layers", 0), "effects": c.get("effects", 0)}
             for k, c in comps.items()]
    return {"nodes": nodes, "edges": edges, "roots": roots, "depth": depth}


def ae_precomps(d: dict, detail: bool) -> dict:
    g = precomp_graph(d)
    rows, issues = [], []
    max_depth = max(g["depth"].values()) if g["depth"] else 0
    uses = Counter(b for _, b in g["edges"])
    names = {n["id"]: n["name"] for n in g["nodes"]}
    for n in sorted(g["nodes"], key=lambda n: (g["depth"].get(n["id"], 0), n["name"] or "")):
        rows.append([("    " * g["depth"].get(n["id"], 0)) + (n["name"] or "?"), str(g["depth"].get(n["id"], 0)),
                     str(uses.get(n["id"], 0)), str(n["layers"])])
    if max_depth >= 6:
        issues.append(("warning", f"Precomps are nested {max_depth} levels deep — every level adds a render pass. "
                                  "Flatten levels that only hold one layer."))
    unused = [names[n["id"]] for n in g["nodes"] if uses.get(n["id"], 0) == 0 and n["id"] not in g["roots"]]
    multi = [names[k] for k, v in uses.items() if v >= 5]
    if multi:
        issues.append(("info", f"{len(multi)} precomp(s) are used 5+ times (e.g. “{multi[0]}”) — a good candidate to "
                               "pre-render once and reuse the file."))
    if not g["edges"] and detail:
        issues.append(("good", "No nested compositions."))
    summary = (f"{len(g['nodes'])} compositions · {len(g['edges'])} precomp links · deepest nesting {max_depth}"
               if detail else f"{d.get('precomps', 0)} precomp layers in the project")
    sec = _sec("precomps", "Precomp Visualizer", summary, ["Composition", "Depth", "Used in", "Layers"], rows, issues,
               None if detail else AE_NEEDS)
    sec["graph"] = g
    return sec


def _setting(settings: dict, *names) -> str:
    for n in names:
        for k, v in (settings or {}).items():
            if k.lower() == n.lower():
                return str(v)
    return ""


def ae_render_queue(d: dict, hw: dict, detail: bool) -> dict:
    rq = d.get("render_queue") or []
    comps = {c.get("name"): c for c in (d.get("comp_detail") or [])}
    bpc = int(d.get("bit_depth") or 8)
    cores = int((hw or {}).get("cpu_threads") or (hw or {}).get("cpu_cores") or 8)
    rows, issues = [], []
    total = 0.0
    for item in rq:
        c = comps.get(item.get("comp")) or {}
        fps = float(c.get("fps") or 25)
        frames = max(1, int(round(float(item.get("duration") or c.get("duration") or 0) * fps)))
        res = _setting(item.get("settings"), "Resolution")
        scale = {"Half": 0.25, "Third": 1 / 9, "Quarter": 1 / 16}.get(res.split()[0] if res else "", 1.0)
        px = int(c.get("width") or 1920) * int(c.get("height") or 1080) * scale
        cost = px / (1920 * 1080) * (1 + 0.04 * int(c.get("layers") or 10) + 0.08 * int(c.get("effects") or 5)) * \
            {8: 1, 16: 1.6, 32: 3.2}.get(bpc, 1)
        if c.get("motionBlur") and _setting(item.get("settings"), "Motion Blur").lower() != "off for all layers":
            cost *= 1.8
        sec_per_frame = 0.35 * cost * (16 / max(4, cores)) ** 0.6
        est = frames * sec_per_frame
        if item.get("render"):
            total += est
        outs = item.get("outputs") or []
        fmt = _setting(outs[0]["settings"] if outs else {}, "Format") if outs else ""
        rows.append([item.get("comp", "?"), "Yes" if item.get("render") else "No", str(frames),
                     res or "—", fmt or "—", f"~{_hms(est)}"])
        quality = _setting(item.get("settings"), "Quality")
        if quality and quality.lower() == "draft":
            issues.append(("warning", f"“{item['comp']}” renders at Draft quality — fine for tests, not for delivery."))
        if res and res.lower() != "full":
            issues.append(("info", f"“{item['comp']}” renders at {res} resolution."))
        if fmt and "quicktime" in fmt.lower() and "animation" in str(outs[0]["settings"]).lower():
            issues.append(("info", f"“{item['comp']}” writes QuickTime Animation — huge files; ProRes 4444 keeps "
                                   "alpha at a fraction of the size."))
        if fmt and fmt.lower() in ("h.264", "h264"):
            issues.append(("info", f"“{item['comp']}” renders straight to H.264 — rendering a ProRes/DNxHR master "
                                   "and encoding from it is faster and safer."))
        for o in outs:
            if o.get("file") and os.path.exists(o["file"]):
                issues.append(("warning", f"Output for “{item['comp']}” already exists and will be overwritten: "
                                          f"{Path(o['file']).name}"))
    summary = (f"{len(rq)} item(s) in the render queue · about {_hms(total)} to render on this PC (estimate)"
               if detail else "Render-queue details come from After Effects.")
    if detail and not rq:
        issues.append(("info", "The render queue is empty."))
    return _sec("render_queue", "Render Queue Intelligence", summary,
                ["Composition", "Will render", "Frames", "Resolution", "Format", "Time (est.)"], rows, issues,
                None if detail else AE_NEEDS)


def _hms(s: float) -> str:
    s = int(s)
    h, r = divmod(s, 3600)
    m, s = divmod(r, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m {s:02d}s" if m else f"{s}s"
