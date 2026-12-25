"""ProjectIQ's mark: an "IQ" — a ring with a tail (the Q) around a dot (the i).

Drawn in code (crisp at any size) with eased gradients: the ring sweeps from a pale champagne highlight through
the accent to a deep bronze, every stop placed on a smooth ease curve and blended in linear light, so there are
no bands or muddy midpoints. A soft gloss runs across the top, the dot is lit from the upper left, and larger
sizes get a gentle bloom. Any accent colour works: the ramp is derived from it."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QConicalGradient, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPixmap, QRadialGradient)

BRAND = "#E9A84F"          # the mark's base colour on icons, installer and splash
TILE = "#120D09"           # app-icon tile behind the mark

# geometry on a 64-unit canvas
_C = 32.0                  # ring centre
_R = 20.5                  # ring radius
_W = 7.4                   # stroke width
_A0, _SWEEP = 34.0, 304.7  # ring starts at 34° and runs counter-clockwise, leaving the gap for the tail
_TAIL = ((45.6, 45.6), (54.0, 54.0))
_DOT = 6.4


# ------------------------------------------------------------------ colour helpers
def _lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _srgb(c: float) -> float:
    c = max(0.0, min(1.0, c))
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    """Blend in linear light (no grey, muddy middle)."""
    ch = [_srgb(_lin(x) + (_lin(y) - _lin(x)) * t) for x, y in ((a.redF(), b.redF()), (a.greenF(), b.greenF()),
                                                                 (a.blueF(), b.blueF()))]
    return QColor.fromRgbF(*ch, a.alphaF() + (b.alphaF() - a.alphaF()) * t)


def _ease(t: float) -> float:
    """Smootherstep: zero slope at both ends, so one colour melts into the next."""
    t = max(0.0, min(1.0, t))
    return t * t * t * (t * (t * 6 - 15) + 10)


def ramp(color: str | QColor) -> tuple[QColor, QColor, QColor]:
    """Highlight, body and shadow tones for a base colour."""
    base = QColor(color)
    light = _mix(base, QColor("#FFF6E6"), 0.55)
    deep = _mix(base, QColor("#1A0A00"), 0.80)
    return light, base, deep


def _eased_stops(grad, tones: list[QColor], start: float = 0.0, end: float = 1.0, n: int = 24) -> None:
    """Fill a gradient with n stops between start and end, eased between each pair of tones."""
    seg = len(tones) - 1
    for i in range(n + 1):
        u = i / n
        k = min(seg - 1, int(u * seg))
        local = _ease(u * seg - k)
        grad.setColorAt(start + (end - start) * u, _mix(tones[k], tones[k + 1], local))


# ------------------------------------------------------------------ drawing
def _draw(p: QPainter, rect: QRectF, color: str | QColor, bloom: bool) -> None:
    s = rect.width() / 64.0
    p.save()
    p.translate(rect.topLeft())
    p.scale(s, s)
    light, mid, deep = ramp(color)

    ring = QPainterPath()
    box = QRectF(_C - _R, _C - _R, 2 * _R, 2 * _R)
    ring.arcMoveTo(box, _A0)
    ring.arcTo(box, _A0, _SWEEP)
    tail = QPainterPath(QPointF(*_TAIL[0]))
    tail.lineTo(QPointF(*_TAIL[1]))

    # the ring: champagne at its start (top right), through the accent, to bronze where it meets the tail.
    # The tail is drawn first, in the ring's own colour where they join, so the ring passes over it seamlessly.
    tones = [light, mid, deep]
    g0 = 6.0                                              # gradient seam sits in the gap, never on the stroke
    a0, a1 = (_A0 - g0) / 360.0, (_A0 + _SWEEP - g0) / 360.0

    def ring_colour(angle: float) -> QColor:
        u = ((angle - g0) / 360.0 - a0) / (a1 - a0)
        k = min(1, int(u * 2))
        return _mix(tones[k], tones[k + 1], _ease(u * 2 - k))

    tg = QLinearGradient(QPointF(*_TAIL[0]), QPointF(*_TAIL[1]))
    join = ring_colour(315.0)
    _eased_stops(tg, [join, join, _mix(join, mid, 0.45)], n=12)
    p.setPen(QPen(tg, _W, Qt.SolidLine, Qt.RoundCap))
    p.drawPath(tail)

    cg = QConicalGradient(QPointF(_C, _C), g0)
    cg.setColorAt(0.0, light)
    _eased_stops(cg, tones, a0, a1, n=32)
    cg.setColorAt(1.0, deep)
    p.setPen(QPen(cg, _W, Qt.SolidLine, Qt.RoundCap))
    p.drawPath(ring)

    # gloss: a faint highlight over the top of the strokes, eased away to nothing by the middle. Only on large
    # renderings: below ~96 px it would be a sub-pixel line, which just looks fuzzy.
    if rect.width() < 96:                         # rect is in device pixels: images here are drawn 1:1
        _dot(p, light, mid, deep)
        p.restore()
        return
    gl = QLinearGradient(QPointF(0, _C - _R - _W / 2), QPointF(0, _C + 2))
    _eased_stops(gl, [QColor(255, 250, 240, 60), QColor(255, 250, 240, 0)], n=10)
    p.setPen(QPen(gl, _W * 0.30, Qt.SolidLine, Qt.RoundCap))
    p.save()
    p.translate(0, -_W * 0.16)
    p.drawPath(ring)
    p.restore()

    _dot(p, light, mid, deep)
    p.restore()


def _dot(p: QPainter, light: QColor, mid: QColor, deep: QColor) -> None:
    """The dot: lit from the upper left."""
    rg = QRadialGradient(QPointF(_C - _DOT * 0.45, _C - _DOT * 0.5), _DOT * 1.6)
    _eased_stops(rg, [light, mid, deep], n=12)
    p.setPen(Qt.NoPen)
    p.setBrush(rg)
    p.drawEllipse(QPointF(_C, _C), _DOT, _DOT)


def mark_image(size: int, color: str | QColor = BRAND, pad: float = 0.0, bloom: bool | None = None) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    o = size * pad
    rect = QRectF(o, o, size - 2 * o, size - 2 * o)
    if bloom:                                     # off unless asked for: a halo on the strokes reads as blur
        _bloom(p, rect, color)
    _draw(p, rect, color, False)
    p.end()
    return img


def _soft(img: QImage, factor: int) -> QImage:
    """A cheap, smooth blur: shrink, then grow back, twice (no hard edges or steps)."""
    w, h = img.width(), img.height()
    small = img.scaled(max(1, w // factor), max(1, h // factor), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    small = small.scaled(max(1, w // (factor * 2)), max(1, h // (factor * 2)), Qt.IgnoreAspectRatio,
                         Qt.SmoothTransformation)
    return small.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def _bloom(p: QPainter, rect: QRectF, color) -> None:
    """Light spilling softly around the mark, as if it glows."""
    n = max(16, int(rect.width()))
    src = QImage(n, n, QImage.Format_ARGB32_Premultiplied)
    src.fill(Qt.transparent)
    q = QPainter(src)
    q.setRenderHint(QPainter.Antialiasing)
    _draw(q, QRectF(n * 0.1, n * 0.1, n * 0.8, n * 0.8), color, False)
    q.end()
    glow = _soft(src, 6)
    p.save()
    p.setCompositionMode(QPainter.CompositionMode_Plus)
    p.setOpacity(0.55)
    p.drawImage(rect.adjusted(-rect.width() * 0.125, -rect.height() * 0.125, rect.width() * 0.125,
                              rect.height() * 0.125), glow)
    p.restore()


def screen_dpr() -> float:
    from PySide6.QtGui import QGuiApplication
    scr = QGuiApplication.primaryScreen()
    return float(scr.devicePixelRatio()) if scr is not None else 1.0


def mark_pixmap(size: int, color: str | QColor = BRAND, dpr: float | None = None) -> QPixmap:
    """The mark drawn at exactly the screen's pixel scale (no resampling afterwards, so it stays sharp)."""
    dpr = dpr or screen_dpr()
    pm = QPixmap.fromImage(mark_image(int(round(size * dpr)), color))
    pm.setDevicePixelRatio(dpr)
    return pm


def icon_tile(size: int, color: str | QColor = BRAND, tile: str = TILE) -> QImage:
    """The app icon: the mark on a warm, dark rounded square with an eased glow behind it and a fine rim of
    light, so it reads on any taskbar or dock."""
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    r = size * 0.22
    sq = QRectF(0, 0, size, size)
    # tile: lit from above, falling into near-black
    tg = QLinearGradient(QPointF(0, 0), QPointF(0, size))
    _eased_stops(tg, [_mix(QColor(tile), QColor(color), 0.10), QColor(tile), _mix(QColor(tile), QColor("#000"), 0.4)],
                 n=12)
    p.setPen(Qt.NoPen)
    p.setBrush(tg)
    p.drawRoundedRect(sq, r, r)
    # glow behind the mark
    gg = QRadialGradient(QPointF(size * 0.5, size * 0.48), size * 0.48)
    g0 = QColor(color)
    g0.setAlphaF(0.30)
    g1 = QColor(color)
    g1.setAlphaF(0.0)
    _eased_stops(gg, [g0, g1], n=14)
    p.setBrush(gg)
    p.drawRoundedRect(sq, r, r)
    # fine rim of light along the top edge
    if size >= 32:
        rim = QLinearGradient(QPointF(0, 0), QPointF(0, size * 0.6))
        _eased_stops(rim, [QColor(255, 236, 205, 70), QColor(255, 236, 205, 0)], n=8)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(rim, max(1.0, size / 256)))
        p.drawRoundedRect(sq.adjusted(0.5, 0.5, -0.5, -0.5), r, r)
    pad = size * (0.14 if size <= 32 else 0.19)
    mr = QRectF(pad, pad, size - 2 * pad, size - 2 * pad)
    _draw(p, mr, color, False)
    p.end()
    return img


def splash_image(w: int = 1280, h: int = 720, color: str | QColor = BRAND, font: str | None = None,
                 apps: str = "Blender  ·  DaVinci Resolve  ·  After Effects  ·  Unreal Engine") -> QImage:
    """The start-up screen: the mark and wordmark on a warm dark stage with a soft beam of light."""
    from PySide6.QtGui import QFont
    from . import theme
    font = font or theme.DISPLAY
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    bg = QRadialGradient(QPointF(w * 0.30, h * 0.48), w * 0.85)
    _eased_stops(bg, [QColor("#2A1A0C"), QColor("#120C07"), QColor("#060403")], n=16)
    p.fillRect(img.rect(), bg)
    # a soft diagonal beam from the top right
    p.save()
    p.translate(w * 1.02, -h * 0.10)
    p.rotate(180 - 58)
    beam = QLinearGradient(QPointF(0, -h * 0.35), QPointF(0, h * 0.35))
    b0 = QColor(color)
    b0.setAlphaF(0.0)
    b1 = QColor(color)
    b1.setAlphaF(0.16)
    _eased_stops(beam, [b0, b1, b0], n=16)
    p.setCompositionMode(QPainter.CompositionMode_Plus)
    p.fillRect(QRectF(0, -h * 0.35, w * 1.6, h * 0.7), beam)
    p.restore()
    # mark
    m = int(h * 0.30)
    mx, my = int(w * 0.135), int(h * 0.5 - m / 2 - h * 0.04)
    p.drawImage(QRectF(mx, my, m, m), mark_image(m, color))         # 1:1 pixels: sharp
    # wordmark
    tx = mx + m + int(w * 0.045)
    f = QFont(font)
    f.setPixelSize(int(h * 0.128 * theme.DISPLAY_FONTS.get(font, (1, ""))[0]))
    f.setWeight(QFont.Light)
    f.setLetterSpacing(QFont.AbsoluteSpacing, h * 0.002)
    p.setFont(f)
    p.setPen(QColor("#F4ECE1"))
    base = my + m * 0.62
    p.drawText(QPointF(tx, base), "ProjectIQ")
    f2 = QFont(font)
    f2.setPixelSize(int(h * 0.036))
    f2.setWeight(QFont.DemiBold)
    f2.setLetterSpacing(QFont.AbsoluteSpacing, h * 0.009)
    p.setFont(f2)
    p.setPen(_mix(QColor(color), QColor("#F4ECE1"), 0.35))
    p.drawText(QPointF(tx + 3, base + h * 0.085), "CREATIVE  COMPANION")
    # eased hairline under the wordmark
    line = QLinearGradient(QPointF(tx, 0), QPointF(tx + w * 0.30, 0))
    l0 = QColor(color)
    l1 = QColor(color)
    l1.setAlphaF(0.0)
    _eased_stops(line, [l0, l1], n=12)
    p.fillRect(QRectF(tx + 3, base + h * 0.125, w * 0.30, max(1.5, h * 0.003)), line)
    f3 = QFont(font)
    f3.setPixelSize(int(h * 0.030))
    f3.setWeight(QFont.Medium)
    p.setFont(f3)
    p.setPen(QColor(244, 236, 225, 120))
    p.drawText(QPointF(w * 0.07, h * 0.91), apps)
    p.end()
    return img
