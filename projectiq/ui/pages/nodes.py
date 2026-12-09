"""Node Library: save Blender node groups / materials and DaVinci Resolve Fusion nodes, then drag them back into
any project."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QMimeData, QPoint, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QDrag
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QInputDialog,
                               QLineEdit, QMenu, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from ...core import nodelib
from ...core.db import get_db
from ..state import state
from ..theme import APP_COLORS, C
from ..nav import switch
from ..widgets import (Card, FlowGrid, IconBadge, Pill, ago, button, card_header, clear_layout, hbox,
                       label, page_scaffold, run_bg, scroll, vbox)

KIND_ICON = {"GeometryNodeTree": "nodes", "ShaderNodeTree": "sphere", "CompositorNodeTree": "image",
             "TextureNodeTree": "layers", "Material": "sphere", "fusion": "resolve", "ffx": "aftereffects",
             "lut": "palette", "expression": "code"}
APP_NAME = {"blender": "Blender", "fusion": "DaVinci Resolve", "resolve": "DaVinci Resolve",
            "aftereffects": "After Effects"}
TIPS = {"blender": "Drag into Blender (then choose Append), or add the library to Blender's Asset Browser and drag "
                   "from there",
        "fusion": "Drag onto the Fusion page's Node Editor in DaVinci Resolve, or Copy and press Ctrl+V there",
        "ffx": "Press “Add to After Effects”, then drag it from Effects & Presets › User Presets › ProjectIQ onto a "
               "layer",
        "lut": "Press “Add to Resolve”, then in Resolve's Color page drag it from the LUTs panel › ProjectIQ onto a "
               "node (after LUTs › Update Lists)",
        "expression": "Copy, then in After Effects Alt+click a property's stopwatch and paste (Ctrl+V)"}
BLENDER_TIP = ("Copy, then in any Blender node editor press Ctrl+Shift+V — it follows your mouse, click to place. "
               "Or use the ProjectIQ tab in the node editor's sidebar (N).")


def drag_mime(item: dict) -> QMimeData:
    """What a dragged card carries: the saved file, which Blender (Append) and Fusion (adds the nodes) accept."""
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(os.path.abspath(item["file"]))])
    return md


class NodeCard(Card):
    """One saved node setup. Drag the card into Blender or the Fusion page to use it."""

    def __init__(self, item: dict, page: "NodesPage"):
        super().__init__(padding=14, spacing=8, hover=True)
        self.item, self.page = item, page
        self._press: QPoint | None = None
        blender = item["app"] == "blender"
        kind = item["kind"]
        app_key = "aftereffects" if kind in ("ffx", "expression") else ("blender" if blender else "resolve")
        color = APP_COLORS.get(app_key, C["accent"])
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip(BLENDER_TIP if blender else TIPS.get(kind, TIPS["fusion"]))
        more = button("", "Ghost", "chevron-down", tip="More", on_click=self._menu)
        self.more = more
        name = label(item["name"], "H3")
        name.setWordWrap(True)
        top = hbox(IconBadge(KIND_ICON.get(item["kind"], "nodes"), color, 34, 17),
                   vbox(name, label(f"{APP_NAME.get(app_key, 'DaVinci Resolve')} · {ago(item['created_at'])}",
                                    "Faint"), spacing=1), None, more, spacing=10)
        self.lay.addLayout(top)
        pills = hbox(Pill(item["label"], color), spacing=6)
        if item.get("nodes"):
            pills.addWidget(Pill(f"{item['nodes']} node{'s' if item['nodes'] != 1 else ''}", C["text2"], False))
        for t in [t.strip() for t in (item.get("tags") or "").split(",") if t.strip()][:3]:
            pills.addWidget(Pill(t, C["accent"], False))
        pills.addStretch(1)
        self.lay.addLayout(pills)
        if item.get("summary"):
            s = label(("Use on: " if kind == "expression" else "") + item["summary"], "Faint", wrap=True)
            s.setMaximumHeight(34)
            self.lay.addWidget(s)
        if kind == "expression" and not item.get("missing"):
            try:
                code = Path(item["file"]).read_text(encoding="utf-8")
            except OSError:
                code = ""
            lines = [ln for ln in code.splitlines() if ln.strip() and not ln.strip().startswith("//")][:3]
            pre = label("\n".join(ln if len(ln) <= 42 else ln[:41] + "…" for ln in lines), "Mono")
            pre.setToolTip(code)
            pre.setStyleSheet(f"background:{C['bg2']};border-radius:8px;padding:8px;")
            self.lay.addWidget(pre)
        if item.get("missing"):
            self.lay.addWidget(label("The saved file is missing — it may have been moved or deleted.", "Faint"))
        actions = hbox(spacing=6)
        if blender:
            actions.addWidget(button("Copy", "Primary", "copy", tip=BLENDER_TIP,
                                     on_click=lambda: page.copy_blender(item)))
        elif kind == "expression":
            actions.addWidget(button("Copy", "Primary", "copy", tip=TIPS["expression"],
                                     on_click=lambda: page.copy_expression(item)))
        elif kind == "ffx":
            actions.addWidget(button("Add to After Effects", "Ghost", "aftereffects",
                                     on_click=lambda: page.install(item)))
        elif kind == "lut":
            actions.addWidget(button("Add to Resolve", "Ghost", "resolve", on_click=lambda: page.install(item)))
        else:
            actions.addWidget(button("Copy", "Ghost", "copy", tip="Copy the nodes, then press Ctrl+V in Fusion",
                                     on_click=self._copy))
        actions.addStretch(1)
        if kind != "expression":
            actions.addWidget(label("⠿ drag", "Faint"))
        self.lay.addLayout(actions)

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
        m.addAction("Rename…", lambda: self.page.rename(self.item))
        m.addAction("Tags…", lambda: self.page.tags(self.item))
        if self.item["app"] == "fusion":
            m.addAction("Copy nodes (paste in Fusion with Ctrl+V)", self._copy)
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
        self.app_filter = "all"
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search names, node types, tags…")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(260)
        self.search.textChanged.connect(lambda _: self.reload())
        outer, body, right = page_scaffold("Presets & Nodes", "Your Blender node groups, Fusion nodes, After Effects "
                                                              "presets and LUTs — drag them straight into any project",
                                           switch=switch("nodes"))
        right.layout().addWidget(self.search)
        right.layout().addWidget(button("Open folder", None, "folder", on_click=self.open_folder))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.body = body

        # where things come from
        add = hbox(spacing=16)
        bc = Card(padding=18, spacing=10)
        bc.lay.addLayout(card_header("Save from Blender", "Geometry Nodes, shader & compositor groups, materials"))
        bc.lay.addLayout(hbox(button("Project open in Blender", "Primary", "blender", on_click=self.from_open_blender),
                              button("Choose a .blend…", None, "file", on_click=self.from_blend_file), None))
        self.asset_row = hbox(spacing=8)
        bc.lay.addLayout(self.asset_row)
        add.addWidget(bc, 1)
        bc.lay.addWidget(label("Paste into Blender: Copy a card here, then Ctrl+Shift+V in any node editor — or use "
                               "the ProjectIQ tab in the node editor sidebar (N) to add or save nodes.",
                               "Faint", wrap=True))
        fc = Card(padding=18, spacing=10)
        fc.lay.addLayout(card_header("DaVinci Resolve", "Fusion: select nodes, Ctrl+C, then Paste here. "
                                                        "Import .setting files or .cube / .3dl LUTs"))
        fc.lay.addLayout(hbox(button("Paste from Fusion", "Primary", "resolve", on_click=self.paste_fusion),
                              button("Import files…", None, "file", on_click=self.import_settings), None))
        fc.lay.addWidget(label("Using one: drag its card onto the Fusion Node Editor, or Copy and press Ctrl+V there.",
                               "Faint", wrap=True))
        add.addWidget(fc, 1)
        body.addLayout(add)
        add = hbox(spacing=16)
        ac = Card(padding=18, spacing=10)
        ac.lay.addLayout(card_header("After Effects", "Expressions ready to paste, and your own animation presets"))
        ac.lay.addLayout(hbox(button("Import my AE presets", "Primary", "aftereffects", on_click=self.import_ae_presets),
                              button("New expression…", None, "code", on_click=self.new_expression), None))
        ac.lay.addWidget(label("Expressions: Copy, then Alt+click a property's stopwatch in After Effects and paste.",
                               "Faint", wrap=True))
        add.addWidget(ac, 1)
        body.addLayout(add)

        self.busy_card = Card(padding=16, spacing=6)
        self.busy_text = label("", "H3")
        self.busy_card.lay.addLayout(hbox(self.busy_text, None, button("Cancel", "Ghost", on_click=self.cancel)))
        self.busy_card.hide()
        body.addWidget(self.busy_card)

        frow = hbox(spacing=8)
        self.chips: dict[str, QPushButton] = {}
        for key, text in (("all", "All"), ("blender", "Blender"), ("resolve", "DaVinci Resolve"),
                          ("aftereffects", "After Effects")):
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
        state.nodes_changed.connect(self.reload)
        self.reload()

    # ------------------------------------------------------------------ view
    def on_show(self):
        try:
            nodelib.import_inbox()
            nodelib.seed_snippets()
        except Exception:  # noqa: BLE001
            pass
        self.reload()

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

    def new_expression(self):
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
        self.grid.setItems([NodeCard(r, self) for r in rows])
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
            self.empty.lay.addWidget(label("Try another search, or switch the filter to All.", "Muted"))
            return
        self.empty.lay.addWidget(label("Nothing saved yet", "H2"))
        for line in ("Blender: press “Project open in Blender” or choose any .blend, then pick the node groups or "
                     "materials to keep.",
                     "DaVinci Resolve: on the Fusion page select nodes, press Ctrl+C, then “Paste from Fusion”. LUTs: "
                     "Import files.",
                     "After Effects: Import files › choose .ffx presets (Animation › Save Animation Preset makes them).",
                     "Or just drop files anywhere on this page. To use one later, drag its card into the app."):
            self.empty.lay.addWidget(label("•  " + line, "Muted", wrap=True))

    def _asset_row(self):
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

    def import_settings(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Import presets", str(Path.home()),
            "Presets (*.setting *.comp *.ffx *.cube *.3dl);;Fusion (*.setting *.comp);;After Effects presets (*.ffx);;"
            "LUTs (*.cube *.3dl)")
        self.import_files(files)

    def import_files(self, files: list[str]):
        ok, bad = 0, []
        for f in files:
            if f.lower().endswith(".blend"):
                self.save_from_blend(f)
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
            QMessageBox.warning(self, "Import", "These aren't Fusion, After Effects preset or LUT files:\n" +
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
