"""Insights: history of analyses, health trends, optimisation results and hardware profiles."""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QComboBox, QHeaderView, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                               QWidget, QGridLayout, QMessageBox)

from ...core.analysis import hardware
from ...core.db import get_db
from ..nav import switch
from ..state import state
from ..theme import APP_COLORS, APP_LABELS, C, health_color
from ..widgets import (BarList, Card, Donut, IconLabel, LineChart, Pill, StatTile, ago, button, card_header,
                       clear_layout, hbox, label, page_scaffold, vbox)

PALETTE = ["#7C7CF8", "#3FB8A9", "#E0A64B", "#E2738C", "#5AA6E8", "#46A758", "#A3A4AD"]


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QTableWidget.NoEditTriggers)
    t.setSelectionBehavior(QTableWidget.SelectRows)
    t.setShowGrid(False)
    t.horizontalHeader().setStretchLastSection(True)
    t.setMinimumHeight(320)
    return t


class InsightsPage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, right = page_scaffold("Insights", "History, health trends, optimisation results and hardware",
                                           switch=switch("insights"))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.tabs = QTabWidget()
        body.addWidget(self.tabs)
        self.overview = QWidget()
        self.ov_l = vbox(spacing=16, margins=(0, 16, 0, 0))
        self.overview.setLayout(self.ov_l)
        self.tabs.addTab(self.overview, "Overview")

        rp = QWidget()
        rl = vbox(spacing=12, margins=(0, 16, 0, 0))
        self.proj_filter = QComboBox()
        self.proj_filter.currentIndexChanged.connect(self._fill_reports)
        rl.addLayout(hbox(label("Project", "H3"), self.proj_filter, None, spacing=10))
        self.rep_table = _table(["When", "Project", "Application", "Health", "Critical", "Warnings", "Suggestions"])
        self.rep_table.cellDoubleClicked.connect(self._open_report)
        rl.addWidget(self.rep_table, 1)
        rl.addLayout(hbox(label("Double-click a report to open it.", "Faint"), None,
                          button("Compare selected", icon_name="compare", on_click=self._compare),
                          button("Delete project history", "Ghost", "trash", on_click=self._delete_project)))
        rp.setLayout(rl)
        self.tabs.addTab(rp, "Reports")

        op = QWidget()
        ol = vbox(spacing=12, margins=(0, 16, 0, 0))
        self.opt_chart = BarList()
        oc = Card()
        oc.lay.addLayout(card_header("Health gained per optimisation", "After minus before"))
        oc.lay.addWidget(self.opt_chart)
        ol.addWidget(oc)
        self.opt_table = _table(["When", "Project", "Health before", "Health after", "Memory before", "Memory after",
                                 "Changes", "Output"])
        ol.addWidget(self.opt_table, 1)
        op.setLayout(ol)
        self.tabs.addTab(op, "Optimisations")

        hp = QWidget()
        self.hw_l = vbox(spacing=12, margins=(0, 16, 0, 0))
        hp.setLayout(self.hw_l)
        self.tabs.addTab(hp, "Hardware profiles")

        state.reports_changed.connect(self.refresh)
        self.refresh()

    def on_show(self):
        self.refresh()

    def refresh(self):
        self._overview()
        self._fill_projects()
        self._fill_opts()
        self._fill_hw()

    # ------------------------------------------------------------------ overview
    def _overview(self):
        clear_layout(self.ov_l)
        db = get_db()
        reps = db.query("SELECT r.*, p.name, p.app FROM reports r JOIN projects p ON p.id=r.project_id "
                        "WHERE r.kind='analysis' ORDER BY r.created_at")
        n_opt = db.one("SELECT COUNT(*) n FROM optimisations")["n"]
        row = hbox(spacing=12)
        avg = sum(r["health"] or 0 for r in reps) / len(reps) if reps else None
        row.addWidget(StatTile("Analyses run", str(len(reps)), "", "analyse"))
        row.addWidget(StatTile("Average health", f"{avg:.0f}" if avg is not None else "—", "", "shield",
                               health_color(int(avg)) if avg is not None else None))
        row.addWidget(StatTile("Critical found", str(sum(r["issues_critical"] for r in reps)), "", "critical"))
        row.addWidget(StatTile("Optimised copies", str(n_opt), "", "bolt"))
        self.ov_l.addLayout(row)

        # per-project health lines
        c = Card()
        c.lay.addLayout(card_header("Health by project", "Each point is an analysis; hover for values"))
        by_proj: dict[str, list] = {}
        for r in reps:
            by_proj.setdefault(r["name"], []).append(r)
        top = sorted(by_proj.items(), key=lambda kv: -kv[1][-1]["created_at"])[:6]
        n = max((len(v) for _, v in top), default=0)
        series = []
        for i, (name, rs) in enumerate(top):
            vals = [None] * (n - len(rs)) + [r["health"] for r in rs]
            series.append((name, PALETTE[i % len(PALETTE)], vals))
        chart = LineChart(220)
        chart.setData(series, [f"#{i + 1}" for i in range(n)])
        c.lay.addWidget(chart)
        legend = hbox(spacing=14)
        for name, col, _ in series:
            dot = QWidget()
            dot.setFixedSize(8, 8)
            dot.setStyleSheet(f"background:{col};border-radius:4px;")
            legend.addLayout(hbox(dot, label(name, "Faint"), spacing=5))
        legend.addStretch(1)
        c.lay.addLayout(legend)
        self.ov_l.addWidget(c)

        g = QGridLayout()
        g.setSpacing(16)
        # issues by category (latest report per project)
        cats: dict[str, int] = {}
        latest = {}
        for r in reps:
            latest[r["project_id"]] = r
        for r in latest.values():
            for f in json.loads(r["data"])["findings"]:
                if f["severity"] in ("critical", "warning"):
                    cats[f["category"]] = cats.get(f["category"], 0) + 1
        c2 = Card()
        c2.lay.addLayout(card_header("Open issues by category", "Latest analysis of each project"))
        bl = BarList()
        bl.setData([(k, v, str(v), PALETTE[i % len(PALETTE)]) for i, (k, v) in
                    enumerate(sorted(cats.items(), key=lambda kv: -kv[1])[:8])])
        c2.lay.addWidget(bl if cats else label("No open issues.", "Muted"))
        c2.lay.addStretch(1)
        g.addWidget(c2, 0, 0)
        # projects by app
        apps: dict[str, int] = {}
        for p in db.query("SELECT app FROM projects"):
            apps[p["app"]] = apps.get(p["app"], 0) + 1
        c3 = Card()
        c3.lay.addLayout(card_header("Projects by application"))
        d = Donut(130)
        d.setData([(APP_LABELS[k], v, APP_COLORS[k]) for k, v in apps.items()], str(sum(apps.values())))
        leg = vbox(spacing=6)
        for k, v in apps.items():
            leg.addLayout(hbox(IconLabel(k, APP_COLORS[k], 15), label(APP_LABELS[k]), None, label(str(v), "Faint"),
                               spacing=8))
        leg.addStretch(1)
        row3 = hbox(d, 24, leg, spacing=0)
        row3.setAlignment(Qt.AlignTop)
        c3.lay.addLayout(row3)
        c3.lay.addStretch(1)
        g.addWidget(c3, 0, 1)
        self.ov_l.addLayout(g)
        self.ov_l.addStretch(1)

    # ------------------------------------------------------------------ reports
    def _fill_projects(self):
        self.proj_filter.blockSignals(True)
        cur = self.proj_filter.currentData()
        self.proj_filter.clear()
        self.proj_filter.addItem("All projects", None)
        for p in get_db().query("SELECT id, name FROM projects ORDER BY name"):
            self.proj_filter.addItem(p["name"], p["id"])
            if p["id"] == cur:
                self.proj_filter.setCurrentIndex(self.proj_filter.count() - 1)
        self.proj_filter.blockSignals(False)
        self._fill_reports()

    def _fill_reports(self, *_):
        rows = get_db().reports(self.proj_filter.currentData(), limit=500)
        t = self.rep_table
        t.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [time.strftime("%d %b %Y  %H:%M", time.localtime(r["created_at"])), r["project_name"],
                    APP_LABELS.get(r["app"], r["app"]), str(r["health"]), str(r["issues_critical"]),
                    str(r["issues_warning"]), str(r["issues_info"])]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j == 0:
                    it.setData(Qt.UserRole, r["id"])
                if j == 3:
                    it.setForeground(QColor(health_color(r["health"])))
                t.setItem(i, j, it)
        t.resizeColumnsToContents()

    def _open_report(self, row, _col):
        rid = self.rep_table.item(row, 0).data(Qt.UserRole)
        state.open_report.emit(rid)
        self.window().pages["analyse"].load_report(rid)

    def _compare(self):
        rows = sorted({i.row() for i in self.rep_table.selectedIndexes()})
        if len(rows) != 2:
            QMessageBox.information(self, "Compare reports", "Select exactly two reports (Ctrl+click) to compare.")
            return
        db = get_db()
        a, b = (db.report_data(self.rep_table.item(r, 0).data(Qt.UserRole)) for r in rows[::-1])
        ta = {f["title"] for f in a["findings"]}
        tb = {f["title"] for f in b["findings"]}
        msg = (f"Health: {a['health']} → {b['health']}\n\n"
               f"Resolved ({len(ta - tb)}):\n  " + "\n  ".join(sorted(ta - tb) or ["—"]) +
               f"\n\nNew ({len(tb - ta)}):\n  " + "\n  ".join(sorted(tb - ta) or ["—"]))
        bm, am = b.get("bottleneck", {}).get("memory_estimate_gb"), a.get("bottleneck", {}).get("memory_estimate_gb")
        if am and bm:
            msg += f"\n\nEstimated GPU render memory: {am:.2f} GB → {bm:.2f} GB"
        QMessageBox.information(self, "Report comparison (older → newer)", msg)

    def _delete_project(self):
        pid = self.proj_filter.currentData()
        if not pid:
            QMessageBox.information(self, "Delete history", "Choose a project first.")
            return
        if QMessageBox.question(self, "Delete history", "Delete all reports for this project from ProjectIQ?\n"
                                                         "Your project files are not affected.") == QMessageBox.Yes:
            get_db().remove_project(pid)
            state.reports_changed.emit()

    # ------------------------------------------------------------------ optimisations
    def _fill_opts(self):
        db = get_db()
        rows = db.optimisations()
        t = self.opt_table
        t.setRowCount(len(rows))
        bars = []
        for i, o in enumerate(rows):
            before = db.report_data(o["before_report"]) if o["before_report"] else None
            after = db.report_data(o["after_report"]) if o["after_report"] else None
            hb = before["health"] if before else None
            ha = after["health"] if after else None
            mb = (before or {}).get("bottleneck", {}).get("memory_estimate_gb")
            ma = (after or {}).get("bottleneck", {}).get("memory_estimate_gb")
            vals = [time.strftime("%d %b %Y %H:%M", time.localtime(o["created_at"])), o["project_name"],
                    "—" if hb is None else str(hb), "—" if ha is None else str(ha),
                    "—" if mb is None else f"{mb:.2f} GB", "—" if ma is None else f"{ma:.2f} GB",
                    str(len(json.loads(o["changes"]))), o["output_path"]]
            for j, v in enumerate(vals):
                t.setItem(i, j, QTableWidgetItem(v))
            if hb is not None and ha is not None:
                bars.append((f"{o['project_name']} · {ago(o['created_at'])}", max(0.1, ha - hb), f"{ha - hb:+d}",
                             C["good"] if ha >= hb else C["critical"]))
        t.resizeColumnsToContents()
        self.opt_chart.setData(bars[:8])

    # ------------------------------------------------------------------ hardware
    def _fill_hw(self):
        clear_layout(self.hw_l)
        self.hw_l.addLayout(hbox(label("Profiles are recorded automatically when your hardware changes. Each report "
                                       "remembers the hardware it was evaluated against.", "Muted", wrap=True), None,
                                 button("Refresh this PC", icon_name="refresh", on_click=self._refresh_hw)))
        for h in get_db().hardware_profiles():
            d = json.loads(h["data"])
            c = Card(padding=16)
            gpus = ", ".join(f"{g['name']} ({g['vram_gb']:.0f} GB)" if g.get("vram_gb") else g["name"]
                             for g in d.get("gpus", [])) or "No GPU detected"
            c.lay.addLayout(hbox(label(h["name"] or "Profile", "H2"), None,
                                 label(time.strftime("%d %b %Y", time.localtime(h["created_at"])), "Faint")))
            for ic, txt in (("cpu", f"{d.get('cpu')} · {d.get('cpu_cores')}C/{d.get('cpu_threads')}T"),
                            ("gpu", gpus), ("memory", f"{d.get('ram_gb')} GB RAM"),
                            ("disk", " · ".join(f"{s['mount']} {s['free_gb']:.0f}/{s['total_gb']:.0f} GB free"
                                                for s in d.get("storage", [])) or "—"),
                            ("settings", d.get("os", ""))):
                c.lay.addLayout(hbox(IconLabel(ic, C["text3"], 16), label(txt, wrap=True, sel=True), None, spacing=10))
            self.hw_l.addWidget(c)
        self.hw_l.addStretch(1)

    def _refresh_hw(self):
        hardware(refresh=True)
        self._fill_hw()
        state.toast.emit("Hardware profile refreshed", "good")
