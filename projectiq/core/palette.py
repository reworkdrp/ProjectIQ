"""Colour palettes from images: the dominant colours of a reference, render or frame, ready to reuse.

Colours are found with k-means in a perceptual-ish space (OKLab), so similar-looking shades merge and small
but striking accents survive. Exports: hex / RGB text, GIMP .gpl, Adobe .ase swatches, a PNG strip, and a
Blender colour-ramp node group (via the Presets & Nodes library).
"""
from __future__ import annotations

import colorsys
import struct
from pathlib import Path

import numpy as np
from PIL import Image


def _srgb_to_linear(c):
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _to_oklab(rgb: np.ndarray) -> np.ndarray:
    lin = _srgb_to_linear(rgb)
    m1 = np.array([[0.4122214708, 0.5363325363, 0.0514459929], [0.2119034982, 0.6806995451, 0.1073969566],
                   [0.0883024619, 0.2817188376, 0.6299787005]])
    lms = np.cbrt(np.clip(lin @ m1.T, 0, None))
    m2 = np.array([[0.2104542553, 0.7936177850, -0.0040720468], [1.9779984951, -2.4285922050, 0.4505937099],
                   [0.0259040371, 0.7827717662, -0.8086757660]])
    return lms @ m2.T


def extract(path: str, count: int = 6, seed: int = 1) -> list[dict]:
    """[{hex, rgb, share, name}] sorted from darkest to lightest."""
    count = max(2, min(12, int(count)))
    im = Image.open(path).convert("RGB")
    im.thumbnail((200, 200))
    px = np.asarray(im, dtype=np.float32).reshape(-1, 3) / 255.0
    if len(px) > 20000:
        px = px[np.random.default_rng(seed).choice(len(px), 20000, replace=False)]
    lab = _to_oklab(px)
    rng = np.random.default_rng(seed)
    # k-means++ start
    centers = [lab[rng.integers(len(lab))]]
    for _ in range(1, count):
        d = np.min(((lab[:, None, :] - np.array(centers)[None]) ** 2).sum(-1), axis=1)
        probs = d / d.sum() if d.sum() > 0 else None
        centers.append(lab[rng.choice(len(lab), p=probs)])
    C = np.array(centers)
    for _ in range(25):
        lbl = np.argmin(((lab[:, None, :] - C[None]) ** 2).sum(-1), axis=1)
        newC = np.array([lab[lbl == k].mean(0) if np.any(lbl == k) else C[k] for k in range(count)])
        if np.allclose(newC, C, atol=1e-5):
            break
        C = newC
    lbl = np.argmin(((lab[:, None, :] - C[None]) ** 2).sum(-1), axis=1)
    out = []
    for k in range(count):
        mask = lbl == k
        if not np.any(mask):
            continue
        rgb = px[mask].mean(0)
        r, g, b = (int(round(float(v) * 255)) for v in rgb)
        out.append({"hex": f"#{r:02X}{g:02X}{b:02X}", "rgb": (r, g, b), "share": float(mask.mean()),
                    "lum": float(C[k][0]), "name": describe((r, g, b))})
    out = [c for c in out if c["share"] >= 0.006] or out      # drop stray anti-aliasing shades
    out.sort(key=lambda c: c["lum"])
    return out


def describe(rgb) -> str:
    """A plain colour name like 'deep teal' or 'warm off-white'."""
    r, g, b = (v / 255 for v in rgb)
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    if s < 0.12:
        base = "black" if l < 0.12 else "charcoal" if l < 0.3 else "grey" if l < 0.7 else "off-white" if l < 0.94 \
            else "white"
        if s > 0.04 and 0.12 <= l:
            base = ("warm " if (h < 0.17 or h > 0.92) else "cool ") + base
        return base
    hues = [(0.03, "red"), (0.08, "orange"), (0.12, "amber"), (0.18, "yellow"), (0.25, "lime"), (0.42, "green"),
            (0.5, "teal"), (0.58, "cyan"), (0.67, "blue"), (0.75, "indigo"), (0.83, "violet"), (0.92, "magenta"),
            (1.01, "red")]
    name = next(n for lim, n in hues if h < lim)
    if name == "orange" and l < 0.35:
        name = "brown"
    tone = "deep " if l < 0.28 else "dark " if l < 0.42 else "pale " if l > 0.85 else "light " if l > 0.72 else ""
    if s < 0.3 and not tone:
        tone = "muted "
    return tone + name


def mood(colours: list[dict]) -> dict:
    """Warm / cool balance, contrast and saturation of a palette — a quick read of its feel."""
    if not colours:
        return {}
    w = np.array([c["share"] for c in colours])
    rgb = np.array([c["rgb"] for c in colours], dtype=float) / 255
    warmth = float(((rgb[:, 0] - rgb[:, 2]) * w).sum() / w.sum())
    hls = [colorsys.rgb_to_hls(*v) for v in rgb]
    sat = float(sum(h[2] * s for h, s in zip(hls, w)) / w.sum())
    lums = [h[1] for h in hls]
    contrast = float(max(lums) - min(lums))
    feel = ("warm" if warmth > 0.08 else "cool" if warmth < -0.08 else "neutral") + \
        (", vivid" if sat > 0.5 else ", muted" if sat < 0.22 else "") + \
        (", high contrast" if contrast > 0.7 else ", soft contrast" if contrast < 0.35 else "")
    return {"warmth": warmth, "saturation": sat, "contrast": contrast, "feel": feel}


# ------------------------------------------------------------------ exports
def as_text(colours: list[dict]) -> str:
    return "\n".join(f"{c['hex']}  rgb({c['rgb'][0]}, {c['rgb'][1]}, {c['rgb'][2]})  {c['name']}" for c in colours)


def write_gpl(colours: list[dict], path: str, name: str = "ProjectIQ palette") -> str:
    lines = ["GIMP Palette", f"Name: {name}", "Columns: 6", "#"]
    lines += [f"{c['rgb'][0]:3d} {c['rgb'][1]:3d} {c['rgb'][2]:3d}\t{c['hex']} {c['name']}" for c in colours]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_ase(colours: list[dict], path: str) -> str:
    """Adobe Swatch Exchange (Photoshop, Illustrator, After Effects via Libraries)."""
    def ustr(s):
        return struct.pack(">H", len(s) + 1) + (s + "\0").encode("utf-16-be")
    blocks = b""
    for c in colours:
        body = ustr(c["hex"]) + b"RGB " + struct.pack(">fff", *(v / 255 for v in c["rgb"])) + struct.pack(">H", 2)
        blocks += struct.pack(">HI", 0x0001, len(body)) + body
    data = b"ASEF" + struct.pack(">HHI", 1, 0, len(colours)) + blocks
    Path(path).write_bytes(data)
    return path


def write_png(colours: list[dict], path: str, w: int = 1200, h: int = 240) -> str:
    im = Image.new("RGB", (w, h))
    x = 0
    total = sum(c["share"] for c in colours) or 1
    for i, c in enumerate(colours):
        cw = w - x if i == len(colours) - 1 else int(round(w * c["share"] / total))
        im.paste(c["rgb"], (x, 0, x + cw, h))
        x += cw
    im.save(path)
    return path
