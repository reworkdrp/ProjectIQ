"""Compare (Pro): two analyses side by side — versions of a project, or before/after optimising."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtWidgets import QComboBox, QFrame, QGridLayout, QSizePolicy, QVBoxLayout, QWidget

from ...core.compare import compare_reports
from ...core.db import get_db
from ...core.findings import LEVEL_LABELS, LEVELS, finding_level
from ...core.licensing import get_license
from ..state import state
from ..theme import APP_COLORS, C, LEVEL_COLORS
from ..motion import stagger_in
from ..widgets import (Card, HealthRing, IconLabel, Pill, button, card_header, clear_layout, hbox,
                       label, level_pill, page_scaffold, pro_tag, vbox)

VERDICT = {"better": ("Better", C["good"]), "worse": ("Worse", C["critical"]), "same": ("Same", C["text3"]),
           "changed": ("Changed", C["info"])}


class ComparePage(QWidget):
    def __init__(self):
        super().__init__()
        outer, self.body, right = page_scaffold(
            "Compare", "Put two analyses side by side: versions of a project, or a project before and after "
            "optimising")
        self.a = QComboBox()
        self.b = QComboBox()
        for cb in (self.a, self.b):
            cb.activated.connect(lambda _: self.run())
        swap = button("Swap", "Ghost", "compare", on_click=self._swap)
        bar = Card(padding=14)
        bar.lay.addLayout(hbox(label("BASELINE", "StatLabel"), self.a, 6, swap, 6, label("COMPARED", "StatLabel"),
                               self.b, spacing=10))
        self.a.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.a.setMinimumWidth(200)
        self.b.setMinimumWidth(200)
        self.body.addWidget(bar)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.content = vbox(spacing=16)
        self.body.addLayout(self.content)
        self.body.addStretch(1)
        state.reports_changed.connect(self._fill)
        state.license_changed.connect(self.on_show)
        self._fill()

    # ------------------------------------------------------------------ data
    def _fill(self):
        rows = get_db().query(
            "SELECT r.id, r.created_at, r.health, p.name, p.app FROM reports r JOIN projects p ON p.id=r.project_id "
            "WHERE r.kind='analysis' ORDER BY r.created_at DESC LIMIT 300")
        for cb in (self.a, self.b):
            cur = cb.currentData()
            cb.blockSignals(True)
            cb.clear()
            cb.addItem("Choose an analysis…", None)
            for r in rows:
                when = time.strftime("%d %b %H:%M", time.localtime(r["created_at"]))
                cb.addItem(f"{r['name']}  ·  {when}  ·  health {r['health']}", r["id"])
                if r["id"] == cur:
                    cb.setCurrentIndex(cb.count() - 1)
            cb.blockSignals(False)
        self.rows = rows

    def on_show(self):
        self._fill()
        if self.a.currentData() is None and self.b.currentData() is None:
            self._suggest()
        self.run()

    def _suggest(self):
        """Default: the two most recent analyses of the most recently analysed project."""
        seen: dict[str, list] = {}
        for r in self.rows:                       # newest first
            seen.setdefault(r["name"], []).append(r)
            if len(seen[r["name"]]) == 2:
                newer, older = seen[r["name"]]
                self._select(self.a, older["id"])
                self._select(self.b, newer["id"])
                return

    def _select(self, cb: QComboBox, rid: int):
        i = cb.findData(rid)
        if i >= 0:
            cb.setCurrentIndex(i)

    def compare_ids(self, a: int, b: int):
        self._fill()
        self._select(self.a, a)
        self._select(self.b, b)
        self.run()

    def _swap(self):
        a, b = self.a.currentData(), self.b.currentData()
        if a and b:
            self._select(self.a, b)
            self._select(self.b, a)
            self.run()

    def _upsell(self) -> Card:
        c = Card(padding=18)
        c.lay.addLayout(hbox(pro_tag(), label("Advanced comparison", "H2"), None, spacing=8))
        for b in ("Health, memory, geometry, textures and render settings side by side with better / worse verdicts",
                  "Which issues were fixed, which are new and which remain",
                  "Compare many versions of a project at once in Pro Insights"):
            c.lay.addLayout(hbox(IconLabel("check", C["good"], 14), label(b, "Muted", wrap=True), spacing=8))
        c.lay.addLayout(hbox(button("Unlock Pro", "Primary", "crown", on_click=lambda: (
            state.navigate.emit("settings"), self.window().pages["settings"].show_section("account"))), None))
        return c

    # ------------------------------------------------------------------ view
    def run(self):
        clear_layout(self.content)
        ida, idb = self.a.currentData(), self.b.currentData()
        if not ida or not idb or ida == idb:
            c = Card(padding=28)
            c.add(label("Choose two analyses", "H2"),
                  label("Pick a baseline on the left and a newer analysis on the right. Re-analyse a project after "
                        "changing it, or analyse an optimised copy, to compare versions.", "Muted", wrap=True))
            if len(self.rows) < 2:
                c.add(hbox(button("Analyse a project", "Primary", "analyse",
                                  on_click=lambda: state.navigate.emit("analyse")), None))
            self.content.addWidget(c)
            return
        db = get_db()
        ra, rb = db.report_data(ida), db.report_data(idb)
        if not ra or not rb:
            return
        res = compare_reports(ra, rb)
        advanced = get_license().has("compare_advanced")
        cards = [self._header(ra, rb, res)]
        self.content.addWidget(cards[0])
        if not res["same_app"]:
            self.content.addWidget(label("These analyses are from different applications, so only health and "
                                         "issues are compared.", "Faint", wrap=True))
        grid = QGridLayout()
        grid.setSpacing(16)
        lv = self._levels(res)
        cards.append(lv)
        if advanced:
            m = self._metrics(res)
            cards.append(m)
            grid.addWidget(m, 0, 0)
            grid.addWidget(lv, 0, 1)
            grid.setColumnStretch(0, 3)
            grid.setColumnStretch(1, 2)
        else:
            up = self._upsell()
            cards.append(up)
            grid.addWidget(lv, 0, 0)
            grid.addWidget(up, 0, 1)
        self.content.addLayout(grid)
        if advanced:
            iss = self._issues(res)
            cards.append(iss)
            self.content.addWidget(iss)
        stagger_in(cards)

    def _side(self, r: dict, tag: str) -> QWidget:
        w = QFrame()
        w.setObjectName("Inset")
        ring = HealthRing(64, 6)
        ring.setHealth(r["health"])
        name = Path(r["path"].replace("resolve://", "")).name
        l = hbox(ring, vbox(label(tag, "StatLabel"), hbox(IconLabel(r["app"], APP_COLORS.get(r["app"]), 15),
                                                          label(name, "H2"), None, spacing=6),
                            label(r.get("path", ""), "Faint"), spacing=2), None, spacing=14, margins=(16, 14, 16, 14))
        w.setLayout(l)
        return w

    def _header(self, ra: dict, rb: dict, res: dict) -> Card:
        c = Card(padding=18)
        d = res["health_delta"]
        mid = vbox(spacing=2)
        if d is not None:
            col = C["good"] if d > 0 else C["critical"] if d < 0 else C["text2"]
            big = label(f"{d:+d}", "StatValue")
            big.setStyleSheet(f"color:{col}; font-size:30px;")
            mid.addWidget(big)
            mid.addWidget(label("health", "Faint"))
        row = hbox(self._side(ra, "BASELINE"), spacing=16)
        row.addLayout(mid)
        row.addWidget(self._side(rb, "COMPARED"))
        row.setStretch(0, 1)
        row.setStretch(2, 1)
        c.lay.addLayout(row)
        return c

    def _metrics(self, res: dict) -> Card:
        c = Card(padding=18)
        c.lay.addLayout(card_header("Metrics", "Baseline → compared"))
        g = QGridLayout()
        g.setHorizontalSpacing(16)
        g.setVerticalSpacing(10)
        for j, h in enumerate(("", "BASELINE", "COMPARED", "")):
            g.addWidget(label(h, "StatLabel"), 0, j)
        for i, m in enumerate(res["metrics"], start=1):
            g.addWidget(label(m["label"], "Muted"), i, 0)
            g.addWidget(label(m["a_text"]), i, 1)
            g.addWidget(label(m["b_text"], "H3"), i, 2)
            text, col = VERDICT[m["verdict"]]
            g.addWidget(Pill(text, col), i, 3)
        g.setColumnStretch(0, 1)
        c.lay.addLayout(g)
        return c

    def _levels(self, res: dict) -> Card:
        c = Card(padding=18)
        c.lay.addLayout(card_header("Issues by level"))
        for lv in LEVELS:
            x = res["levels"][lv]
            d = x["delta"]
            col = C["good"] if d < 0 else C["critical"] if d > 0 else C["text3"]
            dot = label("●")
            dot.setStyleSheet(f"color:{LEVEL_COLORS[lv]}; font-size:10px;")
            delta = label(f"{d:+d}" if d else "±0")
            delta.setStyleSheet(f"color:{col}; font-weight:600;")
            c.lay.addLayout(hbox(dot, label(LEVEL_LABELS[lv]), None, label(f"{x['a']} → {x['b']}", "Muted"), 12,
                                 delta, spacing=8))
        c.lay.addStretch(1)
        return c

    def _issues(self, res: dict) -> Card:
        c = Card(padding=18)
        c.lay.addLayout(card_header("What changed", f"{len(res['resolved'])} fixed · {len(res['new'])} new · "
                                                    f"{len(res['persisting'])} remaining"))
        cols = QGridLayout()
        cols.setSpacing(12)
        groups = (("Fixed", "good", C["good"], [(f, finding_level(f), None) for f in res["resolved"]]),
                  ("New", "alert", C["critical"], [(f, finding_level(f), None) for f in res["new"]]),
                  ("Still present", "info", C["text2"],
                   [(p["finding"], p["level_after"], p["change"]) for p in res["persisting"]]))
        for j, (title, ic, col, items) in enumerate(groups):
            box = QFrame()
            box.setObjectName("Inset")
            bl = vbox(spacing=8, margins=(14, 12, 14, 12))
            bl.addLayout(hbox(IconLabel(ic, col, 15), label(title, "H3"), None, Pill(str(len(items)), col),
                              spacing=7))
            for f, lv, ch in items[:12]:
                extra = {"better": "  ↓ less severe", "worse": "  ↑ more severe"}.get(ch or "", "")
                bl.addLayout(hbox(level_pill(lv), label(f["title"] + extra, wrap=True), spacing=8))
            if len(items) > 12:
                bl.addWidget(label(f"+ {len(items) - 12} more", "Faint"))
            if not items:
                bl.addWidget(label("None", "Faint"))
            bl.addStretch(1)
            box.setLayout(bl)
            cols.addWidget(box, 0, j)
        c.lay.addLayout(cols)
        return c
