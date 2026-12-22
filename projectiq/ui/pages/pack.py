"""Pack & share (Fix & Render tab): a project and everything it uses in one folder or zip."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QFileDialog, QLineEdit, QMessageBox, QVBoxLayout, QWidget

from ...core import packshare
from ...core.db import get_db
from ..nav import switch
from ..state import state
from ..theme import APP_LABELS, C
from ..widgets import Card, IconBadge, button, card_header, clear_layout, hbox, label, page_scaffold, run_bg

OPEN_RESOLVE = "The project open in DaVinci Resolve"


class PackPage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, _right = page_scaffold("Pack & share", "Everything a project needs in one folder — ready to send "
                                                            "to a client, a teammate or a render farm",
                                            switch=switch("pack"))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.worker = None
        c = Card(padding=20, spacing=12)
        c.lay.addLayout(card_header("1. Choose the project", "Blender, After Effects, Unreal Engine or DaVinci "
                                                             "Resolve"))
        self.src = QLineEdit()
        self.src.setPlaceholderText("Drop a .blend, .aep, .uproject or .drp here, or choose one…")
        c.lay.addLayout(hbox(self.src, button("Choose…", None, "file", on_click=self._pick), spacing=8))
        row = hbox(label("Use the project open in", "Faint"), spacing=6)
        for app in ("blender", "resolve", "aftereffects", "unreal"):
            row.addWidget(button(APP_LABELS[app].replace("DaVinci ", ""), "Ghost", app,
                                 on_click=lambda _=False, a=app: self.use_open(a)))
        row.addStretch(1)
        c.lay.addLayout(row)
        c.lay.addLayout(card_header("2. Where to put the pack"))
        self.dest = QLineEdit(str(Path.home() / "Documents" / "ProjectIQ Packs"))
        c.lay.addLayout(hbox(self.dest, button("Choose…", None, "folder", on_click=self._pick_dest), spacing=8))
        self.zip = QCheckBox("Also make a .zip (one file to send)")
        self.zip.setChecked(True)
        c.lay.addWidget(self.zip)
        self.go = button("Pack project", "Primary", "box", on_click=self.pack)
        self.busy = label("", "Muted")
        c.lay.addLayout(hbox(self.go, self.busy, None, spacing=10))
        body.addWidget(c)
        info = Card(padding=18, spacing=6)
        info.lay.addLayout(card_header("What's included"))
        for app, line in (("blender", "Blender: every texture and image sequence, linked .blend libraries, sounds, "
                                      "fonts, movie clips and volumes. The packed copy uses relative paths, so it "
                                      "opens on any PC."),
                          ("aftereffects", "After Effects: the project and all its footage in a (Footage) folder. On "
                                           "another PC relink one item and After Effects finds the rest."),
                          ("unreal", "Unreal Engine: the project without its regenerable folders (DerivedDataCache, "
                                     "Intermediate, Saved, .vs) — opens on any PC with the same engine version."),
                          ("resolve", "DaVinci Resolve: the project as a .drp and every clip in its Media Pool — video, "
                                      "audio, images and sequences — in a Media folder. Works in the free version "
                                      "and in Studio.")):
            info.lay.addLayout(hbox(IconBadge(app, C["accent"], 28, 14), label(line, "Muted", wrap=True), spacing=10))
        body.addWidget(info)
        self.result = Card(padding=18, spacing=8)
        self.result.hide()
        body.addWidget(self.result)
        body.addStretch(1)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            f = u.toLocalFile()
            if Path(f).suffix.lower() in packshare.APPS:
                self.src.setText(f)
                return

    def set_path(self, path: str):
        self.src.setText(OPEN_RESOLVE if path == "resolve://" else path)

    def use_open(self, app: str):
        """The project open right now in one of the apps."""
        if app == "resolve":
            self.set_path("resolve://")
            return
        from ...core import activity
        its = [i for i in activity.scan_open_projects(tracking=False)["items"] if i["app"] == app and i.get("path")]
        if its:
            self.set_path(its[0]["path"])
        else:
            QMessageBox.information(self, "Pack & share", f"No saved project is open in {APP_LABELS[app]}. Open and "
                                    "save it first, or choose the project file.")

    def _pick(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose a project", get_db().get_setting("last_dir", str(Path.home())),
                                           "Projects (*.blend *.aep *.aepx *.uproject *.drp)")
        if f:
            self.src.setText(f)

    def _pick_dest(self):
        d = QFileDialog.getExistingDirectory(self, "Where to put the pack", self.dest.text())
        if d:
            self.dest.setText(d)

    def pack(self):
        src, dest = self.src.text().strip(), self.dest.text().strip()
        src = "resolve://" if src == OPEN_RESOLVE else src
        if src != "resolve://" and not os.path.isfile(src):
            QMessageBox.information(self, "Pack & share", "Choose a project file first.")
            return
        if src != "resolve://" and Path(src).suffix.lower() not in packshare.APPS:
            QMessageBox.information(self, "Pack & share", "ProjectIQ packs .blend, .aep, .uproject and .drp projects.")
            return
        os.makedirs(dest, exist_ok=True)
        if self.worker is not None:
            return
        self.go.setEnabled(False)
        self.busy.setText("Collecting files…")

        def job(progress=None, cancel=None):
            return packshare.pack(src, dest, self.zip.isChecked(), cancel, progress)

        def done(res):
            self.worker = None
            self.go.setEnabled(True)
            self.busy.setText("")
            self._show(res)

        def fail(msg):
            self.worker = None
            self.go.setEnabled(True)
            self.busy.setText("")
            QMessageBox.warning(self, "Pack & share", msg)
        self.worker = run_bg(job, done, fail, lambda _v, m="": m and self.busy.setText(m))

    def _show(self, res: dict):
        clear_layout(self.result.lay)
        self.result.show()
        files = sum(c.get("files", 1) for c in res.get("copied", []))
        miss = res.get("missing") or []
        self.result.lay.addLayout(card_header("Packed", f"{files} file(s) · {packshare.fmt_bytes(res.get('bytes', 0))}"
                                                        + (f" · {len(miss)} missing" if miss else "")))
        btns = hbox(button("Open folder", "Primary", "folder",
                           on_click=lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(res["folder"]))), spacing=8)
        if res.get("zip"):
            btns.addWidget(label(Path(res["zip"]).name, "Faint"))
        btns.addStretch(1)
        self.result.lay.addLayout(btns)
        if miss:
            self.result.lay.addWidget(label("Missing on this PC (not included):", "H3"))
            for m in miss[:20]:
                self.result.lay.addWidget(label(f"•  {m['kind']}: {m['name']} — {m['path']}", "Faint", wrap=True))
        if res.get("note"):
            self.result.lay.addWidget(label(res["note"], "Muted", wrap=True))
        state.toast.emit("Project packed.", "good")
