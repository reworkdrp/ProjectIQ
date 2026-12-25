"""Light and motion that answer to the pointer, after the Advitam website: a warm light under the pointer on glass
panels, a soft gold ribbon behind the cursor, headings whose letters rise in with a gold-to-coral last word, figures that
flip in, and a liquid lens for comparing pictures.

Rules that keep the app smooth: nothing here runs while the pointer is still or the window is in the background, only
the small areas that change are redrawn, and everything stops with Settings › Smooth transitions and animations."""
from __future__ import annotations

import math
import time

import numpy as np
from PySide6.QtCore import QEasingCurve, QObject, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QRadialGradient, QRegion)
from PySide6.QtWidgets import QApplication, QLabel, QWidget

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
    """A page title: light, its last word bold in gold to coral. Letters rise in when the page opens."""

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
        if not e.spontaneous() and motion_enabled():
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
        f.setWeight(QFont.Light)
        fi = QFont(f)
        fi.setWeight(QFont.DemiBold)
        for ff in (f, fi):                                 # spacing also turns joined letters (tt, fi) off: each one is drawn alone
            ff.setLetterSpacing(QFont.AbsoluteSpacing, -.6)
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
            if it:
                self._span = (x0, x)
        self._glyphs = out

    def paintEvent(self, _):
        self._build()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        plain, grad = QColor(C["text"]), warm_gradient(*self._span)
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
GLOW_R = 230


class Ribbon(QWidget):
    """A soft gold ribbon behind the cursor. Draws, and asks to redraw, only where the ribbon is."""
    LIFE = .40

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.pts: list[tuple[float, float, float]] = []
        self.head: QPointF | None = None
        self._old = QRegion()

    def feed(self, target: QPointF, now: float, dt: float):
        if self.head is None:
            self.head = QPointF(target)
        k = 1 - (1 - .38) ** (dt * 60)
        self.head += (target - self.head) * k
        if not self.pts or math.hypot(self.head.x() - self.pts[-1][0], self.head.y() - self.pts[-1][1]) > .8:
            self.pts.append((self.head.x(), self.head.y(), now))
        while self.pts and now - self.pts[0][2] > self.LIFE:
            self.pts.pop(0)
        reg = QRegion()
        for a, b in zip(self.pts, self.pts[1:]):
            reg += QRectF(min(a[0], b[0]) - 5, min(a[1], b[1]) - 5, abs(a[0] - b[0]) + 10, abs(a[1] - b[1]) + 10).toRect()
        self.update(reg + self._old)
        self._old = reg

    @property
    def busy(self) -> bool:
        return len(self.pts) > 1

    def clear(self):
        self.pts, self.head = [], None
        self.update(self._old)
        self._old = QRegion()

    def paintEvent(self, _):
        n = len(self.pts)
        if n < 3:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        lt, mid, _dp = warm()
        now = self.pts[-1][2]
        for i in range(1, n - 1):
            a, b, c = self.pts[i - 1], self.pts[i], self.pts[i + 1]
            f, age = i / (n - 1), max(0.0, 1 - (now - b[2]) / self.LIFE)
            path = QPainterPath(QPointF((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
            path.quadTo(QPointF(b[0], b[1]), QPointF((b[0] + c[0]) / 2, (b[1] + c[1]) / 2))
            col = QColor(int(mid.red() + (lt.red() - mid.red()) * f), int(mid.green() + (lt.green() - mid.green()) * f),
                         int(mid.blue() + (lt.blue() - mid.blue()) * f), int(255 * .55 * f * age))
            p.strokePath(path, QPen(col, .8 + 3.8 * f * f, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))


class PointerFX(QObject):
    """One per window: follows the pointer and moves the light and the ribbon. Sleeps when the pointer rests."""

    def __init__(self, win: QWidget):
        super().__init__(win)
        self.win = win
        self.ribbon = Ribbon(win)
        self.card = None
        self.fading: dict = {}
        self.tilts: dict = {}                                 # clickable cards leaning towards the pointer
        self._pos = QCursor.pos()
        self._last = time.monotonic()
        self._moved = 0.0
        self.trail_on = self.light_on = True
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.apply()

    def apply(self):
        """Settings changed."""
        from ..core.db import get_db
        db = get_db()
        on = motion_enabled()
        self.light_on = on
        self.trail_on = on and bool(db.get_setting("appearance.cursor_trail", True))
        if on:
            self.timer.start(90)
        else:
            self.timer.stop()
            self._leave()
        if not self.trail_on:
            self.ribbon.clear()
        self.ribbon.setVisible(self.trail_on)

    def _leave(self):
        for c in [self.card, *self.fading]:
            if c is not None:
                self._light(c, None)
        self.card, self.fading = None, {}
        for c in list(self.tilts):
            self._untilt(c)

    def _untilt(self, card):
        t = self.tilts.pop(card, None)
        try:
            if t is not None and card.graphicsEffect() is t:
                card.setGraphicsEffect(None)
        except RuntimeError:
            pass

    @staticmethod
    def _leans(c) -> bool:
        """Clickable cards and small tiles; not panels you type or click in, where things must hold still."""
        if c.objectName() != "Card" or c.width() > 760 or c.height() > 420:
            return False
        if c.property("hover") == "true":
            return True
        from PySide6.QtWidgets import QAbstractButton, QAbstractSlider, QAbstractSpinBox, QComboBox, QLineEdit
        return c.height() < 260 and not any(c.findChildren(k) for k in (QAbstractButton, QLineEdit, QComboBox, QAbstractSlider, QAbstractSpinBox))

    def _tilting(self, pos):
        """Lean the card under the pointer; let the others settle, then free them."""
        from .motion import SWITCHING, Tilt
        c = self.card
        try:
            if c is not None and pos is not None and not SWITCHING and self._leans(c) and c not in self.tilts and c.graphicsEffect() is None:
                self.tilts[c] = Tilt(c)
                c.setGraphicsEffect(self.tilts[c])
        except RuntimeError:
            self.card = c = None
        for k, t in list(self.tilts.items()):
            try:
                t.aim(QPointF(k.mapFromGlobal(pos)) if k is c and pos is not None else None)
                if not t.step():
                    self._untilt(k)
            except RuntimeError:
                self.tilts.pop(k, None)

    @staticmethod
    def _light(card, glow):
        try:
            old = getattr(card, "_glow", None)
            card._glow = glow
            reg = QRegion()
            for g in (old, glow):
                if g:
                    reg += QRectF(g[0].x() - GLOW_R, g[0].y() - GLOW_R, 2 * GLOW_R, 2 * GLOW_R).toRect()
            card.update(reg)
            return True
        except RuntimeError:                               # the card was removed meanwhile
            return False

    def tick(self):
        now = time.monotonic()
        dt, self._last = min(.05, now - self._last), now
        pos = QCursor.pos()
        inside = self.win.isActiveWindow() and self.win.isVisible() and self.win.geometry().contains(pos)
        if pos != self._pos:
            self._pos, self._moved = pos, now
        lively = inside and now - self._moved < .5
        if self.trail_on:
            if self.ribbon.size() != self.win.size():
                self.ribbon.setGeometry(self.win.rect())
                self.ribbon.raise_()
            if inside and (lively or self.ribbon.busy):
                self.ribbon.feed(QPointF(self.win.mapFromGlobal(pos)), now, dt)
            elif self.ribbon.pts:
                self.ribbon.clear()
            elif not inside:
                self.ribbon.head = None
        if self.light_on:
            self._lights(pos if inside else None, now, lively)
            self._tilting(pos if inside else None)
        want = 16 if lively or self.ribbon.busy or self.fading or any(t.tk == 0 or lively for t in self.tilts.values()) else 90
        if self.timer.interval() != want:
            self.timer.setInterval(want)

    def _lights(self, pos, now, lively):
        from .widgets import Card
        w = QApplication.widgetAt(pos) if pos is not None and lively else (self.card if pos is not None else None)
        while w is not None and not isinstance(w, Card):
            w = w.parentWidget() if w is not self.win else None
        if w is not self.card:
            if self.card is not None:
                g = getattr(self.card, "_glow", None)
                if g:
                    self.fading[self.card] = g
            self.card = w
            if w is not None:
                self.fading.pop(w, None)
        for c, g in list(self.fading.items()):
            s = g[1] - .07
            if s <= 0:
                self._light(c, None)
                self.fading.pop(c, None)
            else:
                self.fading[c] = (g[0], s)
                if not self._light(c, (g[0], s)):
                    self.fading.pop(c, None)
        if self.card is not None and lively:
            try:
                g = getattr(self.card, "_glow", None)
                self._light(self.card, (QPointF(self.card.mapFromGlobal(pos)), min(1.0, (g[1] if g else 0) + .12)))
            except RuntimeError:
                self.card = None


def paint_glow(p: QPainter, rect: QRectF, glow, radius: float = 16):
    """The light under the pointer, and a brighter rim where it's near the edge."""
    at, s = glow
    lt = warm()[0]
    g = QRadialGradient(at, GLOW_R)
    for x, a in ((0, .15), (.3, .075), (.6, .022), (1, 0)):
        c = QColor(lt)
        c.setAlphaF(a * s * (1 if theme.MODE == "dark" else .8))
        g.setColorAt(x, c)
    path = QPainterPath()
    path.addRoundedRect(rect.adjusted(.5, .5, -.5, -.5), radius, radius)
    p.setRenderHint(QPainter.Antialiasing)
    p.fillPath(path, g)
    r = QRadialGradient(at, GLOW_R * .8)
    for x, a in ((0, .75), (.5, .22), (1, 0)):
        c = QColor(lt)
        c.setAlphaF(a * s)
        r.setColorAt(x, c)
    p.strokePath(path, QPen(r, 1.2))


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
