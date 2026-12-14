"""Dashboard: overview of projects, health, apps, recent analyses, assets and hardware."""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ...core.analysis import hardware
from ...core.apps import detect_apps
from ...core.db import get_db
from ...core.findings import LEVEL_ORDER, finding_level
from ...core.hardware import primary_gpu
from ...core import library as lib
from ..state import state
from ..theme import APP_COLORS, APP_LABELS, C, health_color
from ..widgets import (Card, ClickCard, HealthRing, IconBadge, IconLabel, LineChart, Pill, StatTile, ThumbLabel,
                       ago, button, card_header, clear_layout, hbox, label, level_pill, page_scaffold, run_bg, vbox)


class DashboardPage(QWidget):
    def __init__(self):
        super().__init__()
        outer, self.body, right = page_scaffold("Dashboard", self._greeting())
        right.layout().addWidget(button("Add library folder", icon_name="folder-plus", on_click=self._add_folder))
        right.layout().addWidget(button("Analyse project", "Primary", "analyse", on_click=self._analyse))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self._build()
        state.reports_changed.connect(self.refresh)
        state.library_changed.connect(self.refresh)
        state.apps_changed.connect(self.refresh)
        self.refresh()

    def _greeting(self) -> str:
        h = time.localtime().tm_hour
        part = "Good morning" if h < 12 else "Good afternoon" if h < 18 else "Good evening"
        return f"{part}. Here's the state of your creative projects."

    def _build(self):
        # Hero: continue the latest project, with live 3D liquid
        from ..liquid import LiquidHero
        self.hero = Card(padding=0)
        hrow = QHBoxLayout()
        hrow.setContentsMargins(0, 0, 8, 0)
        hrow.setSpacing(0)
        self.hero_box = vbox(spacing=10, margins=(26, 24, 12, 24))
        hrow.addLayout(self.hero_box, 6)
        self.liquid = LiquidHero(height=180, blobs=5, seed=11)
        self.liquid.setContentsMargins(0, 8, 0, 8)
        self.liquid.setMinimumWidth(300)
        hcol = QVBoxLayout()
        hcol.setContentsMargins(0, 8, 0, 8)
        hcol.addWidget(self.liquid)
        hrow.addLayout(hcol, 5)
        self.hero.lay.addLayout(hrow)
        self.body.addWidget(self.hero)

        # Quick actions
        qa = QHBoxLayout()
        qa.setSpacing(12)
        for title, sub, ic, color, fn in (
            ("Analyse a project", ".blend · .drp · .aep · .aepx", "analyse", C["accent"], self._analyse),
            ("Optimise", "Create a faster copy safely", "fix", C["good"], lambda: state.navigate.emit("fix")),
            ("Render Boost", "Animations in about half the time", "bolt", C["warning"],
             lambda: state.navigate.emit("boost")),
            ("Organise assets", "Index folders in place", "library", C["info"], lambda: state.navigate.emit("library")),
        ):
            c = ClickCard(padding=16, spacing=10)
            c.add(hbox(IconBadge(ic, color), None))
            c.add(vbox(label(title, "H3"), label(sub, "Faint"), spacing=2))
            c.clicked.connect(fn)
            qa.addWidget(c)
        self.body.addLayout(qa)

        # Stats row
        self.stats = {}
        row = QHBoxLayout()
        row.setSpacing(12)
        for key, lbl, ic, col in (("projects", "Projects", "file", C["accent"]), ("health", "Avg. health", "shield", None),
                                  ("issues", "Open issues", "alert", C["warning"]),
                                  ("assets", "Library assets", "library", C["rim"]),
                                  ("saved", "Optimisations", "bolt", C["good"])):
            t = StatTile(lbl, "—", "", ic, col)
            self.stats[key] = t
            row.addWidget(t)
        self.body.addLayout(row)

        # main grid
        grid = QGridLayout()
        grid.setSpacing(16)
        self.recent_card = Card()
        self.recent_card.lay.addLayout(card_header("Recent projects", "Health from the latest analysis",
                                                   button("View all", "Ghost", on_click=lambda: state.navigate.emit("insights"))))
        self.recent_box = vbox(spacing=2)
        self.recent_card.lay.addLayout(self.recent_box)
        self.recent_card.lay.addStretch(1)
        grid.addWidget(self.recent_card, 0, 0, 2, 1)

        self.apps_card = Card()
        self.apps_card.lay.addLayout(card_header("Connected applications", None,
                                                 button("Configure", "Ghost", on_click=lambda: state.navigate.emit("settings"))))
        self.apps_box = vbox(spacing=10)
        self.apps_card.lay.addLayout(self.apps_box)
        grid.addWidget(self.apps_card, 0, 1)

        self.hw_card = Card()
        self.hw_card.lay.addLayout(card_header("This workstation", "Used for hardware-aware analysis"))
        self.hw_box = vbox(spacing=10)
        self.hw_card.lay.addLayout(self.hw_box)
        grid.addWidget(self.hw_card, 1, 1)

        self.attention_card = Card()
        self.attention_card.lay.addLayout(card_header("Needs attention",
                                                      "Critical and high issues from each project's latest analysis"))
        self.attention_box = vbox(spacing=2)
        self.attention_card.lay.addLayout(self.attention_box)
        self.attention_card.lay.addStretch(1)
        grid.addWidget(self.attention_card, 2, 0)

        self.opt_card = Card()
        self.opt_card.lay.addLayout(card_header("Optimisation activity", "Safe copies made by the Smart Optimizer",
                                                button("Open Fix", "Ghost", on_click=lambda: state.navigate.emit("fix"))))
        self.opt_box = vbox(spacing=2)
        self.opt_card.lay.addLayout(self.opt_box)
        self.opt_card.lay.addStretch(1)
        grid.addWidget(self.opt_card, 2, 1)

        self.trend_card = Card()
        self.trend_card.lay.addLayout(card_header("Project health over time", "Every analysis, all projects"))
        self.trend = LineChart(170)
        self.trend_card.lay.addWidget(self.trend, 1)
        grid.addWidget(self.trend_card, 3, 0)

        self.analyses_card = Card()
        self.analyses_card.lay.addLayout(card_header("Recent analyses"))
        self.analyses_box = vbox(spacing=2)
        self.analyses_card.lay.addLayout(self.analyses_box)
        grid.addWidget(self.analyses_card, 3, 1)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        self.body.addLayout(grid)

        self.assets_card = Card()
        self.assets_card.lay.addLayout(card_header("Recently accessed assets", None,
                                                   button("Open library", "Ghost", on_click=lambda: state.navigate.emit("library"))))
        strip = QWidget()
        self.assets_row = hbox(spacing=12)
        strip.setLayout(self.assets_row)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setWidget(strip)
        sa.setFixedHeight(178)
        self.assets_card.lay.addWidget(sa)
        self.body.addWidget(self.assets_card)
        self.body.addStretch(1)

    # ------------------------------------------------------------------ data
    def on_show(self):
        self.refresh()
        # motion: numbers count up and cards rise in when the Dashboard is opened
        from ..motion import count_up, stagger_in
        for key, (num, fmt) in getattr(self, "_nums", {}).items():
            count_up(self.stats[key].value, num, fmt)
        stagger_in([self.hero, self.recent_card, self.apps_card, self.hw_card, self.attention_card, self.opt_card,
                    self.trend_card, self.analyses_card, self.assets_card])

    def refresh(self):
        db = get_db()
        projects = db.recent_projects(6)
        allp = db.query("SELECT COUNT(*) n, AVG(last_health) h FROM projects")
        n, avg = allp[0]["n"], allp[0]["h"]
        latest = db.query("SELECT r.* FROM reports r JOIN (SELECT project_id, MAX(created_at) m FROM reports "
                          "WHERE kind='analysis' GROUP BY project_id) x ON x.project_id=r.project_id AND x.m=r.created_at")
        issues = sum(r["issues_critical"] + r["issues_warning"] for r in latest)
        crit = sum(r["issues_critical"] for r in latest)
        self.stats["projects"].set(str(n), f"{len(latest)} analysed")
        self.stats["health"].set("—" if avg is None else f"{avg:.0f}", "out of 100")
        self.stats["health"].value.setStyleSheet(f"color:{health_color(None if avg is None else int(avg))}")
        self.stats["issues"].set(str(issues), f"{crit} critical" if crit else "")
        cnt = db.one("SELECT COUNT(*) n FROM assets")["n"]
        roots = db.one("SELECT COUNT(*) n FROM library_roots")["n"]
        self.stats["assets"].set(f"{cnt:,}", f"{roots} folder(s)")
        opt = db.one("SELECT COUNT(*) n FROM optimisations")["n"]
        self.stats["saved"].set(str(opt), "safe copies created")
        self._nums = {"projects": (n, lambda v: f"{v:,.0f}"), "issues": (issues, lambda v: f"{v:,.0f}"),
                      "assets": (cnt, lambda v: f"{v:,.0f}"), "saved": (opt, lambda v: f"{v:,.0f}")}
        if avg is not None:
            self._nums["health"] = (avg, lambda v: f"{v:.0f}")

        clear_layout(self.recent_box)
        if not projects:
            self.recent_box.addWidget(_empty("No projects yet", "Analyse a .blend, .drp or .aep file to begin.",
                                             "Analyse project", self._analyse))
        for p in projects:
            self.recent_box.addWidget(_project_row(p))

        clear_layout(self.analyses_box)
        reps = db.reports(limit=6)
        if not reps:
            self.analyses_box.addWidget(label("Reports appear here after your first analysis.", "Faint", wrap=True))
        for r in reps:
            row = ClickCard(padding=10, spacing=0)
            row.setObjectName("Inset")
            row.lay.addLayout(hbox(IconLabel(r["app"], APP_COLORS.get(r["app"], C["text2"]), 16),
                                   vbox(label(r["project_name"], "H3"),
                                        label(f"{ago(r['created_at'])} · {r['issues_critical']} critical · "
                                              f"{r['issues_warning']} warnings", "Faint"), spacing=1),
                                   None, Pill(str(r["health"] if r["health"] is not None else "—"),
                                              health_color(r["health"])), spacing=10))
            row.clicked.connect(lambda rid=r["id"]: state.open_report.emit(rid))
            self.analyses_box.addWidget(row)

        self._attention(db, latest)
        self._optimisations(db)
        self._hero(db, projects)

        hist = list(reversed(db.query("SELECT created_at, health FROM reports WHERE kind='analysis' "
                                      "ORDER BY created_at DESC LIMIT 40")))
        self.trend.setData([("Health", C["accent"], [h["health"] for h in hist])],
                           [time.strftime("%d %b", time.localtime(h["created_at"])) for h in hist])

        clear_layout(self.assets_row)
        assets = db.query("SELECT * FROM assets ORDER BY COALESCE(last_accessed, 0) DESC, mtime DESC LIMIT 8")
        if not assets:
            self.assets_row.addWidget(_empty("Your library is empty", "Add folders with textures, models, HDRIs "
                                             "and footage. Files stay where they are.", "Add library folder",
                                             self._add_folder))
        for a in assets:
            c = ClickCard(padding=8, spacing=6)
            t = ThumbLabel(132, 92)
            t.setImage(a["thumb"], _cat_icon(a["category"]))
            c.add(t, label(_elide(a["name"], 20), "H3"), label(a["category"], "Faint"))
            c.setFixedWidth(150)
            c.clicked.connect(lambda aid=a["id"]: (state.navigate.emit("library"),
                                                   state.library_changed.emit()))
            self.assets_row.addWidget(c)
        self.assets_row.addStretch(1)
        self._apps()
        self._hw()

    def _hero(self, db, projects):
        clear_layout(self.hero_box)
        self.hero_box.addWidget(label("CONTINUE WHERE YOU LEFT OFF" if projects else "WELCOME TO PROJECTIQ",
                                      "StatLabel"))
        if not projects:
            self.hero_box.addWidget(label("Analyse your first project", "H1"))
            self.hero_box.addWidget(label("Drop in a Blender, DaVinci Resolve or After Effects project. ProjectIQ "
                                          "reads it safely, finds what slows it down and shows how to fix it.",
                                          "Muted", wrap=True))
            self.hero_box.addStretch(1)
            self.hero_box.addLayout(hbox(button("Analyse a project", "Primary", "analyse", on_click=self._analyse),
                                         None))
            return
        p = projects[0]
        latest = db.latest_report(p["id"])
        ring = HealthRing(70, 7)
        ring.setHealth(p["last_health"])
        title = vbox(label(p["name"], "H1"),
                     label(f"{APP_LABELS.get(p['app'], p['app'])} · analysed {ago(p['last_opened'])}", "Muted"),
                     spacing=2)
        self.hero_box.addLayout(hbox(ring, title, None, spacing=16))
        if latest:
            rid, rep = latest
            lc = {k: v for k, v in (rep.get("levels") or {}).items() if v}
            bits = [f"{lc[k]} {k}" for k in ("critical", "high", "medium") if lc.get(k)]
            self.hero_box.addWidget(label(("Open issues: " + ", ".join(bits)) if bits else
                                          "No critical, high or medium issues in the latest analysis.", "Faint"))
        self.hero_box.addStretch(1)
        acts = hbox(spacing=8)
        if latest:
            acts.addWidget(button("Open report", "Primary", "analyse",
                                  on_click=lambda rid=latest[0]: state.open_report.emit(rid)))
            acts.addWidget(button("Optimise", icon_name="bolt", on_click=lambda rid=latest[0]: state.open_fix.emit(rid)))
        acts.addWidget(button("Re-analyse", "Ghost", "refresh", on_click=lambda: state.analyse_path.emit(p["path"])))
        acts.addStretch(1)
        self.hero_box.addLayout(acts)

    def _attention(self, db, latest):
        clear_layout(self.attention_box)
        items = []
        for r in latest:
            try:
                data = json.loads(r["data"])
            except (TypeError, ValueError):
                continue
            name = db.one("SELECT name FROM projects WHERE id=?", (r["project_id"],))
            for f in data.get("findings", []):
                lv = finding_level(f)
                if lv in ("critical", "high"):
                    items.append((LEVEL_ORDER[lv], -r["created_at"], lv, f["title"],
                                  name["name"] if name else "", r["id"]))
        items.sort()
        for _, _, lv, title, pname, rid in items[:5]:
            row = ClickCard(padding=10, spacing=0)
            row.setObjectName("Inset")
            row.lay.addLayout(hbox(IconLabel("critical" if lv == "critical" else "alert",
                                             C["critical"] if lv == "critical" else C["warning"], 16),
                                   vbox(label(_elide(title, 60), "H3"), label(pname, "Faint"), spacing=1),
                                   None, level_pill(lv), spacing=10))
            row.clicked.connect(lambda rid=rid: state.open_report.emit(rid))
            self.attention_box.addWidget(row)
        if len(items) > 5:
            self.attention_box.addWidget(label(f"+ {len(items) - 5} more in Analyse", "Faint"))
        if not items:
            msg = ("No critical or high issues in your latest analyses." if latest
                   else "Analyse a project and anything urgent will be listed here.")
            self.attention_box.addLayout(hbox(IconLabel("good", C["good"], 16), label(msg, "Muted", wrap=True),
                                              None, spacing=10, margins=(4, 6, 4, 6)))

    def _optimisations(self, db):
        clear_layout(self.opt_box)
        rows = db.optimisations(5)
        for o in rows:
            before = db.one("SELECT health FROM reports WHERE id=?", (o["before_report"],)) if o["before_report"] else None
            after = db.one("SELECT health FROM reports WHERE id=?", (o["after_report"],)) if o["after_report"] else None
            try:
                n = len(json.loads(o["changes"]))
            except (TypeError, ValueError):
                n = 0
            delta = None
            if before and after and before["health"] is not None and after["health"] is not None:
                delta = (before["health"], after["health"])
            row = ClickCard(padding=10, spacing=0)
            row.setObjectName("Inset")
            row.lay.addLayout(hbox(IconLabel("bolt", C["good"], 16),
                                   vbox(label(o["project_name"], "H3"),
                                        label(f"{ago(o['created_at'])} · {n} change{'s' if n != 1 else ''}", "Faint"),
                                        spacing=1), None,
                                   Pill(f"{delta[0]} → {delta[1]}", C["good"] if delta[1] >= delta[0] else C["critical"])
                                   if delta else Pill("Copy saved", C["text2"]), spacing=10))
            row.clicked.connect(lambda: state.navigate.emit("insights"))
            self.opt_box.addWidget(row)
        if not rows:
            self.opt_box.addWidget(label("Optimised copies you create in Fix appear here, with their health "
                                         "before and after. Originals are never modified.", "Muted", wrap=True))

    def _apps(self):
        clear_layout(self.apps_box)
        apps = detect_apps()
        for key in ("blender", "resolve", "aftereffects", "unreal"):
            a = apps[key]
            status = Pill("Connected" if a["installed"] else "Not found",
                          C["good"] if a["installed"] else C["text3"])
            sub = (f"{a['version'] or 'Installed'} · {'manual' if a['manual'] else 'auto-detected'}"
                   if a["installed"] else "Locate it in Settings")
            self.apps_box.addLayout(hbox(IconBadge(key, APP_COLORS[key], 32, 17),
                                         vbox(label(APP_LABELS[key], "H3"), label(sub, "Faint"), spacing=1),
                                         None, status, spacing=10))

    def _hw(self):
        def load(progress, cancel):
            return hardware()[0]

        def show(hw):
            clear_layout(self.hw_box)
            for ic, title, sub in workstation_rows(hw):
                self.hw_box.addLayout(hbox(IconLabel(ic, C["text3"], 17),
                                           vbox(label(_elide(title, 40), "H3"), label(sub, "Faint"), spacing=1),
                                           None, spacing=10))
        run_bg(load, show)

    # ------------------------------------------------------------------ actions
    def _analyse(self):
        state.navigate.emit("analyse")
        state.analyse_path.emit("")

    def _add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Add a folder to your library")
        if d:
            rid = lib.add_root(d)
            state.navigate.emit("library")
            QWidget.window(self).pages["library"].scan(rid)


def render_device(gpu: dict | None, mac: bool) -> str:
    """How Blender's Cycles (and Resolve) will use this computer's graphics, in the words the apps use."""
    if mac:
        if gpu and gpu.get("vendor") in ("Apple", "AMD"):
            return "Blender and Resolve render on it with Metal"
        return "Blender renders on the processor"
    if not gpu:
        return "Blender renders on the processor"
    name, vendor = gpu.get("name", ""), gpu.get("vendor", "")
    if vendor == "NVIDIA":
        return "Blender: OptiX (RTX ray tracing)" if any(t in name for t in ("RTX", "Quadro RTX", "A2000", "A4000",
                                                                              "A5000", "A6000", "Ada")) \
            else "Blender: CUDA"
    if vendor == "AMD":
        return "Blender: HIP"
    if vendor == "Intel" and "Arc" in name:
        return "Blender: oneAPI"
    return "Blender renders on the processor"


def workstation_rows(hw: dict, mac: bool | None = None) -> tuple:
    """The 'This workstation' lines, in each system's own terms. A Mac: chip, performance + efficiency cores, GPU
    cores, unified memory shared with the GPU, Metal, named volumes. Windows: CPU threads, GPU with its own VRAM and
    the Blender backend (OptiX / CUDA / HIP / oneAPI), system memory, drive letters."""
    import sys as _sys
    from ...core.hardware import primary_gpu
    mac = _sys.platform == "darwin" if mac is None else mac
    gpu = primary_gpu(hw)
    ram, avail = hw.get("ram_gb", 0) or 0, hw.get("ram_available_gb", 0) or 0
    if mac:
        unified = bool(gpu and gpu.get("unified"))
        p, e = hw.get("cpu_perf_cores"), hw.get("cpu_eff_cores")
        cores = (f"{p + e}-core CPU · {p} performance + {e} efficiency" if p and e
                 else f"{hw.get('cpu_cores')} cores · {hw.get('cpu_threads')} threads")
        chip = (hw.get("cpu") or "Mac").replace("(R)", "").replace("(TM)", "")
        if gpu:
            gname = gpu["name"] if not unified else (f"{gpu['cores']}-core GPU" if gpu.get("cores") else
                                                     "Built-in GPU")
            gsub = (f"Uses up to {gpu['vram_gb']:.0f} GB of the shared memory · {render_device(gpu, True)}"
                    if unified else f"{gpu['vram_gb']:.0f} GB graphics memory · {render_device(gpu, True)}")
        else:
            gname, gsub = "No graphics found", render_device(None, True)
        mem = (f"{ram:.0f} GB unified memory", f"Shared by the CPU and GPU · {avail:.0f} GB free now") if unified \
            else (f"{ram:.0f} GB memory", f"{avail:.0f} GB free now")
        rows = (("cpu", chip, cores), ("gpu", gname, gsub), ("memory",) + mem)
    else:
        rows = (("cpu", hw.get("cpu") or "CPU", f"{hw.get('cpu_cores')} cores · {hw.get('cpu_threads')} threads"),
                ("gpu", gpu["name"] if gpu else "No dedicated GPU detected",
                 (f"{gpu['vram_gb']:.0f} GB VRAM · " if gpu and gpu.get("vram_gb") else "")
                 + render_device(gpu, False)),
                ("memory", f"{ram:.0f} GB system memory", f"{avail:.0f} GB available now"))
    return rows + _storage_rows(hw, mac)


def _storage_rows(hw: dict, mac: bool = False) -> tuple:
    """Up to two real drives (largest first), with their type. A Mac names volumes ("Macintosh HD") and says
    internal / external; Windows shows the drive letter and SSD / HDD · NVMe / SATA / USB."""
    drives = [d for d in hw.get("storage") or [] if (d.get("total_gb") or 0) >= 16]
    rows = []
    for d in sorted(drives, key=lambda d: (d.get("mount") != "/", -(d.get("total_gb") or 0)))[:2]:
        if mac:
            name = d.get("name") or ("Macintosh HD" if d.get("mount") == "/" else
                                     str(d.get("mount", "")).rstrip("/").rsplit("/", 1)[-1] or "Drive")
            kind = " ".join(x for x in (d.get("location") or ("Internal" if d.get("mount") == "/" else ""),
                                        d.get("media_type") if d.get("media_type") not in ("Unknown", None) else "")
                            if x) + (f" · {d['bus']}" if d.get("bus") == "USB" else "")
            rows.append(("disk", f"{name}  {d['free_gb']:.0f} GB free of {d['total_gb']:.0f} GB",
                         kind.strip() or "Drive"))
            continue
        kind = " · ".join(x for x in (d.get("media_type"), d.get("bus"))
                          if x and x not in ("Unknown", "Unspecified"))
        rows.append(("disk", f"{d['mount']}  {d['free_gb']:.0f} GB free of {d['total_gb']:.0f} GB",
                     kind or "Drive type not reported"))
    return tuple(rows)


def _project_row(p) -> QWidget:
    row = ClickCard(padding=10, spacing=0)
    row.setObjectName("Inset")
    ring = HealthRing(40, 4, show_label=True)
    ring.setHealth(p["last_health"], animate=False)
    exists = p["path"].startswith("resolve://") or Path(p["path"]).exists()
    row.lay.addLayout(hbox(ring, vbox(label(p["name"], "H3"),
                                      label(f"{APP_LABELS.get(p['app'], p['app'])} · {ago(p['last_opened'])}"
                                            + ("" if exists else " · file moved"), "Faint"), spacing=1),
                           None, button("Re-analyse", "Ghost", "refresh",
                                        on_click=lambda: state.analyse_path.emit(p["path"])), spacing=12))
    latest = get_db().latest_report(p["id"])
    if latest:
        row.clicked.connect(lambda rid=latest[0]: state.open_report.emit(rid))
    return row


def _empty(title: str, sub: str, action: str | None = None, fn=None) -> QWidget:
    w = QWidget()
    l = vbox(label(title, "H3"), label(sub, "Faint", wrap=True), spacing=4, margins=(4, 10, 4, 10))
    if action:
        l.addWidget(button(action, icon_name="plus", on_click=fn), 0, Qt.AlignLeft)
    w.setLayout(l)
    return w


def _cat_icon(cat: str) -> str:
    return {"Blender": "blender", "Resolve": "resolve", "After Effects": "aftereffects", "3D Models": "cube",
            "Textures": "image", "HDRIs": "sun", "Videos": "film", "Audio": "audio", "Materials": "sphere",
            "References": "image"}.get(cat, "file")


def _elide(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"
