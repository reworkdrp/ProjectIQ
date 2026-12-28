"""One interactive 3D object for every section, in the page's header: it leans towards the pointer, spins with a drag, and
a click sets it off. Each shows what the section does (gears that mesh for Fix, a box that fills for Pack & share…), in a
metal that suits the section's light. It stands in the page's header. All original shapes; drawn by the same live 3D as the home page (gyro3d)."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QMatrix4x4, QPainter, QRadialGradient
from PySide6.QtWidgets import QSizePolicy, QWidget

import numpy as np

from . import gyro3d as G
from .models import PARTS, SCENES

LIGHT = {"analyse": "#4FD3FF", "render forecast": "#4FD3FF", "versions": "#4FD3FF", "ai analysis": "#A06BFF", "scene doctor": "#A06BFF",
         "smart optimizer": "#A06BFF", "library": "#3FE0A5", "presets & nodes": "#3FE0A5"}


HALF = math.tan(math.radians(14.5)) * G.Gyro.CAM               # half the picture's height, in the scene's own units
YAW, PITCH = .36, .32
_FIT: dict[str, float] = {}


def fit(title: str) -> float:
    """How much to enlarge an object so that, however it moves, it just fills a box 3.6 wide and 2.2 high."""
    if title not in _FIT:
        view = QMatrix4x4()
        view.rotate(math.degrees(PITCH), 1, 0, 0)
        view.rotate(math.degrees(YAW), 0, 1, 0)
        few: dict[str, np.ndarray] = {}
        w = h = .1
        for t in np.linspace(0, 27, 40):
            for name, steps, *_ in SCENES[title](float(t), 0):
                if name not in few:
                    q = PARTS[name]()[:, :3]
                    few[name] = np.concatenate([q[::max(1, len(q) // 500)], q[q.argmax(0)], q[q.argmin(0)]])
                m = np.array(matrix(view, steps).copyDataTo(), float).reshape(4, 4)
                x = few[name] @ m[:3, :3].T + m[:3, 3]
                near = G.Gyro.CAM / (G.Gyro.CAM - x[:, 2])
                w, h = max(w, np.abs(x[:, 0] * near).max()), max(h, np.abs(x[:, 1] * near).max())
        _FIT[title] = min(1.8 / w, 1.1 / h)
    return _FIT[title]


class Actor:
    """The section's object, in the open space of the page's header. Nothing is ever written over it. One per window."""
    ASPECT = 1.75

    def __init__(self):
        self.title = None                                      # None: the home page, which has its own 3D
        self.scene = None
        self.zoom = 1.0
        self.light = QColor("#FFB45A")
        self.at = QPointF(0, 0)
        self.H, self.W = 400.0, 700.0                          # of the whole picture; the object fills about half of it
        self.dpr = 1.0
        self.t, self.turn, self.vel, self.burst = 2.0, 0.0, 0.0, 0.0
        self.mx = self.my = self._mx = self._my = 0.0
        self.held = False
        self.im = None
        self.scale, self.cost, self.still = 1.0, [], False

    @property
    def available(self) -> bool:
        return G.shared() is not None

    @property
    def lively(self) -> bool:
        """Moving enough that a slow picture would show."""
        return self.held or abs(self.vel) > .01 or self.burst > .05

    def rect(self) -> QRectF:
        return QRectF(self.at.x() - self.W / 2, self.at.y() - self.H / 2, self.W, self.H)

    def play(self, title: str | None, at: QPointF | None = None, high: float = 0):
        title = title.lower() if title else None
        if at is not None:
            self.at = QPointF(at)
        if high:                                               # room for the object, in pixels
            self.H = high / 2.2 * 2 * HALF
            self.W = self.H * self.ASPECT
        if title == self.title and (title is None or self.scene is not None):
            return
        self.title = title
        self.scene = SCENES.get(title) if title else None
        if self.scene is None:
            self.im = None
            return
        self.zoom = fit(title)
        self.light = QColor(LIGHT.get(title, "#FFB45A"))
        self.turn, self.vel, self.burst = 0.0, 0.0, 0.0
        self.im = None
        self.advance(.001)                                     # there from the first moment of the new page

    def advance(self, dt: float) -> bool:
        """One step. True when there's a new picture."""
        g = G.shared()
        if self.scene is None or g is None:
            return False
        if g.slow:
            self.scale, self.still = .5, True
            if self.im is not None and not self.held:
                return False
        if self.still and self.im is not None and not self.held and abs(self.vel) < .002 and self.burst <= 0:
            return False
        self.t += dt * (.6 + 2 * self.burst)                    # calm: it shouldn't draw the eye from the work
        self.burst = max(0.0, self.burst - dt * .8)
        self._mx += (self.mx - self._mx) * .12
        self._my += (self.my - self._my) * .12
        if not self.held:
            self.turn += self.vel
            self.vel *= .90                                    # a flick turns it a little, then it comes back
            if abs(self.vel) < .01:
                self.turn = math.remainder(self.turn, math.tau) * .97      # back by the short way, never unwinding every turn
        k = min(2.4, max(1.0, self.dpr) * 1.7) * self.scale    # drawn larger than shown, then shrunk: clean edges
        size = QSize(int(self.W * k), int(self.H * k))
        t0 = time.perf_counter()
        try:
            self.im = g.relic(size, self.scene(self.t, self.burst), PARTS, YAW + self.turn + self._mx * .55, PITCH + self._my * .22, self.zoom,
                              self.t, (self.light.redF(), self.light.greenF(), self.light.blueF()))
        except Exception:                                      # noqa: BLE001 — the driver went away
            G.forget()
            self.im = None
            return False
        self.cost.append(time.perf_counter() - t0)
        if len(self.cost) >= 24:
            c, self.cost = sorted(self.cost)[12], []
            if c > .020:
                if g.quality:
                    g.quality = 0                              # shadows go first, then sharpness
                elif self.scale > .55:
                    self.scale *= .8
                elif c > .045:
                    self.still = True                          # a slow PC: it moves only when touched
        return True

    def paint(self, p: QPainter):
        if self.im is None:
            return
        r = self.rect()
        c, rad = r.center(), self.H * .42
        g = QRadialGradient(c, rad)
        for at, a in ((0, .22 + .2 * self.burst), (.45, .08), (1, 0)):
            q = QColor(self.light)
            q.setAlphaF(min(1.0, a))
            g.setColorAt(at, q)
        p.setPen(Qt.NoPen)
        p.fillRect(QRectF(c.x() - rad, c.y() - rad, 2 * rad, 2 * rad), g)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(r, self.im)


class Relic(QWidget):
    """The space in the page's header that belongs to the section's object, where it's grabbed; the drawing is done on the stage
    behind (Actor). Taller on a tall window."""
    W, H = 330, 190
    see_through = True                                         # the stage may redraw under it at full speed

    def __init__(self, title: str):
        super().__init__()
        self.title = title
        self.scene = SCENES.get(title.lower())
        self.setFixedSize(self.W, self.H)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setCursor(Qt.OpenHandCursor)
        self.setAccessibleName(f"{title}, 3D object")
        self._press = self._drag = None

    def actor(self) -> Actor | None:
        w = self.window()
        cw = getattr(w, "centralWidget", None)
        return getattr(cw(), "actor", None) if callable(cw) else None

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.place)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.place()

    def moveEvent(self, e):
        super().moveEvent(e)
        QTimer.singleShot(0, self.place)

    def place(self):
        a = self.actor()
        if a is None or not self.isVisible():
            return
        if not a.available:                                    # no 3D on this PC: nothing to grab, the header closes up
            self.hide()
            return
        tall = self.window().height()
        h = 140 if tall < 760 else 190 if tall < 1000 else 230
        if h != self.height():
            self.setFixedSize(int(h * 1.74), h)
            QTimer.singleShot(0, self.place)
        c = self.mapTo(self.window().centralWidget(), self.rect().center())
        a.dpr = self.devicePixelRatioF()
        a.play(self.title, QPointF(c), h - 8)

    def mousePressEvent(self, e):
        a = self.actor()
        if e.button() == Qt.LeftButton and a is not None:
            self._press, self._drag = e.position(), e.position().x()
            a.held, a.vel = True, 0.0
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        a = self.actor()
        if a is None:
            return
        if self._press is not None:
            a.vel = (e.position().x() - self._drag) * .010
            a.turn += a.vel
            self._drag = e.position().x()

    def mouseReleaseEvent(self, e):
        a = self.actor()
        if a is None:
            return
        if self._press is not None and (e.position() - self._press).manhattanLength() < 5:
            a.burst = 1.0
        a.held, self._press = False, None
        self.setCursor(Qt.OpenHandCursor)


def matrix(base: QMatrix4x4, steps) -> QMatrix4x4:
    m = base * QMatrix4x4()                                   # a copy
    for s in steps:
        if s[0] == "r":
            m.rotate(math.degrees(s[1]), *s[2:])
        elif s[0] == "t":
            m.translate(*s[1:])
        elif s[0] == "v":
            m.scale(1, s[1], 1)
        else:
            m.scale(s[1])
    return m
