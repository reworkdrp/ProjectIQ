"""Render Boost (Fix & Render): render an animation in about half the time — every other frame is rendered, the rest
are built from Blender's exact motion data. A Check compares real and boosted frames first."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QFileDialog, QLabel, QProgressBar, QVBoxLayout, QWidget

from ...core import boost
from ..nav import switch
from ..state import state
from ..theme import C
from ..widgets import Card, IconBadge, Pill, button, card_header, clear_layout, hbox, label, page_scaffold, run_bg, vbox

LEVEL_COLOUR = {"great": "good", "ok": "warning", "poor": "critical"}


class BoostPage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, right = page_scaffold(
            "Render Boost", "Animations in about half the render time: Blender renders every other frame, and "
                            "ProjectIQ builds the ones in between from the scene's exact motion",
            switch=switch("boost"))
        right.layout().addWidget(button("Choose .blend…", "Primary", "folder", on_click=self._pick))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.body = body
        self.path: str | None = None
        self.check_result: dict | None = None
        self.worker = None

        how = Card(padding=18, spacing=8)
        how.lay.addLayout(card_header("How it works", None))
        for n, (head, txt) in enumerate((
                ("Check", "ProjectIQ renders a few real in-between frames at half size and compares them with "
                          "boosted ones, so you see the difference before you commit."),
                ("Render", "Blender renders every other frame with your settings; each in-between frame is built "
                           "from the motion and depth Blender records — exact for anything that moves."),
                ("Result", "Every frame is written in your scene's output format and colour settings, in a folder "
                           "next to the .blend. Your file is never changed.")), start=1):
            how.lay.addLayout(hbox(Pill(str(n), C["accent"]), vbox(label(head, "H3"), label(txt, "Faint", wrap=True),
                                                                  spacing=1), spacing=10))
        how.lay.addWidget(label("Works best for moving objects, characters and camera moves. Flickering lights, "
                                "moving shadows, reflections and smoke change between frames in ways motion can't "
                                "follow — the Check shows when that matters.", "Faint", wrap=True))
        body.addWidget(how)

        self.shot = Card(padding=18, spacing=10)
        body.addWidget(self.shot)
        self.result = Card(padding=18, spacing=10)
        self.result.hide()
        body.addWidget(self.result)
        body.addStretch(1)
        self._show_shot()

    # ------------------------------------------------------------------ choosing a file
    def _pick(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose a Blender animation", "", "Blender (*.blend)")
        if f:
            self.set_path(f)

    def set_path(self, path: str | None):
        if not path:
            return
        self.path = path
        self.check_result = None
        self.result.hide()
        self._show_shot()

    def _show_shot(self, busy: str | None = None, pct: int = 0):
        clear_layout(self.shot.lay)
        if not self.path:
            self.shot.lay.addLayout(hbox(IconBadge("bolt", C["accent"], 36, 18),
                                         vbox(label("Choose an animation", "H2"),
                                              label("A .blend that renders more than a few frames. Cycles and "
                                                    "EEVEE both work.", "Faint", wrap=True), spacing=2),
                                         None, spacing=12))
            self.shot.lay.addLayout(hbox(button("Choose .blend…", "Primary", "folder", on_click=self._pick), None))
            return
        self.shot.lay.addLayout(hbox(IconBadge("bolt", C["accent"], 36, 18),
                                     vbox(label(Path(self.path).name, "H2"), label(self.path, "Mono", sel=True),
                                          spacing=2), None, spacing=12))
        if busy:
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(pct)
            self.bar, self.msg = bar, label(busy, "Faint", wrap=True)
            self.shot.lay.addWidget(bar)
            self.shot.lay.addWidget(self.msg)
            self.shot.lay.addLayout(hbox(button("Cancel", None, "x", on_click=self._cancel), None))
            return
        acts = hbox(spacing=8)
        acts.addWidget(button("Check this shot", "Primary" if not self.check_result else None, "analyse",
                              on_click=self.run_check))
        render = button("Render with Boost", "Primary" if self.check_result else None, "bolt",
                        on_click=self.run_render)
        acts.addWidget(render)
        acts.addStretch(1)
        self.shot.lay.addLayout(acts)

    # ------------------------------------------------------------------ check
    def run_check(self):
        if not self.path:
            return
        self._show_shot("Starting…", 0)
        path = self.path
        self.worker = run_bg(lambda progress, cancel: boost.check(path, progress, cancel),
                             self._checked, self._failed, self._progress)

    def _progress(self, v: int, m: str):
        if hasattr(self, "bar"):
            try:
                if v >= 0:
                    self.bar.setValue(v)
                if m:
                    self.msg.setText(m)
            except RuntimeError:
                pass

    def _checked(self, res: dict):
        self.worker = None
        self.check_result = res
        self._show_shot()
        clear_layout(self.result.lay)
        self.result.show()
        colour = C[LEVEL_COLOUR[res["level"]]]
        head = {"great": "Boost looks the same", "ok": "Small differences", "poor": "Not a good fit"}[res["level"]]
        self.result.lay.addLayout(hbox(Pill(f"{res['score'] * 100:.1f}% match", colour),
                                       label(head, "H2"), None, spacing=10))
        self.result.lay.addWidget(label(res["verdict"], "Muted", wrap=True))
        img = QLabel()
        pm = QPixmap(res["preview"])
        if not pm.isNull():
            img.setPixmap(pm.scaledToWidth(min(900, pm.width() * 2), Qt.SmoothTransformation))
        self.result.lay.addWidget(img)
        self.result.lay.addWidget(label(f"Real frame {res['worst_frame']}  ·  boosted  ·  difference (×4, brighter "
                                        f"= more different) — the least similar of the frames checked", "Faint",
                                        wrap=True))
        pts = "   ".join(f"frame {p['frame']}: {p['ssim'] * 100:.1f}%" for p in res["points"])
        self.result.lay.addWidget(label(pts, "Faint"))
        save = int(round(res["saving"] * 100))
        extra = " (includes a quick extra pass per frame for motion data, because of motion blur or the render " \
                "engine)" if res.get("extra_pass") else ""
        self.result.lay.addWidget(label(f"Renders {res['keyframes']} of {res['frames']} frames — about {save}% less "
                                        f"render time{extra}.", "H3", wrap=True))
        if res["info"].get("note"):
            self.result.lay.addWidget(label(res["info"]["note"], "Faint", wrap=True))

    # ------------------------------------------------------------------ render
    def run_render(self):
        if not self.path:
            return
        from PySide6.QtWidgets import QMessageBox
        if self.check_result is None:
            if QMessageBox.question(self, "Render Boost", "Render without checking first? A Check takes about the "
                                    "time of two or three frames and shows whether boosted frames look right for "
                                    "this shot.") != QMessageBox.Yes:
                return
        elif self.check_result["level"] == "poor":
            if QMessageBox.question(self, "Render Boost", "The Check found visible differences for this shot. "
                                    "Render with Boost anyway?") != QMessageBox.Yes:
                return
        self._show_shot("Starting…", 0)
        path = self.path
        self.worker = run_bg(lambda progress, cancel: boost.run(path, None, progress, cancel),
                             self._rendered, self._failed, self._progress)

    def _rendered(self, res: dict):
        self.worker = None
        self._show_shot()
        clear_layout(self.result.lay)
        self.result.show()
        mins = res["seconds"] / 60
        self.result.lay.addLayout(hbox(Pill("Done", C["good"]), label(f"{res['frames']} frames ready", "H2"), None,
                                       spacing=10))
        self.result.lay.addWidget(label(f"Rendered {res['rendered']}, built {res['built']} in between · "
                                        f"{mins:.1f} min in total.", "Muted"))
        if res.get("video"):
            self.result.lay.addWidget(label("Your scene outputs a video, so the frames are a 16-bit PNG sequence — "
                                            "drop the folder into Resolve, Premiere or Blender's Video Editor.",
                                            "Faint", wrap=True))
        self.result.lay.addWidget(label(res["out_dir"], "Mono", sel=True))
        self.result.lay.addLayout(hbox(button("Open folder", "Primary", "folder",
                                              on_click=lambda: QDesktopServices.openUrl(
                                                  QUrl.fromLocalFile(res["out_dir"]))), None))
        state.toast.emit(f"Render Boost finished: {res['frames']} frames", "good")
        state.notify.emit("Render Boost finished", f"{Path(self.path).name}: {res['frames']} frames")

    def _failed(self, msg: str):
        self.worker = None
        self._show_shot()
        from PySide6.QtWidgets import QMessageBox
        if "Cancelled" not in msg:
            QMessageBox.warning(self, "Render Boost", msg.split("\n\n")[0] if "Traceback" in msg else msg)

    def _cancel(self):
        if self.worker is not None:
            self.worker.cancel.set()
            try:
                self.msg.setText("Stopping…")
            except RuntimeError:
                pass

    def on_show(self):
        pass
