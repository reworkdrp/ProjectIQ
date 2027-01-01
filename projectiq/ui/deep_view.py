"""Nodes, layers and effects: everything core/deep.py stored for a project, as a tree you can open and search."""
from __future__ import annotations

import html

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHeaderView, QLineEdit, QSplitter, QTableWidget,
                               QTableWidgetItem, QTreeWidget, QTreeWidgetItem)

from ..core import deep
from .theme import C
from .widgets import Card, Pill, ago, button, card_header, clear_layout, hbox, label, run_bg, vbox

MAX_HITS = 500              # what a search lists
CHUNK = 1500                # nodes added at once when a tree is opened
TEXT = {
    "blender": ("Every node", "All nodes in the materials, worlds, compositor, Geometry Nodes and node groups"),
    "resolve": ("Every node", "Colour nodes, Fusion nodes, transitions and cache settings, clip by clip"),
    "aftereffects": ("Every layer and effect", "All layers in every composition, with their effects and settings"),
    "unreal": ("Every node", "All nodes in the materials, Blueprints and Niagara assets"),
}
FILTERS = (("Everything", None), ("Not connected", lambda i: i.get("unused")), ("Switched off", lambda i: i.get("off")),
           ("Needs attention", lambda i: i.get("flags")))


def status(item: dict) -> list[tuple[str, str]]:
    out = [(f.capitalize(), C["warning"]) for f in item.get("flags") or []]
    if item.get("unused"):
        out.append(("Not connected", C["text3"]))
    if item.get("off"):
        out.append(("Switched off", C["text3"]))
    return out


class DeepBrowser(Card):
    """`on_read`: what reads (or reads again) the nodes when that needs its own step."""

    def __init__(self, app: str, on_read=None, read_text: str = "", hint: str = ""):
        super().__init__(padding=18)
        self.app, self.data, self.hits = app, None, 0
        title, sub = TEXT.get(app, TEXT["blender"])
        self.read_btn = button(read_text, None, "refresh", on_click=on_read) if on_read else None
        self.lay.addLayout(card_header(title, sub, self.read_btn))
        self.hint = label(hint, "Muted", wrap=True)
        self.hint.setVisible(bool(hint))
        self.lay.addWidget(self.hint)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search names, types, settings and connections…")
        self.search.setClearButtonEnabled(True)
        self.only = QComboBox()
        self.only.addItems([t for t, _f in FILTERS])
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.setInterval(220)
        self.delay.timeout.connect(self.apply_filter)
        self.search.textChanged.connect(lambda _t: self.delay.start())
        self.only.currentIndexChanged.connect(lambda _i: self.apply_filter())
        self.bar = QFrame()
        self.bar.setLayout(hbox(self.search, self.only, spacing=10))
        self.lay.addWidget(self.bar)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(2)
        self.tree.setUniformRowHeights(True)
        self.tree.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.itemExpanded.connect(self._fill)
        self.tree.currentItemChanged.connect(lambda cur, _old: self._show(cur))

        self.side = QFrame()
        self.side.setObjectName("Inset")
        self.head = label("", "H3", wrap=True)
        self.kind = label("", "Faint", wrap=True)
        self.pills = hbox(spacing=6)
        self.table = QTableWidget(0, 2)
        self.table.horizontalHeader().setVisible(False)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setMaximumSectionSize(260)
        self.side.setLayout(vbox(self.head, self.kind, self.pills, self.table, spacing=6, margins=(14, 12, 14, 12)))

        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.tree)
        self.split.addWidget(self.side)
        self.split.setSizes([560, 440])
        self.split.setFixedHeight(460)
        self.lay.addWidget(self.split)
        self.note = label("", "Faint", wrap=True)
        self.lay.addWidget(self.note)
        for w in (self.bar, self.split, self.note):
            w.hide()

    # ------------------------------------------------------------------ data
    def load(self, path: str):
        """From the project's file, in the background."""
        self.note.setText("Loading…")
        self.note.show()

        def done(d):
            try:
                self.set_data(d)
            except RuntimeError:                    # the report was closed meanwhile
                pass
        run_bg(lambda **_k: deep.load(path), done, lambda _m: done(None))

    def set_data(self, data: dict | None):
        self.data = data
        has = bool(data and data.get("trees"))
        self.bar.setVisible(has)
        self.split.setVisible(has)
        lines = list((data or {}).get("notes") or [])
        if has and data.get("at"):
            lines.insert(0, f"Read {ago(data['at'])}.")
        if not has and not lines:
            lines = ["" if self.hint.text() else "There are no nodes in this project."]
        self.note.setText("  ".join(x for x in lines if x))
        self.note.setVisible(bool(self.note.text()))
        if has:
            self.apply_filter()

    def _row(self, parent, text: str, right: str, kind: str, obj, kids: bool, col=None) -> QTreeWidgetItem:
        it = QTreeWidgetItem(parent, [text, right])
        it.setData(0, Qt.UserRole, (kind, obj))
        it.setForeground(1, QColor(C["text3"]))
        if col:
            it.setForeground(0, QColor(col))
        if kids:
            it.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
        return it

    def _node_row(self, parent, item: dict, where: str = ""):
        marks = [t for t, _c in status(item)]
        right = where or (", ".join(marks) if marks else str(item.get("type") or ""))
        col = C["warning"] if item.get("flags") else C["text3"] if item.get("unused") or item.get("off") else None
        return self._row(parent, str(item.get("name") or "?"), right, "item", item, bool(item.get("items")), col)

    def apply_filter(self):
        self.delay.stop()
        words = self.search.text().lower().split()
        test = FILTERS[self.only.currentIndex()][1]
        self.tree.clear()
        self.hits = 0
        if not self.data:
            return
        if not words and test is None:
            groups: dict[str, list] = {}
            for t in self.data["trees"]:
                groups.setdefault(t["group"], []).append(t)
            for g, trees in groups.items():
                self._row(self.tree, g, f"{len(trees):,}", "group", trees, True)
            if self.tree.topLevelItemCount():
                self.tree.topLevelItem(0).setExpanded(True)
                self.tree.setCurrentItem(self.tree.topLevelItem(0).child(0))
            return
        for t in self.data["trees"]:
            title = f"{t['name']} {t.get('sub') or ''}".lower()
            if words and test is None and all(w in title for w in words):
                self.hits += 1
                if self.hits <= MAX_HITS:
                    self._tree_row(self.tree, t)
            for it in deep.walk(t.get("items") or []):
                if test is not None and not test(it):
                    continue
                if words:
                    text = deep.text_of(it)
                    if not all(w in text or w in title for w in words) or not any(w in text for w in words):
                        continue
                self.hits += 1
                if self.hits <= MAX_HITS:
                    self._node_row(self.tree, it, t["name"])
        if self.hits > MAX_HITS:
            self._row(self.tree, f"{self.hits - MAX_HITS:,} more. Add a word to narrow it down.", "", "", None, False)
        elif not self.hits:
            self._row(self.tree, "Nothing matches.", "", "", None, False)
        self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def _tree_row(self, parent, t: dict):
        n = len(t.get("items") or [])
        return self._row(parent, t["name"], t.get("sub") or (f"{n:,}" if n else ""), "tree", t, n > 0)

    def _fill(self, row: QTreeWidgetItem):
        """Children are made when a row is opened, a batch at a time."""
        kind, obj = row.data(0, Qt.UserRole) or ("", None)
        if row.childCount() or obj is None:
            return
        kids = obj if kind == "group" else obj.get("items") or []
        self._add(row, kind, kids, 0)

    def _add(self, row, kind, kids, start: int):
        for k in kids[start:start + CHUNK]:
            self._tree_row(row, k) if kind == "group" else self._node_row(row, k)
        if start + CHUNK < len(kids):
            more = self._row(row, f"Show {len(kids) - start - CHUNK:,} more", "", "more", None, False, C["accent"])
            more.setData(0, Qt.UserRole + 1, (kind, kids, start + CHUNK))

    # ------------------------------------------------------------------ details
    def _show(self, row: QTreeWidgetItem | None):
        kind, obj = (row.data(0, Qt.UserRole) or ("", None)) if row is not None else ("", None)
        if kind == "more":
            args = row.data(0, Qt.UserRole + 1)
            parent = row.parent()

            def more():
                try:
                    parent.removeChild(row)
                    self._add(parent, *args)
                except RuntimeError:                # the list was filtered meanwhile
                    pass
            QTimer.singleShot(0, self, more)
            return
        clear_layout(self.pills)
        rows: list[tuple[str, str]] = []
        if kind == "group":
            self.head.setText(html.escape(row.text(0)))
            self.kind.setText("Open it to see what's inside.")
        elif kind in ("tree", "item"):
            self.head.setText(html.escape(str(obj.get("name") or "")))
            self.kind.setText(html.escape(str(obj.get("type") or obj.get("sub") or obj.get("group") or "")))
            for text, col in status(obj):
                self.pills.addWidget(Pill(text, col))
            for k, v in obj.get("props") or []:
                rows.append((str(k), "Yes" if v is True else "No" if v is False else str(v)))
            rows += [("Connection", x) for x in obj.get("links") or []]
            if not rows:
                n = len(obj.get("items") or [])
                rows = [("Contains", f"{n:,} item{'s' if n != 1 else ''}")] if n else [("", "No settings.")]
        else:
            self.head.setText("")
            self.kind.setText("")
        self.pills.addStretch(1)
        self.table.setRowCount(len(rows))
        for i, (k, v) in enumerate(rows):
            a, b = QTableWidgetItem(k), QTableWidgetItem(v)
            a.setForeground(QColor(C["text3"]))
            a.setToolTip(k)
            b.setToolTip(v)
            self.table.setItem(i, 0, a)
            self.table.setItem(i, 1, b)
        self.table.scrollToTop()
