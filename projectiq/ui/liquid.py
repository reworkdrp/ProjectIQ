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
from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QWidget

# vibrant brand ramp: violet → magenta → orange, with a cyan rim
PALETTES = {
    "Volt": ("#C8F23A", "#4FE3C1", "#3A8DFF", "#E8FF8A"),
    "Aurora": ("#7B5CFF", "#FF4FD8", "#FF9A3D", "#3FE0FF"),
    "Lagoon": ("#2F7BFF", "#22D3EE", "#34F5B5", "#B794FF"),
    "Ember": ("#FF3D6E", "#FF8A3D", "#FFD23D", "#FF6BD6"),
    "Orchid": ("#B44BFF", "#FF5CAA", "#7B8CFF", "#5CF2FF"),
    "Citrus": ("#2FE08B", "#C6F432", "#FFB23D", "#3DC9FF"),
}
DEFAULT_PALETTE = "Volt"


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


# ======================================================================= animated hero
class LiquidHero(QWidget):
    """Hero illustration: a calm node graph with signals travelling along its wires (the kind of graph Blender
    and Fusion users work in all day). Animates for a while after it's shown or hovered, then rests; pauses
    whenever it isn't visible or ProjectIQ isn't the active window."""

    def __init__(self, parent=None, height: int = 180, blobs: int = 5, scale: float = 0.45, fps: int = 16,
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
        self._awake_until = 0.0
        self._t_paused = 0.0      # animation time freezes while resting, so it resumes without a jump
        self._t_last = None
        self.setMouseTracking(True)

    AWAKE_SECONDS = 15.0

    def wake(self):
        """Animate for a while (page shown / hovered); then rest so an idle window costs no CPU."""
        self._awake_until = time.perf_counter() + self.AWAKE_SECONDS
        if self.animated and self.isVisible() and not self.timer.isActive():
            self._t_last = time.perf_counter()
            self.timer.start()

    def enterEvent(self, e):
        self.wake()
        super().enterEvent(e)

    def mouseMoveEvent(self, e):
        if time.perf_counter() > self._awake_until - self.AWAKE_SECONDS + 1:
            self.wake()
        super().mouseMoveEvent(e)

    def set_animated(self, on: bool):
        self.animated = on
        if not on:
            self.timer.stop()
        elif self.isVisible():
            self.timer.start()
        self._bg_key = None
        self._frame()

    def showEvent(self, e):
        self._frame()
        self.wake()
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
        """Advance the animation clock and repaint (vector drawing: crisp at any size, almost free to draw)."""
        if self.width() < 8 or self.height() < 8:
            return
        if self.animated and self.img is not None and not self.window().isActiveWindow():
            return  # don't burn CPU while ProjectIQ is in the background
        now = time.perf_counter()
        if self.animated and self.timer.isActive():
            if self._t_last is not None:
                self._t_paused += now - self._t_last
            self._t_last = now
            if now > self._awake_until:
                self.timer.stop()          # rest: the current frame stays on screen
        self.img = True                    # a frame exists
        self.update()

    # ------------------------------------------------------------------ node-graph illustration
    def _layout(self, w: float, h: float):
        """Nodes in three columns wired left to right, placed from the seed so each panel looks different."""
        rnd = random.Random(len(self.blobs) * 31 + int(self.blobs[0][0] * 1000))
        nw = min(118.0, w * 0.2)
        fit = max(1, int((h - 16) // 70))           # how many nodes stack in a column with room between
        cols = [w * 0.16, w * 0.5, w * 0.84]
        nodes = []
        for ci, cx in enumerate(cols):
            count = min(fit, 2 if ci != 1 else 1 + rnd.randint(1, 2))
            nh = min(58.0, (h - 16) / count - 22)
            for k in range(count):
                jitter = max(0.0, (h / (count + 1) - nh) / 2 - 4)
                cy = h * (k + 1) / (count + 1) + rnd.uniform(-jitter, jitter)
                nodes.append((ci, QRectF(cx - nw / 2, cy - nh / 2, nw, nh), rnd.randint(1, 3)))
        wires = []
        for a in nodes:
            for b in nodes:
                if b[0] == a[0] + 1 and rnd.random() < 0.75:
                    wires.append((a[1], b[1], rnd.uniform(0, 1)))
        return nodes, wires

    def paintEvent(self, e):
        from PySide6.QtGui import QLinearGradient, QPainterPath, QPen
        from .theme import C, MODE
        w, h = self.width(), self.height()
        if w < 8 or h < 8:
            return
        t = self._t_paused if self.animated else 2.0
        acc = QColor(C["accent"])
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.5, 0.5, w - 1, h - 1)
        clip = QPainterPath()
        clip.addRoundedRect(r, self.radius * 0.75, self.radius * 0.75)
        p.setClipPath(clip)
        bg = QLinearGradient(0, 0, w, h)
        base = QColor(C["surface"])
        tint = QColor(C["surface2"])
        bg.setColorAt(0, base)
        bg.setColorAt(1, tint)
        p.fillPath(clip, bg)
        glow = QColor(acc)
        glow.setAlphaF(0.10 if MODE == "dark" else 0.07)
        from PySide6.QtGui import QRadialGradient
        rg = QRadialGradient(QPointF(w * 0.5, h * 0.5), max(w, h) * 0.55)
        rg.setColorAt(0, glow)
        g2 = QColor(acc)
        g2.setAlphaF(0.0)
        rg.setColorAt(1, g2)
        p.fillRect(r, rg)
        # dot grid, like a node editor
        dot = QColor(C["text3"])
        dot.setAlphaF(0.22)
        p.setPen(Qt.NoPen)
        p.setBrush(dot)
        step = 18
        for yy in range(step // 2, int(h), step):
            for xx in range(step // 2, int(w), step):
                p.drawEllipse(QPointF(xx, yy), 0.9, 0.9)
        nodes, wires = self._layout(w, h)
        # wires and travelling signals
        for a, b, ph in wires:
            p0 = QPointF(a.right(), a.center().y())
            p3 = QPointF(b.left(), b.center().y())
            dx = (p3.x() - p0.x()) * 0.5
            path = QPainterPath(p0)
            path.cubicTo(QPointF(p0.x() + dx, p0.y()), QPointF(p3.x() - dx, p3.y()), p3)
            wc = QColor(acc)
            wc.setAlphaF(0.45)
            p.setPen(QPen(wc, 1.8))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            u = (t * 0.22 + ph) % 1.0
            pt = path.pointAtPercent(u)
            for rad, al in ((6.0, 0.18), (2.6, 0.95)):
                c = QColor(acc).lighter(130)
                c.setAlphaF(al)
                p.setPen(Qt.NoPen)
                p.setBrush(c)
                p.drawEllipse(pt, rad, rad)
        # nodes
        edge = QColor(C["text"])
        edge.setAlphaF(0.10)
        body = QColor(C["surface3"])
        for ci, rect, rows in nodes:
            p.setPen(QPen(edge, 1))
            p.setBrush(body)
            p.drawRoundedRect(rect, 7, 7)
            head = QRectF(rect.left(), rect.top(), rect.width(), 12)
            hp = QPainterPath()
            hp.addRoundedRect(rect, 7, 7)
            hc = QColor(acc)
            hc.setAlphaF(0.85 if ci == 1 else 0.55)
            p.save()
            p.setClipRect(head)
            p.fillPath(hp, hc)
            p.restore()
            bar = QColor(C["text2"])
            bar.setAlphaF(0.35)
            p.setPen(Qt.NoPen)
            p.setBrush(bar)
            for k in range(rows):
                bw = rect.width() * (0.62 - 0.14 * k)
                p.drawRoundedRect(QRectF(rect.left() + 10, rect.top() + 20 + k * 10, bw, 4), 2, 2)
            sock = QColor(acc).lighter(120)
            p.setBrush(sock)
            if ci > 0:
                p.drawEllipse(QPointF(rect.left(), rect.center().y()), 3.6, 3.6)
            if ci < 2:
                p.drawEllipse(QPointF(rect.right(), rect.center().y()), 3.6, 3.6)
        p.setClipping(False)
        p.setPen(QPen(edge, 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(r, self.radius * 0.75, self.radius * 0.75)
        p.end()


def _streaks(img: QImage, sw: int, sh: int, cols: list[str], strength: float, seed: int = 7) -> None:
    """Hundreds of thin light filaments sweeping in from the top right, bending through one bright knot and
    streaming away to the bottom — drawn additively, with a soft glow pass under them and a little dust."""
    from PySide6.QtGui import QPainterPath, QPen, QRadialGradient
    rnd = random.Random(seed)
    tip = QPointF(sw * 0.74, sh * 0.74)
    layer = QImage(sw, sh, QImage.Format_ARGB32_Premultiplied)
    layer.fill(Qt.transparent)
    p = QPainter(layer)
    p.setRenderHint(QPainter.Antialiasing)
    p.setCompositionMode(QPainter.CompositionMode_Plus)
    n = 170
    for i in range(n):
        t = i / (n - 1)
        spread = (t - 0.5)
        k = rnd.random()
        col = QColor(cols[0] if k < 0.62 else cols[1] if k < 0.84 else cols[2])
        bend = QPointF(tip.x() + spread * sw * 0.035 + rnd.gauss(0, sw * 0.005),
                       tip.y() + spread * sh * 0.08 + rnd.gauss(0, sh * 0.005))
        start = QPointF(sw * (1.03 + 0.06 * spread) + rnd.gauss(0, sw * 0.015),
                        sh * (-0.04 + 0.50 * (t ** 1.3)) + rnd.gauss(0, sh * 0.02))
        end = QPointF(sw * (0.90 + 0.20 * t) + rnd.gauss(0, sw * 0.015), sh * 1.06)
        path = QPainterPath(start)
        path.cubicTo(QPointF(sw * (0.90 + 0.08 * spread), sh * (0.14 + 0.32 * t)),
                     QPointF(bend.x() - sw * 0.07, bend.y() - sh * (0.28 - 0.10 * t)), bend)
        path.cubicTo(QPointF(bend.x() - sw * 0.03, bend.y() + sh * (0.08 + 0.06 * t)),
                     QPointF(sw * (0.84 + 0.12 * t), sh * (0.96 + 0.02 * spread)), end)
        col.setAlphaF(min(1.0, strength * (0.07 + 0.28 * rnd.random() ** 2)))
        p.setPen(QPen(col, 0.5 + 1.1 * rnd.random() ** 3))
        p.drawPath(path)
    p.end()
    # glow: the same light, blurred (down- and up-scaled) and added underneath
    small = layer.scaled(max(1, sw // 10), max(1, sh // 10), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    glow = small.scaled(sw, sh, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setCompositionMode(QPainter.CompositionMode_Plus)
    p.setOpacity(0.8)
    p.drawImage(0, 0, glow)
    p.setOpacity(1.0)
    p.drawImage(0, 0, layer)
    knot = QRadialGradient(tip, max(sw, sh) * 0.09)
    c0 = QColor(cols[3])
    c0 = QColor(cols[0])
    c0.setAlphaF(0.22 * strength)
    c1 = QColor(cols[0])
    c1.setAlphaF(0.0)
    knot.setColorAt(0, c0)
    knot.setColorAt(1, c1)
    p.fillRect(QRectF(0, 0, sw, sh), knot)
    for _ in range(260):                                     # dust drifting around the light
        a = rnd.random() * math.tau
        r = abs(rnd.gauss(0, 0.16)) * max(sw, sh)
        x, y = tip.x() + math.cos(a) * r * 1.2, tip.y() + math.sin(a) * r * 0.8
        d = QColor(cols[0] if rnd.random() < 0.7 else cols[1])
        d.setAlphaF(min(1.0, strength * rnd.random() * 0.5))
        p.setPen(Qt.NoPen)
        p.setBrush(d)
        s_ = 0.4 + rnd.random() * 1.2
        p.drawEllipse(QPointF(x, y), s_, s_)
    p.end()


def backdrop_image(w: int, h: int, scale: float | None = None, glass: bool = False) -> QImage:
    """Dark: near-black with a faint dot grid and a sweep of glowing light filaments. Light: a pale base with a
    soft accent wash."""
    from PySide6.QtGui import QLinearGradient, QRadialGradient
    from .theme import C, M, MODE
    if MODE == "dark":
        sc = scale or 0.6                      # finer than the light wash: the filaments are thin lines
        sw, sh = max(8, int(w * sc)), max(8, int(h * sc))
        img = QImage(sw, sh, QImage.Format_ARGB32_Premultiplied)
        img.fill(QColor(C["bg"]))
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        dot = QColor(255, 255, 255, 14)
        p.setPen(Qt.NoPen)
        p.setBrush(dot)
        step = 17
        for yy in range(step // 2, sh, step):
            for xx in range(step // 2, sw, step):
                p.drawEllipse(QPointF(xx, yy), 0.55, 0.55)
        p.end()
        _streaks(img, sw, sh, [C["accent"], C["accent2"], C["accent3"], C["rim"]], 0.85)
        p = QPainter(img)                                        # keep the left (sidebar, titles) calm
        fade = QLinearGradient(0, 0, sw * 0.55, 0)
        fade.setColorAt(0, QColor(C["bg"]))
        c = QColor(C["bg"])
        c.setAlphaF(0.0)
        fade.setColorAt(1, c)
        p.fillRect(QRectF(0, 0, sw * 0.55, sh), fade)
        p.end()
        return img
    scale = scale or 0.45
    sw, sh = max(8, int(w * scale)), max(8, int(h * scale))
    img = QImage(sw, sh, QImage.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    base = QLinearGradient(0, 0, sw, sh)
    base.setColorAt(0, QColor(C["bg"]))
    base.setColorAt(1, QColor(C["bg2"]))
    p.fillRect(QRectF(0, 0, sw, sh), base)
    cols = [C["accent"], C["accent2"], C["accent3"], C["rim"]]
    glow = M.get("glow", 0.25) * 0.45      # calm: one soft accent light, nothing competing with the content
    for (fx, fy, fr, ci, al) in ((0.95, -0.05, 0.55, 0, 1.0), (0.02, 1.05, 0.45, 0, 0.45)):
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
        # a few small, clear bubbles in two corners: liquid glass as an accent, never competing with the content
        balls = [(sw * 0.90, sh * 0.07, m * 0.055), (sw * 0.975, sh * 0.19, m * 0.028),
                 (sw * 0.82, sh * 0.03, m * 0.02), (sw * 0.95, sh * 0.93, m * 0.05), (sw * 0.87, sh * 0.985, m * 0.022)]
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
        self._pm = None          # full-size, device-resolution pixmap: painting is a plain copy of the dirty rect
        self._key = None
        self._pending = QTimer(self)
        self._pending.setSingleShot(True)
        self._pending.setInterval(160)
        self._pending.timeout.connect(self._rebuild)
        self.glass = False        # no bubbles: a calm, flat backdrop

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
            from PySide6.QtGui import QPixmap
            dpr = self.devicePixelRatioF()
            full = self._img.scaled(int(self.width() * dpr), int(self.height() * dpr), Qt.IgnoreAspectRatio,
                                    Qt.SmoothTransformation)
            self._pm = QPixmap.fromImage(full)
            self._pm.setDevicePixelRatio(dpr)
        except Exception:      # never let decoration break the window
            self._img, self._pm = None, None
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
        r = e.rect()
        if self._pm is None:
            p.fillRect(r, QColor(C["bg"]))
        elif self._pm.width() < self.width() * self._pm.devicePixelRatio() - 1 or \
                self._pm.height() < self.height() * self._pm.devicePixelRatio() - 1:
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)   # mid-resize: stretch until the rebuild
            p.drawPixmap(QRectF(self.rect()), self._pm, QRectF(self._pm.rect()))
        else:
            dpr = self._pm.devicePixelRatio()
            p.drawPixmap(r, self._pm, QRect(int(r.x() * dpr), int(r.y() * dpr), int(r.width() * dpr),
                                             int(r.height() * dpr)))
        p.end()
