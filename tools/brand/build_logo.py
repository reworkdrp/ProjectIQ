"""Builds every logo asset from the gradient "IQ" mark in projectiq/ui/brand.py:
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
from PySide6.QtCore import QBuffer  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from projectiq.ui.brand import icon_tile, splash_image  # noqa: E402
from projectiq.ui.app import apply_font  # noqa: E402

ASSETS = ROOT / "projectiq" / "assets"
app = QApplication.instance() or QApplication([])
apply_font(app)                      # the splash uses the bundled Cormorant Garamond


def to_pil(img: QImage) -> Image.Image:
    buf = QBuffer()
    buf.open(QBuffer.ReadWrite)
    img.save(buf, "PNG")
    return Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA")


def splash() -> QImage:
    """Rendered at twice its on-screen size (640×360), so it stays sharp on high-DPI screens."""
    return splash_image(1280, 720)


if __name__ == "__main__":
    big = to_pil(icon_tile(1024))
    big.save(ASSETS / "logo.png")
    to_pil(icon_tile(1024)).save(ASSETS / "logo_small.png")
    to_pil(icon_tile(256)).save(ASSETS / "projectiq.png")
    frames = [to_pil(icon_tile(s)) for s in (16, 24, 32, 48, 64, 128, 256)]
    frames[-1].save(ASSETS / "projectiq.ico", format="ICO", sizes=[f.size for f in frames],
                    append_images=frames[:-1])
    to_pil(splash()).convert("RGB").save(ASSETS / "splash.png")
    print("logo assets written to", ASSETS)
