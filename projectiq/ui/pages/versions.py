"""Versions (Library tab): automatic backups of every save, restorable in one click."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QFileDialog, QInputDialog, QMessageBox, QVBoxLayout, QWidget

from ...core import versions as V
from ...core.db import get_db
from ...core.licensing import ProRequired, get_license
from ..nav import switch
from ..paywall import require_pro
from ..state import state
from ..theme import APP_COLORS, C
from ..widgets import (Card, ClickCard, IconBadge, Pill, ago, button, card_header, clear_layout, hbox, label,
                       page_scaffold, pro_tag, vbox)


def _size(b: float) -> str:
    return f"{b / 1024 ** 2:.1f} MB" if b < 1024 ** 3 else f"{b / 1024 ** 3:.2f} GB"


class VersionsPage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, right = page_scaffold("Versions", "Every time you save in Blender or After Effects, a backup is "
                                                       "kept — go back to any of them", switch=switch("versions"))
        right.layout().addWidget(button("Back up a file now", None, "plus", on_click=self._manual))
        right.layout().addWidget(button("Open folder", None, "folder",
                                        on_click=lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(V.root())))))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        top = Card(padding=18, spacing=8)
        self.enabled = QCheckBox("Back up automatically every time a project is saved")
        self.enabled.setChecked(V.enabled())
        self.enabled.toggled.connect(lambda on: get_db().set_setting("versions.enabled", bool(on)))
        self.plan = label("", "Faint")
        top.lay.addLayout(hbox(self.enabled, None, self.plan, spacing=10))
        body.addWidget(top)
        self.projects = Card(padding=18, spacing=8)
        body.addWidget(self.projects)
        self.detail = Card(padding=18, spacing=8)
        self.detail.hide()
        body.addWidget(self.detail)
        body.addStretch(1)
        self.current: str | None = None
        state.versions_changed.connect(self.reload)
        state.license_changed.connect(self.reload)

    def on_show(self):
        self.reload()

    def reload(self):
        pro = get_license().has("versions_pro")
        self.plan.setText("Pro: unlimited versions + labels" if pro else
                          f"Free: last {V.FREE_KEEP} versions per project · Pro keeps them all")
        clear_layout(self.projects.lay)
        self.projects.lay.addLayout(card_header("Projects with backups",
                                                "Backups start when ProjectIQ sees a project open or saved"))
        tracked = V.tracked_projects()
        if not tracked:
            self.projects.lay.addWidget(label("No backups yet. Keep ProjectIQ running while you work in Blender or After "
                                              "Effects and every save is kept here — or back up a file now.",
                                              "Faint", wrap=True))
        for t in tracked:
            row = ClickCard(padding=12, spacing=0)
            app = "blender" if t["path"].lower().endswith(".blend") else "aftereffects"
            row.lay.addLayout(hbox(IconBadge(app, APP_COLORS.get(app, C["accent"]), 30, 15),
                                   vbox(label(t["name"], "H3"), label(t["path"], "Faint"), spacing=1), None,
                                   label(f"{t['count']} version{'s' if t['count'] != 1 else ''} · latest "
                                         f"{ago(t['latest'])}", "Muted"), spacing=10))
            row.clicked.connect(lambda p=t["path"]: self.show_project(p))
            self.projects.lay.addWidget(row)
        if self.current:
            self.show_project(self.current)

    def show_project(self, path: str):
        self.current = path
        clear_layout(self.detail.lay)
        self.detail.show()
        vs = V.list_versions(path)
        self.detail.lay.addLayout(card_header(Path(path).name, f"{len(vs)} versions · original: {path}"))
        for ver in vs:
            lab = ver["label"]
            line = hbox(vbox(label(os.path.basename(ver["file"]), "H3"),
                             label(f"{ago(ver['time'])} · {_size(ver['size'])}", "Faint"), spacing=1), spacing=10)
            if lab:
                line.addWidget(Pill(lab, C["accent"]))
            line.addStretch(1)
            line.addWidget(button("Label" if get_license().has("versions_pro") else "🔒 Label", "Ghost", "tag",
                                  on_click=lambda _=False, f=ver["file"], cur=lab: self._label(f, cur)))
            line.addWidget(button("Restore as copy", "Ghost", "copy",
                                  on_click=lambda _=False, f=ver["file"]: self._restore(f, False)))
            line.addWidget(button("Replace original", "Ghost", "history",
                                  on_click=lambda _=False, f=ver["file"]: self._restore(f, True)))
            self.detail.lay.addLayout(line)

    def _label(self, f: str, cur: str):
        if not require_pro("versions_pro", self):
            return
        t, ok = QInputDialog.getText(self, "Label this version", "Label (kept forever, never auto-deleted):", text=cur)
        if ok:
            V.set_label(f, t)
            self.show_project(self.current)

    def _restore(self, f: str, replace: bool):
        orig = self.current
        if replace:
            if QMessageBox.question(self, "Replace original",
                                    f"Replace {Path(orig).name} with this version?\n\nThe current file is backed up as a "
                                    "version first, so nothing is lost. Close it in Blender / After Effects first.") \
                    != QMessageBox.Yes:
                return
            V.restore_replace(f, orig)
            state.toast.emit("Original replaced (the old one is kept as a version).", "good")
        else:
            dst = V.restore_copy(f, orig)
            state.toast.emit(f"Restored as {Path(dst).name}", "good")
        self.reload()

    def _manual(self):
        f, _ = QFileDialog.getOpenFileName(self, "Back up a project", get_db().get_setting("last_dir", str(Path.home())),
                                           "Projects (*.blend *.aep *.aepx)")
        if f:
            if V.snapshot(f, reason="manual", force=True):
                state.versions_changed.emit()
                self.show_project(f)
