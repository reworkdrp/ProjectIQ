"""Interactive 3D without a graphics driver: real perspective, drawn with the normal painter, so it works on every PC and
costs nothing while it isn't moving. Drag to turn, tap to select.

Towers   what weighs most in a scene, as gold towers (Analyse)
Ring     what fills the space, as a raised ring (Space Saver)
HomeStage  the golden gyroscope: turns with the pointer, spins with a drag, sparks rise around it (Command Centre)
FlowMap  the way through a project, step to step, with light running along the wires (Command Centre)
"""
from __future__ import annotations

import math
import random
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import theme
from .fx import warm
from .motion import motion_enabled
from .theme import C


def shade(c: QColor, k: float) -> QColor:
    """k < 1 darker, > 1 lighter."""
    if k <= 1:                                              # shadows of gold are warm brown, not grey-green
        k = max(0.0, k)
        return QColor(*(int(v * k + d * (1 - k)) for v, d in zip((c.red(), c.green() * (.72 + .28 * k), c.blue() * (.55 + .45 * k)),
                                                                (26, 12, 6))))
    k -= 1
    return QColor(*(int(v + (255 - v) * min(1, k)) for v in (c.red(), c.green(), c.blue())))


class Scene3D(QWidget):
    picked = Signal(int)

    def __init__(self, height: int = 320):
        super().__init__()
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setCursor(Qt.OpenHandCursor)
        self.yaw, self.pitch, self.vel = -.62, .62, 0.0
        self.dist, self.zoom = 7.0, 1.0
        self.sel, self.hover = 0, -1
        self.grow = 1.0
        self._shapes: list[tuple[int, QPainterPath]] = []
        self._press = None
        self._drag = False
        self._used = False                                  # hides the hint after the first drag
        self._t = QTimer(self)
        self._t.setInterval(16)
        self._t.timeout.connect(self._tick)
        self._lift: dict[int, float] = {}

    # -------------------------------------------------------------- movement
    def showEvent(self, e):
        super().showEvent(e)
        if not e.spontaneous() and motion_enabled():
            self.grow, self._at = 0.0, time.monotonic()
            self._t.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._t.stop()

    def _tick(self):
        busy = False
        if self.grow < 1:
            self.grow = min(1.0, (time.monotonic() - self._at) / .95)
            busy = True
        if abs(self.vel) > .0006 and self._press is None:
            self.yaw += self.vel
            self.vel *= .94
            busy = True
        for i in range(len(getattr(self, "items", []))):
            want, now = (1.0 if i == self.sel else .45 if i == self.hover else 0.0), self._lift.get(i, 0.0)
            if abs(want - now) > .01:
                self._lift[i] = now + (want - now) * .2
                busy = True
        self.update()
        if not busy and self._press is None:
            self._t.stop()

    def _wake(self):
        if not motion_enabled():
            for i in range(len(getattr(self, "items", []))):
                self._lift[i] = 1.0 if i == self.sel else 0.0
            self.update()
        elif not self._t.isActive():
            self._t.start()

    def select(self, i: int):
        self.sel = i
        self.picked.emit(i)
        self._wake()

    # -------------------------------------------------------------- camera
    def project(self, pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """World (x right, y up, z towards you) → screen points and distance from the camera."""
        cy, sy, cp, sp = math.cos(self.yaw), math.sin(self.yaw), math.cos(self.pitch), math.sin(self.pitch)
        x, y, z = pts[..., 0], pts[..., 1], pts[..., 2]
        x, z = x * cy + z * sy, z * cy - x * sy
        y, z = y * cp - z * sp, z * cp + y * sp
        d = self.dist - z
        s = min(self.width() * .62, self.height()) * 1.18 * self.zoom / d * (self.dist / 7)
        return np.stack([self.width() / 2 + x * s, self.height() * self.mid - y * s], -1), d

    mid = .60

    @staticmethod
    def poly(a) -> QPolygonF:
        return QPolygonF([QPointF(float(x), float(y)) for x, y in a])

    def at(self, pos: QPointF) -> int:
        for i, path in reversed(self._shapes):
            if path.contains(pos):
                return i
        return -1

    # -------------------------------------------------------------- mouse
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press, self._drag, self.vel = e.position(), False, 0.0
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._press is not None:
            d = e.position() - self._press
            if self._drag or d.manhattanLength() > 5:
                self._drag = self._used = True
                self.vel = d.x() * .0085
                self.yaw += self.vel
                self.pitch = min(1.25, max(.22, self.pitch + d.y() * .006))
                self._press = e.position()
                self.update()
        else:
            h = self.at(e.position())
            if h != self.hover:
                self.hover = h
                self.setCursor(Qt.PointingHandCursor if h >= 0 else Qt.OpenHandCursor)
                self._wake()

    def mouseReleaseEvent(self, e):
        if self._press is None:
            return
        self._press = None
        self.setCursor(Qt.OpenHandCursor)
        if not self._drag:
            i = self.at(e.position())
            if i >= 0:
                self.select(i)
        self._wake()

    def leaveEvent(self, _):
        self.hover = -1
        self._wake()

    # -------------------------------------------------------------- shared drawing
    def _floor(self, p: QPainter, r: float, y: float = 0.0):
        a = np.linspace(0, 2 * math.pi, 49)
        ring = lambda k: self.project(np.stack([np.cos(a) * k, np.full(49, y), np.sin(a) * k], -1))[0]  # noqa: E731
        lt, mid, _ = warm()
        c = self.project(np.array([[0, y, 0]]))[0][0]
        big = ring(r * 1.25)
        g = QRadialGradient(QPointF(*c), float(np.ptp(big[:, 0]) / 2))
        for at, al in ((0, .20), (.45, .09), (1, 0)):
            q = QColor(mid)
            q.setAlphaF(al)
            g.setColorAt(at, q)
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawPolygon(self.poly(big))
        p.setBrush(Qt.NoBrush)
        for k, al in ((1.0, .28), (1.12, .12)):
            q = QColor(lt)
            q.setAlphaF(al)
            p.setPen(QPen(q, 1))
            p.drawPolygon(self.poly(ring(r * k)))

    def _hint(self, p: QPainter):
        if not self._used:
            p.setPen(QColor(C["text3"]))
            f = QFont(self.font())
            f.setPixelSize(11)
            p.setFont(f)
            p.drawText(QRectF(4, self.height() - 20, 300, 18), Qt.AlignLeft | Qt.AlignVCenter, "Drag to turn  ·  tap to select")

    def _tag(self, p: QPainter, at: QPointF, text: str, strong: bool):
        f = QFont(self.font())
        f.setPixelSize(12 if strong else 11)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        w = p.fontMetrics().horizontalAdvance(text) + 18
        r = QRectF(min(max(2, at.x() - w / 2), self.width() - w - 2), max(2, at.y() - 32), w, 24)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(8, 6, 4, 210) if theme.MODE == "dark" else QColor(255, 255, 255, 235))
        p.drawRoundedRect(r, 12, 12)
        p.setPen(warm()[0] if strong and theme.MODE == "dark" else QColor(C["text"]))
        p.drawText(r, Qt.AlignCenter, text)


def ease(t: float) -> float:
    return 1 - (1 - min(1.0, max(0.0, t))) ** 4


class Towers(Scene3D):
    """items: (name, value, text). Height is the share of the largest (square root, so small ones still show)."""

    def __init__(self, items, height: int = 330):
        super().__init__(height)
        self.items = list(items)[:16]
        self.pitch, self.mid, self.zoom = .52, .66, 1.32
        self._wake()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        n = len(self.items)
        if not n:
            return
        side = math.ceil(math.sqrt(n))
        rows = math.ceil(n / side)
        step = 3.3 / max(side, 2)
        b = step * .36
        self._floor(p, 2.35)
        top = max(v for _, v, _ in self.items) or 1
        lt, mid, dp = warm()
        # the largest in the middle, smaller ones around it
        cells = sorted(((c, r) for r in range(rows) for c in range(side)),
                       key=lambda q: (q[0] - (side - 1) / 2) ** 2 + (q[1] - (rows - 1) / 2) ** 2)
        boxes = []
        for i, (_n, v, _t) in enumerate(self.items):
            c, r = cells[i]
            x, z = (c - (side - 1) / 2) * step, (r - (rows - 1) / 2) * step
            h = .10 + 1.75 * math.sqrt(max(0, v) / top)
            h *= ease(self.grow * 1.6 - .6 * i / n) if self.grow < 1 else 1
            boxes.append((i, x, z, max(.02, h), float(self.project(np.array([[x, 0, z]]))[1][0])))
        self._shapes = []
        tags = []
        for i, x, z, h, _d in sorted(boxes, key=lambda q: -q[4]):
            k = self._lift.get(i, 0.0)
            w = b * (1 + .06 * k)
            y0 = .10 * k
            v = np.array([[x + sx * w, y, z + sz * w] for y in (y0, y0 + h) for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
            s, _ = self.project(v)
            t = i / max(1, n - 1)
            col = QColor(int(lt.red() + (dp.red() - lt.red()) * t), int(lt.green() + (dp.green() - lt.green()) * t),
                         int(lt.blue() + (dp.blue() - lt.blue()) * t))
            path = QPainterPath()
            path.setFillRule(Qt.WindingFill)
            for a, c, kk in ((0, 1, .50), (1, 2, .74), (2, 3, .60), (3, 0, .42)):
                q = s[[a, c, c + 4, a + 4]]
                area = np.dot(q[:, 0], np.roll(q[:, 1], -1)) - np.dot(q[:, 1], np.roll(q[:, 0], -1))
                if area <= 0:                                # facing away
                    continue
                g = QLinearGradient(QPointF(*q[3]), QPointF(*q[0]))
                g.setColorAt(0, shade(col, kk + .16 * k))
                g.setColorAt(1, shade(col, kk * .34))
                p.setPen(QPen(shade(col, kk * .8), .7))
                p.setBrush(g)
                p.drawPolygon(self.poly(q))
                path.addPolygon(self.poly(q))
                path.closeSubpath()
            q = s[4:8]
            g = QLinearGradient(QPointF(*q[0]), QPointF(*q[2]))
            g.setColorAt(0, shade(col, 1.18 + .2 * k))
            g.setColorAt(1, shade(col, .92 + .2 * k))
            p.setPen(QPen(shade(col, 1.35), 1))
            p.setBrush(g)
            p.drawPolygon(self.poly(q))
            path.addPolygon(self.poly(q))
            path.closeSubpath()
            self._shapes.append((i, path))
            if i == (self.hover if self.hover >= 0 else self.sel):
                tags.append((i, QPointF(float(q[:, 0].mean()), float(q[:, 1].min()))))
        for i, at in tags:
            self._tag(p, at, f"{self.items[i][0]}  ·  {self.items[i][2]}", i == self.sel)
        self._hint(p)


class Ring(Scene3D):
    """items: (name, value, text, colour). A raised ring; the selected part lifts out."""

    def __init__(self, items, centre: tuple[str, str] = ("", ""), height: int = 320):
        super().__init__(height)
        self.items = [i for i in items if i[1] > 0][:12]
        self.centre = centre
        self.pitch, self.mid, self.yaw, self.zoom = .80, .52, .3, 1.12
        self.gone: set[int] = set()
        self._boom = None
        self._bits: list = []
        self._wake()

    def burst(self, which) -> bool:
        """Parts that were cleared fly off in pieces. False when there's nothing to show."""
        self.gone = {i for i in which if 0 <= i < len(self.items)}
        if not self.gone or not motion_enabled() or not self.isVisible():
            return False
        rnd = random.Random(3)
        self._boom = time.monotonic()
        self._bits = [(rnd.choice(sorted(self.gone)), rnd.random(), rnd.random(), rnd.uniform(.5, 1.6), rnd.uniform(-1, 1), rnd.uniform(.03, .085))
                      for _ in range(260)]
        self._t.start()
        return True

    def _tick(self):
        super()._tick()
        if self._boom is not None and not self._t.isActive():
            self._t.start()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        total = sum(i[1] for i in self.items)
        if not total:
            return
        self._floor(p, 2.15, -.25)
        r0, r1, th = 1.12, 1.95, .34
        full = 2 * math.pi * (ease(self.grow) if self.grow < 1 else 1)
        gap = .035 if len(self.items) > 1 else 0
        # parts too thin to see still get a sliver
        share = np.array([max(i[1] / total, .012) for i in self.items])
        share /= share.sum()
        slices, a = [], -math.pi / 2
        mids = {}
        for i, sh in enumerate(share):
            a1 = a + sh * full
            lo, hi = a + gap / 2, max(a + gap / 2 + .004, a1 - gap / 2)
            m = max(1, int((hi - lo) / .09))
            e = np.linspace(lo, hi, m + 1)
            mids[i] = (lo + hi) / 2
            for j in range(m):
                slices.append((i, e[j], e[j + 1], j == 0, j == m - 1, mids[i]))
            a = a1
        depth = lambda s: float(self.project(np.array([[math.cos((s[1] + s[2]) / 2) * 1.5, 0,          # noqa: E731
                                                       math.sin((s[1] + s[2]) / 2) * 1.5]]))[1][0])
        shapes: dict[int, QPainterPath] = {}
        for i, b0, b1, first, last, am in sorted(slices, key=lambda s: -depth(s)):
            k = self._lift.get(i, 0.0)
            boom = min(1.0, (time.monotonic() - self._boom) / 1.1) if self._boom is not None and i in self.gone else 0.0
            if boom > .30:
                continue                                    # now it's pieces
            k += boom * 4
            ox, oz, oy = math.cos(am) * .16 * k, math.sin(am) * .16 * k, .22 * k
            col = QColor(self.items[i][3])
            P = lambda r, an, y: (math.cos(an) * r + ox, y + oy, math.sin(an) * r + oz)               # noqa: E731
            faces = [([P(r0, b1, 0), P(r0, b0, 0), P(r0, b0, th), P(r0, b1, th)], .40),
                     ([P(r1, b0, 0), P(r1, b1, 0), P(r1, b1, th), P(r1, b0, th)], .62)]
            if first:
                faces.append(([P(r0, b0, 0), P(r1, b0, 0), P(r1, b0, th), P(r0, b0, th)], .5))
            if last:
                faces.append(([P(r1, b1, 0), P(r0, b1, 0), P(r0, b1, th), P(r1, b1, th)], .5))
            faces.append(([P(r0, b0, th), P(r1, b0, th), P(r1, b1, th), P(r0, b1, th)], 1.0 + .22 * k))
            for f, kk in faces:
                q, _ = self.project(np.array(f))
                area = np.dot(q[:, 0], np.roll(q[:, 1], -1)) - np.dot(q[:, 1], np.roll(q[:, 0], -1))
                top = kk >= 1
                if not top and area <= 0:
                    continue
                c = shade(col, kk)
                p.setPen(QPen(c, .8))                       # the same colour closes the seams between slices
                p.setBrush(c)
                pg = self.poly(q)
                p.drawPolygon(pg)
                shapes.setdefault(i, QPainterPath()).addPolygon(pg)
        for s in shapes.values():
            s.setFillRule(Qt.WindingFill)
        self._shapes = list(shapes.items())
        if self._boom is not None:
            u = min(1.0, (time.monotonic() - self._boom) / 1.1)
            g = max(0.0, (u - .18) / .82)
            if g > 0:
                p.setPen(Qt.NoPen)
                edge = np.concatenate([[0], np.cumsum(share)])
                for i, a, rr_, sp, sd, sz in self._bits:
                    an = -math.pi / 2 + (edge[i] + (edge[i + 1] - edge[i]) * a) * 2 * math.pi + sd * g * .5
                    rad = r0 + (r1 - r0) * rr_ + sp * g * 1.5
                    y = th * a + sp * g * 1.5 - 1.7 * g * g
                    q, d = self.project(np.array([[math.cos(an) * rad, y, math.sin(an) * rad]]))
                    s = sz * (1 - g * .6) * 520 / float(d[0])
                    col = QColor(self.items[i][3]).lighter(100 + int(40 * rr_))
                    col.setAlphaF(max(0.0, 1 - g) ** .7)
                    p.setBrush(col)
                    p.save()
                    p.translate(QPointF(*q[0]))
                    p.rotate(sd * 420 * g + a * 90)
                    p.drawRect(QRectF(-s / 2, -s / 2, s, s))
                    p.restore()
            if u >= 1:
                self._boom = None
        c = self.project(np.array([[0, .1, 0]]))[0][0]
        for text, size, dy, col, w in ((self.centre[0], theme.display_px(22), -10, C["text"], QFont.DemiBold), (self.centre[1], 11, 14, C["text3"],
                                                                                         QFont.Medium)):
            f = QFont(theme.DISPLAY if size > 15 else self.font().family())
            f.setPixelSize(size)
            f.setWeight(w)
            p.setFont(f)
            p.setPen(QColor(col))
            p.drawText(QRectF(c[0] - 120, c[1] + dy - 18, 240, 36), Qt.AlignCenter, text)
        for i in (self.hover if self.hover >= 0 else self.sel,):
            if 0 <= i < len(self.items) and i in mids:
                k = self._lift.get(i, 0.0)
                q = self.project(np.array([[math.cos(mids[i]) * 2.0, th + .3 * k, math.sin(mids[i]) * 2.0]]))[0][0]
                self._tag(p, QPointF(*q), f"{self.items[i][0]}  ·  {self.items[i][2]}", i == self.sel)
        self._hint(p)


class HomeStage(QWidget):
    """The home page's stage: the golden gyroscope in live 3D (gyro3d), four small sculptures circling it, sparks, and what
    ProjectIQ does in four lines, one for each sculpture. It leans towards the pointer, spins with a drag, turns as the page
    scrolls; a click on a sculpture brings up its line. Without live 3D: a Blender-rendered loop.
    lines: (key, first words, last words in bold, text, button). LINE_OF: sculpture → line."""
    LINE_OF = (0, 2, 1, 3)
    APPS = ("blender", "resolve", "aftereffects", "unreal")
    chosen = Signal(str)                                    # a project in the list was clicked
    opened = Signal(str)
    EVERY = 7.0                                             # seconds a line stays

    def __init__(self, lines):
        super().__init__()
        self.setFixedHeight(456)
        self.setMouseTracking(True)
        self.setCursor(Qt.OpenHandCursor)
        self.lines = lines
        self.k = 0
        self._since = time.monotonic()
        self._spin, self._v, self._drag = 0.0, 0.0, None
        self._tilt = self._want = 0.0
        self._t0 = self._last = time.monotonic()
        self._hero = None
        self.gyro = None
        self._tried = False
        self._im, self._spots = None, []
        self._scale, self._cost = 1.0, []
        self.mx = self.my = self._mx = self._my = 0.0
        self.turn, self._tv, self._clock = 0.0, 0.0, 0.0
        self._lift = [0.0] * 4
        self._extra = [0.0] * 4
        self.running: set[str] = set()                       # apps open right now: their sculptures glow and spin faster
        self.focus = -1                                      # the sculpture whose projects are listed
        self._rows: list[tuple[str, str, str]] = []
        self._row = -1
        self._over = -1
        self._press = None
        self._sbar = None
        self._aim = 0.0                                      # how far to turn to bring a sculpture to the front
        rnd = random.Random(7)
        self._sparks = [[rnd.random(), rnd.random(), rnd.uniform(.05, .16), rnd.uniform(.5, 2), rnd.random() * 6.28,
                         rnd.random() < .7] for _ in range(54)]
        self._t = QTimer(self)
        self._t.setTimerType(Qt.PreciseTimer)
        self._t.setInterval(40)
        self._t.timeout.connect(self._tick)
        self._hot = False

    # -------------------------------------------------------------- movement
    def showEvent(self, e):
        super().showEvent(e)
        self._since = time.monotonic()
        self._t.start()
        if self._sbar is None:                               # the page's scrolling turns the rings
            from PySide6.QtWidgets import QScrollArea
            w = self.parentWidget()
            while w is not None and not isinstance(w, QScrollArea):
                w = w.parentWidget()
            if w is not None:
                self._sbar = w.verticalScrollBar()
                self._sat = self._sbar.value()
                self._sbar.valueChanged.connect(self._scrolled)

    def _scrolled(self, v):
        self.turn += (v - self._sat) * .0035
        self._sat = v

    def hideEvent(self, e):
        super().hideEvent(e)
        self._t.stop()

    def _tick(self):
        now = time.monotonic()
        dt, self._last = min(.1, now - self._last), now
        if not motion_enabled() or not self.window().isActiveWindow() or self.visibleRegion().isEmpty():
            self._since += dt
            return
        self._clock += dt
        self._mx += (self.mx - self._mx) * .09
        self._my += (self.my - self._my) * .09
        for i in range(4):
            live = self.APPS[i] in self.running
            self._extra[i] += dt * 1.9 * live
            want = 1.0 if i in (self._over, self.focus) else .8 if live else .7 if self.LINE_OF[i] == self.k else 0.0
            self._lift[i] += (want - self._lift[i]) * .14
        if self._drag is None:
            step = self._aim * .055
            self._aim -= step
            self.turn += self._tv + step
            self._tv *= .95
            self._spin += self._v + dt * 9                   # slow turn, plus whatever a drag left behind
            self._v *= .93
        self._tilt += (self._want - self._tilt) * .10
        for s in self._sparks:
            s[1] -= s[2] * dt * (1 + min(4, abs(self._v)))
            if s[1] < -.05:
                s[0], s[1] = random.random(), 1.05
        if now - self._since > self.EVERY and not self._hot and self.focus < 0:
            self.show_line(self.k + 1)
        self._render()
        self.update()

    def _render(self):
        """One picture from the graphics card. A slow one gets fewer pixels, then the ready-made pictures."""
        if not self._tried:
            self._tried = True
            from .gyro3d import shared
            self.gyro = shared()
            if self.gyro is not None and self.gyro.slow:
                self.gyro = None                                 # no graphics card: the ready-made pictures
        if self.gyro is None:
            return
        from PySide6.QtCore import QSize
        k = self.devicePixelRatioF() * self._scale
        t = time.perf_counter()
        try:
            self._im, spots = self.gyro.render(QSize(int(self.PW * k), int(self.height() * k)), self._clock + 4, self.turn, self._mx,
                                               self._my, self._over, self._lift, self._extra)
        except Exception:                                    # noqa: BLE001
            self.gyro, self._im, self._spots = None, None, []
            return
        self._spots = [(QPointF(p.x() / k, p.y() / k), r / k, z) for p, r, z in spots]
        self._cost.append(time.perf_counter() - t)
        if len(self._cost) >= 20:
            c, self._cost = sorted(self._cost)[10], []
            if c > .024:
                if self.gyro.quality:
                    self.gyro.quality = 0                    # shadows go first
                elif self._scale > .6:
                    self._scale *= .75
                elif c > .045:
                    self.gyro, self._im, self._spots = None, None, []

    PW = 700                                                 # width of the 3D picture

    def _left(self) -> float:
        return self.width() - self.PW + 50.0

    def _at(self, pos) -> int:
        """The sculpture under the pointer, nearest first."""
        q = pos - QPointF(self._left(), 0)
        hit = [(z, i) for i, (p, r, z) in enumerate(self._spots) if math.hypot(q.x() - p.x(), q.y() - p.y()) < r]
        return max(hit)[1] if hit else -1

    def show_projects(self, i: int):
        """The latest projects of the app this sculpture stands for."""
        self.show_line(self.LINE_OF[i])
        self.focus = i
        from ..core.db import get_db
        import os
        rows = get_db().query("SELECT name, path, last_health FROM projects WHERE app=? ORDER BY COALESCE(last_opened, added_at) DESC "
                              "LIMIT 12", (self.APPS[i],))
        self._rows = [(r["name"], r["path"], f"{r['last_health']} / 100" if r["last_health"] is not None else "") for r in rows
                      if "://" in r["path"] or os.path.exists(r["path"])][:3]
        self.update()

    def _row_at(self, pos) -> int:
        if self.focus < 0:
            return -1
        return next((i for i in range(len(self._rows)) if self._row_rect(i).contains(pos)), -1)

    @staticmethod
    def _row_rect(i: int) -> QRectF:
        return QRectF(30, 206 + i * 38, 400, 33)

    def show_line(self, k: int):
        self.focus = -1
        self.k = k % len(self.lines)
        self._since = time.monotonic()
        if self.gyro is not None and self.k in self.LINE_OF:   # its sculpture swings round to the front, right of centre
            from .gyro3d import ORBIT
            _n, _r, v, a0 = ORBIT[self.LINE_OF.index(self.k)]
            now = a0 + (self._clock + 4) * v * .55 + self.turn * .8
            self._aim = ((.80 - now + math.pi) % (2 * math.pi) - math.pi) / .8
        self.update()

    # -------------------------------------------------------------- mouse
    def _button(self) -> QRectF:
        return QRectF(30, 330, 188, 44)

    def _dash(self, i: int) -> QRectF:
        return QRectF(8, 128 + i * 54, 14, 44)

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        r = self._row_at(e.position())
        if r >= 0:
            self.chosen.emit(self._rows[r][1])
            return
        if self._button().contains(e.position()):
            self.opened.emit("analyse" if self.focus >= 0 else self.lines[self.k][0])
            return
        for i in range(len(self.lines)):
            if self._dash(i).adjusted(-6, -3, 8, 3).contains(e.position()):
                self.show_line(i)
                return
        self._press = e.position()
        self._drag, self._v, self._tv, self._aim = e.position().x(), 0.0, 0.0, 0.0
        self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        x = e.position().x()
        self.mx, self.my = x / max(1, self.width()) * 2 - 1, e.position().y() / self.height() * 2 - 1
        self._want = (x / max(1, self.width()) - .5) * 9
        if self._drag is not None:
            self._v = (x - self._drag) * .16
            self._spin += self._v
            self._tv = (x - self._drag) * .0075
            self.turn += self._tv
            self._drag = x
            return
        hot = self._button().contains(e.position())
        self._over = self._at(e.position())
        self._row = self._row_at(e.position())
        self.setCursor(Qt.PointingHandCursor if hot or x < 26 or self._over >= 0 or self._row >= 0 else Qt.OpenHandCursor)
        if hot != self._hot:
            self._hot = hot
            self.update()

    def mouseReleaseEvent(self, e):
        if self._press is not None and (e.position() - self._press).manhattanLength() < 5:
            i = self._at(e.position())
            if i >= 0:
                self.show_projects(i)
        self._drag = self._press = None
        self.setCursor(Qt.OpenHandCursor)

    def leaveEvent(self, _):
        self._want, self._hot, self._over = 0.0, False, -1
        self.mx = self.my = 0.0

    # -------------------------------------------------------------- drawing
    def frame(self) -> int:
        n = len(self._hero.frames) if self._hero else 1
        return int(self._spin + self._tilt) % n

    def paintEvent(self, _):
        if self._im is None and not self._tried:
            self._render()
        if self._im is None and self._hero is None:
            from .cinema import Hero
            self._hero = Hero("core")
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        W, H = self.width(), self.height()
        dark = theme.MODE == "dark"
        size = 430.0
        cx, cy = self._left() + self.PW / 2, H * .50
        lt, mid, dp = warm()
        glow = QRadialGradient(QPointF(cx, cy), H / 2)
        for at, al in ((0, .34), (.45, .13), (1, 0)):
            c = QColor(mid)
            c.setAlphaF(al * (1 if dark else .5))
            glow.setColorAt(at, c)
        p.fillRect(QRectF(cx - H / 2, 0, H, H), glow)
        now = time.monotonic() - self._t0
        def sparks(front):                                                                         # noqa: E306
            for x, y, v, w, ph, gold in self._sparks:
                if (ph > 3.14) != front:
                    continue
                px = cx + (x - .5) * size * 1.35 + math.sin(now * w + ph) * 9
                py = y * H
                fade = min(1.0, y * 3, (1.05 - y) * 5)
                c = QColor(lt if gold else dp)
                c.setAlphaF(max(0.0, min(1.0, fade * (.35 + .5 * v / .16))))
                p.setPen(Qt.NoPen)
                r = .9 + 7 * v * (1.35 if front else .8)
                p.setBrush(c)
                p.drawEllipse(QPointF(px, py), r, r)
        sparks(False)
        if self._im is not None:
            p.drawImage(QRectF(self._left(), 0, self.PW, H), self._im)
        elif self._hero:
            p.drawImage(QRectF(cx - size / 2, cy - size / 2 + self._tilt * .4, size, size), self._hero.frames[self.frame()])
        sparks(True)
        if self._spots:
            from .gyro3d import ORBIT
            f0 = QFont(self.font())
            f0.setPixelSize(11)
            f0.setWeight(QFont.DemiBold)
            p.setFont(f0)
            for i, (q, rad, z) in enumerate(self._spots):
                on = i == self._over or self.LINE_OF[i] == self.k
                if z < -1.2 and i != self._over:             # behind the rings: no label
                    continue
                tw = p.fontMetrics().horizontalAdvance(ORBIT[i][0]) + 20
                b = QRectF(self._left() + q.x() - tw / 2, min(H - 24, q.y() + rad * .95), tw, 21)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(248, 237, 220, 240) if on else QColor(10, 7, 5, 150))
                p.drawRoundedRect(b, 10.5, 10.5)
                p.setPen(QColor("#1A1108") if on else QColor(244, 236, 225, 200))
                p.drawText(b, Qt.AlignCenter, ORBIT[i][0])
        # the line: letters rise in one after another
        t = time.monotonic() - self._since if motion_enabled() else 9.0
        _key, head, last, text, action = self.lines[self.k]
        listing = self.focus >= 0
        if listing:
            from ..core.activity import APP_LABELS
            from .gyro3d import ORBIT
            head, last, action = "", ORBIT[self.focus][0], "Analyse another"
            text = "" if self._rows else f"No {APP_LABELS[self.APPS[self.focus]]} projects yet. Analyse one and it appears here."
            sub = f"Your latest {APP_LABELS[self.APPS[self.focus]]} projects" + ("  ·  open now" if self.APPS[self.focus] in self.running else "")
        f = QFont(theme.DISPLAY)
        f.setPixelSize(theme.display_px(64 if W > 1000 else 50))
        f.setWeight(QFont.Light)
        fi = QFont(f)
        fi.setWeight(QFont.DemiBold)
        for ff in (f, fi):                                 # spacing also turns joined letters (tt, fi) off: each one is drawn alone
            ff.setLetterSpacing(QFont.AbsoluteSpacing, -.6)
        n = 0
        from PySide6.QtGui import QFontMetricsF
        from .fx import warm_gradient
        for row, (words, font) in enumerate(((head, f), (last, fi))):
            m = QFontMetricsF(font)
            y = 168 + row * 74 - (112 if listing else 0)
            fill = warm_gradient(30, 30 + m.horizontalAdvance(words)) if row else QColor(C["text"])
            for i, ch in enumerate(words):
                a = ease((t - n * .028) / .8)
                n += 1
                if a <= 0 or ch == " ":
                    continue
                path = QPainterPath()
                path.setFillRule(Qt.WindingFill)
                path.addText(30 + m.horizontalAdvance(words[:i]), y + (1 - a) * 34, font, ch)
                p.setOpacity(a)
                p.fillPath(path, fill)
        a = ease((t - .35) / .8)
        p.setOpacity(a)
        g = QFont(self.font())
        g.setPixelSize(14)
        p.setFont(g)
        p.setPen(QColor(C["text2"]))
        p.drawText(QRectF(31, 268 + (1 - a) * 12, max(260, min(400, self._left() - 10)), 56), Qt.TextWordWrap | Qt.AlignLeft, text)
        if listing:
            p.setPen(QColor(C["text2"]))
            p.drawText(QRectF(31, 158, 420, 26), Qt.AlignLeft | Qt.AlignVCenter, sub)
            for i, (name, _path, health) in enumerate(self._rows):
                r = self._row_rect(i)
                p.setPen(QPen(QColor(248, 220, 170, 150 if i == self._row else 50), 1))
                p.setBrush(QColor(10, 7, 5, 175) if i != self._row else QColor(70, 46, 22, 200))
                p.drawRoundedRect(r, 11, 11)
                p.setPen(QColor(244, 236, 225))
                p.drawText(r.adjusted(14, 0, -90, 0), Qt.AlignLeft | Qt.AlignVCenter,
                           p.fontMetrics().elidedText(name, Qt.ElideMiddle, int(r.width() - 110)))
                p.setPen(QColor(lt))
                p.drawText(r.adjusted(0, 0, -14, 0), Qt.AlignRight | Qt.AlignVCenter, health)
        p.setOpacity(1)
        b = self._button().translated(0, -2 if self._hot else 0)
        grad = QLinearGradient(b.topLeft(), b.bottomLeft())
        grad.setColorAt(0, lt)
        grad.setColorAt(1, mid)
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(b, 22, 22)
        g.setWeight(QFont.DemiBold)
        p.setFont(g)
        p.setPen(QColor("#1A1108"))
        p.drawText(b, Qt.AlignCenter, action)
        for i in range(len(self.lines)):                     # how far along each line is
            r = self._dash(i)
            bar = QRectF(r.x() + 5, r.y(), 2.4, r.height())
            q = QColor(C["text"])
            q.setAlphaF(.18)
            p.setPen(Qt.NoPen)
            p.setBrush(q)
            p.drawRoundedRect(bar, 1.2, 1.2)
            k = 1.0 if i < self.k else min(1.0, t / self.EVERY) if i == self.k else 0.0
            if k:
                p.setBrush(lt if dark else mid)
                p.drawRoundedRect(QRectF(bar.x(), bar.y(), bar.width(), bar.height() * k), 1.2, 1.2)


class FlowMap(QWidget):
    """Steps joined by wires with light running along them. nodes: (key, title, value, note, done)."""
    opened = Signal(str)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(128)
        self.setMouseTracking(True)
        self.nodes: list[tuple] = []
        self.hover = -1
        self._t = QTimer(self)
        self._t.setInterval(50)
        self._t.timeout.connect(self._tick)
        self._phase = 0.0

    def set_nodes(self, nodes):
        self.nodes = list(nodes)
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        self._t.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._t.stop()

    def _rects(self) -> list[QRectF]:
        n = max(1, len(self.nodes))
        gap = 46
        w = (self.width() - gap * (n - 1) - 4) / n
        return [QRectF(2 + i * (w + gap), 10 + (8 if i % 2 else 0), w, 96) for i in range(n)]

    def _tick(self):
        if not motion_enabled() or not self.window().isActiveWindow():
            return
        self._phase += 1.0
        for a, b in zip(self._rects(), self._rects()[1:]):   # only the wires
            self.update(QRectF(a.right() - 2, 20, b.left() - a.right() + 4, 90).toRect())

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
        lt, mid, _dp = warm()
        for i, (a, b) in enumerate(zip(rs, rs[1:])):
            on = i < len(self.nodes) and self.nodes[i][4]
            p0, p1 = QPointF(a.right(), a.center().y()), QPointF(b.left(), b.center().y())
            path = QPainterPath(p0)
            mx = (p0.x() + p1.x()) / 2
            path.cubicTo(QPointF(mx, p0.y()), QPointF(mx, p1.y()), p1)
            base = QColor(mid)
            base.setAlphaF(.30 if on else .14)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(base, 1.4))
            p.drawPath(path)
            c = QColor(lt)
            c.setAlphaF(.95 if on else .35)
            pen = QPen(c, 1.8, Qt.CustomDashLine, Qt.RoundCap)
            pen.setDashPattern([2.2, 4.4])
            pen.setDashOffset(-self._phase * .55)
            p.setPen(pen)
            p.drawPath(path)
        for i, r in enumerate(rs[:len(self.nodes)]):
            _k, title, value, note, done = self.nodes[i]
            hot = i == self.hover
            if hot:
                r = r.translated(0, -3)
            path = QPainterPath()
            path.addRoundedRect(r, 14, 14)
            if theme.MODE == "dark":                         # readable over the bright 3D object behind
                p.fillPath(path, QColor(10, 7, 5, 175))
            p.fillPath(path, QColor(255, 225, 180, 26 if hot else 12) if theme.MODE == "dark" else QColor(255, 255, 255, 180))
            e = QColor(mid)
            e.setAlphaF(.75 if hot else .5 if done else .20)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(e, 1.2))
            p.drawPath(path)
            for x, on in ((r.left(), i > 0), (r.right(), i < len(rs) - 1)):
                if on:
                    p.setPen(Qt.NoPen)
                    p.setBrush(lt if done else QColor(C["text3"]))
                    p.drawEllipse(QPointF(x, r.center().y()), 3.2, 3.2)
            box = r.adjusted(14, 10, -12, -8)
            for text, size, y, col, fam, w in (
                    (title, 11, 0, C["text3"], None, QFont.DemiBold),
                    (value, theme.display_px(21), 17, lt if done and theme.MODE == "dark" else C["text"], theme.DISPLAY, QFont.DemiBold),
                    (note, 11, 52, C["text2"], None, QFont.Medium)):
                f = QFont(fam or self.font().family())
                f.setPixelSize(size)
                f.setWeight(w)
                p.setFont(f)
                p.setPen(QColor(col))
                line = QRectF(box.x(), box.y() + y, box.width(), size * 1.5)
                p.drawText(line, Qt.AlignLeft | Qt.AlignVCenter, p.fontMetrics().elidedText(text, Qt.ElideRight, int(box.width())))


class FontTile(QWidget):
    """A heading face to choose, shown in itself."""
    clicked = Signal()

    def __init__(self, name: str, about: str, on: bool):
        super().__init__()
        self.name, self.about, self.on = name, about, on
        self.setFixedHeight(92)
        self.setMinimumWidth(130)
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
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(QColor(C["text"]))
        p.drawText(r.adjusted(14, 12, -8, -40), Qt.AlignLeft | Qt.AlignVCenter, p.fontMetrics().elidedText(self.name, Qt.ElideRight, int(r.width() - 22)))
        g = QFont(self.font())
        g.setPixelSize(12)
        p.setFont(g)
        p.setPen(QColor(C["text3"]))
        p.drawText(r.adjusted(14, 52, -8, -12), Qt.AlignLeft | Qt.AlignVCenter, self.about)
