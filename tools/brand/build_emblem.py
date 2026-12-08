"""Builds the square app-icon tile and the splash screen from the ProjectIQ logo artwork
(tools/brand/ProjectIQ_logo_source.png).  Run: python tools/brand/build_emblem.py"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
ASSETS = HERE.parents[1] / "projectiq" / "assets"
SRC = Image.open(HERE / "ProjectIQ_logo_source.png").convert("RGB")
EMBLEM_BOX = (330, 92, 1230, 640)  # the glass "IQ" with its orbit ring and star


def _screen(base: np.ndarray, top: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    out = 1 - (1 - base) * (1 - top)
    return base + (out - base) * alpha[..., None]


def _enhance(em: Image.Image, small: bool) -> np.ndarray:
    """Crisper, brighter glass: local contrast, a gentle lift of the glass highlights, richer violet."""
    from PIL import ImageEnhance
    em = em.filter(ImageFilter.UnsharpMask(radius=3 if small else 2, percent=150 if small else 90, threshold=2))
    em = ImageEnhance.Contrast(em).enhance(1.22 if small else 1.12)
    em = ImageEnhance.Color(em).enhance(1.18)
    a = np.asarray(em).astype(float) / 255
    a = np.clip(a ** (0.82 if small else 0.9), 0, 1)           # lift mid-tones so the glass reads on dark
    return a


def tile(size: int = 1024, zoom: float = 1.04, small: bool = False) -> Image.Image:
    s = size
    yy, xx = np.mgrid[0:s, 0:s] / s
    # luminous night-violet tile: lighter top-left, deep bottom-right, glow behind the emblem
    top, bot = np.array([0x2B, 0x17, 0x62]) / 255, np.array([0x07, 0x04, 0x14]) / 255
    t = np.clip(yy * 0.75 + xx * 0.35, 0, 1)[..., None]
    bg = top * (1 - t) + bot * t
    glow = np.exp(-(((xx - 0.5) / 0.38) ** 2 + ((yy - 0.5) / 0.26) ** 2))[..., None]
    bg = bg + glow * (np.array([0x7A, 0x3C, 0xFF]) / 255) * (0.55 if small else 0.45)
    rim = np.exp(-(((xx - 0.2) / 0.4) ** 2 + ((yy + 0.05) / 0.25) ** 2))[..., None]
    bg = bg + rim * 0.07
    em = SRC.crop(EMBLEM_BOX)
    w = int(s * zoom)
    h = int(w * em.height / em.width)
    em = _enhance(em.resize((w, h), Image.LANCZOS), small)
    ey, ex = np.mgrid[0:h, 0:w]
    feather = np.clip(np.minimum.reduce([ex, w - 1 - ex, ey, h - 1 - ey]) / (s * 0.06), 0, 1)
    x0, y0 = (s - w) // 2, int(s * 0.50 - h / 2)
    cx0, cy0 = max(0, -x0), max(0, -y0)
    cx1, cy1 = min(w, s - x0), min(h, s - y0)
    X0, Y0 = x0 + cx0, y0 + cy0
    region = bg[Y0:Y0 + cy1 - cy0, X0:X0 + cx1 - cx0]
    bg[Y0:Y0 + cy1 - cy0, X0:X0 + cx1 - cx0] = _screen(region, em[cy0:cy1, cx0:cx1], feather[cy0:cy1, cx0:cx1])
    # glossy 3D tile: soft top sheen and a darker bottom edge
    sheen = np.clip(1 - yy / 0.42, 0, 1)[..., None] ** 2 * 0.10
    bg = bg + sheen
    bg = bg * (1 - np.clip((yy - 0.82) / 0.18, 0, 1)[..., None] * 0.25)
    img = Image.fromarray((np.clip(bg, 0, 1) * 255).astype(np.uint8)).convert("RGBA")
    k = 4
    m = Image.new("L", (s * k, s * k), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, s * k - 1, s * k - 1), radius=int(s * k * 0.225), fill=255)
    m = m.resize((s, s), Image.LANCZOS)
    edge = Image.new("L", (s * k, s * k), 0)
    ImageDraw.Draw(edge).rounded_rectangle((k, k, s * k - 1 - k, s * k - 1 - k), radius=int(s * k * 0.225),
                                           outline=255, width=max(1, int(s * k * 0.007)))
    edge = edge.resize((s, s), Image.LANCZOS).filter(ImageFilter.GaussianBlur(0.6))
    # edge light is brighter at the top (glass lip)
    lip = np.asarray(edge).astype(float) * (0.25 + 0.6 * np.clip(1 - yy, 0, 1))
    white = Image.new("RGBA", (s, s), (205, 185, 255, 0))
    white.putalpha(Image.fromarray(lip.astype(np.uint8)))
    img = Image.alpha_composite(img, white)
    img.putalpha(Image.fromarray(np.minimum(np.asarray(img.getchannel("A")), np.asarray(m))))
    return img


def splash(w: int = 640, h: int = 360) -> Image.Image:
    sh = int(SRC.width * h / w)  # 16:9 window around the emblem and wordmark
    y0 = 70
    return SRC.crop((0, y0, SRC.width, y0 + sh)).resize((w, h), Image.LANCZOS)


if __name__ == "__main__":
    t = tile(1024)
    t.save(ASSETS / "logo.png")
    t.resize((256, 256), Image.LANCZOS).save(ASSETS / "projectiq.png")
    small = tile(1024, zoom=1.5, small=True)  # 16–48 px: zoom in on the IQ so it stays readable
    small.save(ASSETS / "logo_small.png")
    frames = [small.resize((n, n), Image.LANCZOS) for n in (16, 24, 32, 48)] + \
             [t.resize((n, n), Image.LANCZOS) for n in (64, 128, 256)]
    frames[-1].save(ASSETS / "projectiq.ico", format="ICO", sizes=[f.size for f in frames], append_images=frames[:-1])
    splash().save(ASSETS / "splash.png")
    print("brand assets written to", ASSETS)
