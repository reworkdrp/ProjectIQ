"""Palettes (Enhance tab): the colours of any image or render, ready to reuse (free), plus AI mood and grading /
lighting advice (Pro)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QSpinBox,
                               QVBoxLayout, QWidget)

from ...core import palette as PAL
from ..nav import switch
from ..paywall import require_pro
from ..state import state
from ..theme import C
from ..widgets import Card, button, card_header, clear_layout, hbox, label, page_scaffold, pro_tag, run_bg, vbox


class Swatch(QFrame):
    def __init__(self, c: dict):
        super().__init__()
        self.c = c
        self.setFixedHeight(116)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click to copy " + c["hex"])
        lum = 0.2126 * c["rgb"][0] + 0.7152 * c["rgb"][1] + 0.0722 * c["rgb"][2]
        fg = "#111" if lum > 150 else "#fff"
        self.setStyleSheet(f"QFrame{{background:{c['hex']};border-radius:10px;}} QLabel{{color:{fg};background:transparent;}}")
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 8)
        v.addStretch(1)
        h = QLabel(c["hex"])
        h.setStyleSheet(f"color:{fg};font-weight:700;font-size:14px;background:transparent;")
        v.addWidget(h)
        v.addWidget(QLabel(f"{c['name']} · {c['share'] * 100:.0f}%"))

    def mouseReleaseEvent(self, e):
        QApplication.clipboard().setText(self.c["hex"])
        state.toast.emit(f"Copied {self.c['hex']}", "good")


class PalettesPage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, right = page_scaffold("Palettes", "Pull the colours out of any reference, render or frame — and "
                                                       "reuse them in Blender, Resolve or After Effects",
                                           switch=switch("palettes"))
        right.layout().addWidget(button("Open image…", "Primary", "image", on_click=self._pick))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.image: str | None = None
        self.colours: list[dict] = []
        top = Card(padding=18, spacing=10)
        self.preview = QLabel()
        self.preview.setFixedSize(320, 200)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet(f"background:{C['surface2']};border-radius:10px;color:{C['text3']};")
        self.preview.setText("Drop an image here")
        self.count = QSpinBox()
        self.count.setMinimumSize(76, 34)
        self.count.setRange(3, 10)
        self.count.setValue(6)
        self.count.setFixedWidth(72)
        self.count.valueChanged.connect(lambda _: self._extract())
        self.feel = label("", "H2")
        self.feel_sub = label("", "Faint")
        side = vbox(self.feel, self.feel_sub, hbox(label("Colours", "Muted"), self.count, None, spacing=8), spacing=6)
        side.addStretch(1)
        top.lay.addLayout(hbox(self.preview, side, spacing=18))
        body.addWidget(top)
        self.sw = Card(padding=18, spacing=10)
        self.sw_row = QHBoxLayout()
        self.sw_row.setSpacing(10)
        self.sw.lay.addLayout(card_header("Palette", "Click a colour to copy its hex"))
        self.sw.lay.addLayout(self.sw_row)
        self.exports = hbox(button("Copy all (hex)", None, "copy", on_click=self._copy_all),
                            button("Adobe swatches (.ase)", None, "download", on_click=lambda: self._export("ase")),
                            button("GIMP / Krita (.gpl)", None, "download", on_click=lambda: self._export("gpl")),
                            button("PNG strip", None, "download", on_click=lambda: self._export("png")),
                            None, spacing=8)
        self.sw.lay.addLayout(self.exports)
        self.sw.hide()
        body.addWidget(self.sw)
        ai = Card(padding=18, spacing=10)
        head = card_header("AI mood & grading advice", "What the palette says, matching accents, and how to light or "
                                                       "grade towards it")
        head.addWidget(pro_tag())
        ai.lay.addLayout(head)
        self.ai_btn = button("Ask the AI", "Primary", "sparkle", on_click=self._ai)
        ai.lay.addWidget(self.ai_btn, 0, Qt.AlignLeft)
        self.ai_out = label("", wrap=True)
        self.ai_out.setTextFormat(Qt.MarkdownText)
        self.ai_out.setTextInteractionFlags(Qt.TextSelectableByMouse)
        ai.lay.addWidget(self.ai_out)
        body.addWidget(ai)
        body.addStretch(1)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if Path(u.toLocalFile()).suffix.lower() in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp",
                                                         ".exr"):
                self.load(u.toLocalFile())
                return

    def _pick(self):
        f, _ = QFileDialog.getOpenFileName(self, "Open an image", str(Path.home()),
                                           "Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)")
        if f:
            self.load(f)

    def load(self, path: str):
        self.image = path
        pm = QPixmap(path)
        if pm.isNull():
            QMessageBox.warning(self, "Palettes", "That image couldn't be opened.")
            return
        self.preview.setPixmap(pm.scaled(self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self._extract()

    def _extract(self):
        if not self.image:
            return
        try:
            self.colours = PAL.extract(self.image, self.count.value())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Palettes", f"Couldn't read the image: {exc}")
            return
        m = PAL.mood(self.colours)
        self.feel.setText(m.get("feel", "").capitalize())
        self.feel_sub.setText(f"{Path(self.image).name} · warmth {m['warmth']:+.2f} · saturation "
                              f"{m['saturation']:.0%} · contrast {m['contrast']:.0%}")
        while self.sw_row.count():
            it = self.sw_row.takeAt(0)
            if it.widget():
                it.widget().hide()
                it.widget().deleteLater()
        for c in self.colours:
            self.sw_row.addWidget(Swatch(c), max(1, int(c["share"] * 100)))
        self.sw.show()
        self.ai_out.setText("")

    def _copy_all(self):
        QApplication.clipboard().setText(PAL.as_text(self.colours))
        state.toast.emit("Copied the palette.", "good")

    def _export(self, kind: str):
        if not self.colours:
            return
        stem = Path(self.image).stem + " palette"
        flt = {"ase": "Adobe Swatch Exchange (*.ase)", "gpl": "GIMP palette (*.gpl)", "png": "PNG image (*.png)"}[kind]
        f, _ = QFileDialog.getSaveFileName(self, "Save palette", str(Path.home() / f"{stem}.{kind}"), flt)
        if not f:
            return
        {"ase": PAL.write_ase, "gpl": PAL.write_gpl, "png": PAL.write_png}[kind](self.colours, f)
        state.toast.emit(f"Saved {Path(f).name}", "good")

    def _ai(self):
        if not self.colours:
            QMessageBox.information(self, "Palettes", "Open an image first.")
            return
        from ...core import ai
        from ..ai_ui import run_ai
        self.ai_out.setText("Thinking…")
        run_ai(self, lambda: ai.palette_mood(self.colours, PAL.mood(self.colours), self.image),
               self.ai_out.setText, self.ai_out.setText, self.ai_out.setText)
