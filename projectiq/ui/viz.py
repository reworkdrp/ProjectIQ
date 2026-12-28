"""Dashboard visuals: sparklines, metric cards with big numbers, and a segmented radial gauge."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .theme import C
from .widgets import Card, IconBadge, hbox, label, vbox


class Sparkline(QWidget):
    """A small smooth trend line with a soft fill under it."""

    def __init__(self, color: str, height: int = 54, max_value: float | None = None):
        super().__init__()
        self.color = color
        self.values: list[float] = []
        self.max_value = max_value
        self.setMinimumHeight(height)
        self.setMinimumWidth(110)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(height)

    def set_values(self, values: list[float], max_value: float | None = None):
        self.values = [v for v in values if v is not None][-120:]
        if max_value is not None:
            self.max_value = max_value
        self.update()

    def paintEvent(self, _):
        if len(self.values) < 2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        hi = self.max_value or max(self.values) or 1
        lo = 0.0 if self.max_value else min(self.values)
        span = (hi - lo) or 1
        n = len(self.values)
        pts = [QPointF(2 + (w - 4) * i / (n - 1), 4 + (h - 8) * (1 - (v - lo) / span)) for i, v in enumerate(self.values)]
        path = QPainterPath(pts[0])
        for a, b in zip(pts, pts[1:]):
            mx = (a.x() + b.x()) / 2
            path.cubicTo(QPointF(mx, a.y()), QPointF(mx, b.y()), b)
        fill = QPainterPath(path)
        fill.lineTo(pts[-1].x(), h)
        fill.lineTo(pts[0].x(), h)
        fill.closeSubpath()
        g = QLinearGradient(0, 0, 0, h)
        c1 = QColor(self.color)
        c1.setAlphaF(0.30)
        c2 = QColor(self.color)
        c2.setAlphaF(0.0)
        g.setColorAt(0, c1)
        g.setColorAt(1, c2)
        p.fillPath(fill, g)
        p.setPen(QPen(QColor(self.color), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.color))
        p.drawEllipse(pts[-1], 3, 3)
        p.end()


def _over(c: QColor, a: float) -> str:
    """A touch of colour on the usual smoked glass, so figures stay readable over a bright background."""
    from .theme import MODE
    base, k = ((12, 12, 13), .80) if MODE == "dark" else ((255, 255, 255), .72)
    r, g, b = (round(x * (1 - a) + y * a) for x, y in zip(base, (c.red(), c.green(), c.blue())))
    return f"rgba({r},{g},{b},{k})"


class MetricCard(Card):
    """Icon, title, trend line, big number and a small note — a stat card."""

    def __init__(self, title: str, icon_name: str, color: str, max_value: float | None = None):
        super().__init__(padding=16, spacing=6)
        self.color = color
        c = QColor(color)
        self.setObjectName("MetricCard")
        self.setStyleSheet(
            "QFrame#MetricCard{border-radius:12px;border:1px solid " + f"rgba({c.red()},{c.green()},{c.blue()},0.22);"
            "background:qlineargradient(x1:0,y1:0,x2:1,y2:1,"
            + ",".join(f"stop:{at} {_over(c, a)}" for at, a in ((0, .16), (.55, .05), (1, .03))) + ");}")
        self.title = label(title, "H3")
        self.value = label("—", "Big")
        self.value.setStyleSheet("font-size:28px;font-weight:700;letter-spacing:-0.5px;")
        self.note = label("", "Faint")
        self.note.setWordWrap(True)
        self.spark = Sparkline(color, 46, max_value)
        self.lay.addLayout(hbox(IconBadge(icon_name, color, 34, 17), None, self.spark, spacing=10))
        self.lay.addWidget(self.title)
        self.lay.addLayout(hbox(self.value, None, spacing=8))
        self.lay.addWidget(self.note)

    def set(self, value: str, note: str = "", series: list[float] | None = None, note_color: str | None = None):
        self.value.setText(value)
        self.note.setText(note)
        self.note.setStyleSheet(f"color:{note_color};" if note_color else "")
        if series is not None:
            self.spark.set_values(series)


class Gauge(QWidget):
    """A segmented half-ring score (0–100) with the number in the middle, coloured from warning to good."""

    def __init__(self, size: int = 260, caption: str = "Overall score"):
        super().__init__()
        self.score: float | None = None
        self._shown = 0.0
        self.caption = caption
        self.setMinimumSize(size, int(size * 0.66))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(900)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._tick)

    def _tick(self, v):
        self._shown = float(v)
        self.update()

    def set_score(self, score: float | None, caption: str | None = None):
        self.score = score
        if caption:
            self.caption = caption
        self._anim.stop()
        self._anim.setStartValue(self._shown)
        self._anim.setEndValue(float(score or 0))
        self._anim.start()

    @staticmethod
    def _seg_color(t: float) -> QColor:
        stops = [(0.0, QColor(C["critical"])), (0.45, QColor(C["warning"])), (0.7, QColor(C["accent"])),
                 (1.0, QColor(C["good"]))]
        for (a, ca), (b, cb) in zip(stops, stops[1:]):
            if t <= b:
                k = (t - a) / (b - a)
                return QColor(int(ca.red() + (cb.red() - ca.red()) * k), int(ca.green() + (cb.green() - ca.green()) * k),
                              int(ca.blue() + (cb.blue() - ca.blue()) * k))
        return stops[-1][1]

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        r = min(w / 2 - 12, h - 30)
        cx, cy = w / 2, h - 16
        segs = 44
        for i in range(segs):
            t = i / (segs - 1)
            ang = math.pi * (1 - t)
            on = self.score is not None and t <= self._shown / 100 + 1e-6
            col = self._seg_color(t) if on else QColor(C["text3"])
            if not on:
                col.setAlphaF(0.18)
            pen = QPen(col, 5.5, Qt.SolidLine, Qt.RoundCap)
            p.setPen(pen)
            r1, r2 = r - 22, r
            p.drawLine(QPointF(cx + r1 * math.cos(ang), cy - r1 * math.sin(ang)),
                       QPointF(cx + r2 * math.cos(ang), cy - r2 * math.sin(ang)))
        dot = QColor(C["text3"])
        dot.setAlphaF(0.45)
        p.setPen(Qt.NoPen)
        p.setBrush(dot)
        for i in range(60):
            ang = math.pi * (1 - i / 59)
            rr = r - 32
            p.drawEllipse(QPointF(cx + rr * math.cos(ang), cy - rr * math.sin(ang)), 1.1, 1.1)
        p.setPen(QColor(C["text"]))
        f = QFont(self.font())
        f.setPixelSize(int(r * 0.42))
        f.setWeight(QFont.Bold)
        p.setFont(f)
        txt = "—" if self.score is None else f"{self._shown:.0f}"
        p.drawText(QRectF(0, cy - r * 0.62, w, r * 0.5), Qt.AlignCenter, txt)
        f2 = QFont(self.font())
        f2.setPixelSize(13)
        p.setFont(f2)
        p.setPen(QColor(C["text2"]))
        p.drawText(QRectF(0, cy - r * 0.16, w, 20), Qt.AlignCenter, self.caption)
        p.end()


def fmt_gb(b: float | None) -> str:
    if b is None:
        return "—"
    return f"{b / 1024 ** 3:.1f} GB"


def pct(v: float | None) -> str:
    return "—" if v is None else f"{v:.0f}%"
