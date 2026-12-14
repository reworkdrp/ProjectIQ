"""Colour Assistant (Pro tab) — for Blender, DaVinci Resolve, After Effects and Unreal Engine.

1. Pick the project (or use the one open in its app). ProjectIQ gets frames from it automatically: a render of the
   Blender scene, one still per clip from Resolve, Unreal screenshots — or you add frames yourself.
2. Shot match (free): measured brightness / contrast / colour per frame and which shots don't match.
3. Looks: every look previewed on YOUR frames. Free: ten hand-made looks + .cube / Unreal LUT export.
   Pro: the AI designs looks for these frames and your direction, and ProjectIQ writes the ones you pick straight
   into graded copies of the project (see core/looks_apply.py). The original is never changed.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QGridLayout, QLabel, QLineEdit, QMessageBox,
                               QSpinBox, QVBoxLayout, QWidget)

from ...core import colour_match as CM
from ...core import looks as L
from ...core.licensing import get_license
from ..paywall import require_pro
from ..nav import switch
from ..state import state
from ..theme import APP_COLORS, APP_LABELS, C
from ..viz import Gauge
from ..widgets import (Card, FlowGrid, IconBadge, Pill, button, card_header, clear_layout, hbox, label,
                       page_scaffold, pro_tag, run_bg, vbox)

IMG_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")
PROJECT_EXTS = {".blend": "blender", ".aep": "aftereffects", ".aepx": "aftereffects", ".uproject": "unreal",
                ".drp": "resolve"}


class LookCard(Card):
    def __init__(self, look: dict, frame: str | None, page: "ColourPage"):
        super().__init__(padding=10, spacing=6, hover=True)
        self.look, self.page = look, page
        self.img = QLabel()
        self.img.setAlignment(Qt.AlignCenter)
        self.img.setMinimumHeight(120)
        self.img.setMinimumWidth(160)
        if frame:
            out = os.path.join(page.tmp, f"look_{abs(hash((look['name'], frame))) % 10**8}.png")
            try:
                if not os.path.exists(out):
                    L.preview(frame, look, out, 640)
                self.img.setPixmap(QPixmap(out).scaled(240, 135, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            except Exception:  # noqa: BLE001
                self.img.setText("Preview unavailable")
        else:
            self.img.setText("Add a frame to preview")
        self.lay.addWidget(self.img)
        self.pick = QCheckBox(look["name"].replace("&", "&&"))
        self.pick.setStyleSheet("font-weight:600;")
        self.lay.addLayout(hbox(self.pick, None, Pill("AI" if look.get("source") == "ai" else "Preset",
                                                      C["accent"] if look.get("source") == "ai" else C["text3"],
                                                      look.get("source") == "ai"), spacing=6))
        if look.get("description"):
            self.lay.addWidget(label(look["description"], "Faint", wrap=True))
        self.lay.addLayout(hbox(button("Save LUT", "Ghost", "download", tip="Save as .cube (Resolve, After Effects, "
                                                                            "Premiere) and an Unreal LUT texture",
                                       on_click=lambda: page.save_luts(look)), None))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and not self.pick.geometry().contains(e.position().toPoint()):
            self.pick.setChecked(not self.pick.isChecked())
        super().mousePressEvent(e)


class ColourPage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, right = page_scaffold("Colour Assistant", "Match your shots and give the whole project a look — "
                                                               "Blender, Resolve, After Effects and Unreal", pro=True,
                                           switch=switch("colour"))
        right.layout().addWidget(button("Add frames", None, "image", on_click=self._pick_frames))
        right.layout().addWidget(button("Choose project", "Primary", "folder", on_click=self._pick_project))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.tmp = tempfile.mkdtemp(prefix="piq_colour_")
        self.files: list[str] = []
        self.project: str | None = None
        self.app: str | None = None
        self.res: dict | None = None
        self.looks: list[dict] = L.preset_looks()
        self.cards: list[LookCard] = []
        self.worker = None

        # ---- progress: Project › Looks › Graded copies
        self.steps = []
        srow = hbox(spacing=6)
        for n, text in enumerate(("Project", "Looks", "Graded copies")):
            st = label(text, "Faint")
            self.steps.append(st)
            srow.addWidget(st)
            if n < 2:
                srow.addWidget(label("›", "Faint"))
        srow.addStretch(1)
        body.addLayout(srow)

        # ---- 1. project
        top = Card(padding=18, spacing=10)
        self.gauge = Gauge(200, "Shots match")
        self.proj_title = label("Choose a project to start", "H2")
        self.proj_sub = label("Pick a .blend, .aep, .uproject — or use the project open in its app. ProjectIQ gets "
                              "frames from it automatically.", "Faint", wrap=True)
        self.gauge.setFixedWidth(200)
        self.clear_btn = button("Clear", "Ghost", "trash", on_click=self._clear)
        top.lay.addLayout(hbox(self.gauge, vbox(self.proj_title, self.proj_sub, None, spacing=6), 1, spacing=18))
        open_row = hbox(label("Use the project open in", "Faint"), spacing=6)
        for app in ("blender", "resolve", "aftereffects", "unreal"):
            open_row.addWidget(button(APP_LABELS[app].replace("DaVinci ", ""), "Ghost", app,
                                      on_click=lambda _=False, a=app: self._use_open(a)))
        open_row.addStretch(1)
        open_row.addWidget(self.clear_btn)
        top.lay.addLayout(open_row)
        body.addWidget(top)

        # ---- 2. shot match
        self.grid_card = Card(padding=18, spacing=10)
        self.grid = FlowGrid(min_w=280, spacing=12)
        self.grid_card.lay.addLayout(card_header("Shot consistency", "Exposure, contrast and colour balance per frame "
                                                                     "against the rest of the project"))
        self.grid_card.lay.addLayout(self.grid)
        self.grid_card.hide()
        body.addWidget(self.grid_card)

        # ---- 3. looks
        lk = Card(padding=18, spacing=12)
        self.looks_card = lk
        head = card_header("Looks", "Every look previewed on your frames. Tick the ones you like.")
        head.addWidget(pro_tag())
        lk.lay.addLayout(head)
        self.direction = QLineEdit()
        self.direction.setPlaceholderText("Your direction, e.g. warm nostalgic film, moody thriller, clean commercial")
        self.count = QComboBox()
        for n in (4, 6, 8):
            self.count.addItem(f"{n} looks", n)
        self.count.setCurrentIndex(1)
        self.ai_btn = button("Design looks with AI", "Primary", "sparkle", on_click=self._ai_looks)
        lk.lay.addLayout(hbox(self.direction, self.count, self.ai_btn, spacing=8))
        self.looks_grid = FlowGrid(min_w=260, spacing=12)
        self.looks_host = QWidget()
        self.looks_host.setLayout(self.looks_grid)
        lk.lay.addWidget(self.looks_host)
        self.level = QComboBox()                 # Unreal: which level to grade
        self.level.setEditable(True)
        self.level.hide()
        self.apply_btn = button("Create graded copies of the project", "Primary", "sparkle", on_click=self._apply)
        self.apply_note = label("", "Faint", wrap=True)
        lk.lay.addLayout(hbox(self.level, None, self.apply_btn, spacing=8))
        lk.lay.addWidget(self.apply_note)
        self.ai_note = label("", wrap=True)
        self.ai_note.setTextFormat(Qt.MarkdownText)
        lk.lay.addWidget(self.ai_note)
        body.addWidget(lk)

        # ---- 4. results
        self.out_card = Card(padding=18, spacing=8)
        self.out_card.hide()
        body.addWidget(self.out_card)
        body.addStretch(1)
        self.setAcceptDrops(True)
        state.license_changed.connect(self._labels)
        self._labels()
        self._show_looks()
        lk.hide()

    def _step(self):
        """Highlight the step the user is on and show only what that step needs."""
        picked = any(c.pick.isChecked() for c in self.cards)
        cur = 0 if not (self.project or self.files) else (2 if picked else 1)
        self.looks_card.setVisible(bool(self.project or self.files))
        for i, st in enumerate(self.steps):
            st.setStyleSheet(f"color:{C['text'] if i == cur else C['text3']};"
                             f"font-weight:{700 if i == cur else 500};"
                             f"border-bottom:2px solid {C['accent'] if i == cur else 'transparent'};padding-bottom:2px;")

    # ------------------------------------------------------------------ labels
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relayout()

    def _relayout(self):
        w = max(300, self.looks_host.width() or self.width() - 340)
        self.looks_grid.cols = 0
        self.looks_grid.relayout(w)
        self.grid.cols = 0
        self.grid.relayout(w)

    def _labels(self):
        pro = get_license().has("colour_assistant")
        self.ai_btn.setText("Design looks with AI" if pro else "🔒 Design looks with AI")
        self.apply_btn.setText("Create graded copies of the project" if pro else "🔒 Create graded copies of the "
                                                                                  "project")
        what = {"blender": "a graded .blend copy per look (next to your file, in “ProjectIQ Looks”)",
                "resolve": "a new graded timeline per look in your Resolve project",
                "aftereffects": "a graded .aep copy per look (adjustment layer on your main comps)",
                "unreal": "a graded copy of the level per look (post-process volume with the look's LUT)"}
        self.apply_note.setText(("Writes " + what[self.app] + ". The original is never changed.") if self.app else
                                "Choose a project to write the looks into it.")

    # ------------------------------------------------------------------ project & frames
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        fs = [u.toLocalFile() for u in e.mimeData().urls()]
        projects = [f for f in fs if Path(f).suffix.lower() in PROJECT_EXTS]
        imgs = [f for f in fs if Path(f).suffix.lower() in IMG_EXTS]
        if projects:
            self.set_project(projects[0])
        if imgs:
            self.add(imgs)

    def _pick_project(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose a project", str(Path.home()),
                                           "Projects (*.blend *.aep *.aepx *.uproject)")
        if f:
            self.set_project(f)

    def _use_open(self, app: str):
        if app == "resolve":
            self.project, self.app = "resolve://", "resolve"
            self.proj_title.setText("DaVinci Resolve · open project")
            self._labels()
            self._frames_from_resolve()
            return
        from ...core import activity
        its = [i for i in activity.scan_open_projects(tracking=False)["items"] if i["app"] == app and i.get("path")]
        if not its:
            QMessageBox.information(self, "Colour Assistant", f"No saved project is open in {APP_LABELS[app]}. Save "
                                    "it first, or choose the project file.")
            return
        self.set_project(its[0]["path"])

    def set_project(self, path: str):
        app = PROJECT_EXTS.get(Path(path).suffix.lower())
        if not app or not os.path.exists(path):
            QMessageBox.warning(self, "Colour Assistant", "That isn't a project ProjectIQ can grade.")
            return
        from ...core.ai import validate_project_file
        problem = validate_project_file(path)
        if problem:
            QMessageBox.warning(self, "Colour Assistant", problem)
            return
        self.project, self.app = path, app
        self.proj_title.setText(f"{APP_LABELS[app]} · {Path(path).name}")
        self._labels()
        self._step()
        self.level.setVisible(app == "unreal")
        if app == "blender":
            self._frames_from_blender()
        elif app == "unreal":
            self._frames_from_unreal()
        else:
            self.proj_sub.setText("Add a few frames of this project (exported stills or screenshots) — they're used "
                                  "for the shot match and the look previews.")

    def _frames_from_blender(self):
        from ...core.optimizer import render_original
        self.proj_sub.setText("Rendering a preview of the scene (scripts disabled)…")
        out = os.path.join(self.tmp, f"{Path(self.project).stem}_render.png")

        def done(p):
            self.worker = None
            if p:
                self.proj_sub.setText("Using a render of the scene's camera. Add more frames for other shots.")
                self.add([p])
            else:
                self.proj_sub.setText("The scene has no camera to render — add frames yourself.")

        def fail(msg):
            self.worker = None
            self.proj_sub.setText("Couldn't render a preview: " + msg.split("\n")[0])
        self.worker = run_bg(lambda progress=None, cancel=None: render_original(self.project, out, cancel), done, fail)

    def _frames_from_unreal(self):
        root = Path(self.project).parent
        shots = sorted((p for p in (root / "Saved" / "Screenshots").rglob("*") if p.suffix.lower() in IMG_EXTS),
                       key=lambda p: p.stat().st_mtime, reverse=True)[:6] if (root / "Saved" / "Screenshots").is_dir() \
            else []
        try:
            from ...integrations.unreal.analyze_uproject import analyse
            self.level.clear()
            self.level.addItems(analyse(self.project).get("maps") or [])
        except Exception:  # noqa: BLE001
            pass
        if shots:
            self.proj_sub.setText(f"Using your {len(shots)} newest screenshots from the project. Add more frames if "
                                  "you like.")
            self.add([str(p) for p in shots])
        else:
            self.proj_sub.setText("Take a few screenshots in the editor (F9, or HighResShot in the console), then "
                                  "add them here — or add any frames of the project.")

    def _frames_from_resolve(self):
        self.proj_sub.setText("Grabbing one still per clip from DaVinci Resolve…")

        def done(files):
            self.worker = None
            self.proj_sub.setText(f"{len(files)} stills from the timeline open in Resolve.")
            self.add(files)

        def fail(msg):
            self.worker = None
            self.proj_sub.setText("Couldn't get stills from Resolve")
            QMessageBox.information(self, "Colour Assistant", msg + "\n\nYou can also export stills from Resolve's "
                                                                    "Gallery (right-click › Export) and add them here.")
        self.worker = run_bg(lambda progress=None, cancel=None: CM.resolve_frames(), done, fail)

    def _pick_frames(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "Add frames", str(Path.home()),
                                             "Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)")
        if fs:
            self.add(fs)

    def add(self, files: list[str]):
        self.files = list(dict.fromkeys(self.files + files))[:40]
        self._analyse()
        self._show_looks()

    def _clear(self):
        self.files, self.res, self.project, self.app = [], None, None, None
        self.grid.setItems([])
        self.grid_card.hide()
        self.out_card.hide()
        self.gauge.set_score(None)
        self.proj_title.setText("Choose a project to start")
        self.looks = L.preset_looks()
        self.ai_note.setText("")
        self._labels()
        self._show_looks()

    def _analyse(self):
        frames = []
        for f in self.files:
            try:
                frames.append(CM.frame_stats(f))
            except Exception:  # noqa: BLE001
                continue
        self.res = CM.consistency(frames)
        self.grid_card.show()
        cards = []
        sc = self.res.get("score")
        self.gauge.set_score(sc, "Shot match")
        for i, f in enumerate(self.res["frames"]):
            c = Card(padding=10, spacing=6)
            th = QLabel()
            th.setPixmap(QPixmap(f["file"]).scaled(240, 135, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            th.setAlignment(Qt.AlignCenter)
            c.lay.addWidget(th)
            c.lay.addLayout(hbox(label(f["name"], "H3"), None,
                                 Pill("Mismatch" if f.get("outlier") else "Consistent",
                                      C["warning"] if f.get("outlier") else C["good"]), spacing=6))
            c.lay.addWidget(label(f"Bright {f['brightness']:.2f} · contrast {f['contrast']:.2f} · sat "
                                  f"{f['saturation']:.2f} · warm {f['warmth']:+.2f}", "Faint", wrap=True))
            for n in f.get("notes", [])[:3]:
                c.lay.addWidget(label("•  " + n["label"] + ": " + n["text"], "Muted", wrap=True))
            cards.append(c)
        self.grid.setItems(cards)
        self._relayout()

    # ------------------------------------------------------------------ looks
    def _show_looks(self):
        frame = self.files[0] if self.files else None
        self.cards = [LookCard(lk, frame, self) for lk in self.looks]
        self.looks_grid.setItems(self.cards)
        for c in self.cards:
            c.pick.toggled.connect(lambda _=False: self._step())
        self._relayout()
        self._step()

    def save_luts(self, look: dict):
        from ...core.looks_apply import export_luts
        d = QFileDialog.getExistingDirectory(self, "Save the look's LUTs to", str(Path.home() / "Documents"))
        if not d:
            return
        res = export_luts(look, d)
        state.toast.emit(f"Saved {Path(res['cube']).name} and the Unreal LUT", "good")

    def _ai_looks(self):
        if not self.files:
            QMessageBox.information(self, "Colour Assistant", "Choose a project (or add frames) first.")
            return
        if not require_pro("colour_assistant", self):
            return
        from ...core import ai
        from ..ai_ui import run_ai
        stats = [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in f.items()
                  if k in ("name", "brightness", "contrast", "saturation", "warmth", "tint", "clip_high",
                           "clip_low")} for f in (self.res or {}).get("frames", [])]
        frames = [f["file"] for f in sorted((self.res or {}).get("frames", []),
                                            key=lambda f: -f.get("distance", 0))][:4] or self.files[:4]
        direction, n, app = self.direction.text().strip(), self.count.currentData(), self.app or "blender"
        self.ai_btn.setEnabled(False)
        self.ai_note.setText("The AI is studying your frames and designing looks…")

        def ok(looks):
            self.ai_btn.setEnabled(True)
            self.looks = looks + L.preset_looks()
            self.ai_note.setText(f"**{len(looks)} looks designed for this project.** Presets are below them.")
            self._show_looks()

        def bad(msg):
            self.ai_btn.setEnabled(True)
            self.ai_note.setText(msg.split("\n")[0])
        run_ai(self, lambda: L.ai_looks(frames, stats, app, direction, n), ok, bad)

    def _apply(self):
        chosen = [c.look for c in self.cards if c.pick.isChecked()]
        if not self.project:
            QMessageBox.information(self, "Colour Assistant", "Choose the project to grade first.")
            return
        if not chosen:
            QMessageBox.information(self, "Colour Assistant", "Tick the looks you want (click a look to select it).")
            return
        if not require_pro("colour_assistant", self):
            return
        from ...core.looks_apply import apply_looks
        app, path = self.app, self.project
        level = self.level.currentText().strip() if app == "unreal" else None
        if app == "unreal" and not level:
            QMessageBox.information(self, "Colour Assistant", "Choose the level to grade.")
            return
        self.apply_btn.setEnabled(False)
        self.apply_btn.setText(f"Writing {len(chosen)} graded cop{'ies' if len(chosen) != 1 else 'y'}…")

        def ok(results):
            self.worker = None
            self._labels()
            self.apply_btn.setEnabled(True)
            self._show_results(results)

        def bad(msg):
            self.worker = None
            self._labels()
            self.apply_btn.setEnabled(True)
            QMessageBox.warning(self, "Colour Assistant", msg)
        self.worker = run_bg(lambda progress=None, cancel=None: apply_looks(app, path, chosen, cancel, level=level),
                             ok, bad)

    def _show_results(self, results: list[dict]):
        clear_layout(self.out_card.lay)
        self.out_card.lay.addLayout(card_header("Graded copies", f"{len(results)} ready — your original is untouched"))
        for r in results:
            row = hbox(IconBadge(self.app or "palette", APP_COLORS.get(self.app or "", C["accent"]), 30, 15),
                       vbox(label(r["look"], "H3"), label(r["note"], "Faint", wrap=True), spacing=2), None, spacing=10)
            out = r.get("output") or ""
            if os.path.exists(out):
                row.addWidget(button("Show", "Ghost", "folder",
                                     on_click=lambda _=False, p=out: QDesktopServices.openUrl(
                                         QUrl.fromLocalFile(str(Path(p).parent)))))
            self.out_card.lay.addLayout(row)
        self.out_card.show()
        state.toast.emit("Graded copies created", "good")
