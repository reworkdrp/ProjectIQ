"""Motion graphics: liquid progress, AI "thinking" drops, success bursts, count-ups, staggered entrances,
page slides and button ripples. Everything respects Settings › Appearance › animations."""
from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import (QRect, QEasingCurve, QEvent, QObject, QParallelAnimationGroup, QPoint, QPointF,
                            QPropertyAnimation, QRectF, Qt, QTimer, QVariantAnimation)
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient, QRegion, QTransform
from PySide6.QtWidgets import QAbstractButton, QGraphicsEffect, QGraphicsOpacityEffect, QLabel, QPushButton, QSizePolicy, QWidget

from .theme import C, M


def motion_enabled() -> bool:
    try:
        from ..core.db import get_db
        return bool(get_db().get_setting("appearance.animations", True))
    except Exception:
        return True


def css_color(s: str) -> QColor:
    """QColor from '#RRGGBB' or 'rgba(r,g,b,a)' (a in 0..1)."""
    s = s.strip()
    if s.startswith("rgba"):
        r, g, b, a = [x.strip() for x in s[s.index("(") + 1:s.rindex(")")].split(",")]
        c = QColor(int(r), int(g), int(b))
        c.setAlphaF(float(a))
        return c
    return QColor(s)


def _palette() -> list[QColor]:
    return [QColor(C["accent"]), QColor(C["accent2"]), QColor(C["accent3"])]


# ================================================================ liquid progress
class LiquidProgress(QWidget):
    """Glass capsule filled with moving liquid. Drop-in for QProgressBar (setRange/setValue/value).
    Range (0, 0) means indeterminate: a liquid slug flows back and forth."""

    def __init__(self, parent=None, height: int = 14):
        super().__init__(parent)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._min, self._max, self._val, self._shown = 0, 100, 0.0, 0.0
        self.t0 = time.perf_counter()
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._tick)

    def setRange(self, a: int, b: int):
        self._min, self._max = a, b
        self.update()

    def setValue(self, v: int):
        self._val = float(v)
        if not motion_enabled():
            self._shown = self._val
        self.update()

    def value(self) -> int:
        return int(self._val)

    def setTextVisible(self, _):
        pass

    def showEvent(self, e):
        self.timer.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def _tick(self):
        self._shown += (self._val - self._shown) * 0.18
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        rad = r.height() / 2
        track = QPainterPath()
        track.addRoundedRect(r, rad, rad)
        p.fillPath(track, css_color(M.get("track", "rgba(22,24,40,0.07)")))
        p.setClipPath(track)
        t = time.perf_counter() - self.t0 if motion_enabled() else 0.0
        cols = _palette()
        g = QLinearGradient(r.left(), 0, r.right(), 0)
        for i, c in enumerate(cols):
            g.setColorAt(i / (len(cols) - 1), c)
        indeterminate = self._max <= self._min
        if indeterminate:
            w = r.width() * 0.35
            x = r.left() + (math.sin(t * 2.2) * 0.5 + 0.5) * (r.width() - w)
            fill = QRectF(x, r.top(), w, r.height())
        else:
            frac = max(0.0, min(1.0, (self._shown - self._min) / max(1, self._max - self._min)))
            fill = QRectF(r.left(), r.top(), r.width() * frac, r.height())
        if fill.width() > 0.5:
            path = QPainterPath()
            path.moveTo(fill.left(), fill.bottom())
            amp = r.height() * 0.12
            steps = max(8, int(fill.width() / 6))
            for i in range(steps + 1):
                x = fill.left() + fill.width() * i / steps
                y = fill.top() + amp + math.sin(x * 0.09 + t * 5.0) * amp
                path.lineTo(x, y)
            path.lineTo(fill.right(), fill.bottom())
            path.closeSubpath()
            p.fillPath(path, QBrush(g))
            sheen = QLinearGradient(0, r.top(), 0, r.bottom())
            sheen.setColorAt(0, QColor(255, 255, 255, 110))
            sheen.setColorAt(0.5, QColor(255, 255, 255, 0))
            p.fillPath(path, QBrush(sheen))
        p.setClipping(False)
        p.setPen(QPen(QColor(255, 255, 255, 170), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, rad, rad)
        p.end()


# ================================================================ AI thinking
class ThinkingDrops(QWidget):
    """Three glass drops that orbit, merge and split while the AI works."""

    def __init__(self, text: str = "Thinking…", parent=None):
        super().__init__(parent)
        self.setFixedHeight(34)
        self.text = text
        self.t0 = time.perf_counter()
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.update)

    def setText(self, t: str):
        self.text = t
        self.update()

    def showEvent(self, e):
        self.timer.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = time.perf_counter() - self.t0 if motion_enabled() else 0.0
        cx, cy = 26, self.height() / 2
        cols = _palette()
        for i in range(3):
            a = t * 2.4 + i * 2.094
            rr = 9 * (0.55 + 0.45 * abs(math.sin(t * 1.3)))
            x = cx + math.cos(a) * rr
            y = cy + math.sin(a) * rr * 0.6
            rad = 6.5 + 1.5 * math.sin(t * 3 + i)
            g = QRadialGradient(QPointF(x - rad * 0.35, y - rad * 0.4), rad * 1.4)
            c = QColor(cols[i])
            g.setColorAt(0, QColor(255, 255, 255, 235))
            g.setColorAt(0.35, c.lighter(130))
            g.setColorAt(1, c)
            p.setBrush(QBrush(g))
            p.setPen(QPen(QColor(255, 255, 255, 160), 1))
            p.drawEllipse(QPointF(x, y), rad, rad)
        p.setPen(QColor(C["text2"]))
        p.drawText(QRectF(54, 0, self.width() - 54, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self.text)
        p.end()


# ================================================================ success burst
class _Burst(QWidget):
    def __init__(self, host: QWidget, center: QPointF, text: str = ""):
        super().__init__(host)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setGeometry(host.rect())
        self.center = center
        self.text = text
        rnd = random.Random()
        self.drops = [(rnd.uniform(0, 2 * math.pi), rnd.uniform(60, 130), rnd.uniform(3, 7), rnd.randint(0, 2))
                      for _ in range(16)]
        self.anim = QVariantAnimation(self)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.setDuration(1100)
        self.anim.valueChanged.connect(lambda _: self.update())
        self.anim.finished.connect(self.deleteLater)
        self.show()
        self.raise_()
        self.anim.start()

    def paintEvent(self, _):
        k = float(self.anim.currentValue() or 0.0)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cols = _palette()
        e = 1 - (1 - k) ** 3
        fade = 1.0 if k < 0.6 else max(0.0, 1 - (k - 0.6) / 0.4)
        # expanding glass ring
        ring = 18 + 70 * e
        pen = QPen(QColor(cols[1].red(), cols[1].green(), cols[1].blue(), int(170 * fade)), 3 * (1 - e) + 1)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(self.center, ring, ring)
        # flying droplets
        for a, dist, r, ci in self.drops:
            d = dist * e
            pos = QPointF(self.center.x() + math.cos(a) * d, self.center.y() + math.sin(a) * d + 30 * k * k)
            c = QColor(cols[ci])
            c.setAlpha(int(230 * fade))
            g = QRadialGradient(pos - QPointF(r * 0.3, r * 0.3), r * 1.5)
            g.setColorAt(0, QColor(255, 255, 255, int(240 * fade)))
            g.setColorAt(1, c)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(g))
            p.drawEllipse(pos, r * (1 - 0.5 * k), r * (1 - 0.5 * k))
        # glass disc with a check mark that draws itself
        disc = 26 * min(1.0, k * 4)
        g = QLinearGradient(self.center.x() - disc, self.center.y() - disc, self.center.x() + disc,
                            self.center.y() + disc)
        for i, c in enumerate(cols):
            cc = QColor(c)
            cc.setAlpha(int(235 * fade))
            g.setColorAt(i / 2, cc)
        p.setBrush(QBrush(g))
        p.setPen(QPen(QColor(255, 255, 255, int(200 * fade)), 1.5))
        p.drawEllipse(self.center, disc, disc)
        draw = min(1.0, max(0.0, (k - 0.15) / 0.35))
        if draw > 0:
            pts = [QPointF(-10, 1), QPointF(-3, 8), QPointF(11, -8)]
            path = QPainterPath(self.center + pts[0])
            seg1 = min(1.0, draw * 2)
            path.lineTo(self.center + pts[0] + (pts[1] - pts[0]) * seg1)
            if draw > 0.5:
                path.lineTo(self.center + pts[1] + (pts[2] - pts[1]) * ((draw - 0.5) * 2))
            p.setPen(QPen(QColor(255, 255, 255, int(255 * fade)), 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        if self.text and k > 0.2:
            p.setPen(QColor(C["text"]).lighter(100))
            f = p.font()
            f.setPointSizeF(11)
            f.setBold(True)
            p.setFont(f)
            tc = QColor(C["text"])
            tc.setAlpha(int(255 * fade))
            p.setPen(tc)
            p.drawText(QRectF(self.center.x() - 200, self.center.y() + 36, 400, 24), Qt.AlignCenter, self.text)
        p.end()


def burst(host: QWidget | None, text: str = "", at: QPointF | None = None) -> None:
    """Celebratory liquid burst with a check mark, centred on `host` (or at a point inside it)."""
    if host is None or not motion_enabled() or not host.isVisible():
        return
    win = host.window()
    target = win.centralWidget() if hasattr(win, "centralWidget") and win.centralWidget() else win
    c = at if at is not None else QPointF(host.mapTo(target, QPoint(host.width() // 2, host.height() // 2)))
    _Burst(target, c, text)


# ================================================================ count-up
def count_up(lbl: QLabel, target: float, fmt=lambda v: f"{v:,.0f}", duration: int = 700) -> None:
    if not motion_enabled() or SWITCHING:
        lbl.setText(fmt(target))
        return
    anim = QVariantAnimation(lbl)
    anim.setStartValue(0.0)
    anim.setEndValue(float(target))
    anim.setDuration(duration)
    anim.setEasingCurve(QEasingCurve.OutCubic)
    anim.valueChanged.connect(lambda v: lbl.setText(fmt(v)))
    anim.finished.connect(lambda: lbl.setText(fmt(target)))
    lbl._count_anim = anim
    anim.start()


# ================================================================ entrances / transitions
def stagger_in(widgets: list[QWidget], step: int = 45, duration: int = 320) -> None:
    """Fade cards in one after another."""
    if not motion_enabled() or SWITCHING:      # a page switch animates the whole page already
        return
    i = 0
    for w in widgets:
        if w is None or getattr(w, "_entering", False) or w.graphicsEffect() is not None:
            continue  # already animating (pages may cascade their own cards too)
        eff = QGraphicsOpacityEffect(w)
        eff.setOpacity(0.0)
        w.setGraphicsEffect(eff)
        w._entering = True
        a = QPropertyAnimation(eff, b"opacity", eff)  # owned by the effect: both go together
        a.setDuration(duration)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        a.setEasingCurve(QEasingCurve.OutCubic)
        a.finished.connect(lambda w=w: _end_enter(w))
        QTimer.singleShot(i * step, eff, a.start)  # dropped automatically if the card is rebuilt meanwhile
        i += 1


def slide_in(page: QWidget, dx: int = 28, duration: int = 260) -> None:
    """Page transition: slide in from the right while fading in."""
    if not motion_enabled():
        return
    eff = QGraphicsOpacityEffect(page)
    page.setGraphicsEffect(eff)
    group = QParallelAnimationGroup(page)
    fade = QPropertyAnimation(eff, b"opacity")
    fade.setDuration(duration)
    fade.setStartValue(0.0)
    fade.setEndValue(1.0)
    fade.setEasingCurve(QEasingCurve.OutCubic)
    end = page.pos()
    move = QPropertyAnimation(page, b"pos")
    move.setDuration(duration)
    move.setStartValue(end + QPoint(dx, 0))
    move.setEndValue(end)
    move.setEasingCurve(QEasingCurve.OutCubic)
    group.addAnimation(fade)
    group.addAnimation(move)

    def done():
        page.setGraphicsEffect(None)
        page.move(end)
    group.finished.connect(done)
    page._slide = group
    group.start()


# ================================================================ button ripples
class _Ripple(QWidget):
    def __init__(self, button: QAbstractButton, pos: QPointF):
        super().__init__(button)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setGeometry(button.rect())
        self.pos0 = pos
        self.radius = math.hypot(button.width(), button.height())
        self.primary = button.objectName() == "Primary"
        self.anim = QVariantAnimation(self)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.setDuration(520)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(lambda _: self.update())
        self.anim.finished.connect(self.deleteLater)
        self.show()
        self.anim.start()

    def paintEvent(self, _):
        k = float(self.anim.currentValue() or 0.0)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        clip = QPainterPath()
        rr = min(self.height() / 2, 15)
        clip.addRoundedRect(QRectF(self.rect()), rr, rr)
        p.setClipPath(clip)
        base = QColor(255, 255, 255) if self.primary else QColor(C["accent"])
        a = int((90 if self.primary else 60) * (1 - k))
        g = QRadialGradient(self.pos0, max(1.0, self.radius * k))
        c0 = QColor(base)
        c0.setAlpha(a)
        c1 = QColor(base)
        c1.setAlpha(0)
        g.setColorAt(0.0, c0)
        g.setColorAt(0.8, c0)
        g.setColorAt(1.0, c1)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(self.pos0, self.radius * k, self.radius * k)
        p.end()


class RippleFilter(QObject):
    """App-wide: a liquid ripple spreads from where any push button is pressed."""

    def eventFilter(self, obj, e):
        if e.type() == QEvent.MouseButtonPress and isinstance(obj, QPushButton) and obj.isEnabled() \
                and obj.objectName() not in ("NavButton",) and motion_enabled():
            try:
                _Ripple(obj, QPointF(e.position()))
            except Exception:
                pass
        return False


# ================================================================ liquid sidebar indicator
class NavIndicator(QWidget):
    """Glass pill behind the selected sidebar tab. When the selection moves, the leading edge springs ahead (with a
    small overshoot) and the trailing edge eases after it, so the pill stretches like a droplet and settles."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.top = self.bottom = 0.0
        self.left, self.width_ = 0.0, 0.0
        self.target: QWidget | None = None
        self._from = (0.0, 0.0)
        self._to = (0.0, 0.0)
        self._down = True
        self._glow = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(self._step)
        self._lead_curve = QEasingCurve(QEasingCurve.OutBack)
        self._lead_curve.setOvershoot(1.3)
        self._trail_curve = QEasingCurve(QEasingCurve.InOutCubic)
        self.lower()

    def _step(self, v):
        t = float(v)
        lead = self._lead_curve.valueForProgress(min(1.0, t / 0.62))
        trail = self._trail_curve.valueForProgress(max(0.0, (t - 0.1) / 0.9))
        (t0, b0), (t1, b1) = self._from, self._to
        if self._down:   # bottom edge leads downwards
            self.bottom = b0 + (b1 - b0) * lead
            self.top = t0 + (t1 - t0) * trail
        else:            # top edge leads upwards
            self.top = t0 + (t1 - t0) * lead
            self.bottom = b0 + (b1 - b0) * trail
        h_max = (b1 - t1) * 2.6          # a droplet, not a slab: the trailing edge is pulled along
        if self.bottom - self.top > h_max:
            if self._down:
                self.top = self.bottom - h_max
            else:
                self.bottom = self.top + h_max
        h_min = (b1 - t1) * 0.7
        if self.bottom - self.top < h_min:
            c = (self.top + self.bottom) / 2
            self.top, self.bottom = c - h_min / 2, c + h_min / 2
        self._glow = 1.0 - t
        self.update()

    def move_to(self, w: QWidget, animate: bool = True):
        if w is None:
            self.target = None
            self.hide()
            return
        g = w.geometry()
        if w.parentWidget() is not self.parentWidget():
            g.moveTopLeft(w.mapTo(self.parentWidget(), QPoint(0, 0)))
        self.target = w
        self.setGeometry(self.parentWidget().rect())
        self.left, self.width_ = float(g.x()), float(g.width())
        t, b = float(g.top()), float(g.bottom() + 1)
        if not self.isVisible() or not animate or not motion_enabled() or self.bottom <= self.top:
            self._anim.stop()
            self.top, self.bottom = t, b
            self.show()
            self.lower()
            self.update()
            return
        self._anim.stop()
        self._from = (self.top, self.bottom)
        self._to = (t, b)
        self._down = t > self.top
        dist = abs(t - self.top)
        self._anim.setDuration(int(min(620, 380 + dist * 0.5)))
        self._anim.start()

    def resync(self):
        if self.target is not None:
            if self._anim.state() != QVariantAnimation.Running:
                self.move_to(self.target, animate=False)

    def paintEvent(self, _):
        if self.bottom <= self.top:
            return
        from . import theme
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        dark = theme.MODE == "dark"
        r = QRectF(self.left + 0.5, self.top + 0.5, self.width_ - 1, self.bottom - self.top - 1)
        base_h = max(1.0, self._to[1] - self._to[0]) if self._anim.state() == QVariantAnimation.Running else r.height()
        stretch = min(1.0, max(0.0, (r.height() - base_h) / 80))  # thinner while stretched, like a moving drop
        r = r.adjusted(stretch * 5, 0, -stretch * 5, 0)
        rad = min(12.0, r.height() / 2)
        acc = QColor(C["accent"])
        # soft coloured shadow
        for i in range(5, 0, -1):
            sc = QColor(acc)
            sc.setAlpha(int(6 + self._glow * 10))
            p.setPen(Qt.NoPen)
            p.setBrush(sc)
            p.drawRoundedRect(r.adjusted(-i * 0.5, i * 0.4, i * 0.5, i * 0.9), rad + i * 0.4, rad + i * 0.4)
        g = QLinearGradient(r.topLeft(), r.topRight())
        a1 = QColor(acc)
        a1.setAlpha(int(70 + 40 * self._glow))
        a2 = QColor(255, 255, 255, 40 if dark else 200)
        g.setColorAt(0, a1)
        g.setColorAt(0.55, a2)
        g.setColorAt(1, QColor(255, 255, 255, 25 if dark else 150))
        p.setBrush(g)
        p.setPen(QPen(QColor(255, 255, 255, 70 if dark else 230), 1))
        p.drawRoundedRect(r, rad, rad)
        sheen = QLinearGradient(r.topLeft(), r.bottomLeft())
        sheen.setColorAt(0, QColor(255, 255, 255, 60 if dark else 170))
        sheen.setColorAt(0.5, QColor(255, 255, 255, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(sheen)
        p.drawRoundedRect(r.adjusted(2, 1.5, -2, -r.height() * 0.45), rad * 0.8, rad * 0.8)
        # accent bead on the left edge
        bead = QRectF(r.left() + 4, r.center().y() - min(9, r.height() * 0.28), 3, min(18, r.height() * 0.56))
        p.setBrush(acc)
        p.drawRoundedRect(bead, 1.5, 1.5)


# ================================================================ depth page transition
class _PageGhost(QWidget):
    """Snapshot of the page being left: sinks back (scales down), lifts slightly and fades out quickly."""

    def __init__(self, host: QWidget, pm, duration: int = 170):
        super().__init__(host)
        self.pm = pm
        self.t = 0.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setGeometry(host.rect())
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(duration)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.setEasingCurve(QEasingCurve.InCubic)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self.deleteLater)
        self.show()
        self.raise_()
        self.anim.start()

    def _step(self, v):
        self.t = float(v)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        s = 1.0 - 0.04 * self.t
        w, h = self.width() * s, self.height() * s
        p.setOpacity(max(0.0, 1.0 - self.t))
        p.drawPixmap(QRectF((self.width() - w) / 2, (self.height() - h) / 2 - 10 * self.t, w, h), self.pm,
                     QRectF(self.pm.rect()))


def _content_cards(page: QWidget, limit: int = 10) -> list[QWidget]:
    """Top-level cards of a page, in reading order (cards inside cards are skipped)."""
    from PySide6.QtWidgets import QFrame
    cards = [f for f in page.findChildren(QFrame) if f.objectName() in ("Card", "Hero") and f.isVisible()]
    top = [c for c in cards if not any(o is not c and o.isAncestorOf(c) for o in cards)]
    top.sort(key=lambda c: (c.mapTo(page, QPoint(0, 0)).y() // 40, c.mapTo(page, QPoint(0, 0)).x()))
    return top[:limit]


SWITCHING = False          # true while a page switch is animating
_SWAP = None               # the switch in flight, if any


def _ease_out(t: float, k: float = 3.0) -> float:
    return 1.0 - (1.0 - max(0.0, min(1.0, t))) ** k


class _Swap(QWidget):
    """A page switch, played on two still pictures (cheap to move and fade, so it stays smooth at full frame
    rate): the old page drifts up and fades out while the new one arrives: its panels swing up into place in depth, one
    after another. The real page is shown again the moment it ends."""

    DURATION = 560

    def __init__(self, host: QWidget, old_pm, new_pm, page: QWidget):
        super().__init__(host)
        self.old_pm, self.new_pm, self.page = old_pm, new_pm, page
        self.t = 0.0
        full = QRect(QPoint(0, 0), page.size())
        self.cards: list[QRect] = []
        for c in _content_cards(page, 9):
            r = QRect(c.mapTo(page, QPoint(0, 0)), c.size()) & full
            seen = c.visibleRegion().boundingRect().translated(c.mapTo(page, QPoint(0, 0))) & r
            if seen.height() > 12 and seen.width() > 40:
                self.cards.append(seen.adjusted(-1, -1, 1, 1) & full)
        self.setGeometry(host.rect())          # takes clicks for the moment it plays (nothing half-shown is hit)
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(self.DURATION)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self.finish)
        self.show()
        self.raise_()
        self.anim.start()

    def _step(self, v):
        self.t = float(v)
        self.update()

    def finish(self):
        global SWITCHING, _SWAP
        if _SWAP is self:
            _SWAP, SWITCHING = None, False
        try:
            self.anim.stop()
            if isinstance(self.page.graphicsEffect(), QGraphicsOpacityEffect):
                self.page.setGraphicsEffect(None)
        except RuntimeError:
            pass
        self.hide()
        self.deleteLater()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        t = self.t
        if self.old_pm is not None and t < 0.5:                     # out: first half, quick
            u = _ease_out(t / 0.5, 2.0)
            p.setOpacity(1.0 - u)
            p.drawPixmap(QPointF(0, -10 * u), self.old_pm)
        u = max(0.0, (t - 0.06) / 0.94)                             # in: the page itself, then its panels in depth
        if u > 0:
            rest = QRegion(self.rect())
            for r in self.cards:
                rest -= QRegion(r)
            p.save()
            p.setClipRegion(rest)
            p.setOpacity(_ease_out(u * 1.6, 3.0))
            p.drawPixmap(0, 0, self.new_pm)
            p.restore()
            d = self.new_pm.devicePixelRatio()
            for i, r in enumerate(self.cards):
                a = max(0.0, min(1.0, (u - i * .065) / .60))
                if a <= 0:
                    continue
                e = _ease_out(a, 3.2)
                tr = QTransform()
                tr.translate(r.center().x(), r.top() + 46 * (1 - e))
                if e < .999:
                    tr.rotate(-34 * (1 - e), Qt.XAxis, 1400)
                    s = .94 + .06 * e
                    tr.scale(s, s)
                p.save()
                p.setTransform(tr, True)
                p.setOpacity(min(1.0, e * 1.25))
                p.drawPixmap(QRectF(-r.width() / 2, 0, r.width(), r.height()), self.new_pm,
                             QRectF(r.x() * d, r.y() * d, r.width() * d, r.height() * d))
                p.restore()
        p.end()


def _lay_out_now(page: QWidget) -> None:
    """Show and lay out what was only just added to a page. Qt leaves that for a moment later, and until then a picture of the
    page has gaps where its panels should be."""
    from PySide6.QtCore import QCoreApplication, QEvent
    for _ in range(3):
        new = [w for w in page.findChildren(QWidget) if not w.isWindow() and not w.isVisible() and
               not w.testAttribute(Qt.WA_WState_ExplicitShowHide) and w.parentWidget().isVisible() and w.parentWidget().layout() is not None]
        for w in new:
            w.show()
        QCoreApplication.sendPostedEvents(None, QEvent.LayoutRequest)
        if not new:
            break


def page_transition(stack, old_snapshot, new: QWidget) -> None:
    """Switch pages with a short, smooth cross-move (see _Swap). Call after the new page is current."""
    global SWITCHING, _SWAP
    if not motion_enabled():
        return
    if _SWAP is not None:                  # clicked again mid-switch: finish that one at once
        try:
            _SWAP.finish()
        except RuntimeError:
            pass
    _stop_rise(new)
    _lay_out_now(new)
    pm = new.grab()
    # The page stays "shown" (so live updates still reach it) but is drawn fully transparent while its picture
    # plays; Qt skips drawing a fully transparent effect entirely, so this costs nothing.
    eff = QGraphicsOpacityEffect(new)
    eff.setOpacity(0.0)
    new.setGraphicsEffect(eff)
    SWITCHING = True
    _SWAP = _Swap(stack, old_snapshot if old_snapshot is not None and not old_snapshot.isNull() else None, pm, new)


def _stop_rise(page) -> None:
    r = getattr(page, "_rise", None)
    page._rise = None
    if not r:
        return
    fade, move, eff, end = r
    for a in (fade, move):
        try:
            a.stop()
        except RuntimeError:
            pass
    _settle(page, end)


def _settle(page, end) -> None:
    try:
        page._rise = None
        eff = page.graphicsEffect()
        if isinstance(eff, QGraphicsOpacityEffect):
            page.setGraphicsEffect(None)
        page.move(end)
    except RuntimeError:
        pass


def _end_page_fade(page, eff):
    try:
        if page.graphicsEffect() is eff:
            page.setGraphicsEffect(None)
    except RuntimeError:
        pass


# ================================================================ hover light sweep
class _Sheen(QWidget):
    def __init__(self, host: QWidget, radius: float):
        super().__init__(host)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setGeometry(host.rect())
        self.radius = radius
        self.x = -0.4
        a = QVariantAnimation(self)
        a.setDuration(760)
        a.setStartValue(-0.4)
        a.setEndValue(1.4)
        a.setEasingCurve(QEasingCurve.InOutSine)
        a.valueChanged.connect(self._step)
        a.finished.connect(self.deleteLater)
        self.anim = a
        self.show()
        a.start()

    def _step(self, v):
        self.x = float(v)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), self.radius, self.radius)
        p.setClipPath(path)
        w, h = self.width(), self.height()
        cx = self.x * (w + h)
        g = QLinearGradient(QPointF(cx - h * 0.6, 0), QPointF(cx + h * 0.2, h))
        g.setColorAt(0.0, QColor(255, 255, 255, 0))
        g.setColorAt(0.45, QColor(255, 255, 255, 0))
        g.setColorAt(0.5, QColor(255, 255, 255, 120))
        g.setColorAt(0.56, QColor(255, 255, 255, 0))
        g.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(self.rect(), g)


class SheenFilter(QObject):
    """App-wide: a glint of light sweeps across clickable glass cards and primary buttons on hover."""

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Enter and motion_enabled():
            try:
                name = obj.objectName() if isinstance(obj, QWidget) else ""
                clickable_card = name == "Card" and obj.property("hover") == "true"
                primary = isinstance(obj, QPushButton) and name == "Primary" and obj.isEnabled()
                if (clickable_card or primary) and not getattr(obj, "_sheen_busy", False):
                    obj._sheen_busy = True
                    s = _Sheen(obj, 14 if clickable_card else obj.height() / 2)
                    s.destroyed.connect(lambda *_a, o=obj: _clear_busy(o))
            except Exception:
                pass
        return False


def _clear_busy(o):
    try:
        o._sheen_busy = False
    except RuntimeError:  # the widget itself is gone
        pass


def _end_enter(w):
    try:
        w._entering = False
        w.setGraphicsEffect(None)
    except RuntimeError:
        pass


class AppEventHub(QObject):
    """The only app-wide event filter: one cheap type check per event, then hands button presses to the ripples
    and hover entries to the light sweeps."""

    def __init__(self, parent, ripple=None, sheen=None):
        super().__init__(parent)
        self.ripple, self.sheen = ripple, sheen
        self._press = QEvent.MouseButtonPress
        self._enter = QEvent.Enter

    def eventFilter(self, obj, e):
        et = e.type()
        if et == self._press:
            if self.ripple is not None:
                self.ripple.eventFilter(obj, e)
        elif et == self._enter and self.sheen is not None:
            self.sheen.eventFilter(obj, e)
        return False


# ================================================================ cards that lean towards the pointer
class Tilt(QGraphicsEffect):
    """A clickable card turns a few degrees in depth, away under the pointer, like a tile balanced on its centre."""

    def __init__(self, card: QWidget):
        super().__init__(card)
        self.card = card
        self.rx = self.ry = self.k = 0.0
        self.tx = self.ty = self.tk = 0.0

    def aim(self, pos: QPointF | None):
        if pos is None:
            self.tx = self.ty = self.tk = 0.0
            return
        w, h = max(1, self.card.width()), max(1, self.card.height())
        self.ty = (pos.x() / w - .5) * 2 * min(13.0, 3600 / w)
        self.tx = -(pos.y() / h - .5) * 2 * min(13.0, 1900 / h)
        self.tk = 1.0

    def step(self) -> bool:
        """True while it's still moving or leaning."""
        for a, b in (("rx", "tx"), ("ry", "ty"), ("k", "tk")):
            v = getattr(self, a)
            setattr(self, a, v + (getattr(self, b) - v) * .20)
        self.update()
        return self.tk > 0 or abs(self.rx) + abs(self.ry) + self.k > .03

    def boundingRectFor(self, r):
        return r.adjusted(-14, -14, 14, 14)

    def draw(self, p):
        off = QPoint()
        pm = self.sourcePixmap(Qt.LogicalCoordinates, off, QGraphicsEffect.PadToEffectiveBoundingRect)
        if pm.isNull():
            self.drawSource(p)
            return
        c = QPointF(self.card.width() / 2, self.card.height() / 2)
        tr = QTransform()
        tr.translate(c.x(), c.y())
        tr.rotate(self.ry, Qt.YAxis, 700)
        tr.rotate(self.rx, Qt.XAxis, 700)
        s = 1 + .018 * self.k
        tr.scale(s, s)
        tr.translate(-c.x(), -c.y())
        p.save()
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setTransform(tr, True)
        p.drawPixmap(off, pm)
        p.restore()
