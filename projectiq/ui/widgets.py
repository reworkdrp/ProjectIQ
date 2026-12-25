"""Reusable, hand-drawn widgets: cards, stat tiles, health ring, charts, badges, workers."""
from __future__ import annotations

import math
import threading
import time
import traceback
from typing import Callable

from PySide6.QtCore import (QEasingCurve, QObject, QPointF, QPropertyAnimation, QRectF, QRunnable, Qt,
                            QThreadPool, Signal, Property, QTimer, QVariantAnimation)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QLinearGradient, QBrush
from PySide6.QtWidgets import (QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget, QScrollArea, QGridLayout, QLayout)

from . import icons
from .theme import C, SEV_COLORS, health_color, on, rgba


# ============================================================ background work
class WorkerSignals(QObject):
    progress = Signal(int, str)
    done = Signal(object)
    failed = Signal(str)


class Worker(QRunnable):
    """Runs fn(progress, cancel) on the thread pool. Signals are delivered on the GUI thread."""

    def __init__(self, fn: Callable, *args, **kwargs):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.signals = WorkerSignals()
        self.cancel = threading.Event()
        self.setAutoDelete(True)

    def _emit(self, sig: str, *a) -> None:
        """Signals may already be gone if ProjectIQ is closing (or the page that asked was closed): then the result
        simply has nobody to go to — never an error dialog."""
        try:
            getattr(self.signals, sig).emit(*a)
        except RuntimeError:
            pass

    def run(self):
        try:
            res = self.fn(*self.args, progress=lambda v, m="": self._emit("progress", int(v), m),
                          cancel=self.cancel, **self.kwargs)
            self._emit("done", res)
        except Exception as exc:  # surfaced to the user, never crashes the UI
            msg = str(exc) or exc.__class__.__name__
            if not isinstance(exc, RuntimeError):
                msg += "\n\n" + traceback.format_exc(limit=3)
            self._emit("failed", msg)


_LIVE_WORKERS: set = set()  # keeps workers (and their signal objects) alive until they report back


def busy() -> bool:
    """True while a background task (analysis, optimisation, AI...) is running."""
    return bool(_LIVE_WORKERS)


def run_bg(fn: Callable, on_done=None, on_fail=None, on_progress=None, *args, **kwargs) -> Worker:
    w = Worker(fn, *args, **kwargs)
    pool = QThreadPool.globalInstance()
    if pool.maxThreadCount() < 16:  # long Blender runs must never queue a new job behind them
        pool.setMaxThreadCount(16)
    _LIVE_WORKERS.add(w)
    w.signals.done.connect(lambda *_: _LIVE_WORKERS.discard(w))
    w.signals.failed.connect(lambda *_: _LIVE_WORKERS.discard(w))
    if on_done:
        w.signals.done.connect(on_done)
    if on_fail:
        w.signals.failed.connect(on_fail)
    if on_progress:
        w.signals.progress.connect(on_progress)
        from .relics import BUSY
        me = id(w)
        BUSY[me] = 0.0
        w.signals.progress.connect(lambda v, _m="": BUSY.__setitem__(me, max(0.0, min(1.0, v / 100))) if me in BUSY else None)
        w.signals.done.connect(lambda *_: BUSY.pop(me, None))
        w.signals.failed.connect(lambda *_: BUSY.pop(me, None))
    QThreadPool.globalInstance().start(w)
    return w


# ============================================================ layout helpers
def vbox(*widgets, spacing: int = 8, margins=(0, 0, 0, 0)) -> QVBoxLayout:
    l = QVBoxLayout()
    l.setSpacing(spacing)
    l.setContentsMargins(*margins)
    for w in widgets:
        _add(l, w)
    return l


def hbox(*widgets, spacing: int = 8, margins=(0, 0, 0, 0)) -> QHBoxLayout:
    l = QHBoxLayout()
    l.setSpacing(spacing)
    l.setContentsMargins(*margins)
    for w in widgets:
        _add(l, w)
    return l


def _add(l, w):
    if w is None:
        l.addStretch(1)
    elif isinstance(w, int):
        l.addSpacing(w)
    elif isinstance(w, QLayout):
        l.addLayout(w)
    else:
        l.addWidget(w)


def label(text: str = "", obj: str | None = None, wrap: bool = False, sel: bool = False) -> QLabel:
    lb = QLabel(text)
    if obj:
        lb.setObjectName(obj)
    lb.setWordWrap(wrap)
    if sel:
        lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lb


def button(text: str, obj: str | None = None, icon_name: str | None = None, color: str | None = None,
           on_click=None, tip: str | None = None) -> QPushButton:
    b = QPushButton(text.replace("&", "&&"))
    if obj:
        b.setObjectName(obj)
    if icon_name:
        b.setIcon(icons.icon(icon_name, color or (on(C["accent"]) if obj == "Primary" else C["text2"])))
        b.setIconSize(icons.qsize(16))
    if on_click:
        b.clicked.connect(on_click)
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    return b


def divider() -> QFrame:
    f = QFrame()
    f.setObjectName("Divider")
    return f


def clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.hide()           # gone from view at once, not only when Qt gets round to deleting it
            w.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())
            item.layout().deleteLater()


class Card(QFrame):
    """A glass panel: the stage behind it shows through, blurred (frosted), under a dark tint."""

    def __init__(self, parent=None, padding: int = 18, spacing: int = 12, hover: bool = False):
        super().__init__(parent)
        self.setObjectName("Card")
        if hover:
            self.setProperty("hover", "true")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(padding, padding, padding, padding)
        self.lay.setSpacing(spacing)

    def add(self, *ws):
        for w in ws:
            _add(self.lay, w)
        return self

    def paintEvent(self, e):
        bd = _stage(self)
        if bd is not None and bd.frost is not None:
            from PySide6.QtCore import QPoint
            from PySide6.QtGui import QPainterPath
            fs = bd.frost_scale
            tl = self.mapTo(bd, QPoint(0, 0))
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            path = QPainterPath()
            path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 16, 16)
            p.setClipPath(path)
            p.setOpacity(0.55)
            p.drawImage(QRectF(self.rect()), bd.frost, QRectF(tl.x() / fs, tl.y() / fs, self.width() / fs,
                                                              self.height() / fs))
            p.setOpacity(1.0)
            p.fillRect(self.rect(), QColor(0, 0, 0, 150))        # keep text readable over bright light
            p.end()
        super().paintEvent(e)
        glow = getattr(self, "_glow", None)                      # the light under the pointer (fx.PointerFX)
        if glow is not None:
            from .fx import paint_glow
            p = QPainter(self)
            paint_glow(p, QRectF(self.rect()), glow)
            p.end()


def _stage(w: QWidget):
    """The window's cinematic backdrop, if this widget is in a window that has one (and it's dark)."""
    from .theme import MODE
    if MODE != "dark":
        return None
    win = w.window()
    cw = getattr(win, "centralWidget", None)
    bd = cw() if callable(cw) else None
    return bd if bd is not None and hasattr(bd, "frost_scale") else None


class ClickCard(Card):
    clicked = Signal()

    def __init__(self, *a, **k):
        super().__init__(*a, hover=True, **k)
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


def card_header(title: str, sub: str | None = None, right: QWidget | None = None) -> QHBoxLayout:
    t = label(title, "H2")
    col = vbox(t, spacing=2)
    if sub:
        col.addWidget(label(sub, "Faint"))
    h = hbox(col, None, right)
    h.setAlignment(Qt.AlignTop)
    return h


class IconLabel(QLabel):
    def __init__(self, name: str, color: str = C["text2"], size: int = 18):
        super().__init__()
        self.setPixmap(icons.pixmap(name, color, size))
        self.setFixedSize(size, size)


class IconBadge(QWidget):
    """Glossy 3D icon tile: tinted glass body, top sheen and a light edge."""

    def __init__(self, name: str, color: str, size: int = 34, icon_size: int = 18):
        super().__init__()
        self.name, self.color, self.s, self.isz = name, color, size, icon_size
        self.setFixedSize(size, size)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = self.s
        rad = s * 0.3
        body = QRectF(0.5, 0.5, s - 1, s - 1)
        g = QLinearGradient(0, 0, 0, s)
        c1, c2 = QColor(self.color), QColor(self.color)
        c1.setAlphaF(0.34)
        c2.setAlphaF(0.10)
        g.setColorAt(0, c1)
        g.setColorAt(1, c2)
        p.setPen(QPen(QColor(255, 255, 255, 40), 1))
        p.setBrush(QBrush(g))
        p.drawRoundedRect(body, rad, rad)
        sheen = QLinearGradient(0, 0, 0, s * 0.55)
        sheen.setColorAt(0, QColor(255, 255, 255, 60))
        sheen.setColorAt(1, QColor(255, 255, 255, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(sheen))
        p.drawRoundedRect(QRectF(2, 1.5, s - 4, s * 0.52), rad * 0.8, rad * 0.8)
        from .theme import MODE
        icol = QColor(self.color).lighter(135) if MODE == "dark" else QColor(self.color).darker(112)
        pm = icons.pixmap(self.name, icol.name(), self.isz)
        o = (self.s - self.isz) / 2
        p.drawPixmap(QPointF(o, o), pm)


class Pill(QLabel):
    def __init__(self, text: str, color: str = C["text2"], filled: bool = True):
        super().__init__(text)
        bg = rgba(color, 0.14) if filled else "transparent"
        self.setStyleSheet(f"QLabel{{background:{bg};color:{color};border:1px solid {rgba(color, 0.28)};"
                           f"border-radius:9px;padding:1px 8px;font-size:11px;font-weight:600;}}")
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)


def level_pill(level: str) -> Pill:
    from ..core.findings import LEVEL_LABELS
    from .theme import LEVEL_COLORS
    return Pill(LEVEL_LABELS.get(level, level.title()), LEVEL_COLORS.get(level, C["text2"]))


def severity_pill(sev: str) -> Pill:
    return Pill({"critical": "Critical", "warning": "Warning", "info": "Info", "good": "Good"}.get(sev, sev),
                SEV_COLORS.get(sev, C["text2"]))


class StatTile(Card):
    def __init__(self, label_text: str, value: str, sub: str = "", icon_name: str | None = None,
                 color: str | None = None):
        super().__init__(padding=16, spacing=4)
        top = hbox(label(label_text.upper(), "StatLabel"), None)
        if icon_name:
            top.addWidget(IconLabel(icon_name, color or C["text3"], 15))
        self.lay.addLayout(top)
        from .fx import FlipLabel
        self.value = FlipLabel(value)
        if color:
            self.value.setStyleSheet(f"color:{color}")
        self.lay.addWidget(self.value)
        self.sub = label(sub or " ", "Faint")
        self.lay.addWidget(self.sub)

    def set(self, value: str, sub: str = ""):
        self.value.setText(value)
        self.sub.setText(sub or " ")


# ============================================================ health ring
class HealthRing(QWidget):
    def __init__(self, size: int = 88, thickness: float = 7, show_label: bool = True):
        super().__init__()
        self._value = 0.0
        self.target = None
        self.s, self.t, self.show_label = size, thickness, show_label
        self.setFixedSize(size, size)
        self.anim = QPropertyAnimation(self, b"value", self)
        self.anim.setDuration(700)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)

    def get_value(self):
        return self._value

    def set_value(self, v):
        self._value = v
        self.update()

    value = Property(float, get_value, set_value)

    def setHealth(self, h: int | None, animate: bool = True):
        self.target = h
        if h is None:
            self._value = 0
            self.update()
            return
        if animate:
            self.anim.stop()
            self.anim.setStartValue(0.0)
            self.anim.setEndValue(float(h))
            self.anim.start()
        else:
            self.set_value(float(h))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.t / 2 + 1, self.t / 2 + 1, self.s - self.t - 2, self.s - self.t - 2)
        # recessed glass track
        from .theme import M
        pen = QPen(QColor(*M["ring_track"]), self.t, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        p.drawEllipse(r)
        p.setPen(QPen(QColor(*M["ring_shadow"]), max(1.0, self.t * 0.28)))
        p.drawEllipse(r.adjusted(-self.t * 0.3, -self.t * 0.3, self.t * 0.3, self.t * 0.3))
        if self.target is not None:
            span = int(-self._value / 100 * 360 * 16)
            col = QColor(health_color(self.target))
            glow = QColor(col)
            glow.setAlpha(55)
            p.setPen(QPen(glow, self.t * 2.0, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(r, 90 * 16, span)
            # 3D tube: body, darker underside, bright highlight along the top
            p.setPen(QPen(col, self.t, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(r, 90 * 16, span)
            d = self.t * 0.22
            p.setPen(QPen(col.darker(150), self.t * 0.32, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(r.adjusted(-d, -d, d, d), 90 * 16, span)
            hi = QColor(col.lighter(165))
            hi.setAlpha(200)
            p.setPen(QPen(hi, self.t * 0.26, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(r.adjusted(d, d, -d, -d), 90 * 16, span)
        if self.show_label:
            p.setPen(QColor(C["text"]))
            f = QFont(self.font())
            f.setPixelSize(int(self.s * 0.28))
            f.setWeight(QFont.DemiBold)
            p.setFont(f)
            txt = "—" if self.target is None else f"{int(round(self._value))}"
            p.drawText(self.rect().adjusted(0, -int(self.s * 0.06), 0, 0), Qt.AlignCenter, txt)
            f.setPixelSize(max(9, int(self.s * 0.11)))
            f.setWeight(QFont.Medium)
            p.setFont(f)
            p.setPen(QColor(C["text3"]))
            if self.s >= 70:
                p.drawText(self.rect().adjusted(0, int(self.s * 0.36), 0, 0), Qt.AlignCenter, "HEALTH")


# ============================================================ charts
class LineChart(QWidget):
    """Minimal line/area chart. series: list of (name, color, [values]); labels: x labels."""

    def __init__(self, height: int = 180, y_max: float | None = 100, y_suffix: str = ""):
        super().__init__()
        self.series: list = []
        self.labels: list[str] = []
        self.y_max, self.y_suffix = y_max, y_suffix
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.hover = None
        self.setMouseTracking(True)

    def setData(self, series, labels):
        self.series, self.labels = series, labels
        self.update()

    def _geom(self):
        return QRectF(36, 12, self.width() - 48, self.height() - 40)

    def mouseMoveEvent(self, e):
        n = max((len(s[2]) for s in self.series), default=0)
        if n < 1:
            return
        g = self._geom()
        x = e.position().x()
        i = round((x - g.left()) / max(1, g.width()) * max(1, n - 1)) if n > 1 else 0
        self.hover = max(0, min(n - 1, i))
        self.update()

    def leaveEvent(self, _):
        self.hover = None
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        g = self._geom()
        vals = [v for s in self.series for v in s[2] if v is not None]
        ymax = self.y_max or (max(vals) * 1.15 if vals else 1) or 1
        f = QFont(self.font())
        f.setPixelSize(10)
        p.setFont(f)
        for k in range(5):
            y = g.bottom() - g.height() * k / 4
            p.setPen(QPen(QColor(C["border"]), 1, Qt.SolidLine if k == 0 else Qt.DotLine))
            p.drawLine(QPointF(g.left(), y), QPointF(g.right(), y))
            p.setPen(QColor(C["text3"]))
            v = ymax * k / 4
            p.drawText(QRectF(0, y - 7, 30, 14), Qt.AlignRight | Qt.AlignVCenter,
                       f"{v:.0f}" if ymax >= 10 else f"{v:.1f}")
        if not vals:
            p.setPen(QColor(C["text3"]))
            f.setPixelSize(12)
            p.setFont(f)
            p.drawText(g, Qt.AlignCenter, "No history yet")
            return
        n = max(len(s[2]) for s in self.series)
        xs = [g.left() + (g.width() * i / (n - 1) if n > 1 else g.width() / 2) for i in range(n)]
        for name, color, data in self.series:
            pts = [QPointF(xs[i], g.bottom() - g.height() * min(1, (v or 0) / ymax)) for i, v in enumerate(data)
                   if v is not None]
            if not pts:
                continue
            path = QPainterPath(pts[0])
            for a, b in zip(pts, pts[1:]):
                mx = (a.x() + b.x()) / 2
                path.cubicTo(QPointF(mx, a.y()), QPointF(mx, b.y()), b)
            area = QPainterPath(path)
            area.lineTo(pts[-1].x(), g.bottom())
            area.lineTo(pts[0].x(), g.bottom())
            area.closeSubpath()
            grad = QLinearGradient(0, g.top(), 0, g.bottom())
            c1 = QColor(color); c1.setAlphaF(0.16)
            c2 = QColor(color); c2.setAlphaF(0.0)
            grad.setColorAt(0, c1); grad.setColorAt(1, c2)
            p.fillPath(area, QBrush(grad))
            p.setPen(QPen(QColor(color), 2))
            p.drawPath(path)
            p.setBrush(QColor(C["bg"]))
            for pt in pts if len(pts) < 30 else []:
                p.drawEllipse(pt, 2.6, 2.6)
        p.setPen(QColor(C["text3"]))
        step = max(1, n // 6)
        for i in range(0, n, step):
            if i < len(self.labels):
                p.drawText(QRectF(xs[i] - 40, g.bottom() + 6, 80, 16), Qt.AlignCenter, self.labels[i])
        if self.hover is not None and self.hover < n:
            x = xs[self.hover]
            p.setPen(QPen(QColor(C["border2"]), 1))
            p.drawLine(QPointF(x, g.top()), QPointF(x, g.bottom()))
            lines = [self.labels[self.hover] if self.hover < len(self.labels) else ""]
            for name, color, data in self.series:
                if self.hover < len(data) and data[self.hover] is not None:
                    lines.append(f"{name}: {data[self.hover]:.0f}{self.y_suffix}")
            w = max(p.fontMetrics().horizontalAdvance(t) for t in lines) + 16
            h = 16 * len(lines) + 8
            bx = min(max(g.left(), x + 8), self.width() - w - 2)
            p.setPen(QPen(QColor(C["border2"])))
            p.setBrush(QColor(C["surface3"]))
            p.drawRoundedRect(QRectF(bx, g.top(), w, h), 6, 6)
            p.setPen(QColor(C["text"]))
            for k, t in enumerate(lines):
                p.drawText(QRectF(bx + 8, g.top() + 4 + 16 * k, w, 16), Qt.AlignLeft | Qt.AlignVCenter, t)


class StackBar(QWidget):
    """Horizontal stacked bar with optional capacity marker (e.g. memory vs VRAM)."""

    def __init__(self, height: int = 14):
        super().__init__()
        self.parts: list[tuple[str, float, str]] = []
        self.capacity: float | None = None
        self.cap_label = ""
        self.unit = ""
        self.word = "Needs about"
        self.plain = ""                    # a text of its own instead of "Needs about X of your Y"
        self.setFixedHeight(height + 26)
        self.h = height

    def setData(self, parts, capacity=None, cap_label="", unit=" GB"):
        self.parts, self.capacity, self.cap_label, self.unit = parts, capacity, cap_label, unit
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        total = sum(v for _, v, _ in self.parts)
        scale_max = max(total, self.capacity or 0) or 1
        w = self.width() - 2
        r = QRectF(1, 2, w, self.h)
        path = QPainterPath()
        path.addRoundedRect(r, self.h / 2, self.h / 2)
        p.fillPath(path, QColor(C["surface3"]))
        p.setClipPath(path)
        x = 1.0
        for name, v, color in self.parts:
            ww = w * v / scale_max
            p.fillRect(QRectF(x, 2, ww, self.h), QColor(color))
            x += ww
        p.setClipping(False)
        f = QFont(self.font())
        f.setPixelSize(12)
        p.setFont(f)
        if self.capacity and not self.plain:
            cx = 1 + w * self.capacity / scale_max
            p.setPen(QPen(QColor(C["text"]), 2))
            p.drawLine(QPointF(cx, 0), QPointF(cx, self.h + 4))
            p.setPen(QColor(C["text2"]))
            p.drawText(QRectF(self.width() - 262, self.h + 6, 260, 16), Qt.AlignRight,
                       f"Your {self.cap_label}: {self.capacity:.0f}{self.unit}")
        p.setPen(QColor(C["text3"]))
        p.setPen(QColor(C["text"]))
        of = f" of your {self.capacity:.0f}{self.unit}" if self.capacity else ""
        p.drawText(QRectF(1, self.h + 6, 420, 16), Qt.AlignLeft, self.plain or f"{self.word} {total:.1f}{self.unit}{of}")


class BarList(QWidget):
    """Labelled horizontal bars (top N)."""

    def __init__(self):
        super().__init__()
        self.items: list[tuple[str, float, str, str]] = []
        self.setMinimumHeight(40)

    def setData(self, items):
        self.items = items
        self.setMinimumHeight(max(40, 26 * len(items)))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.items:
            return
        mx = max(v for _, v, _, _ in self.items) or 1
        f = QFont(self.font())
        f.setPixelSize(12)
        p.setFont(f)
        lw = min(170, int(self.width() * 0.38))
        for i, (name, v, txt, color) in enumerate(self.items):
            y = i * 26
            p.setPen(QColor(C["text2"]))
            p.drawText(QRectF(0, y, lw - 8, 22), Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(name, Qt.ElideMiddle, lw - 8))
            bw = (self.width() - lw - 70) * v / mx
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["surface3"]))
            p.drawRoundedRect(QRectF(lw, y + 7, self.width() - lw - 70, 8), 4, 4)
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(lw, y + 7, max(4, bw), 8), 4, 4)
            p.setPen(QColor(C["text3"]))
            p.drawText(QRectF(self.width() - 64, y, 64, 22), Qt.AlignRight | Qt.AlignVCenter, txt)


class Donut(QWidget):
    def __init__(self, size: int = 120):
        super().__init__()
        self.parts: list[tuple[str, float, str]] = []
        self.center = ""
        self.setFixedSize(size, size)

    def setData(self, parts, center=""):
        self.parts, self.center = parts, center
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = 12
        r = QRectF(t / 2 + 1, t / 2 + 1, self.width() - t - 2, self.height() - t - 2)
        total = sum(v for _, v, _ in self.parts)
        p.setPen(QPen(QColor(C["surface3"]), t))
        p.drawEllipse(r)
        a = 90 * 16
        for _, v, color in self.parts:
            if total <= 0 or v <= 0:
                continue
            span = -int(v / total * 360 * 16)
            p.setPen(QPen(QColor(color), t, Qt.SolidLine, Qt.FlatCap))
            p.drawArc(r, a, span)
            a += span
        p.setPen(QColor(C["text"]))
        f = QFont(self.font())
        f.setPixelSize(18)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.drawText(self.rect(), Qt.AlignCenter, self.center)


# ============================================================ misc
class ThumbLabel(QLabel):
    def __init__(self, w: int, h: int, radius: int = 8):
        super().__init__()
        self.setFixedSize(w, h)
        self.radius = radius
        self._pm: QPixmap | None = None
        self.placeholder = ("image", C["text3"])

    def setImage(self, path: str | None, placeholder: str = "image", color: str = C["text3"]):
        self._pm = QPixmap(path) if path else None
        if self._pm is not None and self._pm.isNull():
            self._pm = None
        self.placeholder = (placeholder, color)
        self.update()

    def setPixmapDirect(self, pm: QPixmap | None):
        self._pm = pm
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), self.radius, self.radius)
        p.setClipPath(path)
        p.fillRect(self.rect(), QColor(C["surface2"]))
        if self._pm:
            pm = self._pm.scaled(self.size() * self.devicePixelRatioF(), Qt.KeepAspectRatioByExpanding,
                                 Qt.SmoothTransformation)
            pm.setDevicePixelRatio(self.devicePixelRatioF())
            sz = pm.size() / self.devicePixelRatioF()
            p.drawPixmap(QPointF((self.width() - sz.width()) / 2, (self.height() - sz.height()) / 2), pm)
        else:
            s = min(self.width(), self.height()) // 3
            pm = icons.pixmap(self.placeholder[0], self.placeholder[1], max(14, s))
            p.drawPixmap(QPointF((self.width() - s) / 2, (self.height() - s) / 2), pm)


class Toast(QFrame):
    def __init__(self, parent: QWidget, text: str, kind: str = "good"):
        super().__init__(parent)
        color = SEV_COLORS.get(kind, C["accent"])
        self.setObjectName("Toast")
        self.setStyleSheet(f"QFrame#Toast{{background:{C['surface3']};border:1px solid {C['border2']};border-radius:9px;}}"
                           f"QLabel{{background:transparent;border:none;}}")
        lay = hbox(IconLabel(kind if kind in ("good", "critical", "info") else "info", color, 16),
                   label(text, wrap=True), spacing=10, margins=(14, 10, 16, 10))
        self.setLayout(lay)
        self.setMaximumWidth(460)
        self.adjustSize()
        eff = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(eff)
        self.anim = QPropertyAnimation(eff, b"opacity", self)
        self.anim.setDuration(220)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        pw = parent.width()
        self.move(pw - self.width() - 24, parent.height() - self.height() - 24)
        self.show()
        self.raise_()
        self.anim.start()
        QTimer.singleShot(3800, self._fade)

    def _fade(self):
        self.anim.setDirection(QPropertyAnimation.Backward)
        self.anim.finished.connect(self.deleteLater)
        self.anim.start()


def scroll(widget: QWidget) -> QScrollArea:
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setFrameShape(QFrame.NoFrame)
    s.setWidget(widget)
    s.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    return s


def pro_tag() -> QLabel:
    t = QLabel("PRO")
    t.setObjectName("ProTag")
    t.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    return t


class SubNav(QWidget):
    """Segmented switch between related pages ("Project analysis | Scene Doctor"). The glass highlight slides to
    the chosen segment, then the page changes."""

    def __init__(self, items: list[tuple[str, str]], current: str):
        super().__init__()
        self.items, self.current = items, current
        self.setAttribute(Qt.WA_StyledBackground, False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(2)
        self.btns: dict[str, QPushButton] = {}
        for key, text in items:
            b = QPushButton(text.replace("&", "&&"))
            b.setCursor(Qt.PointingHandCursor)
            b.setFlat(True)
            b.setObjectName("SubNavButton")
            b.setStyleSheet("QPushButton#SubNavButton{background:transparent;border:none;padding:6px 16px;"
                            f"font-weight:600;color:{C['text3'] if key != current else '#1A1108'};}}"
                            f"QPushButton#SubNavButton:hover{{color:{C['text'] if key != current else '#1A1108'};}}")
            b.clicked.connect(lambda _=False, k=key: self._pick(k))
            lay.addWidget(b)
            self.btns[key] = b
        self._hl = QRectF()
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(240)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._set_hl)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def _rect_for(self, key) -> QRectF:
        return QRectF(self.btns[key].geometry()).adjusted(0, 0, 0, 0)

    def _set_hl(self, r):
        self._hl = QRectF(r)
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, lambda: self._set_hl(self._rect_for(self.current)))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._set_hl(self._rect_for(self.current))

    def _pick(self, key):
        if key == self.current:
            return
        from .motion import motion_enabled
        if motion_enabled():
            self._anim.stop()
            self._anim.setStartValue(self._hl)
            self._anim.setEndValue(self._rect_for(key))
            self._anim.start()
            QTimer.singleShot(190, lambda: (from_state_navigate(key), self._reset()))
        else:
            from_state_navigate(key)

    def _reset(self):  # this page's switch snaps back to its own segment for the next visit
        self._set_hl(self._rect_for(self.current))

    def paintEvent(self, _):
        from . import theme
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        dark = theme.MODE == "dark"
        p.setPen(QPen(QColor(255, 255, 255, 40 if dark else 190), 1))
        p.setBrush(QColor(255, 255, 255, 16) if dark else QColor(255, 255, 255, 110))
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        if self._hl.isValid():
            h = self._hl
            g = QLinearGradient(h.topLeft(), h.bottomLeft())
            g.setColorAt(0, QColor(248, 237, 220) if dark else QColor(255, 255, 255))     # cream, like paper in light
            g.setColorAt(1, QColor(232, 214, 184) if dark else QColor(246, 238, 226))
            p.setPen(Qt.NoPen)
            for i in range(4, 0, -1):  # soft shadow under the glass lozenge
                p.setBrush(QColor(40, 30, 90, 7))
                p.drawRoundedRect(h.adjusted(-i * 0.4, i * 0.3, i * 0.4, i * 0.8), h.height() / 2, h.height() / 2)
            p.setBrush(g)
            p.setPen(QPen(QColor(255, 255, 255, 90 if dark else 255), 1))
            p.drawRoundedRect(h, h.height() / 2, h.height() / 2)


def from_state_navigate(key: str):
    from .state import state
    state.navigate.emit(key)


def page_scaffold(title: str, subtitle: str, right: QWidget | None = None,
                  pro: bool = False, switch: QWidget | None = None) -> tuple[QWidget, QVBoxLayout, QWidget]:
    """Returns (outer widget, content layout, header-right container)."""
    outer = QWidget()
    ol = QVBoxLayout(outer)
    ol.setContentsMargins(0, 0, 0, 0)
    ol.setSpacing(0)
    head = QWidget()
    hl = QHBoxLayout(head)
    hl.setContentsMargins(36, 22, 36, 14)
    from .fx import TitleLabel
    t = TitleLabel(title)
    title_row = hbox(t, spacing=10)
    if pro:
        title_row.addWidget(pro_tag(), 0, Qt.AlignVCenter)
    title_row.addStretch(1)
    eyebrow = label("PROJECTIQ  ·  " + title.upper(), "Eyebrow")
    eyebrow.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    col = vbox(eyebrow, title_row, label(subtitle, "Muted"), spacing=6)
    if switch is not None:
        col.addSpacing(8)
        col.addWidget(switch, 0, Qt.AlignLeft)
    hl.addLayout(col)
    hl.addStretch(1)
    right_box = QWidget()
    rb = QHBoxLayout(right_box)
    rb.setContentsMargins(0, 0, 0, 0)
    rb.setSpacing(8)
    if right:
        rb.addWidget(right)
    from .relics import SCENES, Relic
    side = QVBoxLayout()
    side.setSpacing(2)
    side.addStretch(1)
    if title.lower() in SCENES:                              # the section's 3D object, above the page's buttons
        outer.relic = Relic(title)
        side.addWidget(outer.relic, 0, Qt.AlignRight)
    side.addWidget(right_box, 0, Qt.AlignRight)
    hl.addLayout(side)
    ol.addWidget(head)
    body = QWidget()
    bl = QVBoxLayout(body)
    bl.setContentsMargins(36, 4, 36, 36)
    bl.setSpacing(16)
    ol.addWidget(scroll(body), 1)
    return outer, bl, right_box


def ago(ts: float | None) -> str:
    if not ts:
        return "—"
    d = time.time() - ts
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    if d < 86400 * 7:
        return f"{int(d // 86400)} d ago"
    return time.strftime("%d %b %Y", time.localtime(ts))


class FlowGrid(QGridLayout):
    """Simple responsive grid: call relayout(width)."""

    def __init__(self, min_w: int = 220, spacing: int = 12):
        super().__init__()
        self.min_w = min_w
        self.setSpacing(spacing)
        self.items: list[QWidget] = []
        self.cols = 0

    def setItems(self, widgets: list[QWidget]):
        for w in self.items:
            self.removeWidget(w)
            w.deleteLater()
        self.items = widgets
        self.cols = 0

    def relayout(self, width: int):
        cols = max(1, width // self.min_w)
        if cols == self.cols:
            return
        self.cols = cols
        for w in self.items:
            self.removeWidget(w)
        for i, w in enumerate(self.items):
            self.addWidget(w, i // cols, i % cols)
        for c in range(8):
            self.setColumnStretch(c, 1 if c < cols else 0)


class ProLockedCard(Card):
    """Shown on a Pro page when the Free plan is active: what the feature does, and how to unlock it."""

    def __init__(self, title: str, pitch: str, bullets: list[str], on_unlock):
        super().__init__(padding=0)
        from .liquid import LiquidHero
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        hero = LiquidHero(height=300, blobs=5, seed=len(title))
        hero.setMinimumWidth(320)
        row.addWidget(hero, 5)
        col = vbox(spacing=12, margins=(8, 34, 34, 34))
        col.addLayout(hbox(IconLabel("crown", C["accent2"], 18), label("Included in ProjectIQ Pro", "StatLabel"),
                           None, spacing=8))
        col.addWidget(label(title, "H1"))
        col.addWidget(label(pitch, "Muted", wrap=True))
        for b in bullets:
            col.addLayout(hbox(IconLabel("check", C["good"], 15), label(b, wrap=True), spacing=8))
        col.addSpacing(6)
        col.addLayout(hbox(button("Unlock Pro", "Primary", "crown", on_click=on_unlock), None))
        col.addWidget(label("Your projects, reports and library stay available on the Free plan.", "Faint",
                            wrap=True))
        col.addStretch(1)
        row.addLayout(col, 6)
        self.lay.addLayout(row)
