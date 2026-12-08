"""Regenerates the app icon (.ico/.png) and splash screen from the 3D liquid logo.

Run from the repository root:  QT_QPA_PLATFORM=offscreen python tools/make_assets.py
"""
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402
from PySide6.QtCore import QBuffer, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QRadialGradient  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from projectiq.ui import theme  # noqa: E402
from projectiq.ui.liquid import logo_image  # noqa: E402

ASSETS = ROOT / "projectiq" / "assets"


def to_pil(img: QImage) -> Image.Image:
    buf = QBuffer()
    buf.open(QBuffer.ReadWrite)
    img.save(buf, "PNG")
    return Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA")


def icon(size: int = 1024) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    m = int(size * 0.04)
    p.drawImage(QPointF(m, m), logo_image(size - 2 * m))
    p.end()
    return img


def splash(w: int = 640, h: int = 360) -> QImage:
    img = QImage(w * 2, h * 2, QImage.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(2)
    img.fill(QColor("#EEF0F5"))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    for (fx, fy, fr, col, al) in ((0.1, 0.1, 0.7, 3, 70), (0.95, 0.2, 0.6, 1, 80), (0.6, 1.1, 0.7, 2, 60)):
        rg = QRadialGradient(QPointF(w * fx, h * fy), w * fr)
        c = QColor(theme.GRADIENTS["Aurora"][col])
        c.setAlpha(al)
        rg.setColorAt(0, c)
        c.setAlpha(0)
        rg.setColorAt(1, c)
        p.fillRect(QRectF(0, 0, w, h), rg)
    logo = logo_image(300)
    logo.setDevicePixelRatio(2)
    p.drawImage(QPointF(70, 105), logo)
    f = QFont("Segoe UI", 30)
    f.setWeight(QFont.Bold)
    f.setLetterSpacing(QFont.AbsoluteSpacing, 6)
    p.setFont(f)
    p.setPen(QColor("#16171D"))
    p.drawText(QRectF(250, 128, 380, 50), Qt.AlignLeft | Qt.AlignVCenter, "PROJECTIQ")
    f2 = QFont("Segoe UI", 10)
    f2.setWeight(QFont.DemiBold)
    f2.setLetterSpacing(QFont.AbsoluteSpacing, 3)
    p.setFont(f2)
    p.setPen(QColor("#525563"))
    p.drawText(QRectF(252, 178, 380, 24), Qt.AlignLeft | Qt.AlignVCenter, "CREATIVE COMPANION")
    g = QLinearGradient(252, 0, 520, 0)
    for i, col in enumerate(theme.GRADIENTS["Aurora"][:3]):
        g.setColorAt(i / 2, QColor(col))
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawRoundedRect(QRectF(252, 212, 150, 4), 2, 2)
    p.setPen(QColor("#8A8D9A"))
    p.setFont(QFont("Segoe UI", 9))
    p.drawText(QRectF(252, 228, 380, 20), Qt.AlignLeft | Qt.AlignVCenter, "Blender · DaVinci Resolve · After Effects")
    p.end()
    return img


big = to_pil(icon(1024))
big.resize((256, 256), Image.LANCZOS).save(ASSETS / "projectiq.png")
big.save(ASSETS / "projectiq.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
to_pil(splash()).convert("RGB").resize((640, 360), Image.LANCZOS).save(ASSETS / "splash.png")
print("assets written to", ASSETS)
