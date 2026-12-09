"""Exportable analysis reports (no Qt dependency; the UI turns the HTML into a PDF when asked).

basic (Free):        health, summary, findings with recommendations, what the report is based on.
professional (Pro):  everything above plus why each finding matters and its likely impact, the hardware
                     assessment, hardware-prioritised plan, predicted slowdowns, render-setting
                     recommendations, the full project inventory, creative recommendations and (if run) the
                     AI deep analysis.
The HTML uses tables and simple CSS so it prints well and converts cleanly to PDF.
"""
from __future__ import annotations

import html
import time
from pathlib import Path

from .coverage import coverage
from .findings import LEVEL_LABELS, LEVELS, finding_level, level_counts
from .inventory import inventory

APP_LABELS = {"blender": "Blender", "resolve": "DaVinci Resolve", "aftereffects": "After Effects",
              "unreal": "Unreal Engine"}
LEVEL_HEX = {"critical": "#D92D3A", "high": "#E0612E", "medium": "#C77C0E", "low": "#2F80ED", "info": "#6B6E7B"}
RISK_HEX = {"High": "#D92D3A", "Medium": "#C77C0E", "Low": "#18A566"}

CSS = """
body{font-family:'Segoe UI',Arial,sans-serif;font-size:10.5pt;color:#16171D;background:#FFFFFF;margin:28px}
h1{font-size:20pt;margin:0 0 2px 0;font-weight:600} h2{font-size:13pt;margin:22px 0 8px 0;font-weight:600;
border-bottom:1px solid #E2E4EA;padding-bottom:4px} h3{font-size:11pt;margin:14px 0 6px 0}
.muted{color:#525563} .faint{color:#8A8D9A;font-size:9pt} .mono{font-family:Consolas,monospace;font-size:9pt;color:#525563}
table{border-collapse:collapse;width:100%} td,th{padding:5px 7px;vertical-align:top;text-align:left}
th{color:#8A8D9A;font-size:8.5pt;font-weight:600;border-bottom:1px solid #E2E4EA}
td{border-bottom:1px solid #F0F1F4} .tile td{border:1px solid #E2E4EA;background:#F7F8FA}
.lbl{color:#8A8D9A;font-size:8pt;font-weight:600} .val{font-size:15pt;font-weight:600}
.pill{font-weight:600} .health{font-size:30pt;font-weight:600}
.f{margin:0 0 10px 0;padding:8px 10px;border:1px solid #E2E4EA;background:#FAFBFC}
"""


def _e(x) -> str:
    return html.escape(str(x))


def _tiles(items: list[tuple[str, str, str]]) -> str:
    cells = "".join(f"<td width='25%'><div class='lbl'>{_e(l.upper())}</div><div class='val'>{_e(v)}</div>"
                    + (f"<div class='faint'>{_e(s)}</div>" if s else "") + "</td>" for l, v, s in items)
    rows, row = [], []
    for c in cells.split("</td>")[:-1]:
        row.append(c + "</td>")
        if len(row) == 4:
            rows.append("<tr>" + "".join(row) + "</tr>")
            row = []
    if row:
        rows.append("<tr>" + "".join(row) + "</tr>")
    return f"<table class='tile' cellspacing='6'>{''.join(rows)}</table>"


def _table(headers: list[str], rows: list[list], widths: list[str] | None = None) -> str:
    head = "".join(f"<th{(' width=' + chr(39) + widths[i] + chr(39)) if widths else ''}>{_e(h)}</th>"
                   for i, h in enumerate(headers))
    body = "".join("<tr>" + "".join(f"<td>{c if str(c).startswith('<') else _e(c)}</td>" for c in r) + "</tr>"
                   for r in rows)
    return f"<table>{'<tr>' + head + '</tr>'}{body}</table>"


def report_html(r: dict, pro: bool = False, extras: dict | None = None) -> str:
    """extras (professional only): priorities, predictions, render_recs (lists from core.predict) and ai_html."""
    extras = extras or {}
    name = Path(r["path"].replace("resolve://", "")).name
    lc = level_counts(r["findings"])
    pills = " &nbsp; ".join(f"<span class='pill' style='color:{LEVEL_HEX[lv]}'>{lc[lv]} {LEVEL_LABELS[lv].lower()}"
                            f"</span>" for lv in LEVELS if lc[lv]) or "<span class='pill'>No issues found</span>"
    hcol = "#18A566" if (r.get("health") or 0) >= 80 else "#C77C0E" if (r.get("health") or 0) >= 55 else "#D92D3A"
    kind = "Professional report" if pro else "Report"
    parts = [f"<html><head><meta charset='utf-8'><title>ProjectIQ {kind} — {_e(name)}</title><style>{CSS}</style>"
             f"</head><body>",
             f"<div class='faint'>PROJECTIQ · {kind.upper()}</div><h1>{_e(name)}</h1>",
             f"<div class='mono'>{_e(r['path'])}</div>",
             f"<p class='muted'>{_e(APP_LABELS.get(r['app'], r['app']))} · generated "
             f"{time.strftime('%d %b %Y %H:%M')}</p>",
             f"<table><tr><td width='22%'><span class='health' style='color:{hcol}'>{r['health']}</span>"
             f"<span class='faint'> / 100 health</span></td><td>{pills}</td></tr></table>",
             _tiles([(s["label"], s["value"], s.get("sub", "")) for s in r.get("summary", [])])]

    b = r.get("bottleneck") or {}
    hw = r.get("hardware") or {}
    gpus = ", ".join(g.get("name", "") for g in hw.get("gpus") or []) or "no GPU detected"
    if pro:
        parts.append("<h2>Hardware-aware assessment</h2>")
        parts.append("<ul>" + "".join(f"<li>{_e(v)}</li>" for v in b.get("verdicts", [])) + "</ul>")
        parts.append(f"<p class='faint'>{_e(b.get('note', ''))} Analysed against: {_e(hw.get('cpu', '?'))} · "
                     f"{_e(gpus)} · {_e(hw.get('ram_gb', '?'))} GB RAM.</p>")
        if extras.get("priorities"):
            parts.append("<h2>Prioritised plan for this hardware</h2>")
            parts.append(_table(["#", "Level", "Issue", "Why first"], [
                [i + 1, f"<span class='pill' style='color:{LEVEL_HEX[p['level']]}'>{LEVEL_LABELS[p['level']]}</span>",
                 p["finding"]["title"], p["why_first"]] for i, p in enumerate(extras["priorities"])],
                ["4%", "13%", "40%", "43%"]))
        if extras.get("predictions"):
            parts.append("<h2>Predicted slowdowns</h2>")
            parts.append(_table(["Area", "Risk", "When you'll notice", "Why", "Basis"], [
                [p["area"], f"<span class='pill' style='color:{RISK_HEX[p['risk']]}'>{p['risk']}</span>", p["when"],
                 p["why"], p["basis"].title()] for p in extras["predictions"]]))
        if extras.get("render_recs"):
            parts.append("<h2>Render settings for this PC</h2>")
            parts.append(_table(["Setting", "Current", "Recommended", "Why"],
                                [[x["setting"], x["current"], x["recommended"], x["why"]]
                                 for x in extras["render_recs"]]))
        if extras.get("ai_html"):
            parts.append("<h2>AI deep analysis</h2>")
            parts.append(extras["ai_html"])

    parts.append("<h2>Findings</h2>")
    for f in r["findings"]:
        lv = finding_level(f)
        block = (f"<div class='f'><b>{_e(f['title'])}</b> <span class='faint'>· {_e(f['category'])} · </span>"
                 f"<span class='pill' style='color:{LEVEL_HEX[lv]}'>{LEVEL_LABELS[lv]}</span>"
                 f"<div class='muted'>{_e(f['detail'])}</div>")
        if pro and f.get("why"):
            block += f"<div><i>Why it matters:</i> {_e(f['why'])}</div>"
        if pro and f.get("impact"):
            block += f"<div><i>Likely impact:</i> {_e(', '.join(f['impact']))}</div>"
        if f.get("recommendation"):
            block += f"<div><i>What to do:</i> {_e(f['recommendation'])}</div>"
        parts.append(block + "</div>")

    cov = r.get("coverage") or coverage(r["app"], r.get("stats") or {})
    parts.append("<h2>What this report is based on</h2>")
    parts.append(f"<p class='muted'>{_e(cov.get('method', ''))}</p>")
    groups = (("inspected", "Inspected"), ("estimated", "Estimated"), ("unavailable", "Not accessible"))
    parts.append("<table><tr>" + "".join(
        f"<td width='33%'><b>{t}</b><ul>{''.join(f'<li>{_e(x)}</li>' for x in cov.get(k, []))}</ul></td>"
        for k, t in groups) + "</tr></table>")

    if pro:
        enh = r.get("enhance") or []
        if enh:
            parts.append("<h2>Creative recommendations</h2>")
            parts.append(_table(["Area", "Suggestion", "What to do"],
                                [[f["category"], f"{f['title']}: {f['detail']}", f.get("recommendation", "")]
                                 for f in enh]))
        secs = [s for s in inventory(r["app"], r.get("stats") or {}) if s["rows"]]
        if secs:
            parts.append("<h2>Project inventory</h2>")
            for sec in secs:
                parts.append(f"<h3>{_e(sec['title'])}</h3>")
                parts.append(_table(sec["headers"], sec["rows"]))
                if sec["total"] > len(sec["rows"]):
                    parts.append(f"<p class='faint'>Showing {len(sec['rows'])} of {sec['total']:,}.</p>")
    else:
        parts.append("<p class='faint'>ProjectIQ Pro adds the hardware-prioritised plan, predicted slowdowns, render "
                     "recommendations, the full inventory and an AI deep analysis to this report.</p>")
    parts.append("<p class='faint'>Generated by ProjectIQ. Estimates are labelled as such; nothing in the project "
                 "was modified.</p></body></html>")
    return "".join(parts)
