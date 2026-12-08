"""Standalone HTML export of an analysis report (no Qt dependency; opens in any browser)."""
from __future__ import annotations

import html
import time
from pathlib import Path

from .coverage import coverage
from .findings import LEVEL_LABELS, LEVELS, finding_level, level_counts
from .inventory import inventory

APP_LABELS = {"blender": "Blender", "resolve": "DaVinci Resolve", "aftereffects": "After Effects"}
LEVEL_HEX = {"critical": "#E5484D", "high": "#E8804A", "medium": "#E0A64B", "low": "#5AA6E8", "info": "#A3A4AD"}


def _health_hex(h) -> str:
    if h is None:
        return "#6E7079"
    return "#46A758" if h >= 80 else "#E0A64B" if h >= 55 else "#E5484D"


def report_html(r: dict) -> str:
    e = html.escape
    lc = level_counts(r["findings"])
    pills = "".join(f"<span class='pill' style='color:{LEVEL_HEX[lv]};border-color:{LEVEL_HEX[lv]}55'>"
                    f"{lc[lv]} {LEVEL_LABELS[lv].lower()}</span>" for lv in LEVELS if lc[lv])
    rows = "".join(
        f"<div class='f'><div class='t'><span class='s' style='background:{LEVEL_HEX[finding_level(f)]}'></span>"
        f"<b>{e(f['title'])}</b> <span class='c'>{e(f['category'])} · "
        f"{e(LEVEL_LABELS[finding_level(f)])}</span></div>"
        f"<p>{e(f['detail'])}</p>" + (f"<p><i>Why it matters:</i> {e(f['why'])}</p>" if f.get('why') else "")
        + (f"<p><i>Likely impact:</i> {e(', '.join(f['impact']))}</p>" if f.get('impact') else "")
        + (f"<p><i>What to do:</i> {e(f['recommendation'])}</p>" if f.get('recommendation') else "") + "</div>"
        for f in r["findings"])
    tiles = "".join(f"<div class='tile'><div class='l'>{e(s['label'])}</div><div class='v'>{e(s['value'])}</div>"
                    + (f"<div class='c'>{e(s['sub'])}</div>" if s.get("sub") else "") + "</div>"
                    for s in r.get("summary", []))
    verdicts = "".join(f"<li>{e(v)}</li>" for v in r.get("bottleneck", {}).get("verdicts", []))
    cov = r.get("coverage") or coverage(r["app"], r.get("stats") or {})
    cov_html = "".join(
        f"<div class='cov'><h3>{title}</h3><ul>{''.join(f'<li>{e(x)}</li>' for x in cov.get(key, []))}</ul></div>"
        for key, title in (("inspected", "Inspected"), ("estimated", "Estimated"), ("unavailable", "Not accessible")))
    inv_html = ""
    for sec in inventory(r["app"], r.get("stats") or {}):
        if not sec["rows"]:
            continue
        head = "".join(f"<th>{e(h)}</th>" for h in sec["headers"])
        body = "".join("<tr>" + "".join(f"<td>{e(c)}</td>" for c in row) + "</tr>" for row in sec["rows"])
        more = (f"<p class='c'>Showing {len(sec['rows'])} of {sec['total']:,}.</p>"
                if sec["total"] > len(sec["rows"]) else "")
        inv_html += f"<h3>{e(sec['title'])}</h3><table><tr>{head}</tr>{body}</table>{more}"
    enh = "".join(f"<div class='f'><b>{e(f['title'])}</b> <span class='c'>{e(f['category'])}</span>"
                  f"<p>{e(f['detail'])}</p><p>{e(f['recommendation'])}</p></div>" for f in r.get("enhance", []))
    hw = r.get("hardware") or {}
    gpus = ", ".join(g.get("name", "") for g in hw.get("gpus") or []) or "no GPU detected"
    return f"""<!doctype html><meta charset="utf-8"><title>ProjectIQ report</title>
<style>body{{font:14px 'Segoe UI',sans-serif;background:#0E0F11;color:#E8E8EC;max-width:1040px;margin:40px auto;padding:0 24px}}
h1{{font-weight:600;margin-bottom:4px}} h2{{margin-top:34px}} h3{{font-size:14px;margin:18px 0 8px}}
.m{{color:#6E7079;font-family:Consolas,monospace;font-size:12px}}
.tiles{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:20px 0}}
.tile{{background:#16171A;border:1px solid #25262C;border-radius:10px;padding:12px}}
.l{{color:#6E7079;font-size:11px;text-transform:uppercase;letter-spacing:.4px}} .v{{font-size:20px;font-weight:600}}
.f{{background:#16171A;border:1px solid #25262C;border-radius:10px;padding:12px 16px;margin:8px 0}}
.f p{{color:#A3A4AD;margin:6px 0}} .c{{color:#6E7079;font-size:12px}}
.s{{display:inline-block;width:8px;height:8px;border-radius:4px;margin-right:8px}}
.pill{{display:inline-block;border:1px solid;border-radius:10px;padding:1px 9px;margin-right:6px;font-size:12px;font-weight:600}}
.covs{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}}
.cov{{background:#16171A;border:1px solid #25262C;border-radius:10px;padding:4px 14px}} .cov li{{color:#A3A4AD;margin:4px 0}}
table{{border-collapse:collapse;width:100%;font-size:12.5px}} th{{text-align:left;color:#6E7079;font-weight:600}}
th,td{{padding:6px 8px;border-bottom:1px solid #25262C;vertical-align:top;word-break:break-word}}
.h{{font-size:44px;font-weight:600}}</style>
<h1>{e(Path(r['path'].replace('resolve://', '')).name)}</h1><div class="m">{e(r['path'])}</div>
<p>{e(APP_LABELS.get(r['app'], r['app']))} · Generated {time.strftime('%d %b %Y %H:%M')} by ProjectIQ</p>
<div class="h" style="color:{_health_hex(r['health'])}">{r['health']}<span style="font-size:16px;color:#6E7079"> / 100 health</span></div>
<p>{pills}</p>
<div class="tiles">{tiles}</div>
<h2>Hardware-aware assessment</h2><ul>{verdicts}</ul>
<p class="c">{e(r.get('bottleneck', {}).get('note', ''))}</p>
<p class="c">Analysed against: {e(str(hw.get('cpu', '?')))} · {e(gpus)} · {e(str(hw.get('ram_gb', '?')))} GB RAM</p>
<h2>What this report is based on</h2><p class="c">{e(cov.get('method', ''))}</p><div class="covs">{cov_html}</div>
<h2>Findings</h2>{rows}
{'<h2>Creative recommendations</h2>' + enh if enh else ''}
{'<h2>Project inventory</h2>' + inv_html if inv_html else ''}"""
