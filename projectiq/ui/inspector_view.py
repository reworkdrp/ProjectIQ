"""The inspectors inside a DaVinci Resolve or After Effects report: a switch between tools, each showing a
summary, what needs attention, and a detailed table (plus a drawn precomp map and AI expression fixes)."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QMessageBox, QPushButton, QSizePolicy, QTableWidget,
                               QTableWidgetItem, QWidget)

from ..core import inspectors as INS
from ..core.licensing import get_license
from .paywall import require_pro
from .state import state
from .theme import C
from .widgets import Card, IconBadge, button, card_header, clear_layout, hbox, label, pro_tag, run_bg, vbox

LEVEL_ICON = {"critical": "critical", "warning": "alert", "info": "info", "good": "good"}


class PrecompMap(QWidget):
    """Compositions as boxes in columns by nesting depth, with lines to the precomps they use."""

    def __init__(self, graph: dict):
        super().__init__()
        self.g = graph
        cols = {}
        for n in graph["nodes"]:
            cols.setdefault(graph["depth"].get(n["id"], 0), []).append(n)
        self.cols = [cols[k] for k in sorted(cols)]
        rows = max((len(c) for c in self.cols), default=1)
        self.setMinimumHeight(min(900, 40 + rows * 44))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def paintEvent(self, _):
        if not self.cols:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        bw, bh = min(200.0, (w - 40) / max(1, len(self.cols)) - 30), 30.0
        pos = {}
        for ci, col in enumerate(self.cols):
            x = 20 + ci * (bw + 30)
            for ri, n in enumerate(col[:40]):
                pos[n["id"]] = QRectF(x, 20 + ri * 44, bw, bh)
        acc = QColor(C["accent"])
        wire = QColor(acc)
        wire.setAlphaF(0.5)
        p.setPen(QPen(wire, 1.6))
        for a, b in self.g["edges"]:
            if a in pos and b in pos:
                ra, rb = pos[a], pos[b]
                s, e = QPointF(ra.right(), ra.center().y()), QPointF(rb.left(), rb.center().y())
                path = QPainterPath(s)
                dx = (e.x() - s.x()) / 2
                path.cubicTo(QPointF(s.x() + dx, s.y()), QPointF(e.x() - dx, e.y()), e)
                p.drawPath(path)
        f = QFont(self.font())
        f.setPixelSize(12)
        p.setFont(f)
        for n in (n for col in self.cols for n in col[:40]):
            r = pos[n["id"]]
            root = n["id"] in self.g["roots"]
            fill = QColor(acc if root else C["surface3"])
            if root:
                fill.setAlphaF(0.35)
            p.setPen(QPen(QColor(C["border2"]), 1))
            p.setBrush(fill)
            p.drawRoundedRect(r, 7, 7)
            p.setPen(QColor(C["text"]))
            txt = p.fontMetrics().elidedText(f"{n['name']}  ·  {n['layers']}", Qt.ElideRight, int(r.width() - 16))
            p.drawText(r.adjusted(8, 0, -8, 0), Qt.AlignVCenter | Qt.AlignLeft, txt)
        p.end()


def _table(columns: list[str], rows: list[list[str]]) -> QTableWidget:
    t = QTableWidget(min(len(rows), 400), len(columns))
    t.setHorizontalHeaderLabels(columns)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setAlternatingRowColors(True)
    t.setShowGrid(False)
    for r, row in enumerate(rows[:400]):
        for c, val in enumerate(row):
            it = QTableWidgetItem(str(val))
            it.setToolTip(str(val))
            t.setItem(r, c, it)
    hh = t.horizontalHeader()
    hh.setSectionResizeMode(QHeaderView.ResizeToContents)
    hh.setStretchLastSection(True)
    t.setMinimumHeight(min(460, 40 + 30 * max(1, len(rows))))
    t.setStyleSheet(f"QTableWidget{{background:{C['surface']};border:1px solid {C['border']};border-radius:8px;"
                    f"alternate-background-color:{C['surface2']};}} QHeaderView::section{{background:{C['surface2']};"
                    f"color:{C['text2']};border:none;padding:6px;font-weight:600;}}")
    return t


class InspectorPanel(Card):
    def __init__(self, report: dict, on_refresh=None):
        super().__init__(padding=18, spacing=12)
        self.report = report
        self.on_refresh = on_refresh
        app = report["app"]
        st = report.get("stats") or {}
        self.sections = INS.resolve_sections(st) if app == "resolve" else INS.ae_sections(st, report.get("hardware"))
        title = "DaVinci Resolve inspectors" if app == "resolve" else "After Effects inspectors"
        sub = ("Timeline, media, Fusion and proxies" if app == "resolve" else
               "Compositions, expressions, memory, precomps and the render queue")
        right = None
        if app == "resolve":
            right = button("Colour Assistant", "Ghost", "palette", on_click=lambda: state.navigate.emit("colour"))
        self.lay.addLayout(card_header(title, sub, right))
        self.chips = hbox(spacing=6)
        self.btns = {}
        for s in self.sections:
            n_bad = sum(1 for lvl, _ in s["issues"] if lvl in ("critical", "warning"))
            b = QPushButton(s["title"] + (f"  ·  {n_bad}" if n_bad else ""))
            b.setObjectName("Chip")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=s["key"]: self.show_section(k))
            self.chips.addWidget(b)
            self.btns[s["key"]] = b
        self.chips.addStretch(1)
        self.lay.addLayout(self.chips)
        self.body = vbox(spacing=10)
        self.lay.addLayout(self.body)
        if self.sections:
            self.show_section(self.sections[0]["key"])

    def show_section(self, key: str):
        for k, b in self.btns.items():
            b.setChecked(k == key)
        s = next(x for x in self.sections if x["key"] == key)
        clear_layout(self.body)
        self.body.addWidget(label(s["summary"], "H3", wrap=True))
        for lvl, text in s["issues"]:
            self.body.addLayout(hbox(IconBadge(LEVEL_ICON.get(lvl, "info"), C.get(lvl, C["info"]), 26, 14),
                                     label(text, wrap=True), spacing=10))
        if s.get("needs"):
            row = hbox(label(s["needs"], "Faint", wrap=True), spacing=10)
            if self.report["app"] == "aftereffects":
                row.addWidget(button("Read from After Effects", None, "aftereffects", on_click=self._read_ae))
            elif self.report["app"] == "resolve":
                row.addWidget(button("Connect to Resolve", None, "resolve", on_click=self._read_resolve))
            self.body.addLayout(row)
        if key == "precomps" and s.get("graph", {}).get("nodes"):
            self.body.addWidget(PrecompMap(s["graph"]))
        if s["rows"]:
            self.body.addWidget(_table(s["columns"], s["rows"]))
        if key == "expressions" and s.get("flagged"):
            pro = get_license().has("expression_ai")
            row = hbox(button("Fix with AI" if pro else "🔒 Fix with AI", "Primary", "sparkle",
                              on_click=lambda: self._fix_expressions(s["flagged"])), pro_tag(), None, spacing=8)
            self.body.addLayout(row)
            self.ai_out = label("", wrap=True)
            self.ai_out.setTextFormat(Qt.MarkdownText)
            self.ai_out.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.body.addWidget(self.ai_out)

    # ------------------------------------------------------------------ actions
    def _fix_expressions(self, flagged: list[dict]):
        if not require_pro("expression_ai", self):
            return
        from ..core import ai
        items = [{k: f.get(k) for k in ("comp", "layer", "property", "code", "error", "issues")} for f in flagged]
        self.ai_out.setText("Thinking…")
        from .ai_ui import run_ai
        run_ai(self, lambda: ai.expression_fixes(items), self.ai_out.setText, self.ai_out.setText, self.ai_out.setText)

    def _read_ae(self):
        state.navigate.emit("analyse")
        state.analyse_live.emit("aftereffects")

    def _read_resolve(self):
        state.navigate.emit("analyse")
        state.analyse_live.emit("resolve")
