"""Advanced Project Insights (Pro): performance analytics, version history and comparison, optimisation tracking,
hardware-specific recommendations and a professional portfolio report."""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QGridLayout,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ...core.analysis import hardware
from ...core.db import get_db
from ...core.findings import fmt_num
from ...core.insights import hardware_advice, insights_html, optimisation_records, project_versions, \
    projects_with_history
from ...core.licensing import get_license
from ...core.paths import reports_dir
from ..motion import count_up, stagger_in
from ..state import state
from ..theme import C, LEVEL_COLORS
from ..widgets import (Card, LineChart, Pill, ProLockedCard, StatTile, button, card_header, clear_layout, hbox,
                       label, page_scaffold, vbox)


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setShowGrid(False)
    t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    t.verticalHeader().setDefaultSectionSize(34)
    return t


def _fit(t: QTableWidget, max_rows: int = 12):
    t.resizeColumnsToContents()
    t.horizontalHeader().setStretchLastSection(True)
    t.setFixedHeight(t.horizontalHeader().sizeHint().height() + 34 * max(1, min(t.rowCount(), max_rows)) + 4)


class InsightsProPage(QWidget):
    def __init__(self):
        super().__init__()
        self.project_id = None
        outer, self.body, right = page_scaffold(
            "Pro Insights", "Performance analytics, version history, optimisation results and advice for your "
            "hardware", pro=True)
        self.picker = QComboBox()
        self.picker.setMinimumWidth(300)
        self.picker.activated.connect(lambda i: self.load(self.picker.itemData(i)))
        right.layout().addWidget(self.picker)
        self.export_btn = button("Export professional report", "Primary", "download", on_click=self.export)
        right.layout().addWidget(self.export_btn)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.content = vbox(spacing=16)
        self.body.addLayout(self.content)
        self.body.addStretch(1)
        state.reports_changed.connect(self._fill)
        state.license_changed.connect(self.on_show)

    def _fill(self):
        self.picker.blockSignals(True)
        self.picker.clear()
        rows = projects_with_history()
        for r in rows:
            self.picker.addItem(f"{r['name']}  ·  {r['n']} analysis(es)", r["id"])
            if r["id"] == self.project_id:
                self.picker.setCurrentIndex(self.picker.count() - 1)
        self.picker.blockSignals(False)
        if self.project_id is None and rows:
            self.project_id = rows[0]["id"]

    def on_show(self):
        self._fill()
        self.load(self.project_id)

    def load(self, project_id):
        clear_layout(self.content)
        unlocked = get_license().has("insights_pro")
        self.export_btn.setVisible(unlocked)
        self.picker.setVisible(unlocked)
        if not unlocked:
            self.content.addWidget(ProLockedCard(
                "Advanced Project Insights", "See whether your projects are getting faster, and what made the "
                "difference.",
                ["Detailed performance analytics for every version of a project",
                 "Historical health tracking and multi-version comparison",
                 "Track the improvement from every optimisation",
                 "Recommendations specific to your CPU, GPU, RAM and drives",
                 "Exportable professional reports (PDF or HTML)"],
                lambda: (state.navigate.emit("settings"), self.window().pages["settings"].show_section("account"))))
            return
        self.project_id = project_id
        cards = []
        if project_id is None:
            c = Card(padding=28)
            c.add(label("No history yet", "H2"),
                  label("Analyse a project (and re-analyse it after changes) to build its history.", "Muted"))
            self.content.addWidget(c)
            cards.append(c)
        else:
            self.versions = project_versions(project_id)
            cards += [self._analytics(), self._versions()]
        cards += [self._optimisations(), self._hardware()]
        for c in cards[len(cards) - 2:] if project_id is None else cards:
            self.content.addWidget(c)
        stagger_in(cards)

    # ------------------------------------------------------------------ sections
    def _analytics(self) -> Card:
        vs = self.versions
        c = Card(padding=18)
        c.lay.addLayout(card_header("Performance analytics", f"{len(vs)} analysis(es) of this project, oldest to newest"))
        tiles = hbox(spacing=12)
        if vs:
            first, last = vs[0], vs[-1]
            dh = (last["health"] or 0) - (first["health"] or 0)
            t1 = StatTile("Health now", "0", f"{dh:+d} since first analysis", "shield",
                          C["good"] if dh >= 0 else C["critical"])
            count_up(t1.value, last["health"] or 0)
            tiles.addWidget(t1)
            if last.get("memory_gb") is not None and first.get("memory_gb"):
                pct = (1 - last["memory_gb"] / first["memory_gb"]) * 100
                tiles.addWidget(StatTile("Est. memory", f"{last['memory_gb']:.2f} GB",
                                         f"{pct:+.0f}% vs first" if pct else "unchanged", "memory", C["accent"]))
            if last.get("tris") is not None:
                tiles.addWidget(StatTile("Triangles", fmt_num(last["tris"]), f"first {fmt_num(first.get('tris') or 0)}",
                                         "cube", C["rim"]))
            tiles.addWidget(StatTile("Open issues", str(last["issues"]), f"{last['critical']} critical · "
                                     f"{last['high']} high", "alert", C["warning"]))
        c.lay.addLayout(tiles)
        labels = [time.strftime("%d %b", time.localtime(v["created_at"])) for v in vs]
        g = QGridLayout()
        g.setSpacing(16)
        charts = [("Health", "health", C["good"], 100)]
        if any(v.get("memory_gb") is not None for v in vs):
            charts.append(("Estimated memory (GB)", "memory_gb", C["accent"], None))
        if any(v.get("cost") is not None for v in vs):
            charts.append(("Render / playback cost index", "cost", C["accent2"], None))
        if any(v.get("tris") is not None for v in vs):
            charts.append(("Triangles (millions)", "tris", C["rim"], None))
        for i, (title, key, col, ymax) in enumerate(charts):
            box = vbox(spacing=4)
            box.addWidget(label(title.upper(), "StatLabel"))
            ch = LineChart(150, y_max=ymax)
            vals = [(v.get(key) or 0) / (1e6 if key == "tris" else 1) for v in vs]
            ch.setData([(title, col, vals)], labels)
            box.addWidget(ch)
            g.addLayout(box, i // 2, i % 2)
        c.lay.addLayout(g)
        return c

    def _versions(self) -> Card:
        vs = self.versions
        c = Card(padding=18)
        c.lay.addLayout(card_header("Version history", "Tick two versions to compare them in detail"))
        t = _table(["", "Analysed", "Health", "Est. memory", "Cost", "Triangles", "Critical", "High", "Issues"])
        t.setRowCount(len(vs))
        self.version_checks = []
        for i, v in enumerate(reversed(vs)):
            cb = QCheckBox()
            t.setCellWidget(i, 0, cb)
            self.version_checks.append((cb, v["report_id"], v["created_at"]))
            vals = [time.strftime("%d %b %Y %H:%M", time.localtime(v["created_at"])), str(v["health"]),
                    f"{v['memory_gb']:.2f} GB" if v.get("memory_gb") is not None else "—",
                    f"{v['cost']:g}" if v.get("cost") is not None else "—",
                    fmt_num(v["tris"]) if v.get("tris") is not None else "—",
                    str(v["critical"]), str(v["high"]), str(v["issues"])]
            for j, val in enumerate(vals, start=1):
                it = QTableWidgetItem(val)
                if j == 6 and v["critical"]:
                    it.setForeground(Qt.GlobalColor.red)
                t.setItem(i, j, it)
        _fit(t)
        c.lay.addWidget(t)
        self.cmp_hint = label("", "Faint")
        c.lay.addLayout(hbox(button("Compare selected versions", "Primary", "compare", on_click=self._compare),
                             self.cmp_hint, None, spacing=10))
        return c

    def _compare(self):
        picked = sorted([(ts, rid) for cb, rid, ts in self.version_checks if cb.isChecked()])
        if len(picked) != 2:
            self.cmp_hint.setText("Tick exactly two versions.")
            return
        state.navigate.emit("compare")
        page = self.window().pages.get("compare")
        if page is not None:
            page.compare_ids(picked[0][1], picked[1][1])

    def _optimisations(self) -> Card:
        recs = optimisation_records()
        c = Card(padding=18)
        c.lay.addLayout(card_header("Optimisation tracking", "What each optimised copy changed"))
        gains = [r["health_gain"] for r in recs if r.get("health_gain") is not None]
        mem = [r["memory_saved_pct"] for r in recs if r.get("memory_saved_pct") is not None]
        tiles = hbox(spacing=12)
        t1 = StatTile("Optimised copies", "0", "originals never modified", "bolt", C["accent"])
        count_up(t1.value, len(recs))
        tiles.addWidget(t1)
        tiles.addWidget(StatTile("Avg. health gain", f"{sum(gains) / len(gains):+.1f}" if gains else "—",
                                 f"over {len(gains)} re-analysed copies" if gains else "re-analysed copies only",
                                 "shield", C["good"]))
        tiles.addWidget(StatTile("Avg. memory saved", f"{sum(mem) / len(mem):.0f}%" if mem else "—", "estimate",
                                 "memory", C["rim"]))
        c.lay.addLayout(tiles)
        if not recs:
            c.lay.addWidget(label("Create optimised copies in Fix or Smart Optimizer to track their results here.",
                                  "Faint"))
            return c
        t = _table(["Date", "Project", "Changes", "Health", "Memory saved", "Triangles saved", "Copy"])
        t.setRowCount(len(recs))
        for i, r in enumerate(recs):
            vals = [time.strftime("%d %b %Y %H:%M", time.localtime(r["created_at"])), r["project"], str(r["changes"]),
                    f"{r['health_before']} → {r['health_after']}" if r.get("health_after") is not None else "—",
                    f"{r['memory_saved_pct']}%" if r.get("memory_saved_pct") is not None else "—",
                    f"{r['tris_saved_pct']}%" if r.get("tris_saved_pct") is not None else "—",
                    Path(r["output"]).name]
            for j, val in enumerate(vals):
                t.setItem(i, j, QTableWidgetItem(val))
        _fit(t)
        c.lay.addWidget(t)
        return c

    def _hardware(self) -> Card:
        hw = hardware()[0]
        advice = hardware_advice(hw, self._latest_reports())
        c = Card(padding=18)
        c.lay.addLayout(card_header("Recommendations for this hardware", "Based on this PC and your analysed projects"))
        for a in advice:
            lvl = {"high": "high", "medium": "medium"}.get(a["level"], "info")
            c.lay.addLayout(hbox(Pill(a["level"].title(), LEVEL_COLORS.get(lvl, C["text2"])),
                                 vbox(label(a["title"], "H3"), label(a["detail"], "Muted", wrap=True), spacing=2),
                                 spacing=12))
        if not advice:
            c.lay.addWidget(label("No hardware concerns for your current projects.", "Muted"))
        self._advice = advice
        return c

    def _latest_reports(self) -> list[dict]:
        db = get_db()
        rows = db.query("SELECT r.data FROM reports r JOIN (SELECT project_id, MAX(created_at) m FROM reports WHERE "
                        "kind='analysis' GROUP BY project_id) x ON x.project_id=r.project_id AND x.m=r.created_at")
        out = []
        for r in rows:
            try:
                out.append(json.loads(r["data"]))
            except (TypeError, ValueError):
                pass
        return out

    # ------------------------------------------------------------------ export
    def export(self):
        if not get_license().has("insights_pro"):
            return
        hw = hardware()[0]
        name = self.picker.currentText().split("  ·  ")[0] if self.picker.count() else "All projects"
        versions = project_versions(self.project_id) if self.project_id else []
        html_text = insights_html(name, versions, optimisation_records(),
                                  hardware_advice(hw, self._latest_reports()), hw)
        default = str(reports_dir() / f"{name} - ProjectIQ insights.pdf")
        f, chosen = QFileDialog.getSaveFileName(self, "Export professional insights report", default,
                                                "PDF document (*.pdf);;HTML report (*.html)")
        if not f:
            return
        if "PDF" in chosen and not f.lower().endswith(".pdf"):
            f += ".pdf"
        if f.lower().endswith(".pdf"):
            from ..report_export import write_pdf
            write_pdf(html_text, f)
        else:
            if not f.lower().endswith(".html"):
                f += ".html"
            Path(f).write_text(html_text, encoding="utf-8")
        state.toast.emit(f"Report saved: {Path(f).name}", "good")
