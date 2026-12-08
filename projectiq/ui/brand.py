"""ProjectIQ's mark: a flat "IQ" — a ring with a tail (the Q) around a dot (the i). One colour, no effects, so it
stays crisp from 16 px to a splash screen."""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

BRAND = "#8B6CFF"          # the mark's colour on icons, installer and splash
TILE = "#16141D"           # app-icon tile behind the mark


def mark_svg(color: str = BRAND) -> str:
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
            f'<path d="M50.5 19.5A20.5 20.5 0 1 0 52.5 40" fill="none" stroke="{color}" stroke-width="7.2" '
            'stroke-linecap="round"/>'
            f'<circle cx="32" cy="32" r="6.2" fill="{color}"/>'
            f'<path d="M45.5 45.5l8.5 8.5" stroke="{color}" stroke-width="7.2" stroke-linecap="round"/></svg>')


def mark_image(size: int, color: str = BRAND, pad: float = 0.0) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    o = size * pad
    QSvgRenderer(QByteArray(mark_svg(color).encode())).render(p, QRectF(o, o, size - 2 * o, size - 2 * o))
    p.end()
    return img


def mark_pixmap(size: int, color: str = BRAND, dpr: float = 2.0) -> QPixmap:
    pm = QPixmap.fromImage(mark_image(int(size * dpr), color))
    pm.setDevicePixelRatio(dpr)
    return pm


def icon_tile(size: int, color: str = BRAND, tile: str = TILE) -> QImage:
    """The app icon: the mark on a dark rounded square, so it reads on any taskbar."""
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(tile))
    r = size * 0.22
    p.drawRoundedRect(QRectF(0, 0, size, size), r, r)
    pad = size * (0.16 if size <= 32 else 0.2)
    QSvgRenderer(QByteArray(mark_svg(color).encode())).render(p, QRectF(pad, pad, size - 2 * pad, size - 2 * pad))
    p.end()
    return img
