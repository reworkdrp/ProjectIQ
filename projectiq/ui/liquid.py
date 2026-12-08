"""Real-time 3D liquid: shaded metaballs rendered with numpy (no GPU or OpenGL needed).

Used for the liquid cursor, the animated hero on the Dashboard and Pro pages, and the logo.
Each frame computes a metaball field, derives a surface normal from its gradient and shades it with
diffuse + specular + Fresnel rim lighting and an iridescent colour ramp, so blobs read as glossy 3D liquid
that stretches, splits and merges.
"""
from __future__ import annotations

import math
import random
import time

import numpy as np
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QImage, QPainter, QRegion
from PySide6.QtWidgets import QApplication, QWidget

# vibrant brand ramp: violet → magenta → orange, with a cyan rim
PALETTES = {
    "Aurora": ("#7B5CFF", "#FF4FD8", "#FF9A3D", "#3FE0FF"),
    "Lagoon": ("#2F7BFF", "#22D3EE", "#34F5B5", "#B794FF"),
    "Ember": ("#FF3D6E", "#FF8A3D", "#FFD23D", "#FF6BD6"),
    "Orchid": ("#B44BFF", "#FF5CAA", "#7B8CFF", "#5CF2FF"),
    "Citrus": ("#2FE08B", "#C6F432", "#FFB23D", "#3DC9FF"),
}
DEFAULT_PALETTE = "Aurora"


def _rgb(hex_: str) -> np.ndarray:
    c = QColor(hex_)
    return np.array([c.redF(), c.greenF(), c.blueF()], dtype=np.float32)


class LiquidRenderer:
    """Shades a set of balls [(x, y, r), ...] (pixel units) into a premultiplied ARGB QImage."""

    def __init__(self, palette: str = DEFAULT_PALETTE):
        self._grid_key = None
        self.set_palette(palette)
        L = np.array([-0.45, -0.65, 0.62], dtype=np.float32)
        self.L = L / np.linalg.norm(L)
        H = self.L + np.array([0, 0, 1], dtype=np.float32)
        self.H = H / np.linalg.norm(H)

    def set_palette(self, name: str):
        cols = PALETTES.get(name, PALETTES[DEFAULT_PALETTE])
        self.c = [_rgb(h) for h in cols]

    def _grid(self, w: int, h: int):
        if self._grid_key != (w, h):
            self.X, self.Y = np.meshgrid(np.arange(w, dtype=np.float32) + 0.5,
                                         np.arange(h, dtype=np.float32) + 0.5)
            self._grid_key = (w, h)
        return self.X, self.Y

    def render(self, w: int, h: int, balls, t: float = 0.0, threshold: float = 0.25,
               depth: float = 1.0, opacity: float = 1.0) -> QImage:
        """balls: [(x, y, r)] in pixels; r is the visible radius of an isolated ball."""
        w, h = max(1, int(w)), max(1, int(h))
        X, Y = self._grid(w, h)
        f, gx, gy, rmax = self._field(w, h, balls, threshold)
        return self._shade(X, Y, f, gx, gy, rmax, w, h, t, threshold, depth, opacity)

    def _field(self, w: int, h: int, balls, threshold: float):
        X, Y = self._grid(w, h)
        f = np.zeros((h, w), dtype=np.float32)
        gx = np.zeros_like(f)
        gy = np.zeros_like(f)
        self._wr = np.zeros_like(f)   # Σ weight·radius → local drop size, so small drops bend light less
        rmax = 1.0
        # smooth polynomial kernel (1 - d²/R²)³: no singularity, so the surface is a soft dome
        reach = 1.0 / math.sqrt(1.0 - threshold ** (1.0 / 3.0))
        for (bx, by, br) in balls:
            if br <= 0.2:
                continue
            R = br * reach
            rmax = max(rmax, br)
            x0, x1 = max(0, int(bx - R) - 1), min(w, int(bx + R) + 2)
            y0, y1 = max(0, int(by - R) - 1), min(h, int(by + R) + 2)
            if x0 >= x1 or y0 >= y1:
                continue
            dx = X[y0:y1, x0:x1] - np.float32(bx)
            dy = Y[y0:y1, x0:x1] - np.float32(by)
            q = (dx * dx + dy * dy) / np.float32(R * R)
            inside = q < 1.0
            om = np.where(inside, 1.0 - q, 0.0).astype(np.float32)
            om3 = om * om * om
            f[y0:y1, x0:x1] += om3
            self._wr[y0:y1, x0:x1] += om3 * np.float32(br)
            k = np.float32(-6.0 / (R * R)) * om * om
            gx[y0:y1, x0:x1] += k * dx
            gy[y0:y1, x0:x1] += k * dy
        return f, gx, gy, rmax

    def _local_radius(self, f):
        return self._wr / np.maximum(f, 1e-4)

    def _normals(self, f, gx, gy, rmax, threshold, depth):
        e = f - np.float32(threshold)
        g = np.sqrt(gx * gx + gy * gy) + 1e-6
        hs = np.float32(depth * 1.15) * self._local_radius(f)
        se = np.sqrt(np.maximum(e, 1e-4))
        k = hs / (2.0 * se)
        nx = -gx * k
        ny = -gy * k
        inv = 1.0 / np.sqrt(nx * nx + ny * ny + 1.0)
        return e, g, nx * inv, ny * inv, inv

    def _shade(self, X, Y, f, gx, gy, rmax, w, h, t, threshold, depth, opacity) -> QImage:
        e = f - np.float32(threshold)
        g = np.sqrt(gx * gx + gy * gy) + 1e-6
        alpha = np.clip(e / g + 0.5, 0.0, 1.0) * np.float32(opacity)
        # height = Hs·sqrt(f - thr): steep at the rim, flat on top → a rounded, glossy 3D drop
        hs = np.float32(depth * rmax * 1.15)
        se = np.sqrt(np.maximum(e, 1e-4))
        k = hs / (2.0 * se)
        nx = -gx * k
        ny = -gy * k
        inv = 1.0 / np.sqrt(nx * nx + ny * ny + 1.0)
        nx *= inv
        ny *= inv
        nz = inv
        diff = np.clip(nx * self.L[0] + ny * self.L[1] + nz * self.L[2], 0.0, 1.0)
        spec = np.clip(nx * self.H[0] + ny * self.H[1] + nz * self.H[2], 0.0, 1.0) ** 60
        fres = (1.0 - nz) ** 3
        # iridescent ramp across the surface, drifting with time
        u = 0.5 + 0.5 * np.sin(nx * 1.8 - ny * 1.2 + (X / max(w, 1)) * 2.4 + (Y / max(h, 1)) * 0.8
                               + np.float32(t * 0.6))
        a, b, c, rim = self.c
        u3 = u[..., None]
        base = np.where(u3 < 0.5, a + (b - a) * (u3 * 2.0), b + (c - b) * ((u3 - 0.5) * 2.0))
        col = (base * (0.32 + 0.78 * diff[..., None]) + rim * (fres[..., None] * 0.65)
               + spec[..., None] * 0.9)
        col = np.clip(col, 0.0, 1.0) * alpha[..., None]
        out = np.empty((h, w, 4), dtype=np.uint8)
        out[..., 0] = (col[..., 2] * 255.0).astype(np.uint8)   # B
        out[..., 1] = (col[..., 1] * 255.0).astype(np.uint8)   # G
        out[..., 2] = (col[..., 0] * 255.0).astype(np.uint8)   # R
        out[..., 3] = (alpha * 255.0).astype(np.uint8)
        img = QImage(out.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied)
        return img.copy()  # detach from the numpy buffer


    def render_glass(self, bg: QImage, balls, t: float = 0.0, threshold: float = 0.25,
                     refraction: float = 1.0, shadow: bool = True, bevel: float = 0.95,
                     dispersion: float = 1.0, light_ui: bool = True) -> QImage:
        """Liquid glass in the style of a thick, clear slab: a perfectly flat, clear centre and a rounded bevel
        at the edge where the background is bent, a bright specular rim, a soft inner glow, a slowly shifting
        spectral fringe along the edge and a soft contact shadow.

        `bg` holds the pixels behind the glass (same size). Returns a premultiplied image that is transparent
        outside the glass and its shadow."""
        w, h = bg.width(), bg.height()
        X, Y = self._grid(w, h)
        f, gx, gy, rmax = self._field(w, h, balls, threshold)
        e = f - np.float32(threshold)
        g = np.sqrt(gx * gx + gy * gy) + 1e-6
        d = e / g                                            # ≈ distance inside the edge, in pixels
        alpha = np.clip(d + 0.5, 0.0, 1.0)
        R = self._local_radius(f)
        # rounded 3D body: the curved part spans most of the drop, so it reads as a thick glass bead or pill
        # (big shapes keep a calmer, wider top so they don't look like a fish-eye)
        B = np.maximum(np.minimum(R * np.float32(bevel), 10.0 + R * np.float32(bevel * 0.55)), 2.0)
        s = np.clip((B - np.maximum(d, 0.0)) / B, 0.0, 1.0)
        nz = np.sqrt(np.maximum(1.0 - s * s, 0.0))
        ux, uy = gx / g, gy / g                              # unit vector pointing inwards
        nx, ny = -ux * s, -uy * s                            # surface normal (xy) points outwards
        src = bg.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        bpl = src.bytesPerLine()
        arr = np.frombuffer(src.constBits(), dtype=np.uint8, count=bpl * h).reshape(h, bpl // 4, 4)[:, :w]
        bgf = arr[..., :3].astype(np.float32) * (1.0 / 255.0)   # B, G, R
        # refraction through a curved lens: magnified middle, strongly bent rim
        T = B * np.float32(1.25 * refraction) * (s ** 1.25)

        def sample(scale: float, ch: int):
            fx = np.clip(X - 0.5 + ux * T * scale, 0, w - 1.001)
            fy = np.clip(Y - 0.5 + uy * T * scale, 0, h - 1.001)
            x0 = fx.astype(np.int32)
            y0 = fy.astype(np.int32)
            ax = fx - x0
            ay = fy - y0
            x1 = np.minimum(x0 + 1, w - 1)
            y1 = np.minimum(y0 + 1, h - 1)
            c = bgf[..., ch]
            top = c[y0, x0] * (1 - ax) + c[y0, x1] * ax
            bot = c[y1, x0] * (1 - ax) + c[y1, x1] * ax
            return top * (1 - ay) + bot * ay
        k = np.float32(0.09 * dispersion)
        refr = np.stack([sample(1.0 + 2 * k, 0), sample(1.0 + k, 1), sample(1.0, 2)], axis=-1)  # spectral split
        # lighting from the upper left
        Lx, Ly = -0.5, -0.86
        facing = np.clip(nx * Lx + ny * Ly, 0.0, 1.0)
        away = np.clip(-(nx * Lx + ny * Ly), 0.0, 1.0)
        rim = np.clip(1.0 - d / 1.6, 0.0, 1.0) * alpha         # hairline right at the edge
        white = np.float32(1.0)
        col = refr.copy()
        # volume: light passes through more glass near the bottom → slightly denser, cooler there
        col = col * (1.0 - 0.07 * np.clip(-ny, 0, 1) * 0 - 0.06 * np.clip(ny, 0, 1) * s)[..., None]
        # reflection of a soft light source: a broad bright band inside the upper curve
        band = np.clip((-ny - 0.18) * 2.2, 0.0, 1.0) * np.clip((s - 0.18) * 3.0, 0.0, 1.0) * \
            np.clip((0.97 - s) * 6.0, 0.0, 1.0)
        # caustic: light focused through the glass brightens the inside of the lower rim
        caustic = np.clip(ny, 0.0, 1.0) ** 2 * s ** 2
        spec = np.clip(nx * -0.45 + ny * -0.6 + nz * 0.66, 0.0, 1.0) ** 70   # small sharp glint
        col = col + (white - col) * (0.38 * band + 0.30 * facing ** 4 + 0.22 * caustic + 0.9 * spec)[..., None]
        col = col * (1.0 - 0.10 * away ** 3)[..., None]
        # slowly drifting spectral sheen along the lower edge (the iridescent fringe)
        hue = np.arctan2(uy, ux) + np.float32(t * 0.9)
        spec_col = np.stack([0.5 + 0.5 * np.sin(hue + 4.19), 0.5 + 0.5 * np.sin(hue + 2.09),
                             0.5 + 0.5 * np.sin(hue)], axis=-1)        # BGR rainbow
        fringe = (s ** 3 * away * 0.5 * dispersion)[..., None]
        col = col * (1 - fringe) + spec_col * fringe
        col = col + (white - col) * (rim * (0.5 + 0.4 * facing))[..., None]
        col = np.clip(col, 0.0, 1.0)
        out_a = alpha
        out_rgb = col * alpha[..., None]
        if shadow:
            off = max(3, int(rmax * 0.30))
            fs = np.zeros_like(f)
            fs[off:, :] = f[:-off, :]
            es = fs - np.float32(threshold * 0.40)
            sh = np.clip(es * 0.9, 0.0, 1.0) * (0.16 if light_ui else 0.32)
            sh = sh * (1.0 - alpha)
            out_a = alpha + sh
        out = np.empty((h, w, 4), dtype=np.uint8)
        out[..., :3] = (out_rgb * 255.0).astype(np.uint8)
        out[..., 3] = (np.clip(out_a, 0.0, 1.0) * 255.0).astype(np.uint8)
        img = QImage(out.data, w, h, w * 4, QImage.Format_ARGB32_Premultiplied)
        return img.copy()


_shared: LiquidRenderer | None = None


def renderer() -> LiquidRenderer:
    global _shared
    if _shared is None:
        _shared = LiquidRenderer()
    return _shared


def set_palette(name: str) -> None:
    renderer().set_palette(name)


def gradient_tile(w: int, h: int, radius: float, palette: str | None = None, highlights: bool = True) -> QImage:
    """Vibrant diagonal gradient in a rounded tile, with soft light spots, for glass to sit on."""
    from PySide6.QtGui import QLinearGradient, QPainterPath, QRadialGradient
    from .theme import C, GRADIENTS
    cols = GRADIENTS[palette] if palette else (C["accent"], C["accent2"], C["accent3"], C["rim"])
    img = QImage(max(1, int(w)), max(1, int(h)), QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
    p.setClipPath(path)
    lg = QLinearGradient(0, 0, w, h)
    lg.setColorAt(0.0, QColor(cols[3]))
    lg.setColorAt(0.35, QColor(cols[0]))
    lg.setColorAt(0.7, QColor(cols[1]))
    lg.setColorAt(1.0, QColor(cols[2]))
    p.fillRect(QRectF(0, 0, w, h), lg)
    if highlights:
        for fx, fy, fr, al in ((0.25, 0.15, 0.55, 0.40), (0.85, 0.9, 0.5, 0.25)):
            rg = QRadialGradient(QPointF(w * fx, h * fy), max(w, h) * fr)
            rg.setColorAt(0, QColor(255, 255, 255, int(255 * al)))
            rg.setColorAt(1, QColor(255, 255, 255, 0))
            p.fillRect(QRectF(0, 0, w, h), rg)
    p.end()
    return img


_LOGO_CACHE: dict = {}


def logo_image(size: int, palette: str = DEFAULT_PALETTE, small: bool | None = None) -> QImage:
    """ProjectIQ logo: the glass "IQ" emblem with its orbit ring and star, on a night-violet tile.
    `small` uses the zoomed-in artwork that stays readable at 16–48 px (default: when size <= 48)."""
    from ..core.paths import resource_root
    small = size <= 48 if small is None else small
    name = "logo_small.png" if small else "logo.png"
    src = _LOGO_CACHE.get(name)
    if src is None:
        src = QImage(str(resource_root() / "assets" / name))
        if src.isNull():  # fall back to the installer icon artwork
            src = QImage(str(resource_root() / "assets" / "projectiq.png"))
        src = src.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        _LOGO_CACHE[name] = src
    if src.isNull():
        img = QImage(int(size), int(size), QImage.Format_ARGB32_Premultiplied)
        img.fill(QColor("#140C28"))
        return img
    return src.scaled(int(size), int(size), Qt.KeepAspectRatio, Qt.SmoothTransformation)


# ======================================================================= liquid cursor
class LiquidCursor(QWidget):
    """Liquid-glass droplets that follow the mouse and refract the app underneath them.

    The overlay never takes mouse input and only repaints the area around the drops. While the mouse moves it
    runs at ~60 fps; once the drops settle it refreshes a few times a second (so the lens keeps showing what is
    underneath), and it stops completely when the pointer leaves the window.
    """

    N = 6

    def __init__(self, host: QWidget):
        super().__init__(host)
        self.host = host
        self.enabled = True
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.radius = [12.0, 9.0, 7.4, 6.0, 4.9, 3.9]
        self._grabbing = False
        self.pts = [QPointF(-200, -200) for _ in range(self.N)]
        self.vel = [QPointF(0, 0) for _ in range(self.N)]
        self.target = QPointF(-200, -200)
        self.splash: list[list[float]] = []   # x, y, vx, vy, r, life
        self.inside = False
        self.img: QImage | None = None
        self.img_rect = QRect()
        self.t0 = time.perf_counter()
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(self._tick)
        host.installEventFilter(self)
        QApplication.instance().installEventFilter(self)
        self.destroyed.connect(self._detach)
        self.setGeometry(host.rect())
        self.raise_()

    def _detach(self, *_):
        app = QApplication.instance()
        if app is not None:
            try:
                app.removeEventFilter(self)
            except RuntimeError:
                pass

    def set_enabled(self, on: bool):
        self.enabled = on
        if not on:
            self.timer.stop()
            self._invalidate()
            self.img = None
        self.setVisible(on)

    # -------------------------------------------------------------- input
    def eventFilter(self, obj: QObject, e: QEvent) -> bool:
        host = self.__dict__.get("host")
        if host is None:          # not fully constructed, or being torn down
            return False
        et = e.type()
        if obj is host and et == QEvent.Resize:
            self.setGeometry(self.host.rect())
            self.raise_()
        elif not self.enabled:
            return False
        elif et == QEvent.MouseMove or et == QEvent.HoverMove:
            self._follow()
        elif et == QEvent.MouseButtonPress:
            self._follow()
            self._splash()
        elif et == QEvent.Leave and obj is self.host:
            self.inside = False
            self._start()
        return False

    def _follow(self):
        p = self.mapFromGlobal(QCursor.pos())
        if not self.rect().contains(p):
            self.inside = False
            return self._start()
        if not self.inside:
            for i in range(self.N):
                self.pts[i] = QPointF(p)
                self.vel[i] = QPointF(0, 0)
            self.inside = True
        self.target = QPointF(p)
        self.raise_()
        self._start()

    def _splash(self):
        for _ in range(7):
            a = random.uniform(0, 2 * math.pi)
            sp = random.uniform(2.5, 5.5)
            self.splash.append([self.target.x(), self.target.y(), math.cos(a) * sp, math.sin(a) * sp,
                                random.uniform(2.8, 4.6), 1.0])
        self._start()

    def _start(self):
        self.timer.setInterval(16)
        if not self.timer.isActive():
            self.timer.start()

    # -------------------------------------------------------------- simulation
    def _tick(self):
        head_k, follow_k, damp = 0.55, 0.32, 0.62
        moving = False
        for i in range(self.N):
            goal = self.target if i == 0 else self.pts[i - 1]
            k = head_k if i == 0 else follow_k
            d = goal - self.pts[i]
            self.vel[i] = self.vel[i] * damp + d * k
            self.pts[i] = self.pts[i] + self.vel[i]
            if abs(d.x()) + abs(d.y()) > 0.25 or abs(self.vel[i].x()) + abs(self.vel[i].y()) > 0.25:
                moving = True
        for s in self.splash:
            s[0] += s[2]
            s[1] += s[3]
            s[2] *= 0.86
            s[3] = s[3] * 0.86 + 0.25
            s[5] -= 0.045
        self.splash = [s for s in self.splash if s[5] > 0]
        self._render()
        if not moving and not self.splash:
            if self.inside:
                self.timer.setInterval(120)   # idle: keep the lens content fresh at low cost
            else:
                self.timer.stop()

    def _balls(self):
        speed = math.hypot(self.vel[0].x(), self.vel[0].y())
        squash = 1.0 + min(0.35, speed * 0.02)
        balls = []
        if self.inside:
            for i in range(self.N):
                balls.append((self.pts[i].x(), self.pts[i].y(), self.radius[i] * (squash if i == 0 else 1.0)))
        for s in self.splash:
            balls.append((s[0], s[1], s[4] * max(0.0, s[5])))
        return balls

    def _invalidate(self):
        if not self.img_rect.isNull():
            self.update(self.img_rect)

    def _render(self):
        balls = self._balls()
        old = QRect(self.img_rect)
        if not balls:
            self.img, self.img_rect = None, QRect()
            if not old.isNull():
                self.update(old)
            return
        m = 14
        x0 = int(min(b[0] - b[2] for b in balls)) - m
        y0 = int(min(b[1] - b[2] for b in balls)) - m
        x1 = int(max(b[0] + b[2] for b in balls)) + m
        y1 = int(max(b[1] + b[2] for b in balls)) + m
        rect = QRect(x0, y0, x1 - x0, y1 - y0).intersected(self.rect())
        if rect.isEmpty():
            self.img, self.img_rect = None, QRect()
            if not old.isNull():
                self.update(old)
            return
        dpr = self.devicePixelRatioF()
        local = [((bx - rect.x()) * dpr, (by - rect.y()) * dpr, br * dpr) for bx, by, br in balls]
        img = renderer().render_glass(self._grab(rect, dpr), local, t=time.perf_counter() - self.t0)
        img.setDevicePixelRatio(dpr)
        self.img, self.img_rect = img, rect
        self.update(old.united(rect) if not old.isNull() else rect)

    def _grab(self, rect: QRect, dpr: float) -> QImage:
        """What the app looks like under `rect`, without the drops themselves."""
        from .theme import C
        bg = QImage(max(1, int(rect.width() * dpr)), max(1, int(rect.height() * dpr)),
                    QImage.Format_ARGB32_Premultiplied)
        bg.setDevicePixelRatio(dpr)
        bg.fill(QColor(C["bg"]))
        p = QPainter(bg)
        self._grabbing = True
        try:
            self.host.render(p, QPoint(0, 0), QRegion(rect),
                             QWidget.RenderFlag.DrawWindowBackground | QWidget.RenderFlag.DrawChildren)
        finally:
            self._grabbing = False
            p.end()
        bg.setDevicePixelRatio(1.0)
        return bg

    def paintEvent(self, e):
        if self.img is None or self._grabbing:
            return
        p = QPainter(self)
        p.drawImage(self.img_rect.topLeft(), self.img)
        p.end()


# ======================================================================= animated hero
class LiquidHero(QWidget):
    """Clear liquid-glass drops drifting and merging over a vibrant gradient. Renders at reduced resolution
    and pauses whenever it isn't visible or ProjectIQ isn't the active window."""

    def __init__(self, parent=None, height: int = 180, blobs: int = 5, scale: float = 0.6, fps: int = 24,
                 seed: int = 7, radius: float = 16):
        super().__init__(parent)
        self.setMinimumHeight(height)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.scale = scale
        self.radius = radius
        rnd = random.Random(seed)
        self.blobs = [(rnd.uniform(0.15, 0.85), rnd.uniform(0.3, 0.7), rnd.uniform(0.10, 0.17),
                       rnd.uniform(0.22, 0.5) * rnd.choice((-1, 1)), rnd.uniform(0, 6.28), rnd.uniform(0.08, 0.2))
                      for _ in range(blobs)]
        self.t0 = time.perf_counter()
        self.img: QImage | None = None
        self._bg: QImage | None = None
        self._bg_key = None
        self.animated = True
        self.timer = QTimer(self)
        self.timer.setInterval(int(1000 / fps))
        self.timer.timeout.connect(self._frame)

    def set_animated(self, on: bool):
        self.animated = on
        if not on:
            self.timer.stop()
        elif self.isVisible():
            self.timer.start()
        self._bg_key = None
        self._frame()

    def showEvent(self, e):
        if self.animated:
            self.timer.start()
        self._frame()
        super().showEvent(e)

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def balls_at(self, t: float, w: float, h: float):
        out = []
        m = min(w, h)
        for (cx, cy, r, spd, ph, amp) in self.blobs:
            a = ph + t * spd
            rr = r * m * 1.6 * (1.0 + 0.07 * math.sin(t * 1.5 + ph))
            x = (cx + math.cos(a) * amp) * w
            y = (cy + math.sin(a * 1.3) * amp * 0.9) * h
            # keep every drop fully inside the frame
            x = min(max(x, rr * 1.15), w - rr * 1.15)
            y = min(max(y, rr * 1.15), h - rr * 1.15)
            out.append((x, y, rr))
        return out

    def _frame(self):
        from .theme import C
        w, h = self.width(), self.height()
        if w < 8 or h < 8:
            return
        if self.animated and self.img is not None and not self.window().isActiveWindow():
            return  # don't burn CPU while ProjectIQ is in the background
        k = self.devicePixelRatioF() * self.scale
        key = (int(w * k), int(h * k), C["accent"])
        if self._bg_key != key:
            self._bg = gradient_tile(key[0], key[1], self.radius * k)
            self._bg_key = key
        t = time.perf_counter() - self.t0 if self.animated else 2.0
        balls = [(x * k, y * k, r * k) for x, y, r in self.balls_at(t, w, h)]
        glass = renderer().render_glass(self._bg, balls, t=t, refraction=1.3, dispersion=1.2, light_ui=False)
        img = self._bg.copy()
        p = QPainter(img)
        p.setCompositionMode(QPainter.CompositionMode_SourceAtop)
        p.drawImage(0, 0, glass)
        p.end()
        self.img = img
        self.update()

    def paintEvent(self, e):
        if self.img is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawImage(QRectF(self.rect()), self.img)
        p.end()


# ======================================================================= backdrop
def backdrop_image(w: int, h: int, scale: float = 0.45, glass: bool = True) -> QImage:
    """Pale (or dark) base with soft colour washes and a few large liquid-glass shapes refracting them."""
    from PySide6.QtGui import QLinearGradient, QRadialGradient
    from .theme import C, M, MODE
    sw, sh = max(8, int(w * scale)), max(8, int(h * scale))
    img = QImage(sw, sh, QImage.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    base = QLinearGradient(0, 0, sw, sh)
    base.setColorAt(0, QColor(C["bg"]))
    base.setColorAt(1, QColor(C["bg2"]))
    p.fillRect(QRectF(0, 0, sw, sh), base)
    cols = [C["accent"], C["accent2"], C["accent3"], C["rim"]]
    glow = M.get("glow", 0.25)
    for (fx, fy, fr, ci, al) in ((0.92, 0.04, 0.42, 1, 1.0), (0.70, 0.18, 0.30, 0, 0.8), (0.05, 0.95, 0.45, 3, 0.9),
                                 (0.30, 1.05, 0.35, 2, 0.8), (0.55, 0.55, 0.30, 0, 0.35)):
        rg = QRadialGradient(QPointF(sw * fx, sh * fy), max(sw, sh) * fr)
        c0 = QColor(cols[ci])
        c0.setAlphaF(min(1.0, glow * al))
        c1 = QColor(cols[ci])
        c1.setAlphaF(0.0)
        rg.setColorAt(0.0, c0)
        rg.setColorAt(1.0, c1)
        p.fillRect(QRectF(0, 0, sw, sh), rg)
    p.end()
    if glass:
        m = min(sw, sh)
        balls = [(sw * 0.80, sh * 0.08, m * 0.17), (sw * 0.92, sh * 0.13, m * 0.14), (sw * 0.69, sh * 0.06, m * 0.10),
                 (sw * 0.06, sh * 0.93, m * 0.21), (sw * 0.19, sh * 0.99, m * 0.12),
                 (sw * 0.58, sh * 0.86, m * 0.065), (sw * 0.63, sh * 0.89, m * 0.04)]
        g = renderer().render_glass(img, balls, t=0.8, refraction=1.2, light_ui=MODE == "light")
        p = QPainter(img)
        p.drawImage(0, 0, g)
        p.end()
    return img


class AuroraBackdrop(QWidget):
    """Window background. Re-rendered (debounced) when the window is resized or the theme changes."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Root")
        self._img: QImage | None = None
        self._key = None
        self._pending = QTimer(self)
        self._pending.setSingleShot(True)
        self._pending.setInterval(160)
        self._pending.timeout.connect(self._rebuild)
        self.glass = True

    def invalidate(self):
        self._key = None
        self._rebuild()

    def _want_key(self):
        from .theme import C, MODE
        return (self.width(), self.height(), C["accent"], MODE, self.glass)

    def _rebuild(self):
        key = self._want_key()
        if self.width() < 8 or self.height() < 8:
            return
        try:
            self._img = backdrop_image(self.width(), self.height(), glass=self.glass)
        except Exception:      # never let decoration break the window
            self._img = None
        self._key = key
        self.update()

    def paintEvent(self, e):
        from .theme import C
        if self._key != self._want_key():
            if self._img is None:
                self._rebuild()
            else:
                self._pending.start()
        p = QPainter(self)
        if self._img is None:
            p.fillRect(self.rect(), QColor(C["bg"]))
        else:
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            p.drawImage(QRectF(self.rect()), self._img)
        p.end()
