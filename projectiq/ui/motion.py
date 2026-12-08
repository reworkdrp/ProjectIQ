"""Motion graphics: liquid progress, AI "thinking" drops, success bursts, count-ups, staggered entrances,
page slides and button ripples. Everything respects Settings › Appearance › animations."""
from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import (QEasingCurve, QEvent, QObject, QParallelAnimationGroup, QPoint, QPointF,
                            QPropertyAnimation, QRectF, Qt, QTimer, QVariantAnimation)
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QAbstractButton, QGraphicsOpacityEffect, QLabel, QPushButton, QSizePolicy, QWidget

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
    if not motion_enabled():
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
    if not motion_enabled():
        return
    for i, w in enumerate(widgets):
        if w is None:
            continue
        eff = QGraphicsOpacityEffect(w)
        eff.setOpacity(0.0)
        w.setGraphicsEffect(eff)
        a = QPropertyAnimation(eff, b"opacity", w)
        a.setDuration(duration)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        a.setEasingCurve(QEasingCurve.OutCubic)
        a.finished.connect(lambda w=w: w.setGraphicsEffect(None))
        w._enter_anim = a
        QTimer.singleShot(i * step, a.start)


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
