"""Colour Assistant — for Blender, DaVinci Resolve, After Effects and Unreal Engine.

1. Pick the project (or use the one open in its app). ProjectIQ gets frames from it: a quick render of the Blender
   scene, a still per clip from Resolve, footage from After Effects, Unreal screenshots — or you add frames.
2. The viewer: the chosen look on your frame, before / after with a line you drag, and sliders that act as you move
   them. "Fit to my footage" evens out exposure and colour cast first, so looks work on dark or tinted pictures too.
3. Looks: every built-in look previewed on your frame, by category, with the ones that suit your footage first; match
   any reference picture; or (Pro) let the AI pick and tune looks for your direction.
4. Shot match: which shots don't fit the rest, with a LUT that brings each one in line.
5. Pro: write the looks straight into graded copies of the project (core/looks_apply.py). The original never changes.

All pictures are read once in the background (colour_match.load_frames) and graded from small in-memory copies.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget)

from ...core import colour_match as CM
from ...core import looks as L
from ...core.licensing import get_license
from ..fx import LiquidLens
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
SLIDERS = [("strength", "Strength", 0, 150, 100), ("brightness", "Brightness", -100, 100, 0),
           ("contrast", "Contrast", -100, 100, 0), ("warmth", "Warmth", -100, 100, 0),
           ("tint", "Tint", -100, 100, 0), ("saturation", "Saturation", -100, 100, 0), ("fade", "Fade", 0, 100, 0)]
DEFAULTS = {k: d for k, _t, _a, _b, d in SLIDERS}


def to_image(a: np.ndarray) -> QImage:
    a = np.ascontiguousarray(a)
    return QImage(a.data, a.shape[1], a.shape[0], a.shape[1] * 3, QImage.Format_RGB888).copy()


class CompareView(QWidget):
    """Before on the left, after on the right, with a line you drag. Hold the picture down to see all of it before."""

    def __init__(self):
        super().__init__()
        self.before: QImage | None = None
        self.after: QImage | None = None
        self.split = 0.5
        self.names = ("Before", "After")
        self.mode = "line"
        self.lens = LiquidLens()
        self._lt = QTimer(self)
        self._lt.setInterval(20)
        self._lt.timeout.connect(self._flow)
        self._grab = self._hold = False
        self.setMinimumSize(320, 200)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)

    def set_images(self, before, after):
        first = self.before is None or before is None or self.before.size() != before.size()
        self.before, self.after = before, after
        if first:
            self._fit_height()
        self.update()

    def _fit_height(self):
        r = self.before.height() / max(1, self.before.width()) if self.before else 9 / 16
        self.setFixedHeight(int(min(560, max(200, self.width() * r))))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if e.oldSize().width() != self.width():
            self._fit_height()

    def _rect(self) -> QRectF:
        if self.after is None:
            return QRectF(self.rect())
        k = min(self.width() / self.after.width(), self.height() / self.after.height())
        w, h = self.after.width() * k, self.after.height() * k
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    # the liquid lens: a drop of "before" that follows the pointer
    def _pill(self) -> QRectF:
        r = self._rect()
        return QRectF(r.center().x() - 76, r.bottom() - 40, 152, 28)

    def set_mode(self, mode: str):
        self.mode = mode
        if mode == "lens":
            self.lens.trail = []
            self._lt.start()
        self.update()

    def _flow(self):
        moving = self.lens.step()
        self.update()
        if not moving or self.mode != "lens" or not self.isVisible():
            self._lt.stop()

    def _paint_lens(self, p: QPainter, r: QRectF):
        w = 192
        h = max(8, round(w * r.height() / max(1.0, r.width())))
        mask, rim = self.lens.images(w, h)
        dpr = self.devicePixelRatioF()
        layer = QImage(int(r.width() * dpr), int(r.height() * dpr), QImage.Format_ARGB32_Premultiplied)
        layer.fill(Qt.transparent)
        q = QPainter(layer)
        q.setRenderHint(QPainter.SmoothPixmapTransform)
        full = QRectF(layer.rect())
        q.drawImage(full, mask)
        q.setCompositionMode(QPainter.CompositionMode_SourceIn)
        q.drawImage(full, self.before)
        q.end()
        p.drawImage(r, layer)
        p.drawImage(r, rim)

    def mousePressEvent(self, e):
        r = self._rect()
        if self.after is not None and self._pill().contains(e.position()):
            self.set_mode("line" if e.position().x() < self._pill().center().x() else "lens")
            return
        if self.mode == "lens":
            return
        self._grab = abs(e.position().x() - (r.x() + r.width() * self.split)) < 18
        self._hold = not self._grab
        self.update()

    def mouseMoveEvent(self, e):
        r = self._rect()
        if self._pill().contains(e.position()):
            self.setCursor(Qt.PointingHandCursor)
            return
        if self.mode == "lens":
            self.setCursor(Qt.BlankCursor if r.contains(e.position()) else Qt.ArrowCursor)
            self.lens.tx = (e.position().x() - r.x()) / max(1.0, r.width())
            self.lens.ty = (e.position().y() - r.y()) / max(1.0, r.height())
            if not self._lt.isActive():
                self._lt.start()
            return
        near = abs(e.position().x() - (r.x() + r.width() * self.split)) < 18
        self.setCursor(Qt.SplitHCursor if near or self._grab else Qt.ArrowCursor)
        if self._grab:
            self.split = min(1.0, max(0.0, (e.position().x() - r.x()) / max(1.0, r.width())))
            self.update()

    def mouseReleaseEvent(self, _e):
        self._grab = self._hold = False
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if self.after is None or self.before is None:
            p.setPen(QColor(C["text3"]))
            p.drawText(self.rect(), Qt.AlignCenter, "Your frame appears here")
            return
        r = self._rect()
        clip = QPainterPath()
        clip.addRoundedRect(r, 10, 10)
        p.setClipPath(clip)
        p.drawImage(r, self.before if self._hold else self.after)
        x = r.x() + r.width() * self.split
        if self.mode == "lens":
            self._paint_lens(p, r)
        elif not self._hold:
            sx = self.before.width() * self.split
            p.drawImage(QRectF(r.x(), r.y(), x - r.x(), r.height()), self.before,
                        QRectF(0, 0, sx, self.before.height()))
            p.setPen(QPen(QColor(255, 255, 255, 220), 1.5))
            p.drawLine(QPointF(x, r.y()), QPointF(x, r.bottom()))
            p.setBrush(QColor(255, 255, 255, 235))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(x, r.center().y()), 7, 7)
        pill = self._pill()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 165))
        p.drawRoundedRect(pill, 14, 14)
        for i, (m, text) in enumerate((("line", "Line"), ("lens", "Liquid"))):
            half = QRectF(pill.x() + 3 + i * 73, pill.y() + 3, 73, 22)
            if m == self.mode:
                p.setBrush(QColor(248, 237, 220))
                p.drawRoundedRect(half, 11, 11)
            p.setPen(QColor("#1A1108" if m == self.mode else "#FFFFFF"))
            p.drawText(half, Qt.AlignCenter, text)
            p.setPen(Qt.NoPen)
        for text, right in ((self.names[0], False), (self.names[1], True)):
            if self._hold and right:
                continue
            w = p.fontMetrics().horizontalAdvance(text) + 18
            box = QRectF(r.right() - w - 10 if right else r.x() + 10, r.y() + 10, w, 24)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 150))
            p.drawRoundedRect(box, 12, 12)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(box, Qt.AlignCenter, text)


class Thumb(QLabel):
    """A small frame in the strip under the viewer."""
    clicked = Signal()

    def __init__(self, img: QImage, tip: str, on: bool):
        super().__init__()
        self.setPixmap(QPixmap.fromImage(img).scaledToHeight(48, Qt.SmoothTransformation))
        self.setToolTip(tip)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(f"border:2px solid {C['accent'] if on else 'transparent'};border-radius:4px;padding:1px;")

    def mousePressEvent(self, _e):
        self.clicked.emit()


class LookCard(Card):
    """One look on the current frame. Click: show it large. Tick: include it in the graded copies."""

    def __init__(self, look: dict, page: "ColourPage"):
        super().__init__(padding=10, spacing=6, hover=True)
        self.look, self.page = look, page
        self.dirty = True
        self.img = QLabel()
        self.img.setAlignment(Qt.AlignCenter)
        self.img.setMinimumSize(160, 110)
        self.lay.addWidget(self.img)
        self.pick = QCheckBox(look["name"].replace("&", "&&"))
        self.pick.setStyleSheet("font-weight:600;")
        self.pick.setToolTip("Tick to include it in the graded copies")
        self.pick.setChecked(look["name"] in page.picked)
        self.pick.toggled.connect(lambda on: page.set_picked(look["name"], on))
        src = look.get("source")
        tag = {"ai": "AI", "reference": "Reference"}.get(src, look.get("category", ""))
        self.lay.addLayout(hbox(self.pick, None, Pill(tag, C["accent"] if src != "preset" else C["text3"],
                                                      src != "preset"), spacing=6))
        if look.get("description"):
            self.lay.addWidget(label(look["description"], "Faint", wrap=True))
        self.setCursor(Qt.PointingHandCursor)

    def refresh(self):
        self.dirty = False
        fr = self.page.frame()
        if fr is None:
            self.img.setText("Add a frame to preview")
            return
        pm = QPixmap.fromImage(to_image(L.apply8(fr["small"], self.page.tuned(self.look))))
        self.img.setPixmap(pm.scaled(260, 150, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.page.select(self.look)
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
        self.frames: list[dict] = []             # loaded pictures (colour_match.load_frame)
        self.cur = 0
        self.project: str | None = None
        self.app: str | None = None
        self.res: dict | None = None
        self.fit: dict | None = None
        self.extra: list[dict] = []              # AI and reference looks, shown before the built-in ones
        self.presets = L.preset_looks()
        self.look: dict = self.presets[0]
        self.tweaks: dict[str, dict] = {}        # look name → slider values that differ from the defaults
        self.picked: set[str] = set()
        self.category = "For you"
        self.cards: list[LookCard] = []
        self.worker = None
        self._loading = 0
        self._gen = 0

        # ---- 1. project
        top = Card(padding=18, spacing=10)
        self.gauge = Gauge(170, "Shots match")
        self.gauge.setFixedWidth(180)
        self.gauge.setMinimumHeight(130)
        self.proj_title = label("Choose a project to start", "H2")
        self.proj_sub = label("Pick a .blend, .aep, .uproject or .drp — or use the project open in its app. ProjectIQ "
                              "gets frames from it automatically.", "Faint", wrap=True)
        top.lay.addLayout(hbox(self.gauge, vbox(self.proj_title, self.proj_sub, None, spacing=6), 1, spacing=18))
        open_row = hbox(label("Use the project open in", "Faint"), spacing=6)
        for app in ("blender", "resolve", "aftereffects", "unreal"):
            open_row.addWidget(button(APP_LABELS[app].replace("DaVinci ", ""), "Ghost", app,
                                      on_click=lambda _=False, a=app: self._use_open(a)))
        open_row.addStretch(1)
        open_row.addWidget(button("Clear", "Ghost", "trash", on_click=self._clear))
        top.lay.addLayout(open_row)
        body.addWidget(top)

        # ---- 2. viewer and adjustments
        vc = Card(padding=18, spacing=12)
        self.viewer_card = vc
        self.look_title = label("", "H2")
        self.look_sub = label("", "Faint")
        self.fit_box = QCheckBox("Fit to my footage")
        self.fit_box.setChecked(True)
        self.fit_box.setToolTip("Evens out the exposure and colour cast of your own picture before the look")
        self.fit_box.toggled.connect(lambda _=False: self._changed(all_cards=True))
        vc.lay.addLayout(hbox(vbox(self.look_title, self.look_sub, spacing=1), None, self.fit_box, spacing=10))
        self.view = CompareView()
        self.strip = QHBoxLayout()
        self.strip.setSpacing(4)
        left = vbox(self.view, spacing=8)
        left.addLayout(self.strip)
        left.addStretch(1)
        side = vbox(spacing=6)
        self.sliders: dict[str, QSlider] = {}
        self.values: dict[str, QLabel] = {}
        for key, title, lo, hi, dflt in SLIDERS:
            sl = QSlider(Qt.Horizontal)
            sl.setRange(lo, hi)
            sl.setValue(dflt)
            sl.setMinimumWidth(180)
            sl.valueChanged.connect(lambda _v, k=key: self._slid(k))
            val = label("", "Faint")
            self.sliders[key], self.values[key] = sl, val
            side.addLayout(vbox(hbox(label(title, "Muted"), None, val), sl, spacing=2))
        side.addLayout(hbox(button("Reset", "Ghost", "history", on_click=self._reset), None,
                            button("Save LUT", None, "download", tip="Save as .cube (Resolve, After Effects, Premiere) "
                                                                     "and an Unreal LUT texture",
                                   on_click=lambda: self.save_luts(self.tuned(self.look))), spacing=6))
        side.addStretch(1)
        side_w = QWidget()
        side_w.setLayout(side)
        side_w.setFixedWidth(230)
        row = QHBoxLayout()
        row.setSpacing(20)
        row.addLayout(left, 1)
        row.addWidget(side_w)
        vc.lay.addLayout(row)
        body.addWidget(vc)

        # ---- 3. looks
        lk = Card(padding=18, spacing=12)
        self.looks_card = lk
        lk.lay.addLayout(hbox(vbox(label("Looks", "H2"), label("Click one to see it large. Tick the ones you want in "
                                                              "your project.", "Faint"), spacing=1), None,
                              button("Match a reference picture…", None, "image", on_click=self._pick_reference,
                                     tip="Give your project the colours of any film still, photo or other shot"),
                              spacing=8))
        self.chips = QHBoxLayout()
        self.chips.setSpacing(4)
        lk.lay.addLayout(self.chips)
        self.direction = QLineEdit()
        self.direction.setPlaceholderText("Describe the mood, e.g. warm nostalgic film, moody thriller, clean advert")
        self.direction.textChanged.connect(lambda _t: self._dir_timer.start())
        self._dir_timer = QTimer(self)
        self._dir_timer.setSingleShot(True)
        self._dir_timer.setInterval(250)
        self._dir_timer.timeout.connect(lambda: self._set_category("For you"))
        self.count = QComboBox()
        for n in (3, 4, 6):
            self.count.addItem(f"{n} looks", n)
        self.count.setCurrentIndex(1)
        self.ai_btn = button("Ask the AI", "Primary", "sparkle", on_click=self._ai_looks,
                             tip="The AI looks at your frame and picks and tunes looks for your direction")
        lk.lay.addLayout(hbox(self.direction, self.count, self.ai_btn, pro_tag(), spacing=8))
        self.ai_note = label("", "Faint", wrap=True)
        self.ai_note.hide()
        lk.lay.addWidget(self.ai_note)
        self.looks_grid = FlowGrid(min_w=230, spacing=12)
        self.looks_host = QWidget()
        self.looks_host.setLayout(self.looks_grid)
        lk.lay.addWidget(self.looks_host)
        self.level = QComboBox()                 # Unreal: which level to grade
        self.level.setEditable(True)
        self.level.hide()
        self.apply_btn = button("Create graded copies of the project", "Primary", "sparkle", on_click=self._apply)
        self.apply_note = label("", "Faint", wrap=True)
        lk.lay.addLayout(hbox(self.level, self.apply_btn, None, spacing=8))
        lk.lay.addWidget(self.apply_note)
        body.addWidget(lk)

        # ---- 4. results
        self.out_card = Card(padding=18, spacing=8)
        self.out_card.hide()
        body.addWidget(self.out_card)

        # ---- 5. shot match
        self.grid_card = Card(padding=18, spacing=10)
        self.grid = FlowGrid(min_w=280, spacing=12)
        self.grid_card.lay.addLayout(card_header("Shot match", "Exposure, contrast and colour of each frame against "
                                                              "the rest of the project"))
        self.grid_card.lay.addLayout(self.grid)
        self.grid_card.hide()
        body.addWidget(self.grid_card)
        body.addStretch(1)
        self.setAcceptDrops(True)

        self._render_timer = QTimer(self)        # one redraw per screen refresh at most, however fast a slider moves
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(16)
        self._render_timer.timeout.connect(self._render)
        self._card_timer = QTimer(self)          # the small previews follow a few at a time
        self._card_timer.setInterval(0)
        self._card_timer.timeout.connect(self._refresh_some)
        state.license_changed.connect(self._labels)
        self._labels()
        self._show_looks()
        self._sync_sliders()
        self._visible_parts()

    # ------------------------------------------------------------------ the look being worked on
    def frame(self) -> dict | None:
        return self.frames[self.cur] if self.frames else None

    @property
    def looks(self) -> list[dict]:
        return self.extra + self.presets

    def tuned(self, look: dict) -> dict:
        """A look with the user's own adjustments and the footage fit: what is shown is what is written."""
        t = {**DEFAULTS, **self.tweaks.get(look["name"], {})}
        fit = self.fit if self.fit_box.isChecked() and look.get("source") != "reference" else None
        return L.adjust(look, t["strength"] / 100, *(t[k] / 100 for k in ("brightness", "contrast", "warmth", "tint",
                                                                          "saturation", "fade")), fit=fit)

    def select(self, look: dict):
        self.look = look
        self._sync_sliders()
        self._render_timer.start()

    def set_picked(self, name: str, on: bool):
        (self.picked.add if on else self.picked.discard)(name)
        self._labels()

    def _sync_sliders(self):
        t = {**DEFAULTS, **self.tweaks.get(self.look["name"], {})}
        for k, sl in self.sliders.items():
            sl.blockSignals(True)
            sl.setValue(int(t[k]))
            sl.blockSignals(False)
            self._value(k)
        self.look_title.setText(self.look["name"])
        self.look_sub.setText(self.look.get("description", ""))
        self._labels()

    def _value(self, k):
        n = self.sliders[k].value()
        self.values[k].setText(f"{n}%" if k in ("strength", "fade") else f"{n:+d}" if n else "0")

    def _slid(self, k):
        self._value(k)
        t = {key: sl.value() for key, sl in self.sliders.items() if sl.value() != DEFAULTS[key]}
        if t:
            self.tweaks[self.look["name"]] = t
        else:
            self.tweaks.pop(self.look["name"], None)
        self._changed()

    def _reset(self):
        self.tweaks.pop(self.look["name"], None)
        self._sync_sliders()
        self._changed()

    def _changed(self, all_cards: bool = False):
        for c in self.cards:
            if all_cards or c.look["name"] == self.look["name"]:
                c.dirty = True
        self._render_timer.start()
        self._card_timer.start()

    def _render(self):
        fr = self.frame()
        if fr is None:
            self.view.set_images(None, None)
            return
        if "before" not in fr:
            fr["before"] = to_image(fr["view"])
        self.view.set_images(fr["before"], to_image(L.apply8(fr["view"], self.tuned(self.look))))

    def _refresh_some(self):
        todo = [c for c in self.cards if c.dirty]
        for c in todo[:3]:
            c.refresh()
        if len(todo) <= 3:
            self._card_timer.stop()

    def _visible_parts(self):
        on = bool(self.frames)
        self.viewer_card.setVisible(on)
        self.looks_card.setVisible(bool(self.project or on))

    # ------------------------------------------------------------------ labels
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relayout()

    def _relayout(self):
        w = max(300, self.looks_host.width() or self.width() - 340)
        for g in (self.looks_grid, self.grid):
            g.cols = 0
            g.relayout(w)

    def _labels(self):
        pro = get_license().has("colour_assistant")
        self.ai_btn.setText("Ask the AI" if pro else "🔒 Ask the AI")
        n = len(self.picked)
        what = f"{n} graded copies" if n > 1 else "a graded copy"
        name = next(iter(self.picked)) if n == 1 else self.look["name"]
        self.apply_btn.setText(("" if pro else "🔒 ") + f"Create {what} of the project" + (f" · {name}" if n < 2 else ""))
        where = {"blender": "a graded .blend copy per look (next to your file, in “ProjectIQ Looks”)",
                 "resolve": "a new graded timeline per look in Resolve Studio; in the free Resolve, the looks go into "
                            "its LUT browser ready to drop on your clips",
                 "aftereffects": "a graded .aep copy per look (adjustment layer on your main comps)",
                 "unreal": "a graded copy of the level per look (post-process volume with the look's LUT)"}
        self.apply_note.setText(("Writes " + where[self.app] + ". The original is never changed.") if self.app else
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
                                           "Projects (*.blend *.aep *.aepx *.uproject *.drp)")
        if f:
            self.set_project(f)

    def _use_open(self, app: str):
        if app == "resolve":
            self.project, self.app = "resolve://", "resolve"
            self.level.hide()
            self._visible_parts()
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
        self._visible_parts()
        self.level.setVisible(app == "unreal")
        if app == "blender":
            self._frames_from_blender()
        elif app == "unreal":
            self._frames_from_unreal()
        else:
            self._frames_from_footage()

    def _fetch(self, busy: str, job, done_text, none_text: str, fail_text: str, show_error: bool = False):
        """Get pictures of the project in the background, then load them."""
        self.proj_sub.setText(busy)
        self._gen += 1
        gen = self._gen

        def done(files):
            self.worker = None
            if gen != self._gen:
                return
            if files:
                self.proj_sub.setText(done_text(files))
                self.add(files)
            else:
                self.proj_sub.setText(none_text)

        def fail(msg):
            self.worker = None
            if gen == self._gen:
                self.proj_sub.setText(fail_text + msg.split("\n")[0])
                if show_error:
                    QMessageBox.information(self, "Colour Assistant", msg)

        def prog(_v, m=""):
            if m and gen == self._gen:
                self.proj_sub.setText(m)
        self.worker = run_bg(job, done, fail, prog)

    def _frames_from_blender(self):
        from ...core.optimizer import render_quick
        path, out = self.project, os.path.join(self.tmp, f"{Path(self.project).stem}_render.png")

        def job(progress=None, cancel=None):
            p = render_quick(path, out, cancel)
            return [p] if p else []
        self._fetch("Rendering a quick preview of the scene…", job,
                    lambda _f: "Using a quick render of the scene's camera. Add more frames for other shots.",
                    "The scene has no camera to render — add frames yourself.", "Couldn't render a preview: ")

    def _frames_from_footage(self):
        """After Effects projects and .drp files: stills from the footage they use."""
        path, app = self.project, self.app

        def job(progress=None, cancel=None):
            if app == "aftereffects":
                from ...integrations.aftereffects.analyze_aep import analyse
                media = analyse(path).get("footage") or []
            else:
                from ...integrations.resolve.analyze_drp import analyse_drp
                media = analyse_drp(path).get("media_files") or []
            exts = IMG_EXTS + (".mov", ".mp4", ".mxf", ".mkv", ".avi", ".m4v", ".mts", ".webm")
            media = [m for m in dict.fromkeys(media) if Path(m).suffix.lower() in exts and os.path.isfile(m)]
            return CM.stills(media[:12], progress, cancel) if media else []
        self._fetch("Getting stills from the project's footage…", job,
                    lambda f: f"{len(f)} still{'s' if len(f) != 1 else ''} from the project's footage. For finished "
                              "comps, add exported frames.",
                    "Add a few frames of this project (exported stills or screenshots).",
                    "Couldn't read the project's footage — add a few frames yourself. ")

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
        self._fetch("Connecting to DaVinci Resolve…",
                    lambda progress=None, cancel=None: CM.resolve_frames(progress, cancel),
                    lambda f: f"{len(f)} stills, one per clip, from the project open in Resolve.",
                    "No stills found.", "Couldn't get stills from Resolve: ", show_error=True)

    def _pick_frames(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "Add frames", str(Path.home()),
                                             "Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)")
        if fs:
            self.add(fs)

    def add(self, files: list[str]):
        """Load pictures in the background; the page fills in when they're ready."""
        new = [f for f in dict.fromkeys(files) if f not in self.files][:40 - len(self.files)]
        if not new:
            return
        self.files += new
        self._loading += 1
        tmp, token = self.tmp, self.files

        def done(frames):
            self._loading -= 1
            if self.files is not token:                   # cleared meanwhile
                return
            self.frames += frames
            self._frames_ready()

        def fail(_m):
            self._loading -= 1
        run_bg(lambda progress=None, cancel=None: CM.load_frames(new, tmp), done, fail)

    def _frames_ready(self):
        self.fit = L.fit_to([f["small"] for f in self.frames[:12]])
        self._visible_parts()
        self._show_strip()
        self._show_looks(first=self.look is self.presets[0])
        self._analyse()
        self._render_timer.start()

    def _show_strip(self):
        clear_layout(self.strip)
        if len(self.frames) > 1:
            for i, f in enumerate(self.frames[:12]):
                t = Thumb(to_image(f["small"]), f["stats"]["name"], i == self.cur)
                t.clicked.connect(lambda n=i: self._set_frame(n))
                self.strip.addWidget(t)
        self.strip.addStretch(1)

    def _set_frame(self, i: int):
        self.cur = i
        QTimer.singleShot(0, self._show_strip)
        self._changed(all_cards=True)

    def _clear(self):
        self._gen += 1
        self.files, self.frames, self.cur, self.res, self.project, self.app = [], [], 0, None, None, None
        self.fit, self.extra, self.look = None, [], self.presets[0]
        self.tweaks.clear()
        self.picked.clear()
        self.grid.setItems([])
        self.grid_card.hide()
        self.out_card.hide()
        self.level.hide()
        self.gauge.set_score(None)
        self.proj_title.setText("Choose a project to start")
        self.proj_sub.setText("Pick a .blend, .aep, .uproject or .drp — or use the project open in its app.")
        self.ai_note.hide()
        self._sync_sliders()
        self._show_looks()
        self._visible_parts()

    # ------------------------------------------------------------------ shot match
    def _analyse(self):
        self.res = CM.consistency([f["stats"] for f in self.frames])
        self.gauge.set_score(self.res.get("score"), "Shot match")
        if len(self.frames) < 2:
            self.grid_card.hide()
            return
        self.grid_card.show()
        best = min(range(len(self.frames)), key=lambda i: self.res["frames"][i].get("distance", 0))
        cards = []
        for fr, f in zip(self.frames, self.res["frames"]):
            c = Card(padding=10, spacing=6)
            th = QLabel()
            th.setPixmap(QPixmap.fromImage(to_image(fr["small"])).scaled(240, 135, Qt.KeepAspectRatio,
                                                                         Qt.SmoothTransformation))
            th.setAlignment(Qt.AlignCenter)
            c.lay.addWidget(th)
            c.lay.addLayout(hbox(label(f["name"], "H3"), None,
                                 Pill("Mismatch" if f.get("outlier") else "Consistent",
                                      C["warning"] if f.get("outlier") else C["good"]), spacing=6))
            for n in f.get("notes", [])[:3]:
                c.lay.addWidget(label("•  " + n["label"] + ": " + n["text"], "Muted", wrap=True))
            if f.get("outlier"):
                c.lay.addLayout(hbox(button("Save matching LUT", "Ghost", "download",
                                            tip=f"A LUT that brings this shot in line with {self.frames[best]['stats']['name']}",
                                            on_click=lambda _=False, a=fr, b=self.frames[best]: self._match_shot(a, b)),
                                     None))
            cards.append(c)
        self.grid.setItems(cards)
        self._relayout()

    def _match_shot(self, fr: dict, ref: dict):
        self.save_luts(L.match_look(fr["view"], ref["view"], f"Match {Path(fr['stats']['name']).stem}", 0.9))

    # ------------------------------------------------------------------ looks
    def _shown(self) -> list[dict]:
        if self.category == "All":
            return self.looks
        if self.category == "For you":
            by = {lk["name"]: lk for lk in self.presets}
            stats = [f["stats"] for f in self.frames]
            return self.extra + [by[n] for n in L.suggest(stats, self.direction.text(), 9)]
        return [lk for lk in self.looks if lk.get("category") == self.category]

    def _show_chips(self):
        clear_layout(self.chips)
        for name in ["For you", "All"] + L.CATEGORIES:
            on = name == self.category
            b = QPushButton(name.replace("&", "&&"))
            b.setCursor(Qt.PointingHandCursor)
            b.setObjectName("LookChip")
            b.setStyleSheet("QPushButton#LookChip{border:1px solid %s;border-radius:13px;padding:4px 11px;"
                            "background:%s;color:%s;font-weight:600;}" % ("#E8D6B8" if on else C["border"],
                                                                        "#F2E4CC" if on else "transparent",
                                                                        "#1A1108" if on else C["text2"]))
            b.clicked.connect(lambda _=False, n=name: self._set_category(n))
            self.chips.addWidget(b)
        self.chips.addStretch(1)

    def _set_category(self, name: str):
        self.category = name
        QTimer.singleShot(0, self._show_looks)

    def _show_looks(self, first: bool = False):
        shown = self._shown()
        if first and shown:
            self.look = shown[0]
            self._sync_sliders()
        self._show_chips()
        self.cards = [LookCard(lk, self) for lk in shown]
        self.looks_grid.setItems(self.cards)
        self._relayout()
        self._card_timer.start()

    def _add_looks(self, new: list[dict]):
        names = {lk["name"] for lk in new}
        self.extra = new + [lk for lk in self.extra if lk["name"] not in names]
        for n in names:
            self.tweaks.pop(n, None)
        self.category = "For you"
        self._show_looks()
        self.select(new[0])

    def _pick_reference(self):
        fr = self.frame()
        if fr is None:
            QMessageBox.information(self, "Colour Assistant", "Choose a project (or add a frame) first.")
            return
        f, _ = QFileDialog.getOpenFileName(self, "Choose a picture whose colours you like", str(Path.home()),
                                           "Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp)")
        if f:
            self.use_reference(f)

    def use_reference(self, path: str):
        try:
            ref = L.load8(path, 640)
        except Exception:                                  # noqa: BLE001
            QMessageBox.warning(self, "Colour Assistant", "That picture couldn't be read.")
            return
        src = np.concatenate([f["small"].reshape(-1, 3) for f in self.frames[:12]])[None]
        self._add_looks([L.match_look(src, ref, f"Like {Path(path).stem}"[:40])])

    def save_luts(self, look: dict):
        from ...core.looks_apply import export_luts
        d = QFileDialog.getExistingDirectory(self, "Save the look's LUTs to", str(Path.home() / "Documents"))
        if not d:
            return
        res = export_luts(look, d)
        state.toast.emit(f"Saved {Path(res['cube']).name} and the Unreal LUT", "good")

    def _ai_looks(self):
        if not self.frames:
            QMessageBox.information(self, "Colour Assistant", "Choose a project (or add frames) first.")
            return
        if not require_pro("colour_assistant", self):
            return
        from ..ai_ui import run_ai
        order = [self.frame()] + [f for f in self.frames if f is not self.frame()]
        frames, stats = [f["proxy"] for f in order[:2]], [f["stats"] for f in order[:3]]
        direction, n, app = self.direction.text().strip(), self.count.currentData(), self.app or "blender"
        self.ai_btn.setEnabled(False)
        self.ai_note.show()
        self.ai_note.setText("The AI is looking at your frame… The looks below already suit it, so you can carry on "
                             "meanwhile.")

        def ok(looks):
            self.ai_btn.setEnabled(True)
            self.ai_note.setText(f"{len(looks)} looks picked and tuned by the AI — they're first in the list.")
            self._add_looks(looks)

        def bad(msg):
            self.ai_btn.setEnabled(True)
            self.ai_note.setText(msg.split("\n")[0])
        run_ai(self, lambda: L.ai_looks(frames, stats, app, direction, n), ok, bad)

    def _apply(self):
        chosen = [self.tuned(lk) for lk in self.looks if lk["name"] in self.picked] or [self.tuned(self.look)]
        if not self.project:
            QMessageBox.information(self, "Colour Assistant", "Choose the project to grade first.")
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
