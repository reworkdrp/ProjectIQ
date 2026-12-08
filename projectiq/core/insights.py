"""Data for Advanced Project Insights (Pro): version history metrics, optimisation tracking, hardware-specific
recommendations and an exportable portfolio report."""
from __future__ import annotations

import html
import json
import time
from pathlib import Path

from .db import get_db
from .findings import fmt_num, level_counts
from .hardware import primary_gpu

GB = 1024 ** 3


def _metrics(rep: dict) -> dict:
    s = rep.get("stats") or {}
    b = rep.get("bottleneck") or {}
    lc = level_counts(rep.get("findings", []))
    m = {"health": rep.get("health"), "memory_gb": b.get("memory_estimate_gb"), "cost": b.get("cost_index"),
         "critical": lc["critical"], "high": lc["high"], "issues": sum(lc.values())}
    if rep.get("app") == "blender":
        t = s.get("totals") or {}
        m["tris"] = t.get("tris_evaluated")
        m["texture_mem"] = sum(i.get("memory_bytes", 0) for i in s.get("images") or [] if i.get("users"))
        m["samples"] = (s.get("render") or {}).get("samples")
    elif rep.get("app") == "resolve":
        m["clips"] = s.get("video_clips")
        m["fusion"] = s.get("fusion_comps")
    else:
        m["effects"] = s.get("effect_instances")
        m["expressions"] = s.get("expressions")
    return m


def projects_with_history() -> list:
    return get_db().query("SELECT p.id, p.name, p.app, COUNT(r.id) n FROM projects p JOIN reports r ON "
                          "r.project_id=p.id AND r.kind='analysis' GROUP BY p.id ORDER BY MAX(r.created_at) DESC")


def project_versions(project_id: int) -> list[dict]:
    """Every analysis of a project, oldest first, with comparable metrics."""
    db = get_db()
    out = []
    for r in db.query("SELECT id, created_at, data FROM reports WHERE project_id=? AND kind='analysis' "
                      "ORDER BY created_at", (project_id,)):
        try:
            rep = json.loads(r["data"])
        except (TypeError, ValueError):
            continue
        out.append({"report_id": r["id"], "created_at": r["created_at"], "path": rep.get("path"),
                    "app": rep.get("app"), **_metrics(rep)})
    return out


def optimisation_records() -> list[dict]:
    """Every optimised copy with before/after deltas (where the copy was re-analysed)."""
    db = get_db()
    out = []
    for o in db.optimisations(500):
        before = db.report_data(o["before_report"]) if o["before_report"] else None
        after = db.report_data(o["after_report"]) if o["after_report"] else None
        mb = _metrics(before) if before else {}
        ma = _metrics(after) if after else {}

        def pct(a, b):
            return round((1 - b / a) * 100, 1) if a and b is not None else None
        out.append({"created_at": o["created_at"], "project": o["project_name"], "output": o["output_path"],
                    "changes": len(json.loads(o["changes"] or "[]")),
                    "health_before": mb.get("health"), "health_after": ma.get("health"),
                    "health_gain": (ma["health"] - mb["health"]) if ma.get("health") is not None and
                    mb.get("health") is not None else None,
                    "memory_saved_pct": pct(mb.get("memory_gb"), ma.get("memory_gb")),
                    "tris_saved_pct": pct(mb.get("tris"), ma.get("tris")),
                    "before_report": o["before_report"], "after_report": o["after_report"]})
    return out


def hardware_advice(hw: dict, latest_reports: list[dict]) -> list[dict]:
    """Recommendations for this PC, based on its hardware and the user's actual projects."""
    out = []
    gpu = primary_gpu(hw) if hw.get("gpus") else None
    vram = (gpu or {}).get("vram_gb") or 0
    ram = hw.get("ram_gb") or 0
    blend = [r for r in latest_reports if r.get("app") == "blender"]
    mems = [((r.get("bottleneck") or {}).get("memory_estimate_gb") or 0, Path(r["path"]).name) for r in blend]

    def add(title, detail, level="info"):
        out.append({"title": title, "detail": detail, "level": level})

    if gpu and vram:
        over = [n for m, n in mems if m > vram * 0.9]
        if over:
            add(f"{len(over)} project(s) are too big for your {vram:.0f} GB GPU",
                f"{', '.join(over[:4])} likely exceed VRAM. Downscale textures and cap subdivision, or render those "
                "on the CPU.", "high")
        else:
            biggest = max((m for m, _ in mems), default=0)
            add("Your GPU has headroom" if biggest else f"{gpu['name']} with {vram:.0f} GB VRAM",
                f"Your largest scene needs about {biggest:.1f} GB of {vram:.0f} GB." if biggest else
                "Analyse a Blender project to see how close your scenes come to the VRAM limit.", "info")
        cpu_render = [Path(r["path"]).name for r in blend if (r.get("stats") or {}).get("render", {}).get("device") == "CPU"
                      and (r.get("stats") or {}).get("render", {}).get("engine") == "CYCLES"]
        if cpu_render:
            add("Render on your GPU", f"{len(cpu_render)} Cycles project(s) render on the CPU while {gpu['name']} is "
                f"available: {', '.join(cpu_render[:4])}.", "medium")
    elif not gpu:
        add("No dedicated GPU detected", "Cycles will render on the CPU. Lower samples with adaptive sampling and "
            "denoising have the biggest effect on render time.", "medium")
    if ram:
        need = max((m * 1.6 for m, _ in mems), default=0)
        if need > ram * 0.85:
            add("System memory is tight", f"Your heaviest scene may need about {need:.0f} GB of working memory and "
                f"you have {ram:.0f} GB. Close other applications while rendering, or add RAM.", "high")
        elif ram < 16:
            add(f"{ram:.0f} GB RAM", "16–32 GB is recommended for 4K editing in Resolve and RAM previews in After "
                "Effects.", "medium")
    slow = [d for d in hw.get("storage") or [] if str(d.get("media_type", "")).upper() == "HDD"
            or str(d.get("bus", "")).upper() == "USB"]
    if slow:
        add("Keep active media on an SSD", "Slow drives: " + ", ".join(d["mount"] for d in slow) +
            ". Use them for archives and finished renders, not for footage you are editing.", "medium")
    low = [d for d in hw.get("storage") or [] if d.get("total_gb", 0) >= 32 and d.get("free_gb", 0) < d["total_gb"] * 0.1]
    if low:
        add("Low disk space", "Under 10% free on " + ", ".join(d["mount"] for d in low) +
            ". Caches, proxies and renders need room.", "medium")
    threads = hw.get("cpu_threads") or 0
    if threads and threads < 8:
        add(f"{threads}-thread CPU", "Decoding long-GOP footage and CPU rendering will be slow; prefer proxies and "
            "GPU rendering.", "medium")
    return out


def insights_html(project_name: str, versions: list[dict], records: list[dict], advice: list[dict],
                  hw: dict) -> str:
    """Professional portfolio report: version history, optimisation results and hardware advice."""
    e = html.escape
    css = ("body{font-family:'Segoe UI',Arial,sans-serif;font-size:10.5pt;color:#16171D;margin:28px}"
           "h1{font-size:20pt;margin:0} h2{font-size:13pt;border-bottom:1px solid #E2E4EA;padding-bottom:4px;"
           "margin-top:22px} table{border-collapse:collapse;width:100%} th{color:#8A8D9A;font-size:8.5pt;text-align:left;"
           "border-bottom:1px solid #E2E4EA;padding:5px} td{padding:5px;border-bottom:1px solid #F0F1F4}"
           ".faint{color:#8A8D9A;font-size:9pt}")

    def row(cells):
        return "<tr>" + "".join(f"<td>{e(str(c))}</td>" for c in cells) + "</tr>"
    vrows = "".join(row([time.strftime("%d %b %Y %H:%M", time.localtime(v["created_at"])), v.get("health"),
                         f"{v['memory_gb']:.2f} GB" if v.get("memory_gb") is not None else "—",
                         v.get("cost") if v.get("cost") is not None else "—",
                         fmt_num(v["tris"]) if v.get("tris") is not None else "—", v.get("critical"), v.get("high"),
                         v.get("issues")]) for v in versions)
    orows = "".join(row([time.strftime("%d %b %Y", time.localtime(r["created_at"])), r["project"], r["changes"],
                         f"{r['health_before']} → {r['health_after']}" if r.get("health_after") is not None else "—",
                         f"{r['memory_saved_pct']}%" if r.get("memory_saved_pct") is not None else "—",
                         f"{r['tris_saved_pct']}%" if r.get("tris_saved_pct") is not None else "—"]) for r in records)
    arows = "".join(row([a["level"].title(), a["title"], a["detail"]]) for a in advice)
    gpus = ", ".join(g.get("name", "") for g in hw.get("gpus") or []) or "no GPU detected"
    return (f"<html><head><meta charset='utf-8'><title>ProjectIQ insights — {e(project_name)}</title>"
            f"<style>{css}</style></head><body><div class='faint'>PROJECTIQ · PROFESSIONAL INSIGHTS REPORT</div>"
            f"<h1>{e(project_name)}</h1><p class='faint'>Generated {time.strftime('%d %b %Y %H:%M')} · "
            f"{e(str(hw.get('cpu', '?')))} · {e(gpus)} · {e(str(hw.get('ram_gb', '?')))} GB RAM</p>"
            f"<h2>Version history</h2><table><tr><th>Analysed</th><th>Health</th><th>Est. memory</th><th>Cost</th>"
            f"<th>Triangles</th><th>Critical</th><th>High</th><th>Issues</th></tr>{vrows}</table>"
            f"<h2>Optimisation results</h2><table><tr><th>Date</th><th>Project</th><th>Changes</th><th>Health</th>"
            f"<th>Memory saved</th><th>Triangles saved</th></tr>{orows or row(['—', 'No optimisations yet', '', '', '', ''])}"
            f"</table><h2>Recommendations for this hardware</h2><table><tr><th>Level</th><th>Recommendation</th>"
            f"<th>Detail</th></tr>{arows}</table><p class='faint'>Memory and cost values are estimates from "
            f"scene statistics, not benchmarks.</p></body></html>")

