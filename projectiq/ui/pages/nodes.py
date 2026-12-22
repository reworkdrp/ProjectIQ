"""Node Library: save Blender node groups / materials and DaVinci Resolve Fusion nodes, then drag them back into
any project."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QDrag, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QGridLayout, QFrame, QLabel, QDialog, QDialogButtonBox, QFileDialog, QInputDialog,
                               QLineEdit, QMenu, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from ...core import nodelib
from ...core.db import get_db
from ..state import state
from ..theme import APP_COLORS, C, rgba
from ..nav import switch
from ..widgets import (Card, ClickCard, FlowGrid, IconBadge, Pill, ago, button, card_header, clear_layout, hbox,
                       label, page_scaffold, run_bg, scroll, vbox)

KIND_ICON = {"GeometryNodeTree": "nodes", "ShaderNodeTree": "sphere", "CompositorNodeTree": "image",
             "TextureNodeTree": "layers", "Material": "sphere", "fusion": "resolve", "ffx": "aftereffects",
             "lut": "palette", "expression": "code", "uasset": "unreal", "ue_nodes": "unreal"}
APP_NAME = {"blender": "Blender", "fusion": "DaVinci Resolve", "resolve": "DaVinci Resolve",
            "aftereffects": "After Effects", "unreal": "Unreal Engine"}
MOD = "Cmd" if sys.platform == "darwin" else "Ctrl"      # the copy / paste key on this computer
TIPS = {"blender": "Drag into Blender (then choose Append), or add the library to Blender's Asset Browser and drag "
                   "from there",
        "fusion": "Drag onto the Fusion page's Node Editor in DaVinci Resolve, or Copy and press Ctrl+V there",
        "ffx": "Press “Add to After Effects”, then drag it from Effects & Presets › User Presets › ProjectIQ onto a "
               "layer",
        "lut": "Press “Add to Resolve”, then in Resolve's Color page drag it from the LUTs panel › ProjectIQ onto a "
               "node (after LUTs › Update Lists)",
        "expression": "Copy, then in After Effects Alt+click a property's stopwatch and paste (Ctrl+V)",
        "ue_nodes": f"Copy, then click inside a matching graph in the Unreal Editor (material, Blueprint, Niagara…) "
                    f"and press {MOD}+V"}
BLENDER_TIP = ("Copy, then in any Blender node editor press Ctrl+Shift+V — it follows your mouse, click to place. "
               "Or use the ProjectIQ tab in the node editor's sidebar (N).")


def _read_text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def drag_mime(item: dict) -> QMimeData:
    """What a dragged card carries: the saved file, which Blender (Append) and Fusion (adds the nodes) accept."""
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(os.path.abspath(item["file"]))])
    return md


class DropZone(QFrame):
    """The obvious place to put things: drop files here, browse for them, or paste from the clipboard."""

    def __init__(self, page: "NodesPage"):
        super().__init__()
        self.page = page
        self.setAcceptDrops(True)
        self.setMinimumHeight(118)
        self._hot = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(6)
        lay.addWidget(IconBadge("download", C["accent"], 38, 19), 0, Qt.AlignHCenter)
        t = label("Drop presets and node setups here", "H3")
        t.setAlignment(Qt.AlignCenter)
        lay.addWidget(t)
        f = label(f"Or copy nodes in Blender, Fusion or Unreal and press {MOD}+V here   ·   .blend  ·  .setting / "
                  ".comp  ·  .cube / .3dl  ·  .ffx  ·  .t3d  ·  .txt / .jsx", "Faint", wrap=True)
        f.setAlignment(Qt.AlignCenter)
        lay.addWidget(f)
        lay.addLayout(hbox(None, button("Choose files…", "Primary", "folder", on_click=page.import_settings),
                           button(f"Paste ({MOD}+V)", None, "copy", tip="Nodes copied in Blender, Fusion or Unreal "
                                                                       f"({MOD}+C there), or an After Effects "
                                                                       "expression",
                                  on_click=page.paste_any), None, spacing=8))
        self._style()

    def _style(self):
        self.setStyleSheet(f"DropZone{{border:1.5px dashed {C['accent'] if self._hot else C['border2']};"
                           f"border-radius:14px;background:{rgba(C['accent'], 0.08 if self._hot else 0.025)};}}")

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() or e.mimeData().hasText():
            self._hot = True
            self._style()
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._hot = False
        self._style()

    def dropEvent(self, e):
        self._hot = False
        self._style()
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if files:
            e.acceptProposedAction()
            self.page.import_files(files)
        elif e.mimeData().hasText():
            e.acceptProposedAction()
            self.page.paste_any(e.mimeData().text())


class NodeCard(Card):
    """One saved node setup. Drag the card into Blender or the Fusion page to use it."""

    def __init__(self, item: dict, page: "NodesPage"):
        super().__init__(padding=14, spacing=8, hover=True)
        self.item, self.page = item, page
        self._press: QPoint | None = None
        blender = item["app"] == "blender"
        kind = item["kind"]
        app_key = "aftereffects" if kind in ("ffx", "expression") else \
            ("blender" if blender else "unreal" if kind in ("uasset", "ue_nodes") else "resolve")
        color = APP_COLORS.get(app_key, C["accent"])
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip(BLENDER_TIP if blender else TIPS.get(kind, TIPS["fusion"]))
        # where it came from: a small bar with the source project, and a working "Open project"
        from ...core.openin import source_project
        src = item.get("source") or ""
        src_name = Path(src).name if src and ("/" in src or "\\" in src) else (src or "—")
        bar = hbox(label(f"From: {src_name}", "Faint"), None, spacing=6)
        proj = source_project(item)
        if proj:
            bar.addWidget(button("Open project", "Ghost", "folder", tip=proj,
                                 on_click=lambda: page.open_source(proj)))
        self.lay.addLayout(bar)
        # the item's real output: a render in Blender, the Fusion node graph, a LUT before/after, a value graph
        self.thumb = QLabel()
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setFixedHeight(150)
        self.thumb.setStyleSheet(f"background:{C['bg2']};border-radius:10px;color:{C['text3']};")
        self.set_preview(item.get("preview"))
        self.lay.addWidget(self.thumb)
        more = button("", "Ghost", "chevron-down", tip="More", on_click=self._menu)
        self.more = more
        name = label(item["name"], "H3")
        name.setWordWrap(True)
        top = hbox(IconBadge(KIND_ICON.get(item["kind"], "nodes"), color, 34, 17),
                   vbox(name, label(f"{APP_NAME.get(app_key, 'DaVinci Resolve')} · {ago(item['created_at'])}",
                                    "Faint"), spacing=1), None, more, spacing=10)
        self.lay.addLayout(top)
        ue = nodelib.uasset_info(item["file"]) if kind == "uasset" and not item.get("missing") else None
        pills = hbox(Pill(item["label"], color), spacing=6)
        if ue is not None:
            if ue["version"]:
                pills.addWidget(Pill(f"UE {ue['version']}", C["text2"], False))
            pills.addWidget(Pill("Self-contained", C["good"], False) if not ue["deps"] else
                            Pill(f"Needs {len(ue['deps'])} other asset{'s' if len(ue['deps']) != 1 else ''}",
                                 C["warning"], False))
        if item.get("nodes"):
            pills.addWidget(Pill(f"{item['nodes']} node{'s' if item['nodes'] != 1 else ''}", C["text2"], False))
        for t in [t.strip() for t in (item.get("tags") or "").split(",") if t.strip() and t.strip() != "built-in"][:3]:
            pills.addWidget(Pill(t, C["accent"], False))
        pills.addStretch(1)
        self.lay.addLayout(pills)
        self.note = label("", "Muted", wrap=True)
        self.note.setVisible(bool(item.get("ai_note")))
        if item.get("ai_note"):
            self.note.setText("✦ " + item["ai_note"])
        self.lay.addWidget(self.note)
        if item.get("summary"):
            s = label(("Use on: " if kind == "expression" else "") + item["summary"], "Faint", wrap=True)
            s.setMaximumHeight(34)
            self.lay.addWidget(s)
        if kind == "expression" and not item.get("missing"):
            try:
                self.setToolTip(TIPS["expression"] + "\n\n" + Path(item["file"]).read_text(encoding="utf-8")[:600])
            except OSError:
                pass
        if item.get("missing"):
            self.lay.addWidget(label("The saved file is missing — it may have been moved or deleted.", "Faint"))
        actions = hbox(spacing=6)
        if ue is not None and ue["deps"]:
            # copying the file alone would leave its textures/meshes missing: Unreal's Migrate brings them along
            self.lay.addWidget(label("Uses " + ", ".join(d.rsplit("/", 1)[-1] for d in ue["deps"][:3]) +
                                     ("…" if len(ue["deps"]) > 3 else "") + " — move it with Migrate in Unreal "
                                     "(right-click › Asset Actions › Migrate).", "Faint", wrap=True))
            if proj:
                actions.addWidget(button("Open source project", "Primary", "unreal",
                                         tip="Opens the project it came from, so you can Migrate it with everything "
                                             "it uses", on_click=lambda: page.open_source(proj)))
            actions.addStretch(1)
            self.lay.addLayout(actions)
            return
        if kind == "ue_nodes":
            actions.addWidget(button("Copy for Unreal", "Primary", "copy", tip=TIPS["ue_nodes"],
                                     on_click=lambda: page.copy_unreal(item)))
            actions.addStretch(1)
            self.lay.addLayout(actions)
            return
        open_label = {"blender": "Open in Blender", "fusion": "Open in Fusion", "lut": "Open in Resolve",
                      "ffx": "Apply in After Effects", "expression": "Apply in After Effects",
                      "uasset": "Open in Unreal"}
        key = "blender" if blender else kind
        actions.addWidget(button(open_label.get(key, "Open"), "Primary", app_key,
                                 tip={"blender": "Opens Blender with this node setup added, ready to use",
                                      "fusion": "Switches Resolve to the Fusion page with the nodes ready to paste "
                                                "(Ctrl+V)",
                                      "lut": "Adds the LUT to Resolve and opens the Color page",
                                      "ffx": "Applies the preset to the layer(s) selected in After Effects",
                                      "expression": "Sets the expression on the property selected in After "
                                                    "Effects",
                                      "uasset": "Copies the asset into the project open in the Unreal Editor, "
                                                "into the same Content folder it came from"}.get(key),
                                 on_click=lambda: page.send(item)))
        if blender:
            actions.addWidget(button("Copy", None, "copy", tip=BLENDER_TIP, on_click=lambda: page.copy_blender(item)))
        elif kind == "expression":
            actions.addWidget(button("Copy", None, "copy", tip=TIPS["expression"],
                                     on_click=lambda: page.copy_expression(item)))
        elif kind == "fusion":
            actions.addWidget(button("Copy", None, "copy", tip="Copy the nodes, then press Ctrl+V in Fusion",
                                     on_click=self._copy))
        elif kind == "uasset":
            actions.addWidget(button("Show file", None, "file",
                                     tip="Opens the folder with the .uasset — copy it into your project's Content "
                                         "folder (keep its name)",
                                     on_click=lambda: QDesktopServices.openUrl(
                                         QUrl.fromLocalFile(str(Path(item["file"]).parent)))))
        actions.addStretch(1)
        self.lay.addLayout(actions)

    def set_preview(self, path: str | None):
        from PySide6.QtGui import QPixmap
        if path and os.path.exists(path):
            pm = QPixmap(path)
            self.thumb.setPixmap(pm.scaled(320, 150, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.thumb.setText("Making a preview…" if not self.item.get("missing") else "File missing")

    def no_preview(self):
        self.thumb.hide()                       # nothing to show for this kind: keep the card compact

    def set_note(self, text: str):
        self.note.setText("✦ " + text)
        self.note.show()

    # drag out ---------------------------------------------------------------
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.position().toPoint()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._press is None or not (e.buttons() & Qt.LeftButton) or self.item["kind"] == "expression":
            return super().mouseMoveEvent(e)
        if (e.position().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        self._press = None
        if self.item.get("missing"):
            return
        drag = QDrag(self)
        drag.setMimeData(drag_mime(self.item))
        drag.setPixmap(self.grab().scaledToWidth(min(260, self.width()), Qt.SmoothTransformation))
        drag.setHotSpot(QPoint(20, 20))
        if drag.exec(Qt.CopyAction) == Qt.CopyAction:
            nodelib.used(self.item["id"])

    def mouseReleaseEvent(self, e):
        self._press = None
        super().mouseReleaseEvent(e)

    # actions ------------------------------------------------------------------
    def _show(self):
        self.page.show_file(self.item)

    def _copy(self):
        self.page.copy_fusion(self.item)

    def _menu(self):
        m = QMenu(self)
        m.addAction("What does it do? (AI looks at its output)", lambda: self.page.describe(self))
        m.addAction("Make the preview again", lambda: self.page.remake_preview(self))
        m.addSeparator()
        m.addAction("Rename…", lambda: self.page.rename(self.item))
        m.addAction("Tags…", lambda: self.page.tags(self.item))
        if self.item["app"] == "fusion":
            m.addAction("Copy nodes (paste in Fusion with Ctrl+V)", self._copy)
        if self.item["kind"] == "ue_nodes":
            m.addAction(f"Copy nodes (paste in Unreal with {MOD}+V)", lambda: self.page.copy_unreal(self.item))
            m.addAction("Add to Fusion's Macros menu", lambda: self.page.to_macros(self.item))
        m.addAction("Show file", self._show)
        m.addAction("Save a copy to…", lambda: self.page.save_copy(self.item))
        m.addSeparator()
        m.addAction("Delete from library", lambda: self.page.delete(self.item))
        m.exec(self.more.mapToGlobal(QPoint(0, self.more.height())))


class PickDialog(QDialog):
    """Choose which node setups of a .blend to save."""

    def __init__(self, parent, path: str, found: list[dict]):
        super().__init__(parent)
        self.setWindowTitle("Save node setups")
        self.setMinimumWidth(560)
        v = QVBoxLayout(self)
        v.setSpacing(10)
        v.addWidget(label(f"Node setups in {Path(path).name}", "H2"))
        v.addWidget(label("Tick the ones to keep. Each is saved on its own with the node groups and images it uses, "
                          "so it works in any project.", "Muted", wrap=True))
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setSpacing(4)
        self.boxes: list[tuple[QCheckBox, dict]] = []
        order = {"GeometryNodeTree": 0, "ShaderNodeTree": 1, "Material": 2, "CompositorNodeTree": 3}
        for it in sorted(found, key=lambda i: (order.get(i["kind"], 9), i["name"].lower())):
            text = f"{it['name']}   —   {nodelib.KIND_LABEL.get(it['kind'], it['kind'])}, {it['nodes']} nodes"
            cb = QCheckBox(text)
            cb.setChecked(it["kind"] != "Material" or len(found) <= 6)
            if it.get("summary"):
                cb.setToolTip(it["summary"])
            hl.addWidget(cb)
            self.boxes.append((cb, it))
        hl.addStretch(1)
        sc = scroll(holder)
        sc.setMinimumHeight(min(420, 40 + 30 * len(found)))
        v.addWidget(sc, 1)
        allrow = hbox(button("Select all", "Ghost", on_click=lambda: [b.setChecked(True) for b, _ in self.boxes]),
                      button("Select none", "Ghost", on_click=lambda: [b.setChecked(False) for b, _ in self.boxes]),
                      None)
        v.addLayout(allrow)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Save to library")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def chosen(self) -> list[dict]:
        return [it for cb, it in self.boxes if cb.isChecked()]


class NodesPage(QWidget):
    def __init__(self):
        super().__init__()
        self.worker = None
        self._pv_worker = None
        self._pv_failed: set = set()
        self.cards = []
        self.app_filter = "all"
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search names, node types, tags…")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(260)
        self.search.textChanged.connect(lambda _: self.reload())
        outer, body, right = page_scaffold("Presets & Nodes", "Blender node groups, Fusion nodes, LUTs, After Effects "
                                                              "presets and Unreal assets — saved once, used anywhere",
                                           switch=switch("nodes"))
        right.layout().addWidget(self.search)
        right.layout().addWidget(button("Open folder", None, "folder", on_click=self.open_folder))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.body = body

        # 1. add things — three big, plain choices
        addc = Card(padding=18, spacing=12)
        addc.lay.addLayout(card_header("Add to library", "Node setups, presets, LUTs and expressions — saved once, "
                                                         "reusable in every project"))
        tiles = QGridLayout()
        tiles.setSpacing(12)
        for n, (app_key, title, sub, acts) in enumerate((
                ("blender", "Blender", "Node groups, Geometry Nodes, materials",
                 (("Paste nodes", "blender", self.paste_blender),
                  ("Open project", "folder", self.from_open_blender),
                  ("Choose .blend", "file", self.from_blend_file))),
                ("resolve", "DaVinci Resolve", "Fusion nodes, LUTs",
                 (("Paste nodes / LUT", "resolve", self.paste_any),
                  ("Import file", "file", self.import_settings))),
                ("aftereffects", "After Effects", "Animation presets, expressions",
                 (("My presets", "aftereffects", self.import_ae_presets),
                  ("Expression", "code", self.new_expression))),
                ("unreal", "Unreal Engine", "Material, Blueprint & Niagara nodes, assets",
                 (("Paste nodes", "unreal", self.paste_unreal),
                  ("Open project", "folder", self.from_open_unreal),
                  ("Choose .uasset", "file", self.from_uasset_files))))):
            t = Card(padding=14, spacing=10)
            plus = button("", "PlusAdd", "plus", C["accent"], tip=f"Add from {title}")
            plus.setFixedSize(32, 32)
            plus.clicked.connect(lambda _=False, b=plus, a=acts: self._popup(b, [(x[0], x[2]) for x in a]))
            t.lay.addLayout(hbox(IconBadge(app_key, APP_COLORS[app_key], 34, 17),
                                 vbox(label(title, "H3"), label(sub, "Faint", wrap=True), spacing=1), 1, plus,
                                 spacing=10))
            row = hbox(spacing=6)
            for k, (text, icon, fn) in enumerate(acts):
                row.addWidget(button(text, "Primary" if k == 0 else None, icon, on_click=fn))
            row.addStretch(1)
            t.lay.addLayout(row)
            tiles.addWidget(t, n // 2, n % 2)
        addc.lay.addLayout(tiles)
        steps = hbox(spacing=14)
        for n, (head, txt) in enumerate((("Save", f"Select nodes in Blender, Fusion or Unreal (or LUT files in "
                                                  f"{'Finder' if sys.platform == 'darwin' else 'File Explorer'}), "
                                                  f"press {MOD}+C, then {MOD}+V here — or press + on an app above"),
                                         ("Open in", "Each card opens its setup in the app"),
                                         ("Or by hand", f"Blender — Copy, then {MOD}+Shift+V\n"
                                                         f"Fusion — Copy, then {MOD}+V\n"
                                                         f"After Effects — Copy, Alt-click the stopwatch, {MOD}+V\n"
                                                         f"Unreal — Copy, then {MOD}+V in the graph "
                                                         "(assets: Show file › Content)")), start=1):
            num = label(str(n), "H3")
            num.setAlignment(Qt.AlignCenter)
            num.setFixedSize(24, 24)
            num.setStyleSheet(f"background:{rgba(C['accent'], 0.16)};color:{C['accent']};border:1px solid "
                              f"{rgba(C['accent'], 0.35)};border-radius:6px;font-weight:700;font-size:12px;")
            col = vbox(label(head, "H3"), label(txt, "Faint", wrap=True), spacing=0)
            col.addStretch(1)
            row = hbox(num, col, 1, spacing=10)
            row.setAlignment(num, Qt.AlignTop)
            steps.addLayout(row, 1)
        addc.lay.addLayout(steps)
        self.asset_row = hbox(spacing=8)          # kept for the Asset Browser status (Blender menu)
        body.addWidget(addc)

        self.busy_card = Card(padding=16, spacing=6)
        self.busy_text = label("", "H3")
        self.busy_card.lay.addLayout(hbox(self.busy_text, None, button("Cancel", "Ghost", on_click=self.cancel)))
        self.busy_card.hide()
        body.addWidget(self.busy_card)

        frow = hbox(spacing=8)
        self.chips: dict[str, QPushButton] = {}
        for key, text in (("all", "My library"), ("blender", "Blender"), ("resolve", "DaVinci Resolve"),
                          ("aftereffects", "After Effects"), ("unreal", "Unreal Engine")):
            b = QPushButton(text)
            b.setObjectName("Chip")
            b.setCheckable(True)
            b.setChecked(key == "all")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self._set_filter(k))
            frow.addWidget(b)
            self.chips[key] = b
        self.count = label("", "Faint")
        frow.addStretch(1)
        frow.addWidget(self.count)
        body.addLayout(frow)
        self.grid_host = QWidget()
        self.grid = FlowGrid(min_w=300, spacing=12)
        self.grid_host.setLayout(self.grid)
        body.addWidget(self.grid_host)
        self.empty = Card(padding=24, spacing=8)
        body.addWidget(self.empty)
        body.addStretch(1)
        self._asset_row()
        self.setAcceptDrops(True)
        # Ctrl+V (Cmd+V on a Mac) anywhere on this page keeps what you copied in Blender, Fusion or Unreal;
        # typing in the search box still pastes text there
        self._paste_sc = QShortcut(QKeySequence.Paste, self, activated=lambda: self.paste_any())
        self._paste_sc.setContext(Qt.WidgetWithChildrenShortcut)
        state.nodes_changed.connect(self.reload)
        self.reload()

    # ------------------------------------------------------------------ view
    def on_show(self):
        try:
            nodelib.import_inbox()
            nodelib.remove_builtin_snippets()
        except Exception:  # noqa: BLE001
            pass
        self.reload()

    # ------------------------------------------------------------------ add menus
    def _popup(self, anchor, actions):
        m = QMenu(self)
        for text, fn in actions:
            if text is None:
                m.addSeparator()
            else:
                m.addAction(text, fn)
        m.exec(anchor.mapToGlobal(QPoint(0, anchor.height())))

    def _menu_blender(self, anchor):
        done = bool(get_db().get_setting("nodes.blender_library"))
        self._popup(anchor, [("Save from the project open in Blender", self.from_open_blender),
                             ("Choose a .blend file…", self.from_blend_file), (None, None),
                             ("Tip: in Blender select nodes, then N › ProjectIQ › Save selected", lambda: None),
                             ("Already in Blender's Asset Browser ✓" if done else
                              "Also show the library in Blender's Asset Browser", self.register_library)])

    def _menu_resolve(self, anchor):
        self._popup(anchor, [("Paste Fusion nodes (select them in Fusion, Ctrl+C first)", self.paste_fusion),
                             ("Import .setting or LUT files…", self.import_settings)])

    def _menu_ae(self, anchor):
        self._popup(anchor, [("Import my After Effects presets", self.import_ae_presets),
                             ("Add an expression…", self.new_expression),
                             ("Import .ffx files…", self.import_settings)])

    # ------------------------------------------------------------------ output previews
    def _queue_previews(self):
        """Make missing previews one at a time in the background (Blender items are real renders)."""
        if getattr(self, "_pv_worker", None) is not None:
            return
        todo = [c for c in getattr(self, "cards", []) if not c.item.get("preview") and not c.item.get("missing")
                and c.item["id"] not in self._pv_failed]
        if not todo:
            return
        card = todo[0]
        item = dict(card.item)
        from ...core import nodepreview

        def done(path):
            self._pv_worker = None
            if not path:
                self._pv_failed.add(item["id"])
            for c in getattr(self, "cards", []):
                try:
                    if c.item["id"] == item["id"]:
                        c.item["preview"] = path
                        c.set_preview(path)
                        if not path:
                            c.no_preview()
                except RuntimeError:
                    pass
            self._queue_previews()

        def fail(_msg):
            done(None)
        self._pv_worker = run_bg(lambda progress=None, cancel=None: nodepreview.make_preview(item, cancel), done,
                                 fail)

    def remake_preview(self, card):
        from ...core import nodepreview
        self._pv_failed.discard(card.item["id"])
        card.item["preview"] = None
        card.set_preview(None)
        try:
            os.remove(nodepreview.preview_path(card.item))
        except OSError:
            pass
        self._queue_previews()

    def describe(self, card):
        from ..paywall import require_pro
        if not require_pro("ai_analysis", self):
            return
        from ...core import nodepreview
        from ..ai_ui import run_ai
        card.set_note("The AI is looking at its output…")
        item = dict(card.item)

        def ok(text):
            try:
                card.set_note(text)
            except RuntimeError:
                pass

        def bad(msg):
            try:
                card.set_note(msg.split("\n")[0])
            except RuntimeError:
                pass
        run_ai(self, lambda: nodepreview.describe(item), ok, bad)

    def from_open_unreal(self):
        from ...core import activity
        its = [i for i in activity.scan_open_projects(tracking=False)["items"] if i["app"] == "unreal"
               and i.get("path")]
        start = str(Path(its[0]["path"]).parent / "Content") if its else str(Path.home())
        if not its:
            QMessageBox.information(self, "Unreal Engine", "No project is open in the Unreal Editor — choose the "
                                    ".uasset files from your project's Content folder instead.")
        self.from_uasset_files(start)

    def from_uasset_files(self, start: str | None = None):
        files, _ = QFileDialog.getOpenFileNames(self, "Choose Unreal assets", start if isinstance(start, str) else
                                                str(Path.home()), "Unreal assets (*.uasset)")
        if not files:
            return
        try:
            n = len(nodelib.import_uassets(files))
        except ValueError as exc:
            QMessageBox.warning(self, "Unreal Engine", str(exc))
            return
        self.reload()
        state.toast.emit(f"Saved {n} Unreal asset{'s' if n != 1 else ''}", "good")

    def send(self, item: dict):
        """“Open in …”: put the item into its app (see core/openin.py)."""
        from ...core.openin import send_to_app

        def ok(msg):
            state.toast.emit(msg, "good")

        def bad(msg):
            QMessageBox.information(self, "Open in app", msg.split("\n")[0])
        run_bg(lambda progress=None, cancel=None: send_to_app(item), ok, bad) if item["kind"] in ("ffx", "expression") \
            else self._send_now(item, ok, bad)

    def _send_now(self, item, ok, bad):
        from ...core.openin import send_to_app
        try:
            ok(send_to_app(item))           # clipboard / Resolve calls stay on the main thread
        except Exception as exc:  # noqa: BLE001
            bad(str(exc))

    def open_source(self, path: str):
        from ...core.openin import open_project
        try:
            state.toast.emit(open_project(path), "good")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.information(self, "Open project", str(exc))

    def paste_any(self, text: str | None = None):
        """Clipboard (or dropped text): Fusion nodes go in as Fusion items, anything else is offered as an
        After Effects expression."""
        if not isinstance(text, str):
            md = QApplication.clipboard().mimeData()
            files = [u.toLocalFile() for u in md.urls() if u.isLocalFile()] if md is not None and md.hasUrls() \
                else []
            files = [f for f in files if os.path.isfile(f)]
            if files:                            # files copied in Explorer / Finder (LUTs, presets, .blend…)
                self.import_files(files)
                return
            text = QApplication.clipboard().text()
        if not text.strip():
            QMessageBox.information(self, "Presets & Nodes", f"The clipboard is empty. Select nodes in Blender, "
                                    f"Fusion or Unreal and press {MOD}+C there — or copy LUT / preset files in "
                                    f"{'Finder' if sys.platform == 'darwin' else 'File Explorer'}, or an After "
                                    f"Effects expression — then press {MOD}+V here.")
            return
        if text.lstrip().startswith(nodelib.BLENDER_CLIP_MARK):
            self.paste_blender(text)
            return
        if nodelib.looks_like_unreal(text):
            self.paste_unreal(text)
            return
        if nodelib.looks_like_cube(text):
            self.paste_lut(text)
            return
        if nodelib.looks_like_fusion(text):
            name, ok = QInputDialog.getText(self, "Fusion nodes", "Name:", text="Fusion nodes")
            if ok:
                nodelib.save_fusion(text, name)
                self.reload()
                state.toast.emit("Fusion nodes saved", "good")
            return
        self.new_expression(text)

    def copy_blender(self, item: dict):
        try:
            nodelib.copy_for_blender(item["id"])
        except FileNotFoundError as exc:
            QMessageBox.warning(self, "Copy", str(exc))
            return
        state.toast.emit("Copied — in Blender's node editor press Ctrl+Shift+V, then click to place it.", "good")

    def copy_expression(self, item: dict):
        try:
            QApplication.clipboard().setText(nodelib.snippet_text(item["id"]))
        except (OSError, FileNotFoundError) as exc:
            QMessageBox.warning(self, "Copy", str(exc))
            return
        state.toast.emit("Expression copied — Alt+click a stopwatch in After Effects and press Ctrl+V.", "good")

    def import_ae_presets(self):
        added, found = nodelib.import_ae_user_presets()
        self.reload()
        if not found:
            QMessageBox.information(self, "After Effects presets",
                                    "No presets found in Documents › Adobe › After Effects › User Presets yet. In "
                                    "After Effects select keyframes or effects and use Animation › Save Animation "
                                    "Preset, then import again.")
            return
        state.toast.emit(f"Imported {added} new preset{'s' if added != 1 else ''} ({found} found)", "good")

    def new_expression(self, prefill: str | None = None):
        dlg = QDialog(self)
        dlg.setWindowTitle("New expression")
        dlg.setMinimumWidth(520)
        v = QVBoxLayout(dlg)
        name = QLineEdit()
        name.setPlaceholderText("Name, e.g. Bouncy scale")
        where = QLineEdit()
        where.setPlaceholderText("Use on (optional), e.g. Scale")
        from PySide6.QtWidgets import QPlainTextEdit
        code = QPlainTextEdit()
        code.setPlaceholderText("Paste the expression here")
        if isinstance(prefill, str):
            code.setPlainText(prefill)
        code.setMinimumHeight(180)
        for w in (name, where, code):
            v.addWidget(w)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        if dlg.exec() == QDialog.Accepted and code.toPlainText().strip():
            nodelib.save_snippet(name.text(), code.toPlainText(), where.text())
            self.reload()
            state.toast.emit("Expression saved", "good")

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and e.source() is None:      # files from Explorer, not our own cards
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if files:
            e.acceptProposedAction()
            self.import_files(files)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.grid.relayout(max(300, self.grid_host.width()))

    def _set_filter(self, key: str):
        self.app_filter = key
        for k, b in self.chips.items():
            b.setChecked(k == key)
        self.reload()

    def reload(self):
        app = None if self.app_filter == "all" else self.app_filter
        rows = nodelib.items(app, self.search.text().strip())
        self.cards = [NodeCard(r, self) for r in rows]
        self.grid.setItems(self.cards)
        self._queue_previews()
        self.grid.cols = 0
        self.grid.relayout(max(300, self.grid_host.width() or 900))
        total = len(nodelib.items())
        self.count.setText(f"{len(rows)} of {total} saved" if total else "")
        clear_layout(self.empty.lay)
        if rows:
            self.empty.hide()
            return
        self.empty.show()
        if total:
            self.empty.lay.addWidget(label("Nothing matches", "H2"))
            self.empty.lay.addWidget(label("Try another search, or switch to My library.", "Muted"))
            return
        self.empty.lay.addWidget(label("Library is empty", "H2"))
        self.empty.lay.addWidget(label("Press + on Blender, DaVinci Resolve, After Effects or Unreal Engine above "
                                       "to save your first setup.", "Muted", wrap=True))

    def _asset_row(self):
        return                                   # status now lives in the “From Blender” menu
        clear_layout(self.asset_row)
        done = bool(get_db().get_setting("nodes.blender_library"))
        self.asset_row.addWidget(label("✓ In Blender's Asset Browser as “ProjectIQ Node Library”" if done else
                                       "Tip: add the library to Blender's Asset Browser to drag node groups straight "
                                       "into the node editor.", "Faint", wrap=True), 1)
        self.asset_row.addWidget(button("Check again" if done else "Add to Blender", "Ghost", "cube",
                                        on_click=self.register_library))

    # ------------------------------------------------------------------ background work
    def _run(self, text: str, fn, done, *args):
        if self.worker is not None:
            state.toast.emit("Still busy with the last step — one moment.", "info")
            return
        self.busy_text.setText(text)
        self.busy_card.show()

        def ok(res):
            self.worker = None
            self.busy_card.hide()
            done(res)

        def fail(msg):
            self.worker = None
            self.busy_card.hide()
            if msg.strip() != "Cancelled.":
                QMessageBox.warning(self, "Node Library", msg)
        self.worker = run_bg(lambda progress, cancel: fn(*args, cancel=cancel), ok, fail)

    def cancel(self):
        if self.worker is not None:
            self.worker.cancel.set()

    # ------------------------------------------------------------------ Blender
    def from_blend_file(self):
        last = get_db().get_setting("last_dir", str(Path.home()))
        f, _ = QFileDialog.getOpenFileName(self, "Choose a Blender file", last, "Blender files (*.blend)")
        if f:
            self.save_from_blend(f)

    def from_open_blender(self):
        from ...core import activity
        snap = activity.scan_open_projects(tracking=False)
        items = [i for i in snap["items"] if i["app"] == "blender"]
        with_path = [i for i in items if i.get("path") and os.path.exists(i["path"])]
        if not items:
            QMessageBox.information(self, "Node Library", "Blender isn't running, or no project is open in it.\n\n"
                                                          "Open your project in Blender, or use Choose a .blend.")
            return
        if not with_path:
            QMessageBox.information(self, "Node Library", "The project open in Blender hasn't been saved yet. Save it "
                                                          "once (Ctrl+S), then try again.")
            return
        pick = with_path[0]
        if len(with_path) > 1:
            names = [f"{i['name']}  —  {i['path']}" for i in with_path]
            choice, ok = QInputDialog.getItem(self, "Node Library", "Several Blender projects are open:", names, 0,
                                              False)
            if not ok:
                return
            pick = with_path[names.index(choice)]
        if pick.get("unsaved"):
            state.toast.emit("Blender has unsaved changes — reading the last saved version. Save in Blender "
                             "(Ctrl+S) to include them.", "info")
        self.save_from_blend(pick["path"])

    def save_from_blend(self, path: str):
        self._run(f"Reading the node setups in {Path(path).name}…", nodelib.list_blend,
                  lambda found: self._picked(path, found), path)

    def _picked(self, path: str, found: list[dict]):
        if not found:
            QMessageBox.information(self, "Node Library", f"{Path(path).name} has no node groups or node "
                                                          "materials to save.")
            return
        dlg = PickDialog(self, path, found)
        if dlg.exec() != QDialog.Accepted or not dlg.chosen():
            return
        chosen = dlg.chosen()
        self._run(f"Saving {len(chosen)} node setup{'s' if len(chosen) != 1 else ''}…", nodelib.save_blender,
                  self._saved, path, chosen)

    def _saved(self, ids: list[int]):
        self.reload()
        state.toast.emit(f"Saved {len(ids)} node setup{'s' if len(ids) != 1 else ''} to your Node Library.", "good")

    def register_library(self):
        from ...core import activity
        running = [i for i in activity.scan_open_projects(tracking=False)["items"] if i["app"] == "blender"]
        if running and QMessageBox.question(
                self, "Add to Blender",
                "Blender is open. Close it first, otherwise it may undo this change when it quits.\n\n"
                "Continue anyway?") != QMessageBox.Yes:
            return
        self._run("Adding the library to Blender's Asset Browser…", nodelib.register_blender_library,
                  self._registered)

    def _registered(self, res: dict):
        self._asset_row()
        QMessageBox.information(
            self, "Added to Blender",
            "Done. In Blender, open an Asset Browser editor, choose “ProjectIQ Node Library” at the top left, and "
            "drag a node group into the node editor (or a material onto an object).\n\n"
            "New items you save appear there automatically.")

    # ------------------------------------------------------------------ Fusion
    def paste_fusion(self):
        text = QApplication.clipboard().text()
        if not nodelib.looks_like_fusion(text):
            QMessageBox.information(self, "Paste from Fusion",
                                    "The clipboard doesn't hold Fusion nodes.\n\nIn DaVinci Resolve's Fusion page, "
                                    "select the nodes you want, press Ctrl+C, then press Paste from Fusion again.")
            return
        n, _ = nodelib.fusion_summary(text)
        tools = nodelib.fusion_tools(text)
        suggested = tools[0][0] if len(tools) == 1 else (f"{tools[0][0]} setup" if tools else "Fusion setup")
        name, ok = QInputDialog.getText(self, "Paste from Fusion", f"Name for these {n} node(s):", text=suggested)
        if not ok:
            return
        nodelib.save_fusion(text, name.strip() or suggested)
        self.reload()
        state.toast.emit("Fusion nodes saved to your Node Library.", "good")

    # ------------------------------------------------------------------ LUT pasted as text (.cube contents)
    def paste_lut(self, text: str):
        ok_lut, kind, title = nodelib.cube_check(text)
        if not ok_lut:
            QMessageBox.warning(self, "Paste LUT", "That LUT is incomplete or damaged (the number of colour rows "
                                "doesn't match its size), so Resolve couldn't use it. Copy the whole .cube file.")
            return
        name, ok = QInputDialog.getText(self, "Paste LUT", f"Name for this {kind}:", text=title or "My LUT")
        if not ok:
            return
        nodelib.save_lut_text(text, name.strip() or title or "My LUT")
        self.reload()
        state.toast.emit("LUT saved — press “Add to Resolve” on its card to use it in the Color page.", "good")

    # ------------------------------------------------------------------ Blender: Ctrl+C in Blender, Ctrl+V here
    def paste_blender(self, text: str | None = None):
        text = text if isinstance(text, str) else QApplication.clipboard().text()
        info = nodelib.blender_clip(text)
        if info is None:
            if (text or "").lstrip().startswith(nodelib.BLENDER_CLIP_MARK):
                msg = ("Those nodes were copied in Blender, but their saved copy is gone. Select them in Blender and "
                       f"press {MOD}+C again.")
            else:
                msg = (f"Nothing copied in Blender yet.\n\nIn any Blender node editor (Geometry Nodes, Shader, "
                       f"Compositor), select the nodes and press {MOD}+C, then press {MOD}+V here.\n\nThis uses "
                       "ProjectIQ's helper in Blender, which ProjectIQ adds by itself (Settings › Connected apps) — "
                       "restart Blender once after it's added.")
            QMessageBox.information(self, "Paste from Blender", msg)
            return
        n = int(info.get("nodes") or 0)
        name, ok = QInputDialog.getText(self, "Paste from Blender", f"Name for these {n} node(s):",
                                        text=info.get("name") or "Blender nodes")
        if not ok:
            return
        try:
            nodelib.save_blender_clip(info, name.strip() or info.get("name") or "Blender nodes")
        except OSError as exc:
            QMessageBox.warning(self, "Paste from Blender", f"Couldn't save the nodes: {exc}")
            return
        self.reload()
        state.toast.emit("Blender nodes saved to your library — making a preview.", "good")

    # ------------------------------------------------------------------ Unreal: Ctrl+C in a graph, Ctrl+V here
    def paste_unreal(self, text: str | None = None):
        text = text if isinstance(text, str) else QApplication.clipboard().text()
        if not nodelib.looks_like_unreal(text):
            QMessageBox.information(self, "Paste from Unreal",
                                    "The clipboard doesn't hold Unreal nodes.\n\nIn the Unreal Editor, open a "
                                    "material, Blueprint, Niagara or MetaSound graph, select the nodes, press "
                                    f"{MOD}+C, then press {MOD}+V here.\n\nWhole assets (.uasset) are added with "
                                    "“Choose .uasset”.")
            return
        n, _ = nodelib.unreal_summary(text)
        nodes = [x for x in nodelib.unreal_nodes(text) if not x["comment"]]
        suggested = nodes[0]["title"] if len(nodes) == 1 else f"{nodelib.unreal_graph(text)} nodes"
        name, ok = QInputDialog.getText(self, "Paste from Unreal", f"Name for these {n} node(s):", text=suggested)
        if not ok:
            return
        nodelib.save_unreal(text, name.strip() or suggested)
        self.reload()
        state.toast.emit("Unreal nodes saved to your library.", "good")

    def copy_unreal(self, item: dict):
        try:
            QApplication.clipboard().setText(nodelib.unreal_text(item["id"]))
        except FileNotFoundError as exc:
            QMessageBox.warning(self, "Copy", str(exc))
            return
        graph = (item.get("summary") or "").split(":")[0] or "matching"
        state.toast.emit(f"Copied. In Unreal, click inside a {graph} graph and press {MOD}+V.", "good")

    def import_settings(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Import presets", str(Path.home()),
            "Presets & node setups (*.blend *.setting *.comp *.ffx *.cube *.3dl *.txt *.jsx *.js *.uasset *.t3d);;"
            "Blender (*.blend);;Unreal assets (*.uasset);;Unreal nodes (*.t3d);;"
            "Fusion (*.setting *.comp);;After Effects presets (*.ffx);;LUTs (*.cube *.3dl);;Expressions (*.txt *.jsx *.js)")
        self.import_files(files)

    def import_files(self, files: list[str]):
        ok, bad = 0, []
        for f in files:
            if f.lower().endswith(".blend"):
                self.save_from_blend(f)
                continue
            if f.lower().endswith(".t3d") or (f.lower().endswith(".txt") and
                                               nodelib.looks_like_unreal(_read_text(f))):
                try:
                    nodelib.save_unreal(_read_text(f), Path(f).stem, source=f)
                    ok += 1
                except ValueError:
                    bad.append(Path(f).name)
                continue
            if f.lower().endswith((".txt", ".jsx", ".js")):
                try:
                    code = Path(f).read_text(encoding="utf-8")
                    if code.strip():
                        nodelib.save_snippet(Path(f).stem, code, "", f)
                        ok += 1
                        continue
                except (OSError, UnicodeDecodeError):
                    pass
                bad.append(Path(f).name)
                continue
            try:
                nodelib.import_preset_file(f)
                ok += 1
            except Exception:  # noqa: BLE001
                bad.append(Path(f).name)
        if files:
            self.reload()
        if ok:
            state.toast.emit(f"Imported {ok} preset{'s' if ok != 1 else ''}.", "good")
        if bad:
            QMessageBox.warning(self, "Import", "These couldn't be added (not a Blender, Fusion, After Effects, Unreal or LUT "
                                "file):\n" +
                                "\n".join(bad))

    def install(self, item: dict):
        try:
            dst = nodelib.install(item["id"])
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Presets & Nodes", str(exc))
            return
        if item["kind"] == "ffx":
            msg = ("Added. In After Effects open Effects & Presets › * Animation Presets › User Presets › ProjectIQ "
                   "(use the panel menu › Refresh List if it's open) and drag it onto a layer.")
        else:
            msg = ("Added. In Resolve's Color page open the LUTs panel, right-click › Update Lists, then drag it from "
                   "ProjectIQ onto a node.")
        QMessageBox.information(self, "Presets & Nodes", msg + f"\n\n{dst}")

    def copy_fusion(self, item: dict):
        try:
            QApplication.clipboard().setText(nodelib.fusion_text(item["id"]))
        except FileNotFoundError as exc:
            QMessageBox.warning(self, "Copy", str(exc))
            return
        nodelib.used(item["id"])
        state.toast.emit("Copied. In Resolve's Fusion page, click the Node Editor and press Ctrl+V.", "good")

    def to_macros(self, item: dict):
        d = nodelib.fusion_macros_dir()
        if d is None:
            QMessageBox.information(self, "Fusion macros", "DaVinci Resolve's settings folder wasn't found on this PC.")
            return
        d.mkdir(parents=True, exist_ok=True)
        dst = nodelib.export_copy(item["id"], str(d))
        QMessageBox.information(self, "Fusion macros", f"Added as {Path(dst).name}.\n\nRestart DaVinci Resolve; it "
                                                       "then appears under Add Tool › Macros on the Fusion page.")

    # ------------------------------------------------------------------ item actions
    def show_file(self, item: dict):
        if not os.path.exists(item["file"]):
            QMessageBox.warning(self, "Show file", "The saved file is missing.")
            return
        import subprocess
        import sys
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(item["file"])])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(item["file"]).parent)))

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(nodelib.library_dir())))

    def rename(self, item: dict):
        name, ok = QInputDialog.getText(self, "Rename", "Name:", text=item["name"])
        if ok and name.strip():
            nodelib.rename(item["id"], name)
            self.reload()

    def tags(self, item: dict):
        t, ok = QInputDialog.getText(self, "Tags", "Tags, separated by commas:", text=item.get("tags") or "")
        if ok:
            nodelib.set_tags(item["id"], t)
            self.reload()

    def save_copy(self, item: dict):
        d = QFileDialog.getExistingDirectory(self, "Save a copy to", str(Path.home()))
        if d:
            try:
                dst = nodelib.export_copy(item["id"], d)
            except FileNotFoundError as exc:
                QMessageBox.warning(self, "Save a copy", str(exc))
                return
            state.toast.emit(f"Saved {Path(dst).name}", "good")

    def delete(self, item: dict):
        if QMessageBox.question(self, "Delete", f"Delete “{item['name']}” from your Node Library?") == \
                QMessageBox.Yes:
            nodelib.delete(item["id"])
            self.reload()
