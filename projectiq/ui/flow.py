"""The moving window background: light filaments that drift, sway and carry travelling pulses of light.

Each part of the app has its own scene, built from the same language (thin glowing filaments in the accent palette,
dust, pulses):

  ribbon         Command Centre — a sweep from the top right through one bright knot
  scan           Analyse — waves running along the bottom like a scanner
  twist          Fix & Render — two bundles winding round each other
  timeline       Productions — long parallel streams with frames of light running along them
  vortex         Library — arcs turning round a centre
  constellation  AI pages — drifting points linking up as they pass
  spectrum       Colour — a fan of filaments across the whole palette
  calm           everything else — one slow bundle low on the screen

Cost is kept low: the still part (base, dot grid, glow) is drawn once per size/scene; each frame only redraws the
filaments at half resolution inside the scene's own area, ~20 times a second, and the animation stops whenever
ProjectIQ is not the active window, is minimised, or animations are off in Settings.
"""
from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

FPS = 16
SCALE = 0.5                     # filaments are drawn at half size and scaled up: soft, cheap
FADE_MS = 650

SCENE_OF = {
    "dashboard": "ribbon", "insights": "ribbon",
    "analyse": "scan", "doctor": "scan", "versions": "scan", "activity": "calm",
    "fix": "twist", "renders": "twist", "boost": "twist", "pack": "twist",
    "productions": "timeline",
    "library": "vortex", "nodes": "vortex",
    "ai_analysis": "constellation", "assistant": "constellation", "optimizer": "constellation",
    "colour": "spectrum", "palettes": "spectrum",
}


def scene_for(page: str | None) -> str:
    return SCENE_OF.get(page or "", "calm")


# ------------------------------------------------------------------ scenes: filament i of n at time t → points (0..1)
def _ribbon(i, n, t, r):
    u = i / (n - 1)
    s = u - 0.5
    w = math.sin(t * 0.35 + r[0] * 6.28) * 0.012
    tip = (0.74 + s * 0.035 + w, 0.74 + s * 0.08 + math.cos(t * 0.3 + r[1] * 6) * 0.01)
    return [(1.03 + 0.06 * s + r[2] * 0.03, -0.04 + 0.5 * u ** 1.3 + w * 2),
            (0.90 + 0.08 * s + w, 0.14 + 0.32 * u),
            (tip[0] - 0.07, tip[1] - (0.28 - 0.10 * u)), tip,
            (tip[0] - 0.03, tip[1] + 0.08 + 0.06 * u),
            (0.84 + 0.12 * u + w, 0.96 + 0.02 * s), (0.90 + 0.2 * u + r[3] * 0.03, 1.06)]


def _scan(i, n, t, r):
    u = i / (n - 1)
    base = 0.70 + 0.22 * u
    amp = 0.025 + 0.05 * r[0]
    k = 2.2 + 1.6 * r[1]
    pts = []
    for j in range(25):
        x = 0.18 + 0.86 * j / 24
        y = base + amp * math.sin(k * x * 6.28 - t * (0.9 + 0.6 * r[2]) + r[3] * 6.28) * (0.4 + 0.6 * x)
        pts.append((x, y))
    return pts


def _twist(i, n, t, r):
    u = i / (n - 1)
    side = 1 if i % 2 else -1
    pts = []
    for j in range(25):
        v = j / 24
        y = -0.05 + 1.1 * v
        x = 0.80 + side * 0.10 * math.sin(v * 6.0 + t * 0.6 + u * 0.8) * (0.4 + 0.6 * math.sin(v * 3.14)) \
            + (u - 0.5) * 0.04 + r[0] * 0.01
        pts.append((x, y))
    return pts


def _timeline(i, n, t, r):
    u = i / (n - 1)
    y0 = 0.55 + 0.42 * u
    pts = []
    for j in range(20):
        v = j / 19
        x = 0.25 + 0.80 * v
        y = y0 - 0.18 * v ** 1.6 + 0.012 * math.sin(v * 7 + t * 0.5 + r[0] * 6.28)
        pts.append((x, y))
    return pts


def _vortex(i, n, t, r):
    u = i / (n - 1)
    cx, cy = 0.80, 0.68
    rad = 0.06 + 0.30 * u
    a0 = r[0] * 6.28 + t * (0.12 + 0.10 * (1 - u))
    span = 1.6 + 1.4 * r[1]
    return [(cx + rad * 1.2 * math.cos(a0 + span * j / 20), cy + rad * 0.85 * math.sin(a0 + span * j / 20))
            for j in range(21)]


def _spectrum(i, n, t, r):
    u = i / (n - 1)
    ang = math.radians(200 + 70 * u) + math.sin(t * 0.3 + u * 3) * 0.03
    ox, oy = 0.98, 0.98
    pts = []
    for j in range(16):
        v = j / 15
        d = 0.05 + 0.85 * v
        bend = 0.08 * math.sin(v * 3.14) * (1 if u > 0.5 else -1)
        pts.append((ox + d * math.cos(ang + bend), oy + d * math.sin(ang + bend) * 0.9))
    return pts


def _calm(i, n, t, r):
    u = i / (n - 1)
    pts = []
    for j in range(20):
        v = j / 19
        x = 0.35 + 0.70 * v
        y = 0.92 + 0.04 * u - 0.10 * math.sin(v * 3.14) + 0.01 * math.sin(v * 5 + t * 0.4 + r[0] * 6)
        pts.append((x, y))
    return pts


SCENES = {"ribbon": (_ribbon, 90), "scan": (_scan, 56), "twist": (_twist, 70), "timeline": (_timeline, 52),
          "vortex": (_vortex, 64), "constellation": (None, 0), "spectrum": (_spectrum, 80), "calm": (_calm, 36)}
AREA = {"ribbon": (0.45, 0.0, 0.55, 1.0), "scan": (0.16, 0.55, 0.84, 0.45), "twist": (0.55, 0.0, 0.45, 1.0),
        "timeline": (0.20, 0.30, 0.80, 0.70), "vortex": (0.38, 0.25, 0.62, 0.75),
        "constellation": (0.48, 0.22, 0.52, 0.78), "spectrum": (0.15, 0.10, 0.85, 0.90), "calm": (0.30, 0.70, 0.70, 0.30)}


def _path(pts, w, h) -> QPainterPath:
    p = QPainterPath(QPointF(pts[0][0] * w, pts[0][1] * h))
    if len(pts) == 7:                         # two cubic segments (ribbon)
        for a, b, c in (pts[1:4], pts[4:7]):
            p.cubicTo(QPointF(a[0] * w, a[1] * h), QPointF(b[0] * w, b[1] * h), QPointF(c[0] * w, c[1] * h))
        return p
    for k in range(1, len(pts) - 1):          # smooth through the points (midpoint quadratic)
        mx, my = (pts[k][0] + pts[k + 1][0]) / 2 * w, (pts[k][1] + pts[k + 1][1]) / 2 * h
        p.quadTo(QPointF(pts[k][0] * w, pts[k][1] * h), QPointF(mx, my))
    p.lineTo(QPointF(pts[-1][0] * w, pts[-1][1] * h))
    return p


def _sprite(color: QColor, r: int) -> QImage:
    img = QImage(2 * r, 2 * r, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    g = QRadialGradient(QPointF(r, r), r)
    c0 = QColor(color)
    c0.setAlphaF(1.0)
    c1 = QColor(color)
    c1.setAlphaF(0.0)
    g.setColorAt(0, QColor(255, 255, 255, 230))
    g.setColorAt(0.18, c0)
    g.setColorAt(1, c1)
    p.fillRect(img.rect(), g)
    p.end()
    return img


class FlowBackdrop(QWidget):
    """The window background (central widget): call set_scene(page_key) when the page changes."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Root")
        self.scene = "ribbon"
        self._t0 = time.monotonic()
        self._static: QPixmap | None = None
        self._static_key = None
        self._layer: QImage | None = None
        self._prev: QPixmap | None = None
        self._prev_at = 0.0
        self._rnd = []
        self._seed_filaments()
        self._timer = QTimer(self)
        self._timer.setInterval(int(1000 / FPS))
        self._timer.timeout.connect(self._tick)
        self.glass = False
        self._animate = True
        self._sprites = {}
        self._stars = []

    # ------------------------------------------------------------------ control
    def set_scene(self, page_or_scene: str | None):
        scene = page_or_scene if page_or_scene in SCENES else scene_for(page_or_scene)
        if scene == self.scene and self._static is not None:
            return
        if self._static is not None and self.isVisible() and self.width() > 8:
            self._prev = self.grab_background()
            self._prev_at = time.monotonic()
        self.scene = scene
        self._seed_filaments()
        self._static_key = None
        self.update()
        self._sync_timer()

    def set_animated(self, on: bool):
        self._animate = bool(on)
        self._sync_timer()
        self.update()

    def invalidate(self):
        self._static_key = None
        self._sprites.clear()
        self.update()

    def _running(self) -> bool:
        w = self.window()
        return (self._animate and self.isVisible() and w is not None and w.isActiveWindow()
                and not w.isMinimized())

    def _sync_timer(self):
        if self._running():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def event(self, e):
        from PySide6.QtCore import QEvent
        if e.type() in (QEvent.WindowActivate, QEvent.WindowDeactivate, QEvent.Show, QEvent.Hide,
                        QEvent.WindowStateChange):
            QTimer.singleShot(0, self._sync_timer)
        return super().event(e)

    def showEvent(self, e):
        super().showEvent(e)
        w = self.window()
        if w is not None and w is not self:
            w.installEventFilter(self)
        self._sync_timer()

    def eventFilter(self, obj, e):
        from PySide6.QtCore import QEvent
        if e.type() in (QEvent.WindowActivate, QEvent.WindowDeactivate, QEvent.WindowStateChange, QEvent.Hide,
                        QEvent.Show):
            QTimer.singleShot(0, self._sync_timer)
        return False

    def _tick(self):
        if not self._running():
            self._timer.stop()
            return
        if self._prev is not None:
            self.update()
            return
        self.update(self._area())

    # ------------------------------------------------------------------ geometry
    def _area(self) -> QRect:
        x, y, w, h = AREA[self.scene]
        W, H = self.width(), self.height()
        return QRect(int(x * W) - 20, int(y * H) - 20, int(w * W) + 40, int(h * H) + 40).intersected(self.rect())

    def _seed_filaments(self):
        rnd = random.Random(hash(self.scene) & 0xFFFF)
        n = SCENES[self.scene][1] or 0
        self._rnd = [(rnd.random(), rnd.random(), rnd.random(), rnd.random(), rnd.random(), rnd.random())
                     for _ in range(n)]
        self._stars = [(rnd.uniform(0.52, 0.99), rnd.uniform(0.30, 0.98), rnd.uniform(-1, 1), rnd.uniform(-1, 1),
                        rnd.random()) for _ in range(40)]
        self._dust = [(rnd.random(), rnd.random(), rnd.uniform(0.2, 1.0), rnd.random()) for _ in range(70)]

    def _colors(self):
        from .theme import C
        return [QColor(C["accent"]), QColor(C["accent2"]), QColor(C["accent3"]), QColor(C["rim"])]

    def _color_of(self, i, cols):
        k = self._rnd[i][4] if i < len(self._rnd) else 0.5
        if self.scene == "spectrum":
            u = i / max(1, len(self._rnd) - 1)
            seg = min(2, int(u * 3))
            f = u * 3 - seg
            a, b = cols[[0, 1, 2, 3][seg]], cols[[1, 2, 3, 3][seg]]
            return QColor(int(a.red() + (b.red() - a.red()) * f), int(a.green() + (b.green() - a.green()) * f),
                          int(a.blue() + (b.blue() - a.blue()) * f))
        if self.scene == "scan":
            return cols[1] if k < 0.5 else cols[2] if k < 0.8 else cols[0]
        return cols[0] if k < 0.62 else cols[1] if k < 0.84 else cols[2]

    # ------------------------------------------------------------------ the still part
    def _ensure_static(self):
        from .theme import C, MODE
        key = (self.width(), self.height(), self.scene, MODE, C["accent"])
        if key == self._static_key and self._static is not None:
            return
        W, H = max(8, self.width()), max(8, self.height())
        dpr = self.devicePixelRatioF()
        img = QImage(int(W * dpr), int(H * dpr), QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        img.fill(QColor(C["bg"]))
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        dark = MODE == "dark"
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 14) if dark else QColor(20, 24, 30, 16))
        for yy in range(14, H, 28):
            for xx in range(14, W, 28):
                p.drawEllipse(QPointF(xx, yy), 0.9, 0.9)
        # soft glow of the scene's resting shape, so the light has depth behind the moving filaments
        if SCENES[self.scene][0] is not None:
            sw, sh = max(8, W // 8), max(8, H // 8)
            g = QImage(sw, sh, QImage.Format_ARGB32_Premultiplied)
            g.fill(Qt.transparent)
            gp = QPainter(g)
            gp.setRenderHint(QPainter.Antialiasing)
            cols = self._colors()
            fn, n = SCENES[self.scene]
            for i in range(0, n, 3):
                c = self._color_of(i, cols)
                c.setAlphaF(0.10 if dark else 0.05)
                gp.setPen(QPen(c, 1.6))
                gp.drawPath(_path(fn(i, n, 0.0, self._rnd[i]), sw, sh))
            gp.end()
            g = g.scaled(sw // 2 or 1, sh // 2 or 1, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            g = g.scaled(W, H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)        # a soft blur, not blocks
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            p.setCompositionMode(QPainter.CompositionMode_Plus if dark else QPainter.CompositionMode_SourceOver)
            p.drawImage(QRectF(0, 0, W, H), g)
        p.end()
        self._static = QPixmap.fromImage(img)
        self._static_key = key

    def grab_background(self) -> QPixmap:
        pm = QPixmap(self.size() * self.devicePixelRatioF())
        pm.setDevicePixelRatio(self.devicePixelRatioF())
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        self._paint(p, self.rect(), time.monotonic() - self._t0)
        p.end()
        return pm

    # ------------------------------------------------------------------ painting
    def paintEvent(self, e):
        p = QPainter(self)
        t = (time.monotonic() - self._t0) if self._animate else 0.0
        self._paint(p, e.rect(), t)
        if self._prev is not None:
            a = 1.0 - (time.monotonic() - self._prev_at) * 1000 / FADE_MS
            if a <= 0:
                self._prev = None
            else:
                p.setClipRect(e.rect())
                p.setOpacity(a)
                p.drawPixmap(0, 0, self._prev)
                p.setOpacity(1.0)
                if not self._timer.isActive():
                    QTimer.singleShot(30, self.update)
        p.end()

    def _paint(self, p: QPainter, clip: QRect, t: float):
        from .theme import MODE
        self._ensure_static()
        dark = MODE == "dark"
        p.save()
        p.setClipRect(clip)
        p.drawPixmap(0, 0, self._static)
        p.restore()
        W, H = self.width(), self.height()
        cols = self._colors()
        fn, n = SCENES[self.scene]
        # the filaments only live inside the scene's area: draw just that part, at half size
        area = self._area()
        if area.isEmpty():
            return
        lw, lh = max(8, int(W * SCALE)), max(8, int(H * SCALE))
        ax, ay = area.x() * SCALE, area.y() * SCALE
        aw, ah = max(8, int(area.width() * SCALE) + 2), max(8, int(area.height() * SCALE) + 2)
        if self._layer is None or self._layer.width() != aw or self._layer.height() != ah:
            self._layer = QImage(aw, ah, QImage.Format_ARGB32_Premultiplied)
        layer = self._layer
        layer.fill(Qt.transparent)
        lp = QPainter(layer)
        lp.setRenderHint(QPainter.Antialiasing)
        lp.translate(-ax, -ay)
        lp.setCompositionMode(QPainter.CompositionMode_Plus if dark else QPainter.CompositionMode_SourceOver)
        paths = []
        if fn is not None:
            for i in range(n):
                r = self._rnd[i]
                path = _path(fn(i, n, t, r), lw, lh)
                c = self._color_of(i, cols)
                c.setAlphaF(min(1.0, (0.10 + 0.40 * r[5] ** 2) * (1.0 if dark else 0.55)))
                lp.setPen(QPen(c, 0.45 + 0.8 * r[1] ** 3))
                lp.drawPath(path)
                if i % 6 == 0:
                    paths.append((path, r, c))
        else:                                    # constellation: drifting points that link when close
            pts = []
            for (x, y, vx, vy, ph) in self._stars:
                px = (x + 0.02 * math.sin(t * 0.21 * (1 + vx) + ph * 6.28)) * lw
                py = (y + 0.03 * math.cos(t * 0.17 * (1 + vy) + ph * 6.28)) * lh
                pts.append((px, py))
            lim = (0.16 * lw) ** 2
            for a in range(len(pts)):
                for b in range(a + 1, len(pts)):
                    d2 = (pts[a][0] - pts[b][0]) ** 2 + (pts[a][1] - pts[b][1]) ** 2
                    if d2 < lim:
                        c = QColor(cols[0] if (a + b) % 3 else cols[1])
                        c.setAlphaF((1 - d2 / lim) * (0.55 if dark else 0.35))
                        lp.setPen(QPen(c, 0.6))
                        lp.drawLine(QPointF(*pts[a]), QPointF(*pts[b]))
            lp.setPen(Qt.NoPen)
            for k, (px, py) in enumerate(pts):
                c = QColor(cols[k % 3])
                c.setAlphaF(0.9 if dark else 0.6)
                lp.setBrush(c)
                lp.drawEllipse(QPointF(px, py), 1.3, 1.3)
        lp.end()
        p.save()
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setCompositionMode(QPainter.CompositionMode_Plus if dark else QPainter.CompositionMode_SourceOver)
        p.setClipRect(clip)
        p.drawImage(QRectF(area.x(), area.y(), aw / SCALE, ah / SCALE), layer)
        # pulses of light travelling along some filaments
        for k, (path, r, c) in enumerate(paths):
            f = (t * (0.05 + 0.07 * r[2]) + r[3]) % 1.0
            pt = path.pointAtPercent(f)
            spr = self._sprite(c, 10)
            p.setOpacity(math.sin(f * math.pi) * (0.9 if dark else 0.6))
            p.drawImage(QPointF(pt.x() / SCALE - 10, pt.y() / SCALE - 10), spr)
        # dust drifting up through the scene's area
        x0, y0, aw, ah = AREA[self.scene]
        for (dx, dy, sp, ph) in self._dust:
            yy = (dy - t * 0.01 * sp) % 1.0
            xx = dx + 0.01 * math.sin(t * 0.4 * sp + ph * 6.28)
            spr = self._sprite(cols[0] if ph < 0.7 else cols[1], 3)
            p.setOpacity((0.25 + 0.5 * sp) * math.sin(yy * math.pi) * (1.0 if dark else 0.5))
            p.drawImage(QPointF((x0 + xx * aw) * W, (y0 + yy * ah) * H), spr)
        p.restore()

    def _sprite(self, c: QColor, r: int) -> QImage:
        key = (c.rgb(), r)
        s = self._sprites.get(key)
        if s is None:
            s = self._sprites[key] = _sprite(c, r)
        return s
