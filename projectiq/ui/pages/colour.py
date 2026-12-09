"""Colour Assistant (Pro tab): shot-to-shot colour consistency (measured, free) and the AI Colour Grading
Assistant with exact DaVinci Resolve steps (Pro)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFileDialog, QGridLayout, QLabel, QLineEdit, QMessageBox, QVBoxLayout, QWidget

from ...core import colour_match as CM
from ...core.licensing import get_license
from ..paywall import require_pro
from ..state import state
from ..theme import C
from ..viz import Gauge
from ..widgets import (Card, Pill, button, card_header, clear_layout, hbox, label, page_scaffold, pro_tag, run_bg,
                       vbox)


class ColourPage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, right = page_scaffold("Colour Assistant", "Check that your shots match, and get grading "
                                                               "directions for DaVinci Resolve", pro=True)
        right.layout().addWidget(button("From DaVinci Resolve", None, "resolve", on_click=self._from_resolve))
        right.layout().addWidget(button("Add frames…", "Primary", "image", on_click=self._pick))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.files: list[str] = []
        self.res: dict | None = None
        self.worker = None

        top = Card(padding=18, spacing=10)
        self.gauge = Gauge(220, "Shot match")
        self.sum_title = label("Add a few frames from one project", "H2")
        self.sum_sub = label("Exported stills, renders or screenshots — or grab one still per clip straight from the "
                             "timeline open in DaVinci Resolve. Free: measured match check. Pro: the AI grading "
                             "assistant.", "Faint", wrap=True)
        self.clear_btn = button("Clear", "Ghost", "trash", on_click=self._clear)
        top.lay.addLayout(hbox(self.gauge, vbox(self.sum_title, self.sum_sub, hbox(self.clear_btn, None), spacing=6),
                               spacing=18))
        body.addWidget(top)
        self.grid_card = Card(padding=18, spacing=10)
        self.grid = QGridLayout()
        self.grid.setSpacing(12)
        self.grid_card.lay.addLayout(card_header("Shots", "Flagged shots don't match the rest — with what to change"))
        self.grid_card.lay.addLayout(self.grid)
        self.grid_card.hide()
        body.addWidget(self.grid_card)

        ai = Card(padding=18, spacing=10)
        head = card_header("AI Colour Grading Assistant", "Exact Color-page steps to match every shot, and a look for "
                                                          "the whole piece")
        head.addWidget(pro_tag())
        ai.lay.addLayout(head)
        self.direction = QLineEdit()
        self.direction.setPlaceholderText("Direction (optional), e.g. warm nostalgic film look, natural skin tones")
        self.ai_btn = button("Get grading advice", "Primary", "sparkle", on_click=self._ai)
        ai.lay.addLayout(hbox(self.direction, self.ai_btn, spacing=8))
        self.ai_out = label("", wrap=True)
        self.ai_out.setTextFormat(Qt.MarkdownText)
        self.ai_out.setTextInteractionFlags(Qt.TextSelectableByMouse)
        ai.lay.addWidget(self.ai_out)
        body.addWidget(ai)
        body.addStretch(1)
        self.setAcceptDrops(True)
        state.license_changed.connect(self._labels)
        self._labels()

    def _labels(self):
        self.ai_btn.setText("Get grading advice" if get_license().has("colour_assistant") else "🔒 Get grading advice")

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        fs = [u.toLocalFile() for u in e.mimeData().urls()
              if Path(u.toLocalFile()).suffix.lower() in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")]
        if fs:
            self.add(fs)

    def _pick(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "Add frames", str(Path.home()),
                                             "Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)")
        if fs:
            self.add(fs)

    def _from_resolve(self):
        if self.worker is not None:
            return
        self.sum_title.setText("Grabbing stills from DaVinci Resolve…")

        def done(files):
            self.worker = None
            self.add(files)

        def fail(msg):
            self.worker = None
            self.sum_title.setText("Couldn't get stills from Resolve")
            QMessageBox.information(self, "Colour Assistant", msg + "\n\nYou can also export stills from Resolve's "
                                                                    "Gallery (right-click › Export) and add them here.")
        self.worker = run_bg(lambda progress=None, cancel=None: CM.resolve_frames(), done, fail)

    def add(self, files: list[str]):
        self.files = list(dict.fromkeys(self.files + files))[:40]
        self._analyse()

    def _clear(self):
        self.files, self.res = [], None
        clear_layout(self.grid)
        self.grid_card.hide()
        self.gauge.set_score(None)
        self.sum_title.setText("Add a few frames from one project")
        self.ai_out.setText("")

    def _analyse(self):
        frames = []
        for f in self.files:
            try:
                frames.append(CM.frame_stats(f))
            except Exception:
                continue
        self.res = CM.consistency(frames)
        clear_layout(self.grid)
        self.grid_card.show()
        sc = self.res.get("score")
        self.gauge.set_score(sc, "Shot match")
        n_out = len(self.res.get("outliers", []))
        self.sum_title.setText(f"{len(frames)} shots · " + ("all match" if sc is not None and not n_out else
                                                            f"{n_out} don't match" if sc is not None else
                                                            "add at least two"))
        for i, f in enumerate(self.res["frames"]):
            c = Card(padding=10, spacing=6)
            th = QLabel()
            pm = QPixmap(f["file"])
            th.setPixmap(pm.scaled(240, 135, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            th.setAlignment(Qt.AlignCenter)
            c.lay.addWidget(th)
            c.lay.addLayout(hbox(label(f["name"], "H3"), None,
                                 Pill("Off" if f.get("outlier") else "Match",
                                      C["warning"] if f.get("outlier") else C["good"]), spacing=6))
            c.lay.addWidget(label(f"Bright {f['brightness']:.2f} · contrast {f['contrast']:.2f} · sat "
                                  f"{f['saturation']:.2f} · warm {f['warmth']:+.2f}", "Faint", wrap=True))
            for n in f.get("notes", [])[:3]:
                c.lay.addWidget(label("•  " + n["label"] + ": " + n["text"], "Muted", wrap=True))
            self.grid.addWidget(c, i // 3, i % 3)

    def _ai(self):
        if not self.res or not self.res.get("frames"):
            QMessageBox.information(self, "Colour Assistant", "Add some frames first.")
            return
        if not require_pro("colour_assistant", self):
            return
        from ...core import ai
        frames = [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in f.items()
                   if k in ("name", "brightness", "contrast", "saturation", "warmth", "tint", "clip_high", "clip_low",
                            "outlier")} | {"notes": [n["text"] for n in f.get("notes", [])]} for f in self.res["frames"]]
        imgs = [f["file"] for f in sorted(self.res["frames"], key=lambda f: -f.get("distance", 0))][:6]
        self.ai_out.setText("Thinking…")
        from ..ai_ui import run_ai
        direction = self.direction.text().strip()
        run_ai(self, lambda: ai.colour_advice(frames, imgs, direction), self.ai_out.setText, self.ai_out.setText)
