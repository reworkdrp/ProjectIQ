"""The window background: a cinematic stage, different for each part of the app.

Every stage is built in layers, back to front, like a camera shot:

  base        a deep colour wash with a vignette, faint guide lines and film grain
  light       one or two wide volumetric beams that drift and breathe (added light, like bloom)
  far stars   tiny points that twinkle, barely moving
  hero        a 3D object rendered in Blender (metal, glass, emission, depth of field) turning in a seamless
              loop, with its own bloom glow behind it and a soft reflection beneath
  near bokeh  big out-of-focus discs in front of everything, for depth
  depth       all layers shift with the mouse by their distance (near moves more than far): parallax

Stages (colours): amber (Command Centre, which also has the 3D gyroscope), cyan (Analyse), ember (Fix &
Share), jade (Library), violet (AI), white/indigo (Colour), steel (everything else).

It runs at 20 frames a second only while ProjectIQ is the active window; hidden, minimised, behind another app or
with animations off in Settings, it stops and shows a still.
"""
from __future__ import annotations

import math
import random
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QColor, QCursor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient,
                           QRegion)
from PySide6.QtWidgets import QWidget

FPS = 30                # a slow PC drops to 20 by itself
GLASS_EVERY = 5      # glass panels (and what's in them) refresh every 5th frame: 6 times a second
HERO_FPS = 20          # = FPS: one rendered frame per tick, no blending between frames
FADE_MS = 420         # scene crossfade, eased; about as long as the page swap
ASSETS = Path(__file__).parent / "assets" / "heroes"
HERO_STAGES: set[str] = set()      # none: the 3D object has its own stage on the Command Centre (HomeStage)

# page → stage
STAGE_OF = {
    "dashboard": "core", "insights": "core", "activity": "core",
    "analyse": "lens", "forecast": "lens", "deliver": "engine", "convert": "engine", "doctor": "lens", "versions": "lens",
    "fix": "engine", "pack": "engine",
    "library": "archive", "nodes": "archive",
    "ai_analysis": "crystal", "optimizer": "crystal",
    "colour": "prism", "palettes": "prism",
}

# per stage: base (centre, edge), beam colours, star colour, hero position (x, y, size as share of height)
STAGES = {
    "core": {"base": ("#2A1708", "#050302"), "beams": ("#F0A65A", "#8A4A1C"), "star": "#FFD9A0",
             "hero": (0.78, 0.60, 0.78), "beam_angle": -58},
    "lens": {"base": ("#06202A", "#020506"), "beams": ("#4FD3FF", "#1A5A8A"), "star": "#BDEBFF",
             "hero": (0.78, 0.58, 0.74), "beam_angle": -64},
    "engine": {"base": ("#2A0F05", "#050202"), "beams": ("#FF7A2E", "#8A2A0C"), "star": "#FFC59A",
               "hero": (0.78, 0.60, 0.80), "beam_angle": -52},
    "archive": {"base": ("#06231A", "#020504"), "beams": ("#3FE0A5", "#165A40"), "star": "#BFFFE4",
                "hero": (0.79, 0.58, 0.80), "beam_angle": -66},
    "crystal": {"base": ("#170A2E", "#030205"), "beams": ("#A06BFF", "#3A1A8A"), "star": "#DCCBFF",
                "hero": (0.78, 0.58, 0.80), "beam_angle": -56},
    "prism": {"base": ("#141418", "#030304"), "beams": ("#FFFFFF", "#6A7AFF"), "star": "#FFFFFF",
              "hero": (0.76, 0.58, 0.74), "beam_angle": -62},
    "orb": {"base": ("#12151C", "#030304"), "beams": ("#A9C2FF", "#3A4A6A"), "star": "#E6EEFF",
            "hero": (0.80, 0.62, 0.70), "beam_angle": -60},
}


def stage_for(page: str | None) -> str:
    return STAGE_OF.get(page or "", "orb")


_GRAIN: QPixmap | None = None


def _grain() -> QPixmap:
    global _GRAIN
    if _GRAIN is None:
        import numpy as np
        rng = np.random.default_rng(3)
        v = rng.integers(0, 256, (160, 160), dtype=np.uint8)
        a = np.where(rng.random((160, 160)) < 0.10, rng.integers(4, 15, (160, 160)), 0).astype(np.uint16)
        px = np.empty((160, 160, 4), np.uint8)                 # premultiplied BGRA
        pm = (v.astype(np.uint16) * a // 255).astype(np.uint8)
        px[..., 0] = px[..., 1] = px[..., 2] = pm
        px[..., 3] = a.astype(np.uint8)
        img = QImage(px.data, 160, 160, 640, QImage.Format_ARGB32_Premultiplied).copy()
        _GRAIN = QPixmap.fromImage(img)
    return _GRAIN


def _smooth(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def _c(hex_: str, a: float = 1.0) -> QColor:
    c = QColor(hex_)
    c.setAlphaF(max(0.0, min(1.0, a)))
    return c


def _blur(img: QImage, factor: int) -> QImage:
    """A soft, cheap blur: shrink and grow back (twice, for a smoother falloff)."""
    w, h = img.width(), img.height()
    s = img.scaled(max(1, w // factor), max(1, h // factor), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    s = s.scaled(max(1, w // (factor // 2 or 1)), max(1, h // (factor // 2 or 1)), Qt.IgnoreAspectRatio,
                 Qt.SmoothTransformation)
    return s.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def _cone(core: str, edge: str, w: int, h: int) -> QImage:
    """A beam of light seen through haze, as an image w×h: the source on the left, spreading to the right."""
    import numpy as np
    x = np.linspace(0, 1, w, dtype=np.float32)[None, :]
    y = np.linspace(-1, 1, h, dtype=np.float32)[:, None]
    spread = 0.16 + 0.95 * x                                   # half-width grows along the beam
    across = np.exp(-(y / spread) ** 2 * 1.6)                  # soft gaussian cross-section
    inner = np.exp(-(y / (spread * 0.28)) ** 2 * 2.0)          # a brighter core
    along = np.clip(x / 0.12, 0, 1) * (1 - x) ** 1.4           # fades in at the source, out at the far end
    a_body = across * along
    a_core = inner * along
    c0, c1 = QColor(core), QColor(edge)
    rgb = np.empty((h, w, 3), np.float32)
    for i, (u, v) in enumerate(((c0.redF(), c1.redF()), (c0.greenF(), c1.greenF()), (c0.blueF(), c1.blueF()))):
        rgb[..., i] = (a_body * 0.55 * v + a_body * 0.25 * u + a_core * 0.55 * u)
    alpha = np.clip(a_body * 0.8 + a_core * 0.5, 0, 1)
    out = np.empty((h, w, 4), np.uint8)                        # premultiplied BGRA
    out[..., 0] = np.clip(rgb[..., 2] * 255, 0, 255)
    out[..., 1] = np.clip(rgb[..., 1] * 255, 0, 255)
    out[..., 2] = np.clip(rgb[..., 0] * 255, 0, 255)
    out[..., 3] = np.clip(alpha * 255, 0, 255)
    out[..., :3] = np.minimum(out[..., :3], out[..., 3:4])
    img = QImage(out.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied).copy()
    return img


def _disc(color: QColor, r: int, soft: float) -> QImage:
    """A light disc: soft = 0 a crisp point, 1 an out-of-focus bokeh disc with a faint bright rim."""
    img = QImage(2 * r + 2, 2 * r + 2, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    g = QRadialGradient(QPointF(r + 1, r + 1), r)
    c = QColor(color)
    if soft > 0.5:            # bokeh: flat body, brighter edge, soft fall-off
        g.setColorAt(0.0, _c(c.name(), 0.22))
        g.setColorAt(0.70, _c(c.name(), 0.26))
        g.setColorAt(0.86, _c(c.name(), 0.34))
        g.setColorAt(1.0, _c(c.name(), 0.0))
    else:
        g.setColorAt(0.0, _c("#FFFFFF", 1.0))
        g.setColorAt(0.25, _c(c.name(), 0.9))
        g.setColorAt(1.0, _c(c.name(), 0.0))
    p.fillRect(img.rect(), g)
    p.end()
    return img


class Hero:
    """A turntable loop of a Blender-rendered object, with a matching bloom glow for every frame."""

    def __init__(self, name: str):
        self.name = name
        self.frames: list[QImage] = []
        self.glows: list[QImage] = []
        folder = ASSETS / name
        for f in sorted(folder.glob(f"{name}_*.webp")) or sorted(folder.glob(f"{name}_*.png")):
            img = QImage(str(f))
            if img.isNull():
                continue
            img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            self.frames.append(img)
            self.glows.append(_blur(img, 8))

    def __bool__(self):
        return bool(self.frames)


class CinemaBackdrop(QWidget):
    """The window background (central widget). set_scene(page_key) switches the stage with a crossfade."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Root")
        self.scene = "core"
        self._t0 = time.monotonic()
        self._base: QPixmap | None = None
        self._base_key = None
        self._beam: QImage | None = None
        self._heroes: dict[str, Hero] = {}
        self._prev: QPixmap | None = None
        self._prev_at = 0.0
        self._mouse = QPointF(0.5, 0.5)
        self._look = QPointF(0.5, 0.5)
        self._animate = True
        self.glass = False
        self._sprites: dict = {}
        self._beam_layer: QImage | None = None
        self._frozen: QPixmap | None = None
        self._base_cache: dict = {}
        self._ticks = 0
        self._open: QRegion | None = None
        self._open_size = QSize()
        self._occl_at = 0.0
        self._frozen_until = 0.0
        self.frost: QImage | None = None        # the stage, small and blurred: frosted glass for the panels
        self.frost_scale = 8
        self._frost_at = 0.0
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)     # steady ticks, so the turntable never skips a frame
        self._timer.setInterval(int(1000 / FPS))
        self._timer.timeout.connect(self._tick)
        self._seed()
        from .relics import Actor
        self.actor = Actor()                          # the section's 3D object
        self._acted = time.monotonic()
        self._paint_cost: list[float] = []

    # ------------------------------------------------------------------ control
    def set_scene(self, page_or_stage: str | None):
        stage = page_or_stage if page_or_stage in STAGES else stage_for(page_or_stage)
        if stage == self.scene and self._base is not None:
            return
        if self._base is not None and self.isVisible() and self.width() > 8:
            self._prev = self.grab_background()
            self._prev_at = time.monotonic()
        self.scene = stage
        self._base_key = None
        self._seed()
        self.update()
        self._sync_timer()

    def set_animated(self, on: bool):
        self._animate = bool(on)
        self._sync_timer()
        self.update()

    def invalidate(self):
        self._base_key = None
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
        pos = self.mapFromGlobal(QCursor.pos())
        if self.width() > 0 and self.height() > 0:
            self._mouse = QPointF(min(1, max(0, pos.x() / self.width())), min(1, max(0, pos.y() / self.height())))
        self._ticks += 1
        now = time.monotonic()
        dt, self._acted = min(.1, now - self._acted), now
        if self._frozen is None or now >= self._frozen_until:       # a page switch has the stage: it goes on after
            a = self.actor
            a.mx, a.my = self._mouse.x() * 2 - 1, self._mouse.y() * 2 - 1
            a.advance(dt)
        if self._ticks % GLASS_EVERY == 0 or self._prev is not None or self._frozen is not None:
            self.update()                               # everything, glass panels included
        else:
            reg = self._open_region()                   # only the stage between the panels…
            a, quick = self.actor, self._timer.interval() < 40
            if a.im is not None and self._ticks % (1 if a.lively and quick else 2 if quick or a.lively else GLASS_EVERY) == 0:
                reg = reg.united(a.rect().toAlignedRect() & self.rect())   # …and the object, through the glass as well
            self.update(reg)

    def _open_region(self) -> QRegion:
        """The parts of the window not covered by panels, controls or text. Redrawing only these keeps the
        widgets from repainting on every frame (they refresh with the glass, a few times a second). Layout
        containers (anything bigger than half the window) don't count. Refreshed twice a second."""
        now = time.monotonic()
        if self._open is None or now - self._occl_at > 0.5 or self._open_size != self.size():
            area = self.width() * self.height()
            reg = QRegion(self.rect())
            for wdg in self.findChildren(QWidget):
                if not wdg.isVisible() or wdg.width() * wdg.height() > area * 0.5 or wdg.width() < 6:
                    continue
                if not wdg.window() is self.window() or type(wdg) is QWidget or getattr(wdg, "see_through", False):
                    continue                          # plain containers have nothing of their own to redraw
                reg = reg.subtracted(QRegion(QRect(wdg.mapTo(self, QPoint(0, 0)), wdg.size())))
            self._open, self._occl_at, self._open_size = reg, now, self.size()
        return self._open

    # ------------------------------------------------------------------ content
    def _seed(self):
        rnd = random.Random(sum(map(ord, self.scene)))
        self._far = [(rnd.random(), rnd.random(), rnd.uniform(0.3, 1.0), rnd.random()) for _ in range(140)]
        self._mid = [(rnd.random(), rnd.random(), rnd.uniform(0.5, 1.0), rnd.random()) for _ in range(36)]
        self._near = [(rnd.uniform(0.3, 1.0), rnd.random(), rnd.uniform(14, 34), rnd.random()) for _ in range(9)]
        self._lines = [0.25, 0.5, 0.75]

    def hero(self) -> Hero | None:
        if self.scene not in HERO_STAGES:            # one object, on the home screen only: the rest stay clean
            return None
        h = self._heroes.get(self.scene)
        if h is None:
            h = self._heroes[self.scene] = Hero(self.scene)
            for k in [k for k in self._heroes if k != self.scene][:-1]:   # keep this and the previous stage
                self._heroes.pop(k, None)
        return h if h else None

    def _sprite(self, color: str, r: int, soft: float) -> QImage:
        key = (color, r, soft)
        s = self._sprites.get(key)
        if s is None:
            s = self._sprites[key] = _disc(QColor(color), r, soft)
        return s

    def _ensure_base(self):
        from .theme import MODE
        key = (self.width(), self.height(), self.scene, MODE, self.devicePixelRatioF())
        if key == self._base_key and self._base is not None:
            return
        hit = self._base_cache.get(key)
        if hit is not None:                     # a scene seen recently: no rebuild on the way back
            self._base, self._beam, self._vignette, self._beam_size = hit
            self._base_key = key
            return
        st = STAGES[self.scene]
        W, H = max(8, self.width()), max(8, self.height())
        dpr = self.devicePixelRatioF()
        img = QImage(int(W * dpr), int(H * dpr), QImage.Format_ARGB32_Premultiplied)
        img.setDevicePixelRatio(dpr)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        light = MODE == "light"
        if light:
            img.fill(QColor("#F3F1EC"))
        else:
            img.fill(QColor(st["base"][1]))
            g = QRadialGradient(QPointF(W * 0.74, H * 0.56), max(W, H) * 0.75)
            g.setColorAt(0.0, QColor(st["base"][0]))
            g.setColorAt(0.55, _c(st["base"][0], 0.45))
            g.setColorAt(1.0, _c(st["base"][1], 0.0))
            p.fillRect(QRectF(0, 0, W, H), g)
        # guide lines with small nodes, like a drafting table
        p.setPen(_c("#FFFFFF" if not light else "#000000", 0.05))
        for fx in self._lines:
            p.drawLine(QPointF(W * fx, 0), QPointF(W * fx, H))
        p.setPen(Qt.NoPen)
        p.setBrush(_c("#FFFFFF" if not light else "#000000", 0.18))
        rnd = random.Random(3)
        for fx in self._lines:
            for _ in range(3):
                p.drawEllipse(QPointF(W * fx, H * rnd.uniform(0.1, 0.95)), 2.4, 2.4)
        # film grain (one small tile, made once and shared)
        p.setOpacity(0.9)
        p.drawTiledPixmap(QRectF(0, 0, W, H), _grain())
        p.setOpacity(1.0)
        p.end()
        self._base = QPixmap.fromImage(img)
        # the volumetric beam: a cone of light, narrow and bright at its source, widening and fading as it
        # travels, with a gaussian cross-section (so it reads as light through haze, not a stripe)
        bw, bh = int(max(W, H) * 1.7), int(H * 1.1)
        self._beam = _cone(st["beams"][0], st["beams"][1], max(32, bw // 6), max(16, bh // 6))
        vimg = QImage(int(W * dpr), int(H * dpr), QImage.Format_ARGB32_Premultiplied)
        vimg.setDevicePixelRatio(dpr)
        vimg.fill(Qt.transparent)
        if not light:          # vignette so the edges fall into darkness, like a lens
            vp = QPainter(vimg)
            vg = QRadialGradient(QPointF(W * 0.6, H * 0.5), max(W, H) * 0.85)
            vg.setColorAt(0.6, _c("#000000", 0.0))
            vg.setColorAt(1.0, _c("#000000", 0.55))
            vp.fillRect(QRectF(0, 0, W, H), vg)
            # a soft veil where the text lives (left side and the header band), eased so it has no edge:
            # the light stays bright on the right, where the stage is, and never washes out the words
            lg = QLinearGradient(QPointF(0, 0), QPointF(W * 0.75, 0))
            for i in range(13):
                u = i / 12
                lg.setColorAt(u, _c("#000000", 0.50 * (1 - _smooth(u))))
            vp.fillRect(QRectF(0, 0, W, H), lg)
            tg = QLinearGradient(QPointF(0, 0), QPointF(0, H * 0.30))
            for i in range(9):
                u = i / 8
                tg.setColorAt(u, _c("#000000", 0.40 * (1 - _smooth(u))))
            vp.fillRect(QRectF(0, 0, W, H), tg)
            vp.end()
        self._vignette = QPixmap.fromImage(vimg)
        self._beam_size = (bw, bh)
        self._base_key = key
        self._base_cache[key] = (self._base, self._beam, self._vignette, self._beam_size)
        while len(self._base_cache) > 3:
            self._base_cache.pop(next(iter(self._base_cache)))

    def grab_background(self) -> QPixmap:
        pm = QPixmap(self.size() * self.devicePixelRatioF())
        pm.setDevicePixelRatio(self.devicePixelRatioF())
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        self._paint(p, time.monotonic() - self._t0)
        p.end()
        return pm

    # ------------------------------------------------------------------ painting
    def _refresh_frost(self, t: float):
        """Panels show the stage behind them blurred, like frosted glass: a small, soft copy of this frame."""
        fs = self.frost_scale
        w, h = max(2, self.width() // fs), max(2, self.height() // fs)
        img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.black)
        p = QPainter(img)
        p.scale(1 / fs, 1 / fs)
        self._paint(p, t, cheap=True)
        p.end()
        self.frost = _blur(img, 4)
        self._frost_at = time.monotonic()

    def freeze(self, ms: int):
        """Hold the stage still for a moment (a page switch is playing): one picture of the new scene is drawn
        now and simply shown until then, so the switch gets the whole frame budget."""
        if not self.isVisible() or self.width() < 8:
            return
        t = (time.monotonic() - self._t0) if self._animate else 4.0
        self._refresh_frost(t)
        pm = QPixmap(self.size() * self.devicePixelRatioF())
        pm.setDevicePixelRatio(self.devicePixelRatioF())
        pm.fill(Qt.black)
        p = QPainter(pm)
        self._paint(p, t)
        p.end()
        self._frozen, self._frozen_until = pm, time.monotonic() + ms / 1000.0

    def paintEvent(self, e):
        t0 = time.perf_counter()
        p = QPainter(self)
        p.setClipRect(e.rect())
        if self._frozen is not None:
            if time.monotonic() < self._frozen_until and self._frozen.size() == self.size() * \
                    self.devicePixelRatioF():
                p.drawPixmap(0, 0, self._frozen)
                self._paint_prev(p)
                return
            self._frozen = None

        t = (time.monotonic() - self._t0) if self._animate else 4.0
        if self.frost is None or time.monotonic() - self._frost_at > 0.04 or \
                self.frost.width() != max(2, self.width() // self.frost_scale):
            self._refresh_frost(t)
        self._paint(p, t)
        self._paint_prev(p)
        p.end()
        self._paint_cost.append(time.perf_counter() - t0)
        if len(self._paint_cost) >= 60:                             # keep well inside the frame, or slow down
            c, self._paint_cost = sorted(self._paint_cost)[30], []
            want = int(1000 / (FPS if c < .011 else 20))
            if c < .008 or c > .013:
                self._timer.setInterval(want)

    def _paint_prev(self, p: QPainter):
        """The scene being left, fading out over the new one."""
        if self._prev is None:
            return
        a = 1.0 - (time.monotonic() - self._prev_at) * 1000 / FADE_MS
        if a <= 0:
            self._prev = None
            return
        p.setOpacity(_smooth(a))
        p.drawPixmap(0, 0, self._prev)
        p.setOpacity(1.0)
        if not self._timer.isActive():
            QTimer.singleShot(16, self.update)

    def _paint(self, p: QPainter, t: float, cheap: bool = False):
        from .theme import MODE
        self._ensure_base()
        st = STAGES[self.scene]
        light = MODE == "light"
        W, H = self.width(), self.height()
        # the camera eases toward the mouse: parallax by depth
        if not cheap:
            self._look = QPointF(self._look.x() + (self._mouse.x() - self._look.x()) * 0.08,
                                 self._look.y() + (self._mouse.y() - self._look.y()) * 0.08)
        lx, ly = (self._look.x() - 0.5), (self._look.y() - 0.5)
        p.drawPixmap(0, 0, self._base)
        add = QPainter.CompositionMode_Plus if not light else QPainter.CompositionMode_SourceOver
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setRenderHint(QPainter.Antialiasing, True)
        # light beams: drawn into a small layer (light is soft, so a quarter of the pixels is enough), then
        # scaled up over the stage, which also keeps it cheap
        if self._beam is not None:
            q = 4
            lw, lh = max(8, W // q), max(8, H // q)
            if self._beam_layer is None or self._beam_layer.size() != QSize(lw, lh):
                self._beam_layer = QImage(lw, lh, QImage.Format_ARGB32_Premultiplied)
            layer = self._beam_layer
            layer.fill(Qt.transparent)
            lp = QPainter(layer)
            lp.setRenderHint(QPainter.SmoothPixmapTransform, True)
            lp.setCompositionMode(QPainter.CompositionMode_Plus)
            lp.scale(1 / q, 1 / q)
            bw, bh = self._beam_size
            for k, (ox, oy, ang, op, sp) in enumerate(((1.02, -0.08, 180 + st["beam_angle"], 0.95, 0.05),
                                                       (0.70, -0.12, 180 + st["beam_angle"] + 14, 0.45, 0.03))):
                lp.save()
                lp.setOpacity(min(1.0, (op + 0.10 * math.sin(t * 0.4 + k * 2))))
                lp.translate(W * ox + math.sin(t * sp * 2 + k) * W * 0.02 - lx * W * 0.02,
                             H * oy + math.cos(t * sp * 2 + k) * H * 0.015 - ly * H * 0.02)
                lp.rotate(ang + math.sin(t * sp) * 2.5)
                lp.drawImage(QRectF(0, -bh / 2, bw, bh), self._beam)
                lp.restore()
            lp.setOpacity(1.0)
            hz = QRadialGradient(QPointF(W * 1.0, 0), W * 0.38)      # haze where the light enters
            hz.setColorAt(0.0, _c(st["beams"][0], 0.30))
            hz.setColorAt(0.4, _c(st["beams"][1], 0.10))
            hz.setColorAt(1.0, _c(st["beams"][1], 0.0))
            lp.fillRect(QRectF(W * 0.6, 0, W * 0.4, H * 0.45), hz)
            self._pattern(lp, t, st, W, H)
            lp.end()
            p.setCompositionMode(add)
            p.setOpacity(0.35 if light else 0.80)
            p.drawImage(QRectF(0, 0, W, H), layer)
            p.setOpacity(1.0)
        if cheap:                       # the frosted copy only needs the big shapes: base, light, objects
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            self.actor.paint(p)
            self._paint_hero(p, t, st, light, W, H, lx, ly, add)
            return
        # far stars: tiny, twinkling, barely moving
        # (grouped by brightness and drawn as a few batches of round points: far cheaper than one image each)
        p.setCompositionMode(add)
        levels = 6
        buckets = [[] for _ in range(levels)]
        for (x, y, b, ph) in self._far:
            tw = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(t * (0.6 + b) + ph * 6.28))
            k = min(levels - 1, int(tw * b * levels))
            buckets[k].append(QPointF(((x - lx * 0.01) % 1) * W, ((y - ly * 0.01 - t * 0.0015 * b) % 1) * H))
        pen = QPen(QColor(st["star"] if not light else "#3A3A3A"), 1.7, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        for k, pts in enumerate(buckets):
            if pts:
                p.setOpacity((k + 0.5) / levels * (0.55 if light else 0.8))
                p.drawPoints(pts)
        p.setPen(Qt.NoPen)
        for (x, y, b, ph) in self._mid:
            p.setOpacity(b * 0.6 * (0.6 if light else 1.0))
            spr = self._sprite(st["star"] if not light else "#3A3A3A", 4, 0)
            p.drawImage(QPointF(((x - lx * 0.03) % 1) * W, ((y - ly * 0.03 - t * 0.004 * b) % 1) * H), spr)
        self._paint_hero(p, t, st, light, W, H, lx, ly, add)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setOpacity(1.0)
        self.actor.paint(p)
        self._paint_front(p, t, st, light, W, H, lx, ly, add)

    def _pattern(self, p, t, st, W, H):
        """Each part of the app has its own slow figure of light: rays round a compass (Analyse, Colour), orbits (AI),
        signal waves (Fix, Deliver) or silk (Library). Drawn in the small light layer, so it stays soft and cheap."""
        kind = {"lens": "rays", "prism": "rays", "crystal": "orbits", "orb": "orbits", "engine": "waves",
                "archive": "silk"}.get(self.scene)
        if not kind:
            return
        a, b = st["beams"]
        p.setOpacity(1.0)
        p.setBrush(Qt.NoBrush)
        if kind == "rays":
            c, R = QPointF(W * .80, H * .52), H * .62
            for k in range(16):
                an = k * math.pi / 8 + t * .035
                g = QLinearGradient(c, c + QPointF(math.cos(an) * R, math.sin(an) * R))
                g.setColorAt(.12, _c(a, 0.0))
                g.setColorAt(.35, _c(a, .07))
                g.setColorAt(1, _c(a, 0.0))
                p.setPen(QPen(g, 22))
                p.drawLine(c, c + QPointF(math.cos(an) * R, math.sin(an) * R))
            for r, al in ((.40 + .01 * math.sin(t * .5), .05), (.55, .03)):
                p.setPen(QPen(_c(a, al), 14))
                p.drawEllipse(c, H * r, H * r)
        elif kind == "orbits":
            c = QPointF(W * .78, H * .50)
            for k, (r, sp, sz) in enumerate(((.26, .22, 9), (.42, -.14, 13), (.60, .09, 8))):
                rx, ry = H * r, H * r * .62
                p.setPen(QPen(_c(a, .055 - .01 * k), 11))
                p.drawEllipse(c, rx, ry)
                an = t * sp + k * 2.1
                at = c + QPointF(math.cos(an) * rx, math.sin(an) * ry)
                g = QRadialGradient(at, sz * 5)
                g.setColorAt(0, _c(st["star"], .40))
                g.setColorAt(.25, _c(a, .16))
                g.setColorAt(1, _c(a, 0.0))
                p.fillRect(QRectF(at.x() - sz * 5, at.y() - sz * 5, sz * 10, sz * 10), g)
        else:
            n = 30
            for k in range(3):
                pts = []
                for i in range(n + 1):
                    u = i / n
                    if kind == "waves":
                        y = .34 + .20 * k + .055 * math.sin(u * 7.5 - t * .55 + k * 1.7) + .03 * math.sin(u * 12 + t * .4 + k)
                        pts.append(QPointF(u * W, y * H))
                    else:
                        y = -.1 + u * 1.2
                        x = .50 + .17 * k + .10 * math.sin(y * 3.4 + t * .32 + k * .8) + .22 * (1 - y)
                        pts.append(QPointF(x * W, y * H))
                path = QPainterPath(pts[0])
                for q, r in zip(pts[1:], pts[2:]):
                    path.quadTo(q, (q + r) / 2)
                for w, al in ((90, .022), (46, .03), (18, .045)):
                    p.setPen(QPen(_c(a if k != 1 else b, al * (1.5 if k == 1 else 1)), w, Qt.SolidLine, Qt.RoundCap))
                    p.drawPath(path)

    def _paint_hero(self, p, t, st, light, W, H, lx, ly, add):
        # the hero: a Blender turntable loop played one frame per tick, with a bloom glow behind and a faint
        # reflection under it. It stays exactly where it is (whole pixels, fixed size): only the light, stars
        # and bokeh drift, so the object itself never wobbles or shimmers.
        hero = self.hero()
        if not hero:
            return
        hx, hy, hs = st["hero"]
        size = int(round(H * hs))
        cx, cy = int(round(W * hx)), int(round(H * hy))
        n = len(hero.frames)
        i = int(t * HERO_FPS + 1e-6) % n
        rect = QRectF(cx - size // 2, cy - size // 2, size, size)
        g = int(round(size * 0.15))
        p.setCompositionMode(add)
        p.setOpacity(0.85 if not light else 0.3)
        p.drawImage(rect.adjusted(-g, -g, g, g), hero.glows[i])
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.save()                                          # reflection: flipped, faded, a little below
        p.setOpacity(0.10)
        p.translate(cx, cy + int(round(size * 0.95)))
        p.scale(1, -0.35)
        p.drawImage(QRectF(-(size // 2), -(size // 2), size, size), hero.frames[i])
        p.restore()
        p.setOpacity(1.0)
        p.drawImage(rect, hero.frames[i])

    def _paint_front(self, p, t, st, light, W, H, lx, ly, add):
        # near bokeh: big, out of focus, in front of everything; moves the most with the mouse
        p.setCompositionMode(add)
        for (x, y, r, ph) in self._near:
            yy = (y - t * 0.006 - ly * 0.08) % 1.0
            xx = (x - lx * 0.10 + 0.01 * math.sin(t * 0.3 + ph * 6)) % 1.0
            p.setOpacity((0.16 + 0.12 * math.sin(t * 0.5 + ph * 6)) * (0.4 if light else 1.0))
            spr = self._sprite(st["beams"][0], int(r), 1.0)
            p.drawImage(QPointF(xx * W - r, yy * H - r), spr)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setOpacity(1.0)
        if not light:
            p.drawPixmap(0, 0, self._vignette)
