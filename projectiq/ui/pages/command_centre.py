"""Command Centre: the home screen — every creative app, live hardware, project health, recent work, renders,
warnings, recommended next steps and every tool, at a glance."""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QProgressBar, QPushButton, QVBoxLayout, QWidget

from ...core.db import get_db
from ...core.licensing import get_license
from ..nav import switch
from ..perf import hub
from ..platform_text import IS_MAC
from ..state import state
from ..theme import APP_COLORS, C
from ..viz import Gauge, MetricCard, fmt_gb, pct
from ..widgets import (Card, ClickCard, IconBadge, LineChart, Pill, ago, button, card_header, clear_layout, hbox,
                       label, page_scaffold, pro_tag, run_bg, vbox)

TOOLS = [  # (key, title, line, icon, pro)
    ("analyse", "Analyse", "Health check & inspectors for any project", "analyse", False),
    ("fix", "Fix", "One-click fixes, always on a safe copy", "fix", False),
    ("forecast", "Render Forecast", "How long your render will really take", "clock", False),
    ("deliver", "Export Check", "Finds glitches in finished videos", "search", False),
    ("convert", "Convert", "Sequences, proxies, GIFs, vertical versions", "refresh", False),
    ("space", "Space Saver", "Clear the caches your apps leave behind", "disk", False),
    ("nodes", "Presets & Nodes", "Your node groups, Fusion nodes, presets, LUTs", "nodes", False),
    ("versions", "Versions", "Every save backed up, restore in one click", "history", False),
    ("pack", "Pack & share", "A project and all its files in one zip", "box", False),
    ("ai_analysis", "AI Analysis", "A senior TD reviews your project", "sparkle", True),
    ("colour", "Colour Assistant", "Match shots and grade with AI", "palette", True),
]


class QuickBar(QFrame):
    """The pill of quick actions at the top right."""

    def __init__(self, items):
        super().__init__()
        self.setObjectName("QuickBar")
        self.setStyleSheet(f"QFrame#QuickBar{{background:{C['surface2']};border:1px solid {C['border']};"
                           "border-radius:20px;}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(5, 5, 5, 5)
        lay.setSpacing(2)
        for i, (text, fn) in enumerate(items):
            b = QPushButton(text.replace("&", "&&"))
            b.setCursor(Qt.PointingHandCursor)
            b.setObjectName("Primary" if i == 0 else "QuickBtn")
            if i:
                b.setStyleSheet("QPushButton#QuickBtn{background:transparent;border:none;padding:7px 14px;"
                                f"color:{C['text2']};font-weight:600;border-radius:15px;}}"
                                f"QPushButton#QuickBtn:hover{{color:{C['text']};background:{C['surface3']};}}")
            else:
                b.setStyleSheet("QPushButton{border-radius:15px;padding:7px 16px;}")
            b.clicked.connect(fn)
            lay.addWidget(b)


class CommandCentrePage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, right = page_scaffold(self._greeting(), "Your creative workflow at a glance",
                                           switch=switch("dashboard"))
        right.layout().addWidget(QuickBar([
            ("Analyse project", lambda: state.navigate.emit("analyse")),
            ("Colour", lambda: state.navigate.emit("colour")),
            ("Free up space", lambda: state.navigate.emit("space")),
            ("Pack & share", lambda: state.navigate.emit("pack")),
        ]))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.body = body

        from ..stage import FlowMap, HomeStage
        self.stage = HomeStage([
            ("analyse", "Find what", "slows it", "Open a Blender, Resolve, After Effects or Unreal project and see every problem in "
             "plain words.", "Analyse a project"),
            ("forecast", "Know the", "render time", "A short test render tells you when the whole animation will be done, before you "
             "press Render.", "Time a render"),
            ("colour", "Give it", "a look", "38 looks previewed on your own shots, matched to any picture you like.", "Open Colour"),
            ("deliver", "Send it", "clean", "Catches black frames, glitches and bad sound before your client does.", "Check an export")])
        self.stage.opened.connect(state.navigate.emit)
        self.stage.chosen.connect(self._open_project)
        body.addWidget(self.stage)

        # the way through a project
        self.flow = FlowMap()
        self.flow.opened.connect(self._flow_open)
        body.addWidget(self.flow)

        # row 1: live hardware
        g = QGridLayout()
        g.setSpacing(14)
        # a Mac's GPU shares the computer's memory (unified memory), so the fourth gauge is the GPU's share of it;
        # on Windows it's the graphics card's own VRAM
        self.mac = IS_MAC
        self.cpu = MetricCard("CPU", "cpu", C["accent"], 100)
        self.ram = MetricCard("Unified memory" if self.mac else "Memory", "memory", C["accent2"])
        self.gpu = MetricCard("GPU", "gpu", C["accent3"], 100)
        self.vram = MetricCard("GPU memory in use" if self.mac else "VRAM", "layers", C["rim"])
        self._gpu_label = ""
        for i, c in enumerate((self.cpu, self.ram, self.gpu, self.vram)):
            g.addWidget(c, 0, i)
        body.addLayout(g)

        # row 2: work chart + project health gauge
        r2 = QHBoxLayout()
        r2.setSpacing(14)
        self.work = Card(padding=18, spacing=8)
        self.work_total = label("—", "Big")
        self.work_total.setStyleSheet("font-size:30px;font-weight:700;letter-spacing:-0.5px;")
        self.work_delta = Pill("", C["good"], False)
        self.work_delta.hide()
        self.work.lay.addLayout(card_header("Time on your projects", "Last 14 days, all apps",
                                            button("Activity", "Ghost", "chevron-right",
                                                   on_click=lambda: state.navigate.emit("activity"))))
        self.work.lay.addLayout(hbox(self.work_total, self.work_delta, None, spacing=10))
        self.chart = LineChart(200, None, "h")
        self.work.lay.addWidget(self.chart)
        r2.addWidget(self.work, 3)
        self.health = Card(padding=18, spacing=8)
        self.health_title = label("Project health", "H2")
        self.health_sub = label("", "Faint")
        self.health.lay.addLayout(hbox(vbox(self.health_title, self.health_sub, spacing=2), None,
                                       button("Open", "Ghost", "chevron-right", on_click=self._open_latest)))
        self.gauge = Gauge(240, "Health score")
        self.health.lay.addWidget(self.gauge)
        self.legend = QGridLayout()
        self.legend.setHorizontalSpacing(18)
        self.legend.setVerticalSpacing(6)
        self.health.lay.addLayout(self.legend)
        r2.addWidget(self.health, 2)
        body.addLayout(r2)

        # row 3: apps
        r3 = QHBoxLayout()
        r3.setSpacing(14)
        from .live import AppsCard, RecordingsCard, WorkstationCard
        self.apps = AppsCard()
        r3.addWidget(self.apps)
        body.addLayout(r3)

        # row 4: warnings + next steps
        r4 = QHBoxLayout()
        r4.setSpacing(14)
        self.warn = Card(padding=18, spacing=8)
        r4.addWidget(self.warn, 1)
        self.next = Card(padding=18, spacing=8)
        r4.addWidget(self.next, 1)
        body.addLayout(r4)

        # row 5: recordings + workstation
        r5 = QHBoxLayout()
        r5.setSpacing(14)
        self.recs = RecordingsCard()
        r5.addWidget(self.recs, 3)
        self.ws = WorkstationCard()
        r5.addWidget(self.ws, 2)
        body.addLayout(r5)

        # row 6: tools
        body.addLayout(card_header("Your tools", "Everything ProjectIQ can do"))
        tg = QGridLayout()
        tg.setSpacing(14)
        for i, (key, title, line, ic, pro) in enumerate(TOOLS):
            t = ClickCard(padding=16, spacing=6)
            t.lay.addLayout(hbox(IconBadge(ic, C["accent"], 34, 17), label(title, "H3"), None,
                                 pro_tag() if pro else None, spacing=10))
            t.lay.addWidget(label(line, "Faint", wrap=True))
            t.clicked.connect(lambda k=key: state.navigate.emit(k))
            tg.addWidget(t, i // 4, i % 4)
        body.addLayout(tg)
        body.addStretch(1)

        hub().sample.connect(self._on_sample)
        state.reports_changed.connect(self._refresh)
        state.activity_changed.connect(self._work)
        self._latest_rid = None
        self._apps_cache = None

    @staticmethod
    def _greeting() -> str:
        h = time.localtime().tm_hour
        part = "Good morning" if h < 12 else "Good afternoon" if h < 18 else "Good evening"
        name = (get_db().get_setting("user.name") or "").strip()
        return f"{part}, {name}" if name else part

    def on_show(self):
        hub().start()
        if not self._gpu_label:                # macOS doesn't name the GPU in its live statistics
            def name(progress=None, cancel=None):
                from ...core.analysis import hardware
                from ...core.hardware import primary_gpu
                g = primary_gpu(hardware()[0])
                if not g:
                    return ""
                if g.get("unified") and g.get("cores"):
                    return f"{g['cores']}-core Apple GPU · Metal"
                return g["name"] + (" · Metal" if self.mac else "")
            run_bg(name, lambda n: setattr(self, "_gpu_label", n or ""))
        self._refresh()

    def _refresh(self):
        self._work()
        self._health()
        self._flow()
        self.stage.show_projects(self.stage.app)
        self._apps()
        self._next_steps()
        if hub().last is not None:
            self._on_sample(hub().last)

    # ------------------------------------------------------------------ the way through a project
    def _flow(self):
        """Where the latest project stands: checked, fixed, timed, coloured, delivered."""
        rows = get_db().reports(limit=1)
        if not rows:
            self._flow_path = ""
            self.flow.set_nodes([("analyse", "1  ANALYSE", "Start here", "Drop in a project", False),
                                 ("fix", "2  FIX", "Fix", "One click, on a copy", False),
                                 ("forecast", "3  FORECAST", "Time it", "How long it will render", False),
                                 ("colour", "4  COLOUR", "Colour", "38 looks for your shots", False),
                                 ("deliver", "5  DELIVER", "Deliver", "Check, convert, pack", False)])
            return
        r = rows[0]
        data = r["data"] if isinstance(r["data"], dict) else json.loads(r["data"])
        path = data.get("path") or ""
        self._flow_path = path
        n = sum(1 for f in data.get("findings") or [] if f.get("severity") in ("critical", "warning"))
        from ...core import forecast
        fc = forecast.last(path) if data.get("app") == "blender" else None
        name = Path(path).name if path and "://" not in path else "Open project"
        self.flow.set_nodes([
            ("analyse", "1  ANALYSE", f"{r['health']} / 100", name, True),
            ("fix", "2  FIX", f"{n} to fix" if n else "All good", "One click, on a copy", True),
            ("forecast", "3  FORECAST", forecast.fmt_time(fc["total"]) if fc else "Not timed", f"{fc['frames']} frames" if fc else
             "Test how long it renders", bool(fc)),
            ("colour", "4  COLOUR", "Colour", "38 looks for your shots", False),
            ("deliver", "5  DELIVER", "Deliver", "Check, convert, pack", False)])

    def _open_project(self, path: str):
        """A project picked on the home stage opens in its own app."""
        from ...core.openin import open_project
        name = Path(path).name
        state.toast.emit(f"Opening {name}…", "info")
        run_bg(lambda progress=None, cancel=None: open_project(path), lambda _m: None,
               lambda m: state.toast.emit(m.split("\n")[0], "warning"))

    def _flow_open(self, key: str):
        state.navigate.emit(key)
        if key == "forecast" and self._flow_path.lower().endswith(".blend"):
            page = getattr(self.window(), "pages", {}).get("forecast")
            if page:
                page.set_path(self._flow_path)

    # ------------------------------------------------------------------ live
    def _on_sample(self, s):
        if not self.isVisible():
            return
        h = list(hub().monitor.history)
        open_apps = len(s.apps)
        self.stage.set_running({a["app"] for a in s.apps})
        self.cpu.set(pct(s.cpu), f"{open_apps} creative app{'s' if open_apps != 1 else ''} open", [x.cpu for x in h])
        ram_sub = (f"of {fmt_gb(s.ram_total)}" + (" · shared with the GPU" if self.mac else "")) if s.ram_total else ""
        self.ram.set(fmt_gb(s.ram_used), ram_sub, [x.ram_used for x in h])
        if s.ram_total:
            self.ram.spark.max_value = s.ram_total
        if s.gpu is None and s.vram_used is None:
            self.gpu.set("—", "Not available on this PC")
            self.vram.set("—", "")
        else:
            self.gpu.set(pct(s.gpu), (s.gpu_name or self._gpu_label or "")[:40], [x.gpu for x in h])
            vsub = ((f"up to {fmt_gb(s.vram_total)} of the shared memory" if self.mac else
                     f"of {fmt_gb(s.vram_total)}") if s.vram_total else "")
            self.vram.set(fmt_gb(s.vram_used), vsub, [x.vram_used for x in h])
            if s.vram_total:
                self.vram.spark.max_value = s.vram_total
        self.apps.update_sample(s)
        ws = hub().monitor.warnings(s)
        if [w[1] for w in ws] != getattr(self, "_live_ws", None):
            self._live_ws = [w[1] for w in ws]
            self._warnings()

    # ------------------------------------------------------------------ work
    def _work(self):
        db = get_db()
        days = 14
        now = time.time()
        start_today = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
        buckets = [0.0] * days
        for r in db.query("SELECT started_at, active_seconds FROM work_sessions WHERE started_at>=?",
                          (start_today - (days - 1) * 86400,)):
            i = int((r["started_at"] - (start_today - (days - 1) * 86400)) // 86400)
            if 0 <= i < days:
                buckets[i] += (r["active_seconds"] or 0) / 3600
        labels = [time.strftime("%d %b", time.localtime(start_today - (days - 1 - i) * 86400)) for i in range(days)]
        self.chart.setData([("Hours", C["accent"], [round(b, 2) for b in buckets])],
                           [lb if i % 3 == 0 or i == days - 1 else "" for i, lb in enumerate(labels)])
        week, prev = sum(buckets[7:]), sum(buckets[:7])
        self.work_total.setText(f"{week:.1f} h this week")
        if prev > 0:
            ch = (week - prev) / prev * 100
            self.work_delta.setText(f"{ch:+.0f}% vs last week")
            self.work_delta.setStyleSheet(f"color:{C['good'] if ch >= 0 else C['warning']};")
            self.work_delta.show()
        else:
            self.work_delta.hide()

    # ------------------------------------------------------------------ health
    def _health(self):
        rows = get_db().reports(limit=1)
        clear_layout(self.legend)
        if not rows:
            self._latest_rid = None
            self.health_title.setText("Project health")
            self.health_sub.setText("Analyse a project to see its score")
            self.gauge.set_score(None, "No project yet")
            return
        r = rows[0]
        self._latest_rid = int(r["id"])
        self.health_title.setText(r["project_name"])
        self.health_sub.setText(f"{ {'blender': 'Blender', 'resolve': 'DaVinci Resolve', 'aftereffects': 'After Effects'}.get(r['app'], r['app'])} · analysed {ago(r['created_at'])}")
        self.gauge.set_score(float(r["health"] or 0), "Health score")
        for i, (name, key, col) in enumerate((("Critical", "issues_critical", C["critical"]),
                                              ("Warnings", "issues_warning", C["warning"]),
                                              ("Tips", "issues_info", C["info"]))):
            dot = label("●")
            dot.setStyleSheet(f"color:{col};")
            self.legend.addLayout(hbox(dot, label(name, "Muted"), None, label(str(r[key] or 0), "H3"), spacing=6),
                                  0, i)

    def _open_latest(self):
        if self._latest_rid:
            state.open_report.emit(self._latest_rid)
        else:
            state.navigate.emit("analyse")

    # ------------------------------------------------------------------ apps
    def _apps(self):
        def job(progress=None, cancel=None):
            from ...core import activity
            from ...core.apps import detect_apps
            return detect_apps(), activity.scan_open_projects(tracking=False)

        def done(res):
            try:
                self.apps.set_static(*res)
            except RuntimeError:
                pass
        run_bg(job, done, lambda _m: None)

    # ------------------------------------------------------------------ warnings & next steps
    def _warnings(self):
        clear_layout(self.warn.lay)
        self.warn.lay.addLayout(card_header("Warnings", "Live hardware and your latest analysis"))
        items = []
        for lvl, text in (hub().monitor.warnings(hub().last) if hub().last else []):
            items.append((lvl, text))
        rows = get_db().reports(limit=1)
        if rows:
            data = get_db().report_data(int(rows[0]["id"])) or {}
            for f in [f for f in data.get("findings", []) if f.get("severity") == "critical"][:3]:
                items.append(("critical", f"{rows[0]['project_name']}: {f.get('title')}"))
            for f in [f for f in data.get("findings", []) if f.get("severity") == "warning"][:2]:
                items.append(("warning", f"{rows[0]['project_name']}: {f.get('title')}"))
        if not items:
            self.warn.lay.addLayout(hbox(IconBadge("good", C["good"], 28, 15), label("Nothing needs your attention.",
                                                                                      "Muted"), None, spacing=10))
        for lvl, text in items[:6]:
            self.warn.lay.addLayout(hbox(IconBadge("alert" if lvl != "info" else "info", C.get(lvl, C["info"]), 26, 14),
                                         label(text, wrap=True), spacing=10))

    def _next_steps(self):
        self._warnings()
        clear_layout(self.next.lay)
        self.next.lay.addLayout(card_header("Recommended next steps", "What would help most right now"))
        steps = []
        rows = get_db().reports(limit=1)
        if not rows:
            steps.append(("Analyse your first project", "Drop a .blend, .drp or .aep to get a health score",
                          lambda: state.navigate.emit("analyse")))
        else:
            r = rows[0]
            rid = int(r["id"])
            if (r["issues_critical"] or 0) + (r["issues_warning"] or 0):
                steps.append(("Fix the issues found", f"{r['issues_critical'] or 0} critical · "
                                                      f"{r['issues_warning'] or 0} warnings in {r['project_name']}",
                              lambda: state.open_fix.emit(rid)))
            if time.time() - float(r["created_at"]) > 3 * 86400:
                steps.append(("Re-analyse", f"{r['project_name']} was last checked {ago(r['created_at'])}",
                              lambda: state.navigate.emit("analyse")))
        if not get_db().get_setting("nodes.blender_library"):
            steps.append(("Save your best node setups", "Keep node groups, Fusion nodes, presets and LUTs in one place",
                          lambda: state.navigate.emit("nodes")))
        if not get_license().has("ai_analysis"):
            steps.append(("Try Pro free for 7 days", "AI Analysis, Smart Optimizer and Colour Assistant",
                          lambda: state.navigate.emit("settings")))
        for title, sub, fn in steps[:4]:
            self.next.lay.addLayout(hbox(vbox(label(title, "H3"), label(sub, "Faint"), spacing=1), None,
                                         button("Go", "Ghost", "chevron-right", on_click=fn), spacing=10))
