"""Headings whose letters rise in with a coloured last word, figures that flip in, a lens for comparing pictures, and the
opening screen. Everything stops with Settings › Smooth transitions and animations."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import QLabel

from . import theme
from .motion import motion_enabled
from .theme import C


def warm(color: str | None = None) -> tuple[QColor, QColor, QColor]:
    """The accent as light, middle and deep: gold runs from pale gold to coral; other accents shift the same way."""
    a = QColor(color or C["accent"])
    h, s, v, _ = a.getHsvF()
    lt = QColor.fromHsvF((h + .028) % 1, max(0.0, s * .68), min(1.0, v * 1.10))
    dp = QColor.fromHsvF((h - .055) % 1, min(1.0, s * .92), v * .90)
    return lt, a, dp


def warm_gradient(x0: float, x1: float) -> QLinearGradient:
    g = QLinearGradient(QPointF(x0, 0), QPointF(x1, 0))
    for at, c in zip((0, .45, 1), warm()):
        g.setColorAt(at, c)
    return g


# ================================================================ headings
class TitleLabel(QLabel):
    """A page title, its last word in the palette's colours. Letters rise in when the page opens."""

    def __init__(self, title: str):
        super().__init__(theme.title_html(title))
        self.setObjectName("PageTitle")
        self.setTextFormat(Qt.RichText)
        self.setAccessibleName(title)
        self.setProperty("plain", title)
        self._need = 0
        self.title = title
        self._t = 1.0
        self._glyphs = None
        self._key = None
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(620 + 14 * len(title))
        self._anim.valueChanged.connect(self._step)

    def sizeHint(self):
        self._build()
        s = super().sizeHint()
        s.setWidth(max(s.width(), self._need))
        return s

    def minimumSizeHint(self):
        s = super().minimumSizeHint()
        s.setWidth(max(s.width(), min(self._need, 420)))
        return s

    def _step(self, v):
        self._t = float(v)
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        from . import motion
        if motion.SWITCHING:                               # it comes in with the page
            self._anim.stop()
            self._t = 1.0
        elif not e.spontaneous() and motion_enabled():
            self._anim.stop()
            self._anim.start()

    def _build(self):
        self.ensurePolished()
        key = (self.font().toString(), self.height())
        if self._key == key:
            return
        self._key = key
        words = self.title.split(" ")
        head, last = " ".join(words[:-1]), words[-1]
        f = QFont(self.font())
        f.setFamily(theme.DISPLAY)
        f.setWeight(theme.display_weight(600))
        fi = QFont(f)
        for ff in (f, fi):                                 # spacing also turns joined letters (tt, fi) off: each one is drawn alone
            ff.setLetterSpacing(QFont.AbsoluteSpacing, -1.4 if theme.display_weight(600) > 400 else 0)
        fm = QFontMetricsF(f)
        y = (self.height() - fm.height()) / 2 + fm.ascent()
        x, out = 0.0, []
        for text, font, it in ((head + " " if head else "", f, False), (last, fi, True)):
            m = QFontMetricsF(font)
            x0 = x
            for i, ch in enumerate(text):
                if ch != " ":
                    p = QPainterPath()
                    p.setFillRule(Qt.WindingFill)
                    p.addText(x0 + m.horizontalAdvance(text[:i]), y, font, ch)
                    out.append((p, it))
            x = x0 + m.horizontalAdvance(text)
        need = int(x) + 8                                  # the letters are drawn by hand: make sure they all fit
        if need != self._need:
            self._need = need
            self.updateGeometry()
        self._span = (x0, x)
        self._glyphs = out

    def paintEvent(self, _):
        self._build()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        grad = warm_gradient(*self._span)
        plain = QLinearGradient(0, self.height() * .25, 0, self.height() * .85)       # lit from above
        dark = theme.MODE == "dark"
        plain.setColorAt(0, QColor("#FFFFFF" if dark else C["text"]))
        plain.setColorAt(1, QColor("#C4BDB1" if dark else "#4A4640"))
        n = len(self._glyphs)
        for i, (path, it) in enumerate(self._glyphs):
            t = 1.0
            if self._t < 1:
                t = min(1.0, max(0.0, (self._t * (1 + .5) - .5 * i / max(1, n)) / .75))
                t = 1 - (1 - t) ** 3
                if t <= 0:
                    continue
            p.save()
            p.setOpacity(t)
            p.translate(0, (1 - t) * 26)
            p.fillPath(path, grad if it else plain)
            p.restore()


class FlipLabel(QLabel):
    """A figure whose characters flip in like a departure board, the first time it's seen."""

    def __init__(self, text: str = "", name: str = "StatValue"):
        super().__init__(text)
        self.setObjectName(name)
        self._t = 1.0
        self._seen = False
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(self._step)

    def _step(self, v):
        self._t = float(v)
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        if not self._seen and motion_enabled() and self.text() and len(self.text()) < 16:
            self._seen = True
            self._anim.setDuration(420 + 45 * len(self.text()))
            self._anim.start()

    def paintEvent(self, e):
        if self._t >= 1:
            super().paintEvent(e)
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setFont(self.font())
        p.setPen(self.palette().color(self.foregroundRole()))
        fm = QFontMetricsF(self.font())
        r = QRectF(self.contentsRect())
        s = self.text()
        base = r.top() + (r.height() - fm.height()) / 2 + fm.ascent()
        total = 420 + 45 * len(s)
        for i, ch in enumerate(s):
            t = min(1.0, max(0.0, (self._t * total - 45 * i) / 420))
            if t <= 0:
                continue
            k = 1 - (1 - t) ** 3
            p.save()
            p.setOpacity(k)
            p.translate(r.left() + fm.horizontalAdvance(s[:i]), base - fm.ascent() / 2 - (1 - k) * 8)
            p.scale(1, max(.02, math.sin(k * math.pi / 2)))
            p.drawText(QPointF(0, fm.ascent() / 2), ch)
            p.restore()


# ================================================================ the pointer: light on panels, and the ribbon
# ================================================================ the liquid lens
class LiquidLens:
    """A drop that follows the pointer with a tail that stretches and closes up again (metaballs). mask() is how much of
    the other picture shows at each point; worked out small and drawn smooth."""
    N = 14

    def __init__(self):
        self.x = self.y = self.tx = self.ty = .5
        self.trail: list[tuple[float, float]] = []

    def step(self) -> bool:
        self.x += (self.tx - self.x) * .2
        self.y += (self.ty - self.y) * .2
        self.trail.insert(0, (self.x, self.y))
        del self.trail[self.N:]
        return math.hypot(self.tx - self.trail[-1][0], self.ty - self.trail[-1][1]) > .002

    def field(self, w: int, h: int, r: float = .17) -> np.ndarray:
        asp = w / h
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        xx, yy = (xx + .5) / w * asp, (yy + .5) / h
        f = np.zeros((h, w), np.float32)
        pts = [(self.x, self.y, r)] + [(a, b, r * .42 * (1 - i / 15)) for i, (a, b) in enumerate(self.trail[1:], 1)]
        for px, py, pr in pts:
            f += pr * pr / ((xx - px * asp) ** 2 + (yy - py) ** 2 + 1e-5)
        return f

    def images(self, w: int, h: int) -> tuple[QImage, QImage]:
        """(mask, rim) as small premultiplied pictures."""
        f = self.field(w, h)
        s = lambda a, b: (lambda t: t * t * (3 - 2 * t))(np.clip((f - a) / (b - a), 0, 1))    # noqa: E731
        m = (s(.93, 1.07) * 255).astype(np.uint8)
        rim = s(.80, 1.0) - s(1.0, 1.28)
        lt = warm()[0]
        a = (rim * 150).astype(np.uint16)
        out = []
        for alpha, rgb in ((m, (255, 255, 255)), (a, (lt.blue(), lt.green(), lt.red()))):
            px = np.empty((h, w, 4), np.uint8)
            for k in range(3):
                px[..., k] = alpha.astype(np.uint16) * rgb[k] // 255
            px[..., 3] = alpha
            out.append(QImage(px.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy())
        return out[0], out[1]


# ================================================================ opening
class FillSplash:
    """The opening screen: the mark fills with gold as the app really loads, then the screen clears."""

    def __init__(self, pixmap, dpr_rect: QRectF | None = None):
        from PySide6.QtWidgets import QSplashScreen
        fx = self

        class _S(QSplashScreen):
            def drawContents(self, p):
                fx.paint(p)
        self.k = 0.0
        self.mark = dpr_rect
        self.w = _S(pixmap)
        self.w.show()

    def paint(self, p: QPainter):
        r = QRectF(self.w.rect())
        if self.mark is not None:                           # what isn't filled yet is dimmed
            m = self.mark
            p.fillRect(QRectF(m.x() - 2, m.y() - 2, m.width() + 4, (m.height() + 4) * (1 - self.k)), QColor(14, 9, 5, 205))
        p.fillRect(QRectF(0, r.height() - 3, r.width(), 3), QColor(255, 255, 255, 22))
        p.fillRect(QRectF(0, r.height() - 3, r.width() * self.k, 3), warm_gradient(0, r.width()))

    def progress(self, k: float):
        self.k = max(self.k, min(1.0, k))
        self.w.repaint()

    def finish(self, win):
        self.progress(1.0)
        a = QVariantAnimation(self.w)
        a.setStartValue(1.0)
        a.setEndValue(0.0)
        a.setDuration(420)
        a.setEasingCurve(QEasingCurve.InOutCubic)
        a.valueChanged.connect(lambda v: self.w.setWindowOpacity(float(v)))
        a.finished.connect(self.w.close)
        self.anim = a
        a.start()
        win.raise_()
        self.w.raise_()
