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


def compare_image_stats(a: dict, b: dict) -> list[dict]:
    """Before/after rows for two image_stats() results with a better/worse/same verdict.

    Exposure and contrast are judged by distance from a balanced target; clipping and colour cast by lower-is-better.
    """
    def closer(va, vb, target, tol):
        da, db = abs(va - target), abs(vb - target)
        return "same" if abs(da - db) < tol else ("better" if db < da else "worse")

    def lower(va, vb, tol):
        return "same" if abs(va - vb) < tol else ("better" if vb < va else "worse")

    rows = [
        ("Brightness", f"{a['mean'] * 100:.0f}%", f"{b['mean'] * 100:.0f}%", closer(a["mean"], b["mean"], 0.45, 0.01)),
        ("Contrast", f"{a['contrast']:.2f}", f"{b['contrast']:.2f}", closer(a["contrast"], b["contrast"], 0.21, 0.005)),
        ("Clipped highlights", f"{a['clip_high'] * 100:.1f}%", f"{b['clip_high'] * 100:.1f}%",
         lower(a["clip_high"], b["clip_high"], 0.001)),
        ("Crushed shadows", f"{a['clip_low'] * 100:.1f}%", f"{b['clip_low'] * 100:.1f}%",
         lower(a["clip_low"], b["clip_low"], 0.001)),
        ("Saturation", f"{a['saturation'] * 100:.0f}%", f"{b['saturation'] * 100:.0f}%",
         closer(a["saturation"], b["saturation"], 0.42, 0.01)),
        ("Colour cast", f"{a['cast'].split(' /')[0]} ({a.get('cast_strength', 0):.2f})",
         f"{b['cast'].split(' /')[0]} ({b.get('cast_strength', 0):.2f})",
         lower(a.get("cast_strength", 0), b.get("cast_strength", 0), 0.005)),
    ]
    return [{"label": r[0], "a": r[1], "b": r[2], "verdict": r[3]} for r in rows]
