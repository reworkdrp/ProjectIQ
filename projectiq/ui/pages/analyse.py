"""Analyse: import a project, run a safe background scan, browse the detailed report."""
from __future__ import annotations

import html
import time
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QFileDialog, QFrame, QHBoxLayout, QProgressBar,
                               QPushButton, QVBoxLayout, QWidget, QStackedWidget, QGridLayout)

from ...core.db import get_db
from ...core.findings import fmt_bytes, fmt_num
from ...core.paths import reports_dir
from ...core.analysis import analyse_file, analyse_resolve_live
from .. import icons
from ..state import state
from ..theme import APP_COLORS, APP_LABELS, C, SEV_COLORS, health_color
from ..widgets import (BarList, Card, HealthRing, IconBadge, IconLabel, Pill, StackBar, StatTile, button,
                       card_header, clear_layout, hbox, label, page_scaffold, run_bg, severity_pill, vbox, ago)
from ..widgets import ClickCard

FILE_FILTER = "Creative projects (*.blend *.drp *.aep *.aepx *.projectiq.json);;Blender (*.blend);;" \
              "DaVinci Resolve export (*.drp);;After Effects (*.aep *.aepx);;All files (*)"


class DropZone(QFrame):
    dropped = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setMinimumHeight(190)
        l = QVBoxLayout(self)
        l.setAlignment(Qt.AlignCenter)
        l.setSpacing(10)
        badge = IconBadge("upload", C["accent"], 46, 22)
        l.addWidget(badge, 0, Qt.AlignCenter)
        l.addWidget(label("Drop a project here", "H2"), 0, Qt.AlignCenter)
        l.addWidget(label("Blender .blend  ·  DaVinci Resolve .drp  ·  After Effects .aep / .aepx", "Faint"),
                    0, Qt.AlignCenter)
        row = hbox(None, button("Browse files…", "Primary", "folder", on_click=self.browse),
                   button("Analyse open Resolve project", icon_name="resolve", on_click=self.live,
                          tip="Connects to a running DaVinci Resolve via its scripting API"), None)
        l.addSpacing(4)
        l.addLayout(row)
        l.addWidget(label("Projects are opened read-only in a background process. Embedded scripts are never run.",
                          "Faint"), 0, Qt.AlignCenter)
        self.live_requested = None

    def browse(self):
        last = get_db().get_setting("last_dir", str(Path.home()))
        f, _ = QFileDialog.getOpenFileName(self, "Choose a project to analyse", last, FILE_FILTER)
        if f:
            get_db().set_setting("last_dir", str(Path(f).parent))
            self.dropped.emit(f)

    def live(self):
        if self.live_requested:
            self.live_requested()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self.setProperty("active", "true")
            self.style().polish(self)

    def dragLeaveEvent(self, e):
        self.setProperty("active", "false")
        self.style().polish(self)

    def dropEvent(self, e):
        self.setProperty("active", "false")
        self.style().polish(self)
        urls = e.mimeData().urls()
        if urls:
            self.dropped.emit(urls[0].toLocalFile())


class FindingCard(QFrame):
    def __init__(self, f: dict):
        super().__init__()
        self.setObjectName("Card")
        self.f = f
        l = QVBoxLayout(self)
        l.setContentsMargins(16, 13, 16, 13)
        l.setSpacing(8)
        sev = f["severity"]
        self.chev = IconLabel("chevron-right", C["text3"], 16)
        top = hbox(IconLabel(sev if sev in ("critical", "good", "info") else "alert", SEV_COLORS.get(sev), 18),
                   label(f["title"], "H3"), None, *[Pill(i, C["text3"], False) for i in f.get("impact", [])[:3]],
                   Pill(f["category"], C["text2"], False), severity_pill(sev), self.chev, spacing=10)
        l.addLayout(top)
        self.summary = label(f["detail"], "Muted", wrap=True, sel=True)
        l.addWidget(self.summary)
        self.more = QWidget()
        ml = vbox(spacing=8)
        if f.get("why"):
            ml.addWidget(label("WHY IT MATTERS", "StatLabel"))
            ml.addWidget(label(f["why"], wrap=True, sel=True))
        if f.get("recommendation"):
            ml.addWidget(label("WHAT TO DO", "StatLabel"))
            ml.addWidget(label(f["recommendation"], wrap=True, sel=True))
        if f.get("fix"):
            fx = f["fix"]
            ml.addLayout(hbox(IconLabel("bolt", C["good"], 15),
                              label(f"Safe fix available in Fix: {fx['label']}", "Faint", wrap=True), None, spacing=6))
        self.more.setLayout(ml)
        self.more.setVisible(False)
        l.addWidget(self.more)
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, e):
        if self.f.get("why") or self.f.get("recommendation"):
            vis = not self.more.isVisible()
            self.more.setVisible(vis)
            self.chev.setPixmap(icons.pixmap("chevron-down" if vis else "chevron-right", C["text3"], 16))


class ReportView(QWidget):
    """Full report: header, summary tiles, bottleneck panel, filterable findings."""

    def __init__(self, show_actions: bool = True):
        super().__init__()
        self.report: dict | None = None
        self.report_id: int | None = None
        self.show_actions = show_actions
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(0, 0, 0, 0)
        self.v.setSpacing(16)

    def set_report(self, report_id: int, report: dict):
        self.report, self.report_id = report, report_id
        clear_layout(self.v)
        r = report
        # header
        head = Card(padding=20)
        ring = HealthRing(92, 8)
        ring.setHealth(r["health"])
        name = Path(r["path"].replace("resolve://", "")).name
        c = r["counts"]
        info = vbox(hbox(IconLabel(r["app"], APP_COLORS.get(r["app"]), 18), label(name, "H1"), None, spacing=10),
                    label(r["path"], "Mono", sel=True),
                    hbox(Pill(f"{c.get('critical', 0)} critical", C["critical"]),
                         Pill(f"{c.get('warning', 0)} warnings", C["warning"]),
                         Pill(f"{c.get('info', 0)} suggestions", C["info"]), None, spacing=6), spacing=6)
        actions = vbox(spacing=8)
        if self.show_actions:
            actions.addWidget(button("Optimise in Fix", "Primary", "fix",
                                     on_click=lambda: state.open_fix.emit(self.report_id)))
            actions.addWidget(button("Creative review", icon_name="enhance",
                                     on_click=lambda: state.open_enhance.emit(self.report_id)))
            actions.addWidget(button("Export report", icon_name="download", on_click=self.export))
        head.lay.addLayout(hbox(ring, 18, info, None, actions, spacing=0))
        self.v.addWidget(head)

        # summary tiles
        grid = QGridLayout()
        grid.setSpacing(12)
        for i, s in enumerate(r.get("summary", [])):
            grid.addWidget(StatTile(s["label"], s["value"], s.get("sub", "")), i // 4, i % 4)
        self.v.addLayout(grid)

        # bottleneck
        self.v.addWidget(self._bottleneck(r))
        if r["app"] == "blender":
            self.v.addWidget(self._blender_breakdown(r["stats"]))

        # findings
        fc = Card(padding=18)
        self.filter_group = QButtonGroup(self)
        chips = hbox(spacing=6)
        for key, text in (("all", "All"), ("critical", "Critical"), ("warning", "Warnings"), ("info", "Suggestions")):
            b = QPushButton(text)
            b.setObjectName("Chip")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            if key == "all":
                b.setChecked(True)
            b.clicked.connect(lambda _=False, k=key: self._filter(k))
            self.filter_group.addButton(b)
            chips.addWidget(b)
        cats = sorted({f["category"] for f in r["findings"]})
        self.cat_combo = QComboBox()
        self.cat_combo.addItems(["All categories"] + cats)
        self.cat_combo.currentIndexChanged.connect(lambda _: self._filter(self._sev))
        chips.addStretch(1)
        chips.addWidget(self.cat_combo)
        fc.lay.addLayout(card_header("Findings", "Click a finding for the explanation and recommended action"))
        fc.lay.addLayout(chips)
        self.findings_box = vbox(spacing=8)
        fc.lay.addLayout(self.findings_box)
        self.v.addWidget(fc)
        self._sev = "all"
        self._filter("all")
        hw = r.get("hardware") or {}
        self.v.addWidget(label(f"Analysed against: {hw.get('cpu', '?')} · "
                               f"{', '.join(g['name'] for g in hw.get('gpus') or []) or 'no GPU detected'} · "
                               f"{hw.get('ram_gb', '?')} GB RAM", "Faint", wrap=True))

    def _filter(self, sev: str):
        self._sev = sev
        clear_layout(self.findings_box)
        cat = self.cat_combo.currentText()
        items = [f for f in self.report["findings"]
                 if (sev == "all" or f["severity"] == sev) and (cat == "All categories" or f["category"] == cat)]
        if not items:
            self.findings_box.addWidget(label("Nothing in this filter.", "Faint"))
        for f in items:
            self.findings_box.addWidget(FindingCard(f))

    def _bottleneck(self, r: dict) -> Card:
        b = r.get("bottleneck") or {}
        card = Card(padding=18)
        titles = {"vram": ("Limited by GPU memory", C["critical"], "gpu"),
                  "ram": ("Limited by system RAM", C["warning"], "memory"),
                  "compute": ("Compute-bound", C["info"], "cpu"),
                  "decode": ("Limited by media decoding", C["warning"], "film"),
                  "effects": ("Limited by effects processing", C["warning"], "sparkle"),
                  "balanced": ("No hard bottleneck", C["good"], "good")}
        t, color, ic = titles.get(b.get("primary", "balanced"), titles["balanced"])
        card.lay.addLayout(hbox(IconBadge(ic, color, 36, 19),
                                vbox(label("Hardware-aware assessment", "StatLabel"), label(t, "H2"), spacing=2), None,
                                Pill(f"Render/playback cost: {b.get('cost_level', '—')}", C["text2"]), spacing=12))
        for v in b.get("verdicts", []):
            card.lay.addWidget(label("• " + v, "Muted", wrap=True))
        if r["app"] == "blender" and b.get("breakdown"):
            bd = b["breakdown"]
            parts = [("Textures", bd.get("textures", 0), "#7C7CF8"), ("Geometry", bd.get("geometry", 0), "#3FB8A9"),
                     ("Buffers", bd.get("framebuffers", 0), "#E0A64B"), ("Volumes", bd.get("volumes", 0), "#E2738C"),
                     ("Overhead", bd.get("overhead", 0), "#4A4B55")]
            bar = StackBar()
            cap = b.get("vram_gb") if b.get("device") == "GPU" and b.get("vram_gb") else b.get("ram_gb")
            bar.setData(parts, cap or None, "VRAM" if b.get("device") == "GPU" and b.get("vram_gb") else "RAM")
            card.lay.addWidget(label("ESTIMATED RENDER MEMORY", "StatLabel"))
            card.lay.addWidget(bar)
            legend = hbox(spacing=14)
            for n, v, col in parts:
                dot = QWidget()
                dot.setFixedSize(8, 8)
                dot.setStyleSheet(f"background:{col};border-radius:4px;")
                legend.addLayout(hbox(dot, label(f"{n} {v:.2f} GB", "Faint"), spacing=5))
            legend.addStretch(1)
            card.lay.addLayout(legend)
        card.lay.addWidget(label(b.get("note", ""), "Faint", wrap=True))
        return card

    def _blender_breakdown(self, s: dict) -> QWidget:
        w = QWidget()
        g = QHBoxLayout(w)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(16)
        heavy = sorted([o for o in s["objects"] if o.get("evaluated")], key=lambda o: -o["evaluated"]["tris"])[:8]
        c1 = Card()
        c1.lay.addLayout(card_header("Heaviest objects", "Triangles after modifiers"))
        bl = BarList()
        bl.setData([(o["name"], o["evaluated"]["tris"], fmt_num(o["evaluated"]["tris"]), "#3FB8A9") for o in heavy])
        c1.lay.addWidget(bl)
        imgs = sorted([i for i in s["images"] if i["users"] > 0], key=lambda i: -i["memory_bytes"])[:8]
        c2 = Card()
        c2.lay.addLayout(card_header("Largest textures", "Uncompressed memory"))
        bl2 = BarList()
        bl2.setData([(f"{i['name']} ({i['width']}×{i['height']})", i["memory_bytes"], fmt_bytes(i["memory_bytes"]),
                      "#7C7CF8") for i in imgs])
        c2.lay.addWidget(bl2)
        if not heavy:
            c1.lay.addWidget(label("No mesh objects.", "Faint"))
        if not imgs:
            c2.lay.addWidget(label("No image textures.", "Faint"))
        g.addWidget(c1)
        g.addWidget(c2)
        return w

    def export(self):
        r = self.report
        if not r:
            return
        default = str(reports_dir() / f"{Path(r['path'].replace('resolve://', '')).stem} - ProjectIQ report.html")
        f, _ = QFileDialog.getSaveFileName(self, "Export report", default, "HTML report (*.html)")
        if not f:
            return
        Path(f).write_text(report_html(r), encoding="utf-8")
        state.toast.emit(f"Report exported to {Path(f).name}", "good")


def report_html(r: dict) -> str:
    e = html.escape
    sev_col = {"critical": "#E5484D", "warning": "#E0A64B", "info": "#5AA6E8", "good": "#46A758"}
    rows = "".join(
        f"<div class='f'><div class='t'><span class='s' style='background:{sev_col.get(f['severity'])}'></span>"
        f"<b>{e(f['title'])}</b> <span class='c'>{e(f['category'])} · {e(f['severity'])}</span></div>"
        f"<p>{e(f['detail'])}</p>" + (f"<p><i>Why it matters:</i> {e(f['why'])}</p>" if f.get('why') else "")
        + (f"<p><i>What to do:</i> {e(f['recommendation'])}</p>" if f.get('recommendation') else "") + "</div>"
        for f in r["findings"])
    tiles = "".join(f"<div class='tile'><div class='l'>{e(s['label'])}</div><div class='v'>{e(s['value'])}</div></div>"
                    for s in r.get("summary", []))
    verdicts = "".join(f"<li>{e(v)}</li>" for v in r.get("bottleneck", {}).get("verdicts", []))
    enh = "".join(f"<div class='f'><b>{e(f['title'])}</b> <span class='c'>{e(f['category'])}</span>"
                  f"<p>{e(f['detail'])}</p><p>{e(f['recommendation'])}</p></div>" for f in r.get("enhance", []))
    return f"""<!doctype html><meta charset="utf-8"><title>ProjectIQ report</title>
<style>body{{font:14px 'Segoe UI',sans-serif;background:#0E0F11;color:#E8E8EC;max-width:980px;margin:40px auto;padding:0 24px}}
h1{{font-weight:600;margin-bottom:4px}} .m{{color:#6E7079;font-family:Consolas,monospace;font-size:12px}}
.tiles{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:20px 0}}
.tile{{background:#16171A;border:1px solid #25262C;border-radius:10px;padding:12px}}
.l{{color:#6E7079;font-size:11px;text-transform:uppercase;letter-spacing:.4px}} .v{{font-size:20px;font-weight:600}}
.f{{background:#16171A;border:1px solid #25262C;border-radius:10px;padding:12px 16px;margin:8px 0}}
.f p{{color:#A3A4AD;margin:6px 0}} .c{{color:#6E7079;font-size:12px}}
.s{{display:inline-block;width:8px;height:8px;border-radius:4px;margin-right:8px}}
.h{{font-size:44px;font-weight:600}}</style>
<h1>{e(Path(r['path'].replace('resolve://', '')).name)}</h1><div class="m">{e(r['path'])}</div>
<p>{e(APP_LABELS.get(r['app'], r['app']))} · Generated {time.strftime('%d %b %Y %H:%M')} by ProjectIQ</p>
<div class="h" style="color:{health_color(r['health'])}">{r['health']}<span style="font-size:16px;color:#6E7079"> / 100 health</span></div>
<div class="tiles">{tiles}</div><h2>Hardware-aware assessment</h2><ul>{verdicts}</ul>
<p class="c">{e(r.get('bottleneck', {}).get('note', ''))}</p><h2>Findings</h2>{rows}
{'<h2>Creative recommendations</h2>' + enh if enh else ''}"""


class AnalysePage(QWidget):
    def __init__(self):
        super().__init__()
        self.worker = None
        outer, body, right = page_scaffold("Analyse", "Deep technical inspection of Blender, Resolve and After "
                                                      "Effects projects")
        self.history = QComboBox()
        self.history.setMinimumWidth(320)
        self.history.activated.connect(self._pick_history)
        right.layout().addWidget(self.history)
        self.new_btn = button("New analysis", icon_name="plus", on_click=self.show_drop)
        right.layout().addWidget(self.new_btn)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)

        self.stack = QStackedWidget()
        body.addWidget(self.stack)
        # drop page
        dp = QWidget()
        dl = vbox(spacing=16)
        self.drop = DropZone()
        self.drop.dropped.connect(self.start)
        self.drop.live_requested = self.start_live
        dl.addWidget(self.drop)
        self.recent_box = vbox(spacing=8)
        dl.addLayout(self.recent_box)
        dl.addStretch(1)
        dp.setLayout(dl)
        self.stack.addWidget(dp)
        # progress page
        pp = QWidget()
        pc = Card(padding=28, spacing=14)
        self.p_title = label("Analysing…", "H2")
        self.p_file = label("", "Mono")
        self.p_bar = QProgressBar()
        self.p_bar.setRange(0, 100)
        self.p_stage = label("", "Muted")
        pc.add(hbox(IconBadge("analyse", C["accent"], 40, 21), vbox(self.p_title, self.p_file, spacing=2), None,
                    button("Cancel", on_click=self.cancel), spacing=14), self.p_bar, self.p_stage)
        pp.setLayout(vbox(pc, None))
        self.stack.addWidget(pp)
        # report page
        self.report_view = ReportView()
        self.stack.addWidget(self.report_view)

        state.analyse_path.connect(self._external)
        state.open_report.connect(self.load_report)
        state.reports_changed.connect(self._fill_history)
        self._fill_history()
        self._fill_recent()

    def on_show(self):
        self._fill_recent()

    def browse(self):
        self.show_drop()
        self.drop.browse()

    def show_drop(self):
        self.stack.setCurrentIndex(0)
        self._fill_recent()

    def _external(self, path: str):
        if path:
            self.start(path)
        else:
            self.show_drop()

    def _fill_history(self):
        self.history.blockSignals(True)
        self.history.clear()
        self.history.addItem("Report history…", None)
        for r in get_db().reports(limit=100):
            self.history.addItem(f"{r['project_name']}  ·  {ago(r['created_at'])}  ·  {r['health']}", r["id"])
        self.history.blockSignals(False)

    def _fill_recent(self):
        clear_layout(self.recent_box)
        projects = get_db().recent_projects(5)
        if projects:
            self.recent_box.addWidget(label("RECENT PROJECTS", "StatLabel"))
        for p in projects:
            row = ClickCard(padding=12, spacing=0)
            row.lay.addLayout(hbox(IconLabel(p["app"], APP_COLORS.get(p["app"]), 18),
                                   vbox(label(p["name"], "H3"), label(p["path"], "Faint"), spacing=1), None,
                                   Pill(str(p["last_health"]) if p["last_health"] is not None else "—",
                                        health_color(p["last_health"])),
                                   button("Analyse again", "Ghost", "refresh",
                                          on_click=lambda _=False, path=p["path"]: self.start(path)), spacing=12))
            latest = get_db().latest_report(p["id"])
            if latest:
                row.clicked.connect(lambda rid=latest[0]: self.load_report(rid))
            self.recent_box.addWidget(row)

    def _pick_history(self, idx: int):
        rid = self.history.itemData(idx)
        if rid:
            self.load_report(rid)

    def load_report(self, rid: int):
        data = get_db().report_data(rid)
        if data:
            self.report_view.set_report(rid, data)
            self.stack.setCurrentIndex(2)

    # ------------------------------------------------------------------ running
    def start(self, path: str):
        if path.startswith("resolve://"):
            return self.start_live()
        if self.worker is not None:
            state.toast.emit("An analysis is already running.", "info")
            return
        self.p_title.setText(f"Analysing {Path(path).name}")
        self.p_file.setText(path)
        self.p_bar.setValue(0)
        self.p_stage.setText("Starting…")
        self.stack.setCurrentIndex(1)
        self.worker = run_bg(analyse_file, self._done, self._failed, self._progress, path)

    def start_live(self):
        if self.worker is not None:
            return
        self.p_title.setText("Analysing the open DaVinci Resolve project")
        self.p_file.setText("Live connection")
        self.p_bar.setValue(0)
        self.stack.setCurrentIndex(1)
        self.worker = run_bg(lambda progress, cancel: analyse_resolve_live(progress), self._done, self._failed,
                             self._progress)

    def _progress(self, v: int, msg: str):
        self.p_bar.setValue(v)
        if msg:
            self.p_stage.setText(msg)

    def _done(self, res):
        self.worker = None
        pid, rid, report = res
        self.report_view.set_report(rid, report)
        self.stack.setCurrentIndex(2)
        state.reports_changed.emit()
        name = Path(report["path"].replace("resolve://", "")).name
        state.toast.emit(f"{name}: health {report['health']}/100", "good" if report["health"] >= 80 else "info")
        state.notify.emit("Analysis complete", f"{name} — health {report['health']}/100")

    def _failed(self, msg: str):
        self.worker = None
        self.stack.setCurrentIndex(0)
        if msg.strip() != "Cancelled.":
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Analysis couldn't finish", msg)

    def cancel(self):
        if self.worker:
            self.worker.cancel.set()
