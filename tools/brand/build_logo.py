"""Builds every logo asset from the flat "IQ" mark in projectiq/ui/brand.py:
logo.png / logo_small.png (mark on a dark tile), projectiq.png, projectiq.ico and splash.png.
Run: python tools/brand/build_logo.py"""
import io
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402
from PySide6.QtCore import QBuffer, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from projectiq.ui.brand import BRAND, icon_tile, mark_image  # noqa: E402

ASSETS = ROOT / "projectiq" / "assets"
app = QApplication.instance() or QApplication([])


def to_pil(img: QImage) -> Image.Image:
    buf = QBuffer()
    buf.open(QBuffer.ReadWrite)
    img.save(buf, "PNG")
    return Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA")


def splash() -> QImage:
    w, h = 640, 360
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    img.fill(QColor("#141318"))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.drawImage(QRectF(56, 118, 92, 92), mark_image(368))
    f = QFont("DM Sans", 34)
    f.setWeight(QFont.DemiBold)
    f.setLetterSpacing(QFont.AbsoluteSpacing, 7)
    p.setFont(f)
    p.setPen(QColor("#F1F0F5"))
    p.drawText(QRectF(172, 112, 440, 60), Qt.AlignLeft | Qt.AlignVCenter, "PROJECTIQ")
    f2 = QFont("DM Sans", 11)
    f2.setWeight(QFont.DemiBold)
    f2.setLetterSpacing(QFont.AbsoluteSpacing, 3.5)
    p.setFont(f2)
    p.setPen(QColor("#8E8C99"))
    p.drawText(QRectF(175, 168, 440, 28), Qt.AlignLeft | Qt.AlignVCenter, "CREATIVE COMPANION")
    p.setPen(QColor(BRAND))
    p.drawRect(QRectF(175, 206, 46, 2))
    f3 = QFont("DM Sans", 9)
    p.setFont(f3)
    p.setPen(QColor("#6C6A76"))
    p.drawText(QRectF(56, 300, 528, 24), Qt.AlignLeft | Qt.AlignVCenter,
               "Blender  ·  DaVinci Resolve  ·  After Effects")
    p.end()
    return img


if __name__ == "__main__":
    big = to_pil(icon_tile(1024))
    big.save(ASSETS / "logo.png")
    to_pil(icon_tile(1024)).save(ASSETS / "logo_small.png")
    big.resize((256, 256), Image.LANCZOS).save(ASSETS / "projectiq.png")
    frames = [to_pil(icon_tile(s)) for s in (16, 24, 32, 48, 64, 128, 256)]
    frames[-1].save(ASSETS / "projectiq.ico", format="ICO", sizes=[f.size for f in frames],
                    append_images=frames[:-1])
    to_pil(splash()).convert("RGB").save(ASSETS / "splash.png")
    print("logo assets written to", ASSETS)
