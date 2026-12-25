"""One interactive 3D object for every section, in the page's header: it leans towards the pointer, spins with a drag, and
a click sets it off. Each shows what the section does (gears that mesh for Fix, a box that fills for Pack & share…), in a
metal that suits the section's light. It stands large on the stage behind the page. All original shapes; drawn by the same live 3D as the home page (gyro3d)."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QMatrix4x4, QPainter, QRadialGradient
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import gyro3d as G
from .models import PARTS, SCENES, ZOOM

LIGHT = {"analyse": "#4FD3FF", "render forecast": "#4FD3FF", "versions": "#4FD3FF", "ai analysis": "#A06BFF", "scene doctor": "#A06BFF",
         "smart optimizer": "#A06BFF", "library": "#3FE0A5", "presets & nodes": "#3FE0A5"}


BUSY: dict[int, float] = {}                                     # jobs running with progress: id → 0..1 (widgets.run_bg)


class Actor:
    """The section's object, large, on the stage behind the page: seen clearly between the panels and frosted through them.
    One per window."""
    W, H = 960, 730

    def __init__(self):
        self.title = None                                      # None: the home page, which has its own 3D
        self.scene = None
        self.zoom = 1.0
        self.light = QColor("#FFB45A")
        self.at = QPointF(0, 0)
        self.t, self.turn, self.vel, self.burst = 2.0, 0.0, 0.0, 0.0
        self.mx = self.my = self._mx = self._my = 0.0
        self.held = False
        self.im = None
        self.busy = 0.0                                        # eases in and out while something is working
        self.share = 0.0
        self.scale, self.cost, self.still = 1.0, [], False

    @property
    def available(self) -> bool:
        return G.shared() is not None

    @property
    def lively(self) -> bool:
        """Moving enough that a slow picture would show."""
        return self.held or abs(self.vel) > .01 or self.burst > .05 or self.busy > .3

    def rect(self) -> QRectF:
        return QRectF(self.at.x() - self.W / 2, self.at.y() - self.H / 2, self.W, self.H)

    def play(self, title: str | None, at: QPointF | None = None):
        title = title.lower() if title else None
        if at is not None:
            self.at = QPointF(at)
        if title == self.title and (title is None or self.scene is not None):
            return
        self.title = title
        self.scene = SCENES.get(title) if title else None
        if self.scene is None:
            self.im = None
            return
        self.zoom = ZOOM.get(title, 1.0)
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
        if BUSY:
            self.share += (max(BUSY.values()) - self.share) * .15
        self.busy += ((1.0 if BUSY else 0.0) - self.busy) * .10
        if not BUSY and self.busy < .05:
            self.share = 0.0
        if self.still and self.im is not None and not self.held and abs(self.vel) < .002 and self.burst <= 0 and not BUSY:
            return False
        self.t += dt * (1 + 5 * self.burst + 2.6 * self.busy)
        self.burst = max(0.0, self.burst - dt * .8)
        self._mx += (self.mx - self._mx) * .12
        self._my += (self.my - self._my) * .12
        if not self.held:
            self.turn += self.vel
            self.vel *= .95
            if abs(self.vel) < .01:
                self.turn -= self.turn * .010
        size = QSize(int(self.W * self.scale), int(self.H * self.scale))
        t0 = time.perf_counter()
        try:
            self.im = g.relic(size, self.scene(self.t, self.burst), PARTS, .36 + self.turn + self._mx * .55, .32 + self._my * .30, self.zoom,
                              self.share if self.busy > .25 else None, self.t,
                              (self.light.redF(), self.light.greenF(), self.light.blueF()))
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
        for at, a in ((0, .22 + .2 * self.burst + .12 * self.busy), (.45, .08), (1, 0)):
            q = QColor(self.light)
            q.setAlphaF(min(1.0, a))
            g.setColorAt(at, q)
        p.setPen(Qt.NoPen)
        p.fillRect(QRectF(c.x() - rad, c.y() - rad, 2 * rad, 2 * rad), g)
        p.drawImage(r, self.im)


class Relic(QWidget):
    """The place in the page's header where the section's object is grabbed: the object itself is drawn, large, on the stage
    behind (Actor)."""
    W, H = 290, 116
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
        c = self.mapTo(self.window().centralWidget(), self.rect().center())
        # it reaches down behind the first panel, and never over the title on a narrow window
        a.play(self.title, QPointF(c.x() - 105, c.y() + 140))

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
