"""Visual inspection of rendered previews (used by Scene Doctor and before/after comparisons)."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageStat


def image_stats(path: str | Path) -> dict:
    img = Image.open(path).convert("RGB")
    img.thumbnail((512, 512))
    lum = img.convert("L")
    hist = lum.histogram()
    n = sum(hist) or 1
    mean = sum(i * c for i, c in enumerate(hist)) / n / 255
    var = sum(((i / 255) - mean) ** 2 * c for i, c in enumerate(hist)) / n
    clip_hi = sum(hist[250:]) / n
    clip_lo = sum(hist[:5]) / n

    r, g, b = (s / 255 for s in ImageStat.Stat(img).mean)
    avg = (r + g + b) / 3 or 1e-6
    devs = {"red": r - avg, "green": g - avg, "blue": b - avg}
    if b - r > 0.04 and b > avg:
        cast = "blue / cool"
    elif r - b > 0.04 and r > avg:
        cast = "orange / warm"
    else:
        cast = max(devs, key=lambda k: devs[k])
    cast_strength = max(abs(v) for v in devs.values()) / max(avg, 0.05)

    hsv = img.convert("HSV")
    sat = ImageStat.Stat(hsv.getchannel("S")).mean[0] / 255

    edges = lum.filter(ImageFilter.FIND_EDGES)
    w, h = edges.size
    px = edges.load()
    total = centre = thirds = 0.0
    tx, ty = (w / 3, 2 * w / 3), (h / 3, 2 * h / 3)
    rx, ry = w * 0.12, h * 0.12
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            v = px[x, y]
            if v < 24:
                continue
            total += v
            if abs(x - w / 2) < w * 0.18 and abs(y - h / 2) < h * 0.18:
                centre += v
            if any(abs(x - a) < rx for a in tx) and any(abs(y - b_) < ry for b_ in ty):
                thirds += v
    total = total or 1
    return {"mean": round(mean, 3), "contrast": round(var ** 0.5, 3), "clip_high": round(clip_hi, 4),
            "clip_low": round(clip_lo, 4), "saturation": round(sat, 3), "cast": cast,
            "cast_strength": round(cast_strength, 3), "center_weight": round(centre / total, 3),
            "thirds_weight": round(thirds / total, 3), "width": img.width, "height": img.height}


def compare(before: str | Path, after: str | Path) -> dict:
    """Visual similarity between two renders (1.0 = identical), robust to sampling noise.

    Both images are reduced to 256 px and softened slightly before comparison so that per-pixel render
    noise doesn't register as a change; real changes in shape, light or colour still do.
    """
    def prep(p):
        im = Image.open(p).convert("RGB")
        im.thumbnail((256, 256))
        return im.filter(ImageFilter.GaussianBlur(1.2))
    a = prep(before)
    b = prep(after).resize(a.size)
    diff = ImageChops.difference(a, b).convert("L")
    mean_diff = ImageStat.Stat(diff).mean[0] / 255
    hist = diff.histogram()
    n = sum(hist) or 1
    changed = sum(hist[20:]) / n
    return {"similarity": round(1 - mean_diff, 4), "changed_pixels": round(changed, 4)}
