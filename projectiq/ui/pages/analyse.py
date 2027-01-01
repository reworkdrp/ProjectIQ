"""Analyse: import a project, run a safe background scan, browse the detailed report."""
from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLineEdit,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
                               QStackedWidget, QGridLayout, QAbstractItemView, QInputDialog, QMessageBox)

from ...core.db import get_db
from ...core.findings import LEVEL_LABELS, LEVELS, finding_level, fmt_bytes, fmt_num, level_counts
from ...core.coverage import coverage
from ...core.inventory import inventory
from ...core.analysis import analyse_file, analyse_resolve_live
from .. import icons
from ..nav import switch
from ..state import state
from ..theme import APP_COLORS, C, LEVEL_COLORS, SEV_COLORS, health_color
from ..widgets import (BarList, Card, HealthRing, IconBadge, IconLabel, Pill, StackBar, StatTile, button,
                       card_header, clear_layout, hbox, label, level_pill, page_scaffold, run_bg, vbox, ago)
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
        l.addWidget(label("Blender .blend  ·  DaVinci Resolve .drp  ·  After Effects .aep / .aepx  ·  Unreal .uproject",
                          "Faint"),
                    0, Qt.AlignCenter)
        row = hbox(None, button("Browse files…", "Primary", "folder", on_click=self.browse), None)
        l.addSpacing(4)
        l.addLayout(row)
        open_row = hbox(None, label("Analyse the project that's open in", "Faint"), spacing=8)
        for app_id, text, tip in (("blender", "Blender", "The .blend file open in Blender (its last saved version)"),
                                  ("resolve", "DaVinci Resolve", "Connects to a running DaVinci Resolve via its "
                                                                 "scripting API"),
                                  ("aftereffects", "After Effects", "The project open in After Effects (its last "
                                                                    "saved version)"),
                                  ("unreal", "Unreal Engine", "The project open in the Unreal Editor")):
            open_row.addWidget(button(text, icon_name=app_id, tip=tip,
                                      on_click=lambda _=False, a=app_id: self.analyse_open(a)))
        open_row.addStretch(1)
        l.addLayout(open_row)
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

    def analyse_open(self, app_id: str):
        """Find the project currently open in Blender / After Effects (window titles, read-only) and analyse it;
        Resolve projects live in its database, so they go through Resolve's scripting connection."""
        if app_id == "resolve":
            return self.live()
        if app_id == "aftereffects" and getattr(self, "ae_live_requested", None):
            from ...core import ae_live
            if ae_live.ae_running():
                return self.ae_live_requested()      # read it from After Effects itself: full detail
        from ...core import activity
        label_ = {"blender": "Blender", "aftereffects": "After Effects", "unreal": "Unreal Engine"}[app_id]
        snap = activity.scan_open_projects(tracking=False)
        items = [i for i in snap["items"] if i["app"] == app_id]
        with_path = [i for i in items if i.get("path")]
        if not items:
            QMessageBox.information(self, "Analyse open project",
                                    f"{label_} isn't running, or no project is open in it.\n\nOpen your project in "
                                    f"{label_}, or use Browse files.")
            return
        if not with_path:
            QMessageBox.information(self, "Analyse open project",
                                    f"The project open in {label_} hasn't been saved yet (or its location isn't "
                                    "visible). Save it once, then try again — or use Browse files.")
            return
        pick = with_path[0]
        if len(with_path) > 1:
            names = [f"{i['name']}  —  {i['path']}" for i in with_path]
            choice, ok = QInputDialog.getItem(self, "Analyse open project", f"Several {label_} projects are open:",
                                              names, 0, False)
            if not ok:
                return
            pick = with_path[names.index(choice)]
        if pick.get("basis") == "estimate" and QMessageBox.question(
                self, "Analyse open project",
                f"After Effects doesn't show which project is open, so ProjectIQ took the most recent one from its "
                f"recent list:\n\n{pick['path']}\n\nAnalyse this project?") != QMessageBox.Yes:
            return
        if pick.get("unsaved"):
            state.toast.emit(f"{pick['name']} has unsaved changes — analysing its last saved version. Save in "
                             f"{label_} (Ctrl+S) to include them.", "info")
        self.dropped.emit(pick["path"])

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
                   Pill(f["category"], C["text2"], False), level_pill(finding_level(f)), self.chev, spacing=10)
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
        lc = level_counts(r["findings"])
        pills = [Pill(f"{lc[lv]} {LEVEL_LABELS[lv].lower()}", LEVEL_COLORS[lv]) for lv in LEVELS if lc[lv]]
        if not pills:
            pills = [Pill("No issues found", C["good"])]
        info = vbox(hbox(IconLabel(r["app"], APP_COLORS.get(r["app"]), 18), label(name, "H1"), None, spacing=10),
                    label(r["path"], "Mono", sel=True), hbox(*pills, None, spacing=6), spacing=6)
        actions = vbox(spacing=8)
        if self.show_actions:
            actions.addWidget(button("Optimise in Fix", "Primary", "fix",
                                     on_click=lambda: state.open_fix.emit(self.report_id)))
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
        self.v.addWidget(CoverageCard(r.get("coverage") or coverage(r["app"], r.get("stats") or {})))
        if r["app"] == "blender":
            self.v.addWidget(self._blender_breakdown(r["stats"]))
        secs = inventory(r["app"], r.get("stats") or {})
        if r["app"] in ("resolve", "aftereffects"):
            from ..inspector_view import InspectorPanel
            self.v.addWidget(InspectorPanel(r))
        self._add_nodes(r)
        if secs:
            self.v.addWidget(InventoryCard(secs))

        # findings
        fc = Card(padding=18)
        self.filter_group = QButtonGroup(self)
        chips = hbox(spacing=6)
        for key, text in (("all", "All"),) + tuple((lv, LEVEL_LABELS[lv]) for lv in LEVELS if lc[lv]):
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
        self.v.addStretch(1)
        from ..motion import stagger_in
        stagger_in([self.v.itemAt(i).widget() for i in range(self.v.count()) if self.v.itemAt(i).widget()][:8])

    def _add_nodes(self, r: dict):
        """Every node, layer and effect of the project."""
        from ..deep_view import DeepBrowser
        app, path, kw = r["app"], r["path"], {}
        page = getattr(self.window(), "pages", {}).get("analyse") if self.show_actions else None
        src = (r.get("stats") or {}).get("source")
        if app == "unreal" and page:
            kw = {"on_read": lambda: page.start(path, nodes=True),
                  "read_text": "Read again" if r.get("deep") else "Read every node",
                  "hint": "" if r.get("deep") else
                  "Only Unreal can open its assets, so ProjectIQ starts it in the background to read them. That takes a "
                  "few minutes. Close the project in the Unreal Editor first. Nothing in it is changed."}
        elif app == "resolve" and src == "drp":
            kw = {"hint": "An exported .drp file doesn't hold the nodes in a readable form. Open the project in DaVinci "
                          "Resolve and analyse it from there to see every node."}
        elif app == "aftereffects" and src != "jsx" and page:
            kw = {"on_read": page.start_ae_live, "read_text": "Read from After Effects"}
        if not r.get("deep") and not kw:
            kw = {"hint": "Analyse this project again to see them."}
        self.nodes = DeepBrowser(app, **kw)
        self.v.addWidget(self.nodes)
        if r.get("deep"):
            self.nodes.load(path)

    def _filter(self, sev: str):
        self._sev = sev
        clear_layout(self.findings_box)
        cat = self.cat_combo.currentText()
        items = [f for f in self.report["findings"]
                 if (sev == "all" or finding_level(f) == sev) and (cat == "All categories" or f["category"] == cat)]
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
                  "storage": ("Limited by storage speed", C["warning"], "disk"),
                  "balanced": ("No hard bottleneck", C["good"], "good")}
        t, color, ic = titles.get(b.get("primary", "balanced"), titles["balanced"])
        card.lay.addLayout(hbox(IconBadge(ic, color, 36, 19),
                                vbox(label("Hardware-aware assessment", "StatLabel"), label(t, "H2"), spacing=2), None,
                                Pill(f"Render/playback cost: {b.get('cost_level', '—')}", C["text2"]), spacing=12))
        for v in b.get("verdicts", []):
            card.lay.addWidget(label("• " + v, "Muted", wrap=True))
        if r["app"] == "blender" and b.get("breakdown"):
            def mem_bar(title, parts, cap, cap_name):
                bar = StackBar()
                bar.setData(parts, cap or None, cap_name)
                card.lay.addWidget(label(title, "StatLabel"))
                card.lay.addWidget(bar)
                legend = hbox(spacing=14)
                for n, v, col in parts:
                    dot = QWidget()
                    dot.setFixedSize(8, 8)
                    dot.setStyleSheet(f"background:{col};border-radius:4px;")
                    legend.addLayout(hbox(dot, label(f"{n} {v:.2f} GB", "Faint"), spacing=5))
                legend.addStretch(1)
                card.lay.addLayout(legend)
            bd = b["breakdown"]
            if b.get("vram_gb"):
                gpu_parts = [("Textures", bd.get("textures", 0), "#7C7CF8"), ("Geometry", bd.get("geometry", 0), "#3FB8A9"),
                             ("Render buffers", bd.get("framebuffers", 0), "#E0A64B"),
                             ("Volumes", bd.get("volumes", 0), "#E2738C"), ("GPU overhead", bd.get("overhead", 0), "#4A4B55")]
                mem_bar("GRAPHICS CARD MEMORY (VRAM) — THIS SCENE ON YOUR " + (b.get("gpu") or "GPU").upper()
                        + ("" if b.get("device") == "GPU" else "  ·  this scene is set to render on the CPU"),
                        gpu_parts, b.get("vram_gb"), "VRAM")
            rb = b.get("ram_breakdown")
            if rb and b.get("ram_gb"):
                ram_parts = [("Textures", rb.get("textures", 0), "#7C7CF8"), ("Meshes", rb.get("meshes", 0), "#3FB8A9"),
                             ("Render engine's copy", rb.get("render_copy", 0), "#5AA6E8"),
                             ("Render result", rb.get("render_result", 0), "#E0A64B"),
                             ("Blender itself", rb.get("overhead", 0), "#4A4B55")]
                mem_bar("PC MEMORY (RAM) — BLENDER WITH THIS SCENE, WHILE RENDERING", ram_parts, b.get("ram_gb"), "RAM")
        if r["app"] == "blender":
            from ...core import forecast
            got = forecast.last(r.get("path") or "")
            real = []
            if got:
                if got.get("memory_mb") and got["device"] != "CPU":
                    real.append(f"{got['memory_mb'] / 1024:.1f} GB of VRAM")
                if got.get("ram_mb"):
                    real.append(f"{got['ram_mb'] / 1024:.1f} GB of RAM")
                real.append(f"{forecast.fmt_time(got['per_frame'])} per frame")
            card.lay.addLayout(hbox(label("Measured in your last test render: " + ", ".join(real) + "." if real else
                                          "These are estimates from the scene. A short test render measures the real memory and "
                                          "time.", "Faint"), None,
                                    button("Measure for real", None, "clock", on_click=lambda: self._measure(r.get("path") or "")),
                                    spacing=10))
        else:
            card.lay.addWidget(label(b.get("note", ""), "Faint", wrap=True))
        return card

    def _measure(self, path: str):
        state.navigate.emit("forecast")
        page = getattr(self.window(), "pages", {}).get("forecast")
        if page and path:
            page.set_path(path)

    def _blender_breakdown(self, s: dict) -> QWidget:
        w = QWidget()
        g = QHBoxLayout(w)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(16)
        # objects that share one mesh and don't change it are one thing in memory
        users: dict[str, int] = {}
        for o in s["objects"]:
            if o.get("evaluated") and o.get("mesh"):
                users[o["mesh"]] = users.get(o["mesh"], 0) + 1
        by: dict[str, dict] = {}
        for o in s["objects"]:
            if not o.get("evaluated") or not o["evaluated"]["tris"]:
                continue
            mods = [m for m in o.get("modifiers") or [] if m.get("show_render", True) or m.get("show_viewport", True)]
            k = o["name"] if mods or not o.get("mesh") else "mesh:" + o["mesh"]
            grp = by.setdefault(k, {"name": o["name"], "tris": o["evaluated"]["tris"], "n": 0, "mods": mods,
                                  "shared": users.get(o.get("mesh"), 0) > 1})
            grp["n"] += 1
        groups = sorted(by.values(), key=lambda g: -g["tris"])
        heavy = groups[:12]
        c1 = Card()
        c1.lay.addLayout(card_header("Heaviest objects", "What takes the most memory. Click one for details"))
        if heavy:
            from ..stage import Bars
            total = max(1, sum(g["tris"] for g in groups))
            info = label("", "Muted", wrap=True)
            tw = Bars([(g["name"], g["tris"], fmt_num(g["tris"])) for g in heavy])

            def tell(i):
                g = heavy[i]
                mods = ", ".join(dict.fromkeys(m["name"] for m in g["mods"]))
                info.setText(f"<b>{html.escape(g['name'])}</b> — {fmt_num(g['tris'])} triangles, {g['tris'] / total:.0%} of the "
                             "scene." + (f" Used {g['n']} times but stored once, so the copies are free." if g["n"] > 1 else "")
                             + (f" Its modifiers ({html.escape(mods)}) give it a copy of its own." if mods and g["shared"] else
                                f" Modifiers: {html.escape(mods)}." if mods else ""))
            tw.picked.connect(tell)
            c1.lay.addWidget(tw)
            c1.lay.addWidget(info)
            tell(0)
            self.towers = tw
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
        if self.report:
            from ..report_export import export_report
            ai_md = None
            row = get_db().one("SELECT data FROM reports WHERE kind='ai_analysis' AND project_id=(SELECT project_id "
                               "FROM reports WHERE id=?) ORDER BY created_at DESC LIMIT 1", (self.report_id,))
            if row:
                import json as _json
                ai_md = _json.loads(row["data"]).get("ai")
            export_report(self, self.report, ai_md)


class CoverageCard(Card):
    """Inspected / estimated / not accessible: never imply that unavailable data was read."""

    def __init__(self, cov: dict):
        super().__init__(padding=18)
        self.lay.addLayout(card_header("What this report is based on"))
        if cov.get("method"):
            self.lay.addWidget(label(cov["method"], "Muted", wrap=True))
        row = QHBoxLayout()
        row.setSpacing(12)
        for key, title, ic, col in (("inspected", "Inspected", "good", C["good"]),
                                    ("estimated", "Estimated", "info", C["warning"]),
                                    ("unavailable", "Not accessible", "alert", C["text3"])):
            items = cov.get(key) or []
            box = QFrame()
            box.setObjectName("Inset")
            bl = vbox(spacing=7, margins=(14, 12, 14, 12))
            bl.addLayout(hbox(IconLabel(ic, col, 15), label(title, "H3"), None,
                              Pill(str(len(items)), col), spacing=7))
            for it in items:
                bl.addWidget(label(it, "Faint", wrap=True))
            if not items:
                bl.addWidget(label("Nothing in this group.", "Faint"))
            bl.addStretch(1)
            box.setLayout(bl)
            row.addWidget(box, 1)
        self.lay.addLayout(row)


STATUS_COLORS = {"Missing": C["critical"], "Unused": C["text3"], "Packed": C["info"], "Very high": C["critical"],
                 "High": C["warning"]}


class InventoryCard(Card):
    """Tabbed, searchable tables of everything the analysis inspected."""

    ROW_H = 34

    def __init__(self, sections: list[dict]):
        super().__init__(padding=18)
        self.sections = sections
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter rows…")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(220)
        self.search.textChanged.connect(lambda _: self._fill())
        self.lay.addLayout(card_header("Project inventory", "Everything ProjectIQ read from the project",
                                       self.search))
        chips = hbox(spacing=6)
        self.group = QButtonGroup(self)
        for i, sec in enumerate(sections):
            b = QPushButton(f"{sec['title'].replace('&', '&&')}  {sec['total']:,}")
            b.setObjectName("Chip")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setChecked(i == 0)
            b.clicked.connect(lambda _=False, k=i: self.show_section(k))
            self.group.addButton(b, i)
            chips.addWidget(b)
        chips.addStretch(1)
        self.lay.addLayout(chips)
        self.sub = label("", "Faint")
        self.lay.addWidget(self.sub)
        self.table = QTableWidget(0, 1)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(self.ROW_H)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.setSortingEnabled(False)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.lay.addWidget(self.table)
        self.note = label("", "Faint")
        self.lay.addWidget(self.note)
        self.current = 0
        self.show_section(0)

    def show_section(self, i: int):
        self.current = i
        b = self.group.button(i)
        if b and not b.isChecked():
            b.setChecked(True)
        self.sub.setText(self.sections[i]["subtitle"])
        self._fill()

    def _fill(self):
        sec = self.sections[self.current]
        q = self.search.text().strip().lower()
        rows = [r for r in sec["rows"] if not q or any(q in c.lower() for c in r)]
        t = self.table
        t.clear()
        t.setColumnCount(len(sec["headers"]))
        t.setHorizontalHeaderLabels(sec["headers"])
        t.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, val in enumerate(row):
                it = QTableWidgetItem(val)
                it.setToolTip(val if len(val) > 40 else "")
                col = STATUS_COLORS.get(val)
                if col:
                    it.setForeground(QColor(col))
                t.setItem(i, j, it)
        hh = t.horizontalHeader()
        hh.setStretchLastSection(False)
        for j in range(len(sec["headers"])):
            hh.setSectionResizeMode(j, QHeaderView.ResizeToContents)
        wide = max(range(len(sec["headers"])), key=lambda j: max([len(r[j]) for r in rows] or [0]))
        hh.setSectionResizeMode(wide, QHeaderView.Stretch)
        visible = max(1, min(len(rows), 12))
        t.setFixedHeight(hh.sizeHint().height() + visible * self.ROW_H + 4)
        shown = len(rows)
        if not rows:
            self.note.setText("No rows match this filter." if q else "Nothing of this kind in the project.")
        elif sec["total"] > len(sec["rows"]) and not q:
            self.note.setText(f"Showing the first {len(sec['rows'])} of {sec['total']:,}.")
        else:
            self.note.setText(f"{shown:,} row{'s' if shown != 1 else ''}")


class AnalysePage(QWidget):
    def __init__(self):
        super().__init__()
        self.worker = None
        self._token = None
        self.setAcceptDrops(True)
        outer, body, right = page_scaffold("Analyse", "Deep technical inspection of Blender, Resolve, After Effects and "
                                                      "Unreal projects", switch=switch("analyse"))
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
        self.drop.ae_live_requested = self.start_ae_live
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
        from ..motion import LiquidProgress
        self.p_bar = LiquidProgress(height=16)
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
        state.analyse_live.connect(self._on_live)
        state.open_report.connect(self.load_report)
        state.reports_changed.connect(self._fill_history)
        self._fill_history()
        self._fill_recent()


    def _on_live(self, app: str):
        if app == "resolve":
            self.start_live()
        else:
            self.start_ae_live()
    def on_show(self):
        self._fill_recent()

    # a project dropped anywhere on the page counts, not only on the drop box
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if urls:
            e.acceptProposedAction()
            self.start(urls[0])

    def browse(self):
        self.show_drop()
        self.drop.browse()

    def show_drop(self):
        if self.worker is not None:  # "New analysis" while one runs: stop it, the page must never stay locked
            self.cancel()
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
    def start(self, path: str, nodes: bool = False):
        if path.startswith("resolve://"):
            return self.start_live()
        if self.worker is not None:
            self.cancel()  # the newest request wins
        self.p_title.setText(f"Analysing {Path(path).name}")
        self.p_file.setText(path)
        self.p_bar.setValue(0)
        self.p_stage.setText("Starting…")
        self.stack.setCurrentIndex(1)
        if nodes:
            self.worker = self._run(lambda progress, cancel: analyse_file(path, progress, cancel, nodes=True))
        else:
            self.worker = self._run(analyse_file, path)

    def start_live(self):
        if self.worker is not None:
            self.cancel()
        self.p_title.setText("Analysing the open DaVinci Resolve project")
        self.p_file.setText("Live connection")
        self.p_bar.setValue(0)
        self.p_stage.setText("Connecting to DaVinci Resolve…")
        self.stack.setCurrentIndex(1)
        self.worker = self._run(lambda progress, cancel: analyse_resolve_live(progress, cancel))

    def start_ae_live(self):
        if self.worker is not None:
            self.cancel()
        from ...core.analysis import analyse_ae_live
        self.p_title.setText("Analysing the open After Effects project")
        self.p_file.setText("Read from After Effects")
        self.p_bar.setValue(0)
        self.p_stage.setText("Asking After Effects…")
        self.stack.setCurrentIndex(1)
        self.worker = self._run(lambda progress, cancel: analyse_ae_live(progress, cancel))

    def _run(self, fn, *args):
        """Start a run; results of a run that was cancelled or replaced are ignored, so a slow or stuck
        background process can never lock the page."""
        self._token = token = object()
        w = run_bg(fn, lambda res: self._done(res) if self._token is token else None,
                   lambda msg: self._failed(msg) if self._token is token else None,
                   lambda v, m: self._progress(v, m) if self._token is token else None, *args)
        return w

    def _progress(self, v: int, msg: str):
        if v >= 0:                       # -1: just a new message (e.g. waiting for Resolve)
            self.p_bar.setValue(v)
        if msg:
            self.p_stage.setText(msg)

    def _done(self, res):
        self.worker = None
        self._token = None
        pid, rid, report = res
        self.report_view.set_report(rid, report)
        self.stack.setCurrentIndex(2)
        state.reports_changed.emit()
        name = Path(report["path"].replace("resolve://", "")).name
        state.toast.emit(f"{name}: health {report['health']}/100", "good" if report["health"] >= 80 else "info")
        state.notify.emit("Analysis complete", f"{name} — health {report['health']}/100")
        from ..motion import burst
        QTimer.singleShot(120, lambda: burst(self.report_view, "Analysis complete"))

    def _failed(self, msg: str):
        self.worker = None
        self._token = None
        self.stack.setCurrentIndex(0)
        if msg.strip() != "Cancelled.":
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Analysis couldn't finish", msg)

    def cancel(self):
        """Stops the background process and gives the page back straight away."""
        if self.worker:
            try:
                self.worker.cancel.set()
            except RuntimeError:
                pass
        self.worker = None
        self._token = None
        self.stack.setCurrentIndex(0)
        self._fill_recent()
