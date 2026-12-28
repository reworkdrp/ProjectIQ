"""Larger pieces of the pages, drawn flat.

HomeStage  what ProjectIQ does, line by line, next to your latest projects (Command Centre)
FlowMap    the way through a project, step to step (Command Centre)
Bars       what weighs most in a scene (Analyse)
Donut      what fills the space (Space Saver)
FontTile   a heading face to choose (Settings)
"""
from __future__ import annotations

import math
import os
import time

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from . import theme
from .fx import warm, warm_gradient
from .motion import motion_enabled
from .theme import APP_COLORS, APP_LABELS, C


def ease(t: float) -> float:
    return 1 - (1 - min(1.0, max(0.0, t))) ** 4


class Headline(QWidget):
    """Lines that take turns: (key, first words, last words, text, button)."""
    opened = Signal(str)
    EVERY = 7.0

    def __init__(self, lines):
        super().__init__()
        self.setMinimumWidth(430)
        self.setMouseTracking(True)
        self.lines, self.k, self._hot = lines, 0, False
        self._since = time.monotonic()
        self._t = QTimer(self)
        self._t.timeout.connect(self._tick)

    def showEvent(self, e):
        super().showEvent(e)
        from . import motion
        self._since = time.monotonic() - (1.3 if motion.SWITCHING else 0)      # part of a page on its way in: complete
        self._t.start(16)

    def hideEvent(self, e):
        super().hideEvent(e)
        self._t.stop()

    def _tick(self):
        t = time.monotonic() - self._since
        if not motion_enabled() or not self.window().isActiveWindow():
            self._since += self._t.interval() / 1000 if t > 1.4 else 0
            if t > 1.4:
                self._t.setInterval(250)
                return
        if t >= self.EVERY:
            self.show_line(self.k + 1)
        elif t < 1.4:                                        # the words come in: the whole piece
            self._t.setInterval(16)
            self.update()
        else:                                                # then only the little bar
            self._t.setInterval(120)
            self.update(self._dash(self.k).toAlignedRect())

    def show_line(self, k: int):
        self.k = k % len(self.lines)
        self._since = time.monotonic()
        if self.isVisible():
            self._t.start(16)
        self.update()

    def _button(self) -> QRectF:
        return QRectF(30, 252, 188, 44)

    def _dash(self, i: int) -> QRectF:
        return QRectF(6, 40 + i * 66, 14, 56)

    def _which(self, pos) -> int:
        return next((i for i in range(len(self.lines)) if self._dash(i).adjusted(-6, -3, 8, 3).contains(pos)), -1)

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        if self._button().contains(e.position()):
            self.opened.emit(self.lines[self.k][0])
        elif (i := self._which(e.position())) >= 0:
            self.show_line(i)

    def mouseMoveEvent(self, e):
        hot = self._button().contains(e.position())
        self.setCursor(Qt.PointingHandCursor if hot or self._which(e.position()) >= 0 else Qt.ArrowCursor)
        if hot != self._hot:
            self._hot = hot
            self.update(self._button().adjusted(-3, -5, 3, 3).toAlignedRect())

    def leaveEvent(self, _):
        self._hot = False
        self.update(self._button().adjusted(-3, -5, 3, 3).toAlignedRect())

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        dark = theme.MODE == "dark"
        lt, mid, _dp = warm()
        t = time.monotonic() - self._since if motion_enabled() else 9.0
        _key, head, last, text, action = self.lines[self.k]
        f = QFont(theme.DISPLAY)
        f.setPixelSize(theme.display_px(58))
        f.setWeight(theme.display_weight(600))
        f.setLetterSpacing(QFont.AbsoluteSpacing, -1.8 if theme.display_weight(600) > 400 else 0)
        m, n = QFontMetricsF(f), 0
        for row, words in enumerate((head, last)):
            y = 86 + row * 66
            if row:
                fill = warm_gradient(30, 30 + m.horizontalAdvance(words))
            else:
                fill = QLinearGradient(0, y - 44, 0, y + 8)
                fill.setColorAt(0, QColor("#FFFFFF" if dark else C["text"]))
                fill.setColorAt(1, QColor("#C9C2B6" if dark else "#4A4640"))
            for i, ch in enumerate(words):
                a = ease((t - n * .022) / .7)
                n += 1
                if a <= 0 or ch == " ":
                    continue
                path = QPainterPath()
                path.setFillRule(Qt.WindingFill)
                path.addText(30 + m.horizontalAdvance(words[:i]), y + (1 - a) * 26, f, ch)
                p.setOpacity(a)
                p.fillPath(path, fill)
        a = ease((t - .30) / .7)
        p.setOpacity(a)
        g = QFont(self.font())
        g.setPixelSize(15)
        p.setFont(g)
        p.setPen(QColor(C["text2"]))
        p.drawText(QRectF(31, 180 + (1 - a) * 10, min(430, self.width() - 40), 60), Qt.TextWordWrap | Qt.AlignLeft, text)
        p.setOpacity(1)
        b = self._button().translated(0, -2 if self._hot else 0)
        grad = QLinearGradient(b.topLeft(), b.bottomLeft())
        grad.setColorAt(0, lt)
        grad.setColorAt(1, mid)
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(b, 22, 22)
        g.setPixelSize(14)
        g.setWeight(QFont.DemiBold)
        p.setFont(g)
        p.setPen(QColor(theme.on(mid.name())))
        p.drawText(b, Qt.AlignCenter, action)
        for i in range(len(self.lines)):                     # how far along each line is
            r = self._dash(i)
            bar = QRectF(r.x() + 5, r.y(), 2.4, r.height())
            q = QColor(C["text"])
            q.setAlphaF(.16)
            p.setPen(Qt.NoPen)
            p.setBrush(q)
            p.drawRoundedRect(bar, 1.2, 1.2)
            k = 1.0 if i < self.k else min(1.0, t / self.EVERY) if i == self.k else 0.0
            if k:
                p.setBrush(lt if dark else mid)
                p.drawRoundedRect(QRectF(bar.x(), bar.y(), bar.width(), bar.height() * k), 1.2, 1.2)


class HomeStage(QWidget):
    """The top of the home page: the headline, and the latest projects of each app, one click away."""
    chosen = Signal(str)
    opened = Signal(str)
    APPS = ("all", "blender", "resolve", "aftereffects", "unreal")

    def __init__(self, lines):
        super().__init__()
        from .widgets import Card, label
        self.setFixedHeight(340)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 6, 0, 10)
        row.setSpacing(24)
        self.head = Headline(lines)
        self.head.opened.connect(self.opened)
        row.addWidget(self.head, 6)
        self.panel = Card(padding=18, spacing=6)
        self.panel.setMaximumWidth(620)
        self.panel.lay.addWidget(label("Your projects", "H2"))
        tabs = QHBoxLayout()
        tabs.setSpacing(6)
        self.group = QButtonGroup(self)
        self.tabs: dict[str, QPushButton] = {}
        for a in self.APPS:
            b = QPushButton({"all": "All", "resolve": "Resolve", "unreal": "Unreal"}.get(a) or APP_LABELS[a])
            b.setObjectName("Chip")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=a: self.show_projects(k))
            self.group.addButton(b)
            self.tabs[a] = b
            tabs.addWidget(b)
        tabs.addStretch(1)
        self.panel.lay.addSpacing(4)
        self.panel.lay.addLayout(tabs)
        self.panel.lay.addSpacing(6)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(4)
        self.panel.lay.addLayout(self.rows)
        self.panel.lay.addStretch(1)
        row.addWidget(self.panel, 5)
        self.running: set[str] = set()
        self.app = "all"
        self.show_projects("all")

    def set_running(self, apps: set[str]):
        """Apps open right now get a dot on their button."""
        if apps == self.running:
            return
        self.running = set(apps)
        for a, b in self.tabs.items():
            t = b.text().removesuffix("  •")
            b.setText(t + ("  •" if a in apps else ""))

    def show_projects(self, app: str):
        from ..core.db import get_db
        from .widgets import clear_layout, label
        self.app = app
        self.tabs[app].setChecked(True)
        clear_layout(self.rows)
        got = get_db().query("SELECT name, path, app, last_health FROM projects" + ("" if app == "all" else " WHERE app=?") +
                             " ORDER BY COALESCE(last_opened, added_at) DESC LIMIT 14", () if app == "all" else (app,))
        self.items = [r for r in got if "://" in r["path"] or os.path.exists(r["path"])][:4]
        for r in self.items:
            self.rows.addWidget(ProjectRow(r["name"], r["app"], r["last_health"], lambda path=r["path"]: self.chosen.emit(path)))
        if not self.items:
            self.rows.addWidget(label("Nothing here yet. Projects appear as you analyse them or work on them.", "Muted", wrap=True))


class ProjectRow(QWidget):
    """One project: its app's colour, its name and its health. A click opens it."""

    def __init__(self, name: str, app: str, health, fn):
        super().__init__()
        self.name, self.app, self.health, self.fn = name, app, health, fn
        self.setFixedHeight(40)
        self.setAttribute(Qt.WA_Hover, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(f"Open {name}")

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.fn()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        dark = theme.MODE == "dark"
        c = QColor(255, 255, 255) if dark else QColor(22, 24, 40)
        c.setAlphaF((.09 if self.underMouse() else .035))
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(r, 10, 10)
        p.setBrush(QColor(APP_COLORS.get(self.app, C["accent"])))
        p.drawEllipse(QPointF(18, r.center().y()), 4, 4)
        f = QFont(self.font())
        f.setPixelSize(13)
        f.setWeight(QFont.Medium)
        p.setFont(f)
        p.setPen(QColor(C["text"]))
        p.drawText(r.adjusted(34, 0, -76, 0), Qt.AlignLeft | Qt.AlignVCenter, p.fontMetrics().elidedText(self.name, Qt.ElideMiddle, int(r.width() - 112)))
        if self.health is not None:
            p.setPen(QColor(theme.health_color(self.health)))
            p.drawText(r.adjusted(0, 0, -14, 0), Qt.AlignRight | Qt.AlignVCenter, f"{self.health}/100")


class FlowMap(QWidget):
    """Steps joined by wires. nodes: (key, title, value, note, done)."""
    opened = Signal(str)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(112)
        self.setMouseTracking(True)
        self.nodes: list[tuple] = []
        self.hover = -1

    def set_nodes(self, nodes):
        self.nodes = list(nodes)
        self.update()

    def _rects(self) -> list[QRectF]:
        n = max(1, len(self.nodes))
        gap = 36
        w = (self.width() - gap * (n - 1) - 4) / n
        return [QRectF(2 + i * (w + gap), 6, w, 98) for i in range(n)]

    def mouseMoveEvent(self, e):
        h = next((i for i, r in enumerate(self._rects()) if i < len(self.nodes) and r.contains(e.position())), -1)
        if h != self.hover:
            self.hover = h
            self.setCursor(Qt.PointingHandCursor if h >= 0 else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, _):
        self.hover = -1
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and 0 <= self.hover < len(self.nodes):
            self.opened.emit(self.nodes[self.hover][0])

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rs = self._rects()
        dark = theme.MODE == "dark"
        lt, mid, _dp = warm()
        for i, (a, b) in enumerate(zip(rs, rs[1:])):
            on = i < len(self.nodes) and self.nodes[i][4]
            g = QLinearGradient(a.right(), 0, b.left(), 0)
            for at, al in ((0, .9 if on else .30), (1, .35 if on else .12)):
                c = QColor(mid)
                c.setAlphaF(al)
                g.setColorAt(at, c)
            p.setPen(QPen(g, 1.6))
            p.drawLine(QPointF(a.right(), a.center().y()), QPointF(b.left(), b.center().y()))
        for i, r in enumerate(rs[:len(self.nodes)]):
            _k, title, value, note, done = self.nodes[i]
            hot = i == self.hover
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(10, 9, 8, 205 if hot else 184) if dark else QColor(255, 255, 255, 225 if hot else 170))
            p.drawRoundedRect(r, 14, 14)
            e = QColor(mid)
            e.setAlphaF(.85 if hot else .45 if done else .18)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(e, 1.2))
            p.drawRoundedRect(r.adjusted(.6, .6, -.6, -.6), 14, 14)
            for x, on in ((r.left(), i > 0), (r.right(), i < len(rs) - 1)):
                if on:
                    p.setPen(Qt.NoPen)
                    p.setBrush(lt if done else QColor(C["text3"]))
                    p.drawEllipse(QPointF(x, r.center().y()), 3.0, 3.0)
            box = r.adjusted(16, 12, -12, -8)
            for text, size, y, col, fam, w in (
                    (title, 11, 0, C["text3"], theme.MONO, QFont.Medium),
                    (value, theme.display_px(21), 19, (lt if dark else mid) if done else C["text"], theme.DISPLAY, theme.display_weight(600)),
                    (note, 12, 54, C["text2"], None, QFont.Normal)):
                f = QFont(fam or self.font().family())
                f.setPixelSize(size)
                f.setWeight(QFont.Weight(w))
                p.setFont(f)
                p.setPen(QColor(col))
                p.drawText(QRectF(box.x(), box.y() + y, box.width(), size * 1.5), Qt.AlignLeft | Qt.AlignVCenter,
                           p.fontMetrics().elidedText(text, Qt.ElideRight, int(box.width())))


class _Chart(QWidget):
    """Grows in once, picks a part on click."""
    picked = Signal(int)

    def __init__(self, items, height: int):
        super().__init__()
        self.items = list(items)
        self.sel, self.hover, self.grow = 0, -1, 1.0
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(620)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.anim.valueChanged.connect(self._step)

    def _step(self, v):
        self.grow = float(v)
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        if not e.spontaneous() and motion_enabled():
            self.anim.start()

    def at(self, pos: QPointF) -> int:
        raise NotImplementedError

    def mouseMoveEvent(self, e):
        h = self.at(e.position())
        if h != self.hover:
            self.hover = h
            self.setCursor(Qt.PointingHandCursor if h >= 0 else Qt.ArrowCursor)
            self.update()

    def leaveEvent(self, _):
        self.hover = -1
        self.update()

    def mouseReleaseEvent(self, e):
        i = self.at(e.position())
        if e.button() == Qt.LeftButton and i >= 0:
            self.sel = i
            self.update()
            self.picked.emit(i)


class Bars(_Chart):
    """items: (name, value, text), biggest first."""
    ROW = 30

    def __init__(self, items):
        super().__init__(items, max(1, len(items)) * self.ROW + 4)

    def at(self, pos):
        i = int(pos.y() // self.ROW)
        return i if 0 <= i < len(self.items) and pos.y() >= 0 else -1

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        lt, mid, _dp = warm()
        top = max([i[1] for i in self.items] or [1]) or 1
        f = QFont(self.font())
        f.setPixelSize(12)
        p.setFont(f)
        name_w = min(230.0, self.width() * .34)
        full = self.width() - name_w - 90
        for i, (name, v, text) in enumerate(self.items):
            y, on = i * self.ROW, i == self.sel
            if on or i == self.hover:
                c = QColor(mid)
                c.setAlphaF(.13 if on else .06)
                p.setPen(Qt.NoPen)
                p.setBrush(c)
                p.drawRoundedRect(QRectF(0, y + 1, self.width(), self.ROW - 2), 8, 8)
            p.setPen(QColor(C["text"] if on else C["text2"]))
            p.drawText(QRectF(10, y, name_w - 16, self.ROW), Qt.AlignLeft | Qt.AlignVCenter, p.fontMetrics().elidedText(str(name), Qt.ElideMiddle, int(name_w - 18)))
            w = max(4.0, full * v / top * self.grow)
            g = QLinearGradient(name_w, 0, name_w + max(40.0, w), 0)
            a, b = QColor(mid), QColor(lt)
            a.setAlphaF(.95 if on else .55)
            b.setAlphaF(1.0 if on else .70)
            g.setColorAt(0, a)
            g.setColorAt(1, b)
            p.setPen(Qt.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(QRectF(name_w, y + self.ROW / 2 - 4, w, 8), 4, 4)
            p.setPen(QColor(C["text"] if on else C["text3"]))
            p.drawText(QRectF(self.width() - 84, y, 76, self.ROW), Qt.AlignRight | Qt.AlignVCenter, text)


class Donut(_Chart):
    """items: (name, value, text, colour). centre: (figure, words) while nothing is under the pointer."""

    def __init__(self, items, centre: tuple[str, str] = ("", ""), height: int = 260):
        super().__init__(items, height)
        self.centre = centre
        self.sel = -1

    def _geo(self) -> tuple[QPointF, float]:
        return QPointF(self.width() / 2, self.height() / 2), min(self.width(), self.height()) / 2 - 14

    def _spans(self) -> list[tuple[float, float]]:
        total, at, out = sum(i[1] for i in self.items) or 1, 0.0, []
        for i in self.items:
            out.append((at, i[1] / total))
            at += i[1] / total
        return out

    def at(self, pos):
        c, r = self._geo()
        d = pos - c
        if not r - 34 < math.hypot(d.x(), d.y()) < r + 8:
            return -1
        k = (math.atan2(d.x(), -d.y()) / (2 * math.pi)) % 1.0
        return next((i for i, (a, w) in enumerate(self._spans()) if a <= k < a + w), -1)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c, r = self._geo()
        gap = 2.2 if len(self.items) > 1 else 0
        show = self.hover if self.hover >= 0 else self.sel
        for i, (a, w) in enumerate(self._spans()):
            q = QColor(self.items[i][3])
            q.setAlphaF(1.0 if show in (-1, i) else .38)
            thick = 24.0 if i == show else 19.0
            p.setPen(QPen(q, thick, Qt.SolidLine, Qt.FlatCap))
            k = r - 12
            p.drawArc(QRectF(c.x() - k, c.y() - k, 2 * k, 2 * k), round((90 - (a * 360 * self.grow) - gap / 2) * 16), -round(max(.6, w * 360 * self.grow - gap) * 16))
        name, big = (self.items[show][0], self.items[show][2]) if show >= 0 else (self.centre[1], self.centre[0])
        inner = 2 * (r - 34)
        f = QFont(theme.DISPLAY)
        f.setWeight(theme.display_weight(600))
        px = theme.display_px(27)
        f.setPixelSize(px)
        while px > 14 and QFontMetricsF(f).horizontalAdvance(big) > inner * .86:
            px -= 1
            f.setPixelSize(px)
        p.setFont(f)
        p.setPen(QColor(C["text"]))
        p.drawText(QRectF(c.x() - inner / 2, c.y() - 26, inner, 32), Qt.AlignCenter, big)
        g = QFont(self.font())
        g.setPixelSize(12)
        p.setFont(g)
        p.setPen(QColor(C["text3"]))
        p.drawText(QRectF(c.x() - inner / 2, c.y() + 8, inner, 20), Qt.AlignCenter, p.fontMetrics().elidedText(name, Qt.ElideRight, int(inner * .84)))


class FontTile(QWidget):
    """A heading face to choose, shown in itself."""
    clicked = Signal()

    def __init__(self, name: str, about: str, on: bool):
        super().__init__()
        self.name, self.about, self.on = name, about, on
        self.setFixedHeight(92)
        self.setMinimumWidth(104)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(f"{name}: {about}")

    def enterEvent(self, _):
        self.update()

    def leaveEvent(self, _):
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        c = QColor(warm()[1])
        c.setAlphaF(.95 if self.on else .55 if self.underMouse() else .22)
        p.setPen(QPen(c, 1.6 if self.on else 1))
        p.setBrush(QColor(255, 225, 180, 26 if self.on or self.underMouse() else 10))
        p.drawRoundedRect(r, 13, 13)
        k = theme.DISPLAY_FONTS[self.name][0]
        f = QFont(self.name)
        f.setPixelSize(round(23 * k))
        f.setWeight(theme.display_weight(600, self.name))
        p.setFont(f)
        p.setPen(QColor(C["text"]))
        p.drawText(r.adjusted(14, 12, -8, -40), Qt.AlignLeft | Qt.AlignVCenter, p.fontMetrics().elidedText(self.name, Qt.ElideRight, int(r.width() - 22)))
        g = QFont(self.font())
        g.setPixelSize(12)
        p.setFont(g)
        p.setPen(QColor(C["text3"]))
        p.drawText(r.adjusted(14, 52, -8, -12), Qt.AlignLeft | Qt.AlignVCenter, self.about)
