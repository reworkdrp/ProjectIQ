"""Enhance (Enhance tab), for every app.

Blender: one-click looks and single enhancements on a copy of the scene (free), plus AI Enhance, any mix with your
own strengths, and variations side by side (Pro).
DaVinci Resolve, After Effects, Unreal: the project's enhancement recommendations from its analysis (Unreal
settings can be applied in one click, with Undo) and colour looks for the whole project (see Colour Assistant)."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QGridLayout, QLineEdit, QMessageBox, QSlider,
                               QVBoxLayout, QWidget)

from ...core import scene_enhance as SE
from ...core.db import get_db
from ...core.licensing import ProRequired, get_license
from ..nav import switch
from ..paywall import require_pro
from ..state import state
from ..theme import C
from ..widgets import (Card, ClickCard, IconBadge, Pill, button, card_header, clear_layout, hbox, label, page_scaffold,
                       pro_tag, run_bg, vbox)
from .fix import CompareSlider


class SceneEnhancePage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, right = page_scaffold("Enhance", "Better light, colour and atmosphere — for Blender, Resolve, "
                                                      "After Effects and Unreal, always safely on a copy",
                                           switch=switch("enhance"))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.worker = None
        self.preset = "cinematic"

        src = Card(padding=18, spacing=10)
        src.lay.addLayout(card_header("Project", "A saved .blend, .aep, .uproject — or the project open in its app"))
        self.path = QLineEdit()
        self.path.setPlaceholderText("Drop a project here, choose one, or use the one that's open")
        src.lay.addLayout(hbox(self.path, button("Choose…", None, "file", on_click=self._pick),
                               button("Use the open project", None, "pulse", on_click=self._from_open), spacing=8))
        body.addWidget(src)
        self.other = Card(padding=18, spacing=10)          # Resolve / After Effects / Unreal
        self.other.hide()
        body.addWidget(self.other)
        self.path.textChanged.connect(self._mode_for)

        looks = Card(padding=18, spacing=10)
        self._blender_parts = [looks]
        looks.lay.addLayout(card_header("1. Pick a look", "Free: any one look at the standard strength"))
        grid = QGridLayout()
        grid.setSpacing(12)
        self.look_cards = {}
        for i, (key, p) in enumerate(SE.PRESETS.items()):
            c = ClickCard(padding=14, spacing=4)
            c.lay.addLayout(hbox(IconBadge("enhance", C["accent"], 30, 15), label(p["label"], "H3"), None, spacing=8))
            c.lay.addWidget(label(p["desc"], "Faint", wrap=True))
            c.clicked.connect(lambda k=key: self._pick_look(k))
            grid.addWidget(c, 0, i)
            self.look_cards[key] = c
        looks.lay.addLayout(grid)
        self.custom_toggle = QCheckBox("Or choose individual enhancements instead (Free: up to 2)")
        self.custom_toggle.toggled.connect(self._custom_mode)
        looks.lay.addWidget(self.custom_toggle)
        self.custom = QWidget()
        cg = QGridLayout(self.custom)
        cg.setContentsMargins(0, 0, 0, 0)
        cg.setHorizontalSpacing(16)
        cg.setVerticalSpacing(6)
        self.boxes: dict[str, QCheckBox] = {}
        self.sliders: dict[str, QSlider] = {}
        for i, (k, (title, desc)) in enumerate(SE.ACTIONS.items()):
            cb = QCheckBox(title)
            cb.setToolTip(desc)
            sl = QSlider(Qt.Horizontal)
            sl.setRange(10, 100)
            sl.setValue(int(SE.FREE_STRENGTH * 100))
            sl.setFixedWidth(140)
            sl.setToolTip("Strength (Pro)")
            sl.sliderPressed.connect(self._slider_gate)
            self.boxes[k], self.sliders[k] = cb, sl
            cg.addWidget(cb, i // 2, (i % 2) * 2)
            cg.addWidget(sl, i // 2, (i % 2) * 2 + 1)
        self.grade = QComboBox()
        for k, t in SE.GRADE_STYLES.items():
            self.grade.addItem(t, k)
        cg.addWidget(label("Grade style", "Muted"), 5, 0)
        cg.addWidget(self.grade, 5, 1)
        self.custom.hide()
        looks.lay.addWidget(self.custom)
        body.addWidget(looks)

        pro = Card(padding=18, spacing=10)
        self._blender_parts.append(pro)
        head = card_header("AI Enhance & variations", "The AI looks at your render, picks and tunes the "
                                                      "enhancements — optionally following your direction")
        head.addWidget(pro_tag())
        pro.lay.addLayout(head)
        self.direction = QLineEdit()
        self.direction.setPlaceholderText("Direction (optional), e.g. golden hour, warmer, more dramatic")
        self.ai_btn = button("AI Enhance", "Primary", "sparkle", on_click=self.ai_enhance)
        self.var_btn = button("Compare all 3 looks", None, "compare", on_click=self.variations)
        pro.lay.addLayout(hbox(self.direction, self.ai_btn, self.var_btn, spacing=8))
        self.ai_note = label("", "Faint", wrap=True)
        pro.lay.addWidget(self.ai_note)
        body.addWidget(pro)

        run = hbox(spacing=10)
        self.go = button("Enhance a copy", "Primary", "enhance", on_click=self.enhance)
        self._blender_parts.append(self.go)
        self.status = label("", "Muted")
        run.addWidget(self.go)
        run.addWidget(self.status)
        run.addStretch(1)
        self.cancel_btn = button("Cancel", "Ghost", on_click=self.cancel)
        self.cancel_btn.hide()
        run.addWidget(self.cancel_btn)
        body.addLayout(run)

        self.result = Card(padding=18, spacing=10)
        self.result.hide()
        body.addWidget(self.result)
        body.addStretch(1)
        self.setAcceptDrops(True)
        self._pick_look("cinematic")
        state.license_changed.connect(self._plan_labels)
        self._plan_labels()

    # ------------------------------------------------------------------ inputs
    def _plan_labels(self):
        pro = get_license().has("scene_enhance_pro")
        self.ai_btn.setText("AI Enhance" if pro else "🔒 AI Enhance")
        self.var_btn.setText("Compare all 3 looks" if pro else "🔒 Compare all 3 looks")
        self.custom_toggle.setText("Or choose individual enhancements (any mix, with strengths)" if pro else
                                   "Or choose individual enhancements instead (Free: up to 2)")

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if u.toLocalFile().lower().endswith((".blend", ".aep", ".aepx", ".uproject")):
                self.path.setText(u.toLocalFile())
                return

    # ------------------------------------------------------------------ other apps
    def _mode_for(self, text: str):
        p = text.strip()
        ext = Path(p).suffix.lower()
        app = {".blend": "blender", ".aep": "aftereffects", ".aepx": "aftereffects", ".uproject": "unreal",
               ".drp": "resolve"}.get(ext) or ("resolve" if p.startswith("resolve://") else None)
        other = app not in (None, "blender")
        for w in self._blender_parts:
            w.setVisible(not other)
        self.other.setVisible(other)
        if other:
            self._build_other(p, app)

    def _latest_report(self, path: str) -> tuple[int | None, dict | None]:
        db = get_db()
        row = db.one("SELECT r.id FROM reports r JOIN projects p ON p.id=r.project_id WHERE p.path=? AND "
                     "r.kind='analysis' ORDER BY r.created_at DESC LIMIT 1", (path,))
        return (row["id"], db.report_data(row["id"])) if row else (None, None)

    def _build_other(self, path: str, app: str):
        from ..theme import APP_COLORS, APP_LABELS
        clear_layout(self.other.lay)
        self.other.lay.addLayout(hbox(IconBadge(app, APP_COLORS.get(app, C["accent"]), 34, 17),
                                      vbox(label(f"Enhance this {APP_LABELS[app]} project", "H2"),
                                           label(Path(path).name, "Faint"), spacing=1), None, spacing=10))
        rid, rep = self._latest_report(path)
        if rep is None:
            self.other.lay.addWidget(label("ProjectIQ hasn't analysed this project yet — the analysis finds what to "
                                           "improve (lighting, colour, motion, image quality).", "Muted", wrap=True))
            self.other.lay.addLayout(hbox(button("Analyse it now", "Primary", "analyse",
                                                 on_click=lambda: state.analyse_path.emit(path)), None))
        else:
            enh = rep.get("enhance") or []
            self.other.lay.addWidget(label(f"{len(enh)} improvement{'s' if len(enh) != 1 else ''} found"
                                           if enh else "No enhancement issues found — it already looks considered.",
                                           "H3"))
            for f in enh:
                row = hbox(vbox(label(f["title"], "H3"), label(f"{f['detail']} {f['recommendation']}", "Muted",
                                                               wrap=True), spacing=2), None, spacing=10)
                if (f.get("fix") or {}).get("kind") == "ue_cvars":
                    row.addWidget(button("Apply", "Ghost", "check",
                                         on_click=lambda _=False, fx=f["fix"]: self._apply_ue(rid, rep, fx)))
                self.other.lay.addLayout(row)
        self.other.lay.addSpacing(6)
        self.other.lay.addWidget(label("Colour looks for the whole project", "H3"))
        self.other.lay.addWidget(label("Preview ten looks on your own frames (free, with LUT export) — or let the AI "
                                       "design looks and write them into a graded copy of the project (Pro).",
                                       "Muted", wrap=True))
        self.other.lay.addLayout(hbox(button("Open looks for this project", "Primary", "palette",
                                             on_click=lambda: self._to_colour(path)), None))

    def _to_colour(self, path: str):
        state.navigate.emit("colour")
        page = self.window().pages.get("colour") if hasattr(self.window(), "pages") else None
        if page is not None and not path.startswith("resolve://"):
            page.set_project(path)

    def _apply_ue(self, rid, rep, fix):
        from ...core import optimizer
        try:
            pid = get_db().one("SELECT project_id FROM reports WHERE id=?", (rid,))["project_id"]
            res = optimizer.optimise(pid, rid, rep, [fix])
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Enhance", str(exc))
            return
        n = len([c for c in res.get("changes", []) if c["action"] == "setting"])
        state.toast.emit(f"Applied ({n} setting{'s' if n != 1 else ''}) — Config backed up; undo from Fix › "
                         "history", "good")

    def set_path(self, p: str):
        self.path.setText(p)

    def _pick(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose a project", get_db().get_setting("last_dir",
                                                                                          str(Path.home())),
                                           "Projects (*.blend *.aep *.aepx *.uproject)")
        if f:
            self.path.setText(f)

    def _from_open(self):
        from ...core import activity
        its = [i for i in activity.scan_open_projects(tracking=False)["items"]
               if i.get("path") and os.path.exists(i["path"])]
        its.sort(key=lambda i: (not i.get("foreground"), i["app"] != "blender"))
        if not its:
            QMessageBox.information(self, "Enhance", "No saved project is open in Blender, After Effects or Unreal. "
                                                     "Save it in its app first, or choose the project file.")
            return
        self.path.setText(its[0]["path"])
        if its[0].get("unsaved"):
            state.toast.emit("Blender has unsaved changes — the last saved version is used.", "info")

    def _pick_look(self, key: str):
        self.preset = key
        self.custom_toggle.setChecked(False)
        for k, c in self.look_cards.items():
            c.setStyleSheet(f"QFrame#Card{{border:1.5px solid {C['accent']};}}" if k == key else "")

    def _custom_mode(self, on: bool):
        self.custom.setVisible(on)
        for k, c in self.look_cards.items():
            c.setStyleSheet(f"QFrame#Card{{border:1.5px solid {C['accent']};}}" if (k == self.preset and not on) else "")

    def _slider_gate(self):
        if not get_license().has("scene_enhance_pro"):
            for s in self.sliders.values():
                s.setValue(int(SE.FREE_STRENGTH * 100))
            require_pro("scene_enhance_pro", self)

    def _actions(self) -> tuple[list[dict], str | None]:
        if not self.custom_toggle.isChecked():
            return SE.preset_actions(self.preset), self.preset
        acts = []
        for k, cb in self.boxes.items():
            if cb.isChecked():
                a = {"kind": k, "strength": self.sliders[k].value() / 100}
                if k == "color_grade":
                    a["style"] = self.grade.currentData()
                acts.append(a)
        return acts, None

    # ------------------------------------------------------------------ run
    def _src(self) -> str | None:
        p = self.path.text().strip()
        if not p or not os.path.isfile(p) or not p.lower().endswith(".blend"):
            QMessageBox.information(self, "Scene Enhance", "Choose a saved Blender scene (.blend) first.")
            return None
        return p

    def enhance(self):
        src = self._src()
        if not src:
            return
        acts, preset = self._actions()
        if not acts:
            QMessageBox.information(self, "Scene Enhance", "Tick at least one enhancement.")
            return
        try:
            SE.check_plan(acts, preset)
        except ProRequired:
            if not require_pro("scene_enhance_pro", self):
                return
        name = SE.PRESETS[preset]["label"] if preset else "Custom"
        self._run(src, [{"name": name, "preset": preset, "actions": acts}])

    def variations(self):
        if not require_pro("scene_enhance_pro", self):
            return
        src = self._src()
        if src:
            self._run(src, [{"name": p["label"], "preset": k, "actions": SE.preset_actions(k)}
                            for k, p in SE.PRESETS.items()])

    def ai_enhance(self):
        if not require_pro("scene_enhance_pro", self):
            return
        from ..ai_ui import ensure_ai
        if not ensure_ai(self):
            return
        src = self._src()
        if not src:
            return
        direction = self.direction.text().strip()

        def job(progress, cancel):
            from ...core.optimizer import render_original
            import tempfile
            progress(5, "Rendering your scene for the AI")
            tmp = os.path.join(tempfile.mkdtemp(prefix="piq_ai_"), "before.png")
            before = render_original(src, tmp, cancel)
            if not before:
                raise RuntimeError("The scene has no camera to render from.")
            progress(30, "The AI is choosing enhancements")
            plan = SE.ai_plan(before, None, direction)
            progress(40, "Applying the AI's plan")
            res = SE.enhance(src, [{"name": "AI Enhance", "preset": None, "actions": plan["actions"]}],
                             lambda v, m: progress(40 + int(v * 0.6), m), cancel)
            res["ai"] = plan
            return res
        self._start(job)

    def _run(self, src: str, variants: list[dict]):
        self._start(lambda progress, cancel: SE.enhance(src, variants, progress, cancel))

    def _start(self, job):
        if self.worker is not None:
            return
        self.go.setEnabled(False)
        self.cancel_btn.show()
        self.status.setText("Starting…")

        def done(res):
            self.worker = None
            self._idle()
            self._show(res)

        def fail(msg):
            self.worker = None
            self._idle()
            if msg.strip() != "Cancelled.":
                QMessageBox.warning(self, "Scene Enhance", msg)
        self.worker = run_bg(job, done, fail, lambda v, m: self.status.setText(f"{m}… {v}%"))

    def _idle(self):
        self.go.setEnabled(True)
        self.cancel_btn.hide()
        self.status.setText("")

    def cancel(self):
        if self.worker is not None:
            self.worker.cancel.set()

    # ------------------------------------------------------------------ result
    def _show(self, res: dict):
        clear_layout(self.result.lay)
        self.result.show()
        self.result.lay.addLayout(card_header("Before / after", "Drag across the image to compare · double-click "
                                                                "for full size"))
        if res.get("ai"):
            ai = res["ai"]
            self.result.lay.addWidget(label("AI: " + (ai.get("summary") or ""), "H3", wrap=True))
            for w in ai.get("why", []):
                self.result.lay.addWidget(label("•  " + w, "Muted", wrap=True))
        for var in res["variants"]:
            self.result.lay.addWidget(label(var["name"], "H2"))
            if var.get("after_png"):
                cs = CompareSlider()
                cs.setImages(res["before_png"], var["after_png"])
                self.result.lay.addWidget(cs)
            ch = ", ".join(c["after"] for c in var.get("changes", []))
            if ch:
                self.result.lay.addWidget(label("Changed: " + ch, "Faint", wrap=True))
            sk = [s for s in var.get("skipped", []) if s.get("why") != "already well exposed"]
            if sk:
                self.result.lay.addWidget(label("Skipped: " + ", ".join(f"{s['kind']} ({s['why']})" for s in sk),
                                                "Faint", wrap=True))
            out = var["output"]
            self.result.lay.addLayout(hbox(
                button("Open in Blender", "Primary", "blender", on_click=lambda _=False, o=out: self._open(o)),
                button("Save copy to…", None, "download", on_click=lambda _=False, o=out: self._save(o)),
                button("Show in folder", "Ghost", "folder",
                       on_click=lambda _=False, o=out: QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(o).parent)))),
                None, spacing=8))
        state.toast.emit("Enhanced copy ready — your original is untouched.", "good")

    def _open(self, path: str):
        from ...core.apps import detect_apps
        import subprocess
        exe = detect_apps()["blender"]["path"]
        if exe and os.path.exists(exe):
            subprocess.Popen([exe, path])
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _save(self, out: str):
        d = QFileDialog.getExistingDirectory(self, "Save the enhanced copy to", str(Path(self.path.text()).parent))
        if d:
            dst = SE.save_copy(out, d)
            state.toast.emit(f"Saved {Path(dst).name}", "good")
