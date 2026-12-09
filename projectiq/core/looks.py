"""Colour looks for every app: one look = an ASC-CDL grade (slope / offset / power per channel + saturation),
the industry-standard way to describe a primary grade exactly. The same numbers drive:

  * the previews (applied to real frames of the project, in display / sRGB space),
  * a .cube 3D LUT (DaVinci Resolve, After Effects' Apply Color LUT, Premiere…),
  * Unreal's colour-grading LUT texture (256×16 strip),
  * a graded copy of the project (Blender: compositor Color Balance + Hue/Saturation; Resolve: a duplicated
    timeline with the LUT on every clip; After Effects: an adjustment layer; Unreal: a post-process volume in a
    duplicated level).

Free: a set of hand-made looks with previews and LUT export. Pro: looks the AI designs for these exact frames and
your direction, written straight into a copy of the project.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)

# name → (slope, offset, power, saturation, one-line description)
PRESETS = {
    "Clean & natural": ((1.03, 1.02, 1.0), (0.0, 0.0, 0.005), (1.02, 1.02, 1.02), 1.04,
                        "Neutral balance, a touch more contrast and colour"),
    "Teal & orange": ((1.06, 1.0, 0.95), (0.01, 0.0, 0.025), (1.05, 1.03, 1.0), 1.12,
                      "Warm skin and highlights against cool shadows"),
    "Golden hour": ((1.10, 1.03, 0.88), (0.015, 0.008, -0.01), (0.97, 1.0, 1.04), 1.08,
                    "Warm, soft, late-afternoon light"),
    "Cool night": ((0.90, 0.98, 1.10), (-0.01, 0.0, 0.03), (1.08, 1.05, 1.0), 0.92,
                   "Blue moonlight with deeper shadows"),
    "Film emulation": ((1.02, 1.0, 0.96), (0.025, 0.02, 0.02), (1.10, 1.08, 1.06), 0.94,
                       "Lifted blacks, gentle roll-off, filmic palette"),
    "Bleach bypass": ((1.04, 1.04, 1.04), (0.0, 0.0, 0.0), (1.18, 1.18, 1.18), 0.55,
                      "High contrast, low saturation, gritty"),
    "Moody desaturated": ((0.97, 1.0, 1.02), (0.0, 0.004, 0.012), (1.12, 1.10, 1.08), 0.78,
                          "Muted colour and heavier shadows"),
    "Vivid commercial": ((1.04, 1.04, 1.03), (0.0, 0.0, 0.0), (1.04, 1.04, 1.04), 1.28,
                         "Bright, saturated, punchy"),
    "Vintage fade": ((0.98, 0.98, 0.92), (0.05, 0.04, 0.035), (0.96, 0.97, 1.0), 0.85,
                     "Faded blacks and warm, washed highlights"),
    "Noir": ((1.05, 1.05, 1.05), (-0.01, -0.01, -0.01), (1.15, 1.15, 1.15), 0.0,
             "Black and white with rich contrast"),
}


def preset_looks() -> list[dict]:
    return [make_look(n, *v[:4], description=v[4], source="preset") for n, v in PRESETS.items()]


def make_look(name: str, slope, offset, power, sat: float, description: str = "", source: str = "ai") -> dict:
    def three(v, lo, hi, default):
        try:
            vals = [float(x) for x in (v if isinstance(v, (list, tuple)) else [v, v, v])][:3]
        except (TypeError, ValueError):
            vals = [default] * 3
        while len(vals) < 3:
            vals.append(vals[-1] if vals else default)
        return [round(min(hi, max(lo, x)), 4) for x in vals]
    return {"name": str(name)[:60] or "Look", "slope": three(slope, 0.3, 2.5, 1.0),
            "offset": three(offset, -0.25, 0.25, 0.0), "power": three(power, 0.4, 2.5, 1.0),
            "sat": round(min(2.0, max(0.0, float(sat if sat is not None else 1.0))), 4),
            "description": str(description)[:160], "source": source}


# ------------------------------------------------------------------ the grade itself
def apply(rgb: np.ndarray, look: dict) -> np.ndarray:
    """ASC-CDL on display-referred RGB in 0..1: out = clamp(in·slope + offset) ^ power, then saturation around
    Rec.709 luma. Works on any (..., 3) float array."""
    x = np.asarray(rgb, dtype=np.float32)
    s = np.array(look["slope"], np.float32)
    o = np.array(look["offset"], np.float32)
    p = np.array(look["power"], np.float32)
    y = np.clip(x * s + o, 0.0, 1.0) ** p
    luma = (y @ LUMA)[..., None]
    y = luma + (y - luma) * float(look["sat"])
    return np.clip(y, 0.0, 1.0)


def preview(src: str, look: dict, out: str, max_side: int = 960) -> str:
    from PIL import Image
    im = Image.open(src).convert("RGB")
    im.thumbnail((max_side, max_side))
    arr = np.asarray(im, dtype=np.float32) / 255.0
    res = (apply(arr, look) * 255.0 + 0.5).astype(np.uint8)
    Image.fromarray(res).save(out)
    return out


def contact_sheet(frames: list[str], looks: list[dict], out: str, cell: int = 320) -> str:
    """One image: original frames in the first column, each look in the next columns (for the AI to compare)."""
    from PIL import Image
    imgs = []
    for f in frames[:3]:
        im = Image.open(f).convert("RGB")
        im.thumbnail((cell, cell))
        imgs.append(np.asarray(im, dtype=np.float32) / 255.0)
    if not imgs:
        raise ValueError("No frames.")
    h = max(i.shape[0] for i in imgs)
    w = max(i.shape[1] for i in imgs)
    sheet = np.zeros((h * len(imgs), w * (len(looks) + 1), 3), np.float32)
    for r, im in enumerate(imgs):
        sheet[r * h:r * h + im.shape[0], :im.shape[1]] = im
        for c, lk in enumerate(looks, 1):
            g = apply(im, lk)
            sheet[r * h:r * h + g.shape[0], c * w:c * w + g.shape[1]] = g
    Image.fromarray((sheet * 255 + .5).astype(np.uint8)).save(out)
    return out


# ------------------------------------------------------------------ LUTs
def write_cube(look: dict, path: str, size: int = 33) -> str:
    """Standard .cube 3D LUT (red changes fastest), input and output 0..1 display RGB."""
    g = np.linspace(0.0, 1.0, size, dtype=np.float32)
    b, gg, r = np.meshgrid(g, g, g, indexing="ij")
    rgb = np.stack([r, gg, b], axis=-1).reshape(-1, 3)
    out = apply(rgb, look)
    lines = [f'TITLE "{look["name"]}"', "# Made with ProjectIQ (ASC-CDL "
             f"slope {look['slope']} offset {look['offset']} power {look['power']} sat {look['sat']})",
             f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0.0 0.0 0.0", "DOMAIN_MAX 1.0 1.0 1.0"]
    lines += [f"{v[0]:.6f} {v[1]:.6f} {v[2]:.6f}" for v in out]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def read_cube(path: str) -> tuple[int, np.ndarray]:
    size, rows = 0, []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        t = line.strip()
        if t.upper().startswith("LUT_3D_SIZE"):
            size = int(t.split()[1])
        elif t and (t[0].isdigit() or t[0] in "-."):
            rows.append([float(x) for x in t.split()[:3]])
    return size, np.array(rows, np.float32)


def write_ue_lut(look: dict, path: str) -> str:
    """Unreal's colour-grading LUT: a 256×16 PNG of 16 slices (blue picks the slice, red runs across it, green
    down). Import it with Texture Group = ColorLookupTable, sRGB off, no mips."""
    from PIL import Image
    n = 16
    v = np.arange(n, dtype=np.float32) / (n - 1)
    img = np.zeros((n, n * n, 3), np.float32)
    for bi in range(n):
        r, g = np.meshgrid(v, v)                    # x → red, y → green
        rgb = np.stack([r, g, np.full_like(r, v[bi])], -1)
        img[:, bi * n:(bi + 1) * n] = apply(rgb, look)
    Image.fromarray((img * 255 + .5).astype(np.uint8)).save(path)
    return path


# ------------------------------------------------------------------ Lumetri-style numbers (After Effects)
def lumetri_params(look: dict) -> dict:
    """The closest Lumetri Color 'Basic' settings for a look (After Effects can't load a LUT from a script), and
    how close they get: exposure from the average slope, contrast from power, temperature/tint from the channel
    balance and saturation from sat. The exact look is always also delivered as a .cube."""
    s, p = np.array(look["slope"]), np.array(look["power"])
    exposure = math.log2(max(1e-3, float(s.mean())))
    contrast = float((p.mean() - 1.0) * 220)
    temp = float((s[0] - s[2]) * 220 + (look["offset"][0] - look["offset"][2]) * 900)
    tint = float(((s[0] + s[2]) / 2 - s[1]) * 300)
    blacks = float(np.mean(look["offset"]) * 400)
    return {"Exposure": round(max(-4, min(4, exposure)), 3), "Contrast": round(max(-100, min(100, contrast)), 1),
            "Temperature": round(max(-100, min(100, temp)), 1), "Tint": round(max(-100, min(100, tint)), 1),
            "Blacks": round(max(-100, min(100, blacks)), 1), "Saturation": round(look["sat"] * 100, 1)}


# ------------------------------------------------------------------ AI looks (Pro)
LOOK_SYSTEM = """You are a senior colourist. You get frames from ONE project (images) with measured statistics, the
app it was made in and the artist's direction. Design {n} distinct, tasteful looks that suit THESE frames and the
direction — each a real option a colourist would show a client (not small variations of one idea). Keep skin
believable, never clip highlights, and keep the result usable for the whole project.
Each look is an ASC-CDL primary grade applied to display (sRGB) values 0..1:
  out = clamp(in*slope + offset) ^ power, then saturation around Rec.709 luma.
Ranges: slope 0.6–1.6 per channel, offset −0.08–0.08, power 0.7–1.4, sat 0–1.6.
Reply with JSON only:
{{"looks": [{{"name": "<2–3 words>", "description": "<one sentence on mood and use>",
  "slope": [r,g,b], "offset": [r,g,b], "power": [r,g,b], "sat": s}}, ...]}}"""


def parse_ai_looks(text: str) -> list[dict]:
    s = text.strip()
    if "```" in s:
        s = s.split("```")[1]
        s = s[4:] if s.lower().startswith("json") else s
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("The AI didn't return looks.")
    data = json.loads(s[start:end + 1])
    out = []
    for lk in data.get("looks", [])[:8]:
        try:
            out.append(make_look(lk.get("name", "Look"), lk.get("slope"), lk.get("offset"), lk.get("power"),
                                 lk.get("sat", 1.0), lk.get("description", ""), "ai"))
        except (TypeError, ValueError, AttributeError):
            continue
    if not out:
        raise ValueError("The AI didn't return any usable looks.")
    return out


def ai_looks(frames: list[str], stats: list[dict], app: str, direction: str = "", n: int = 6) -> list[dict]:
    """Pro: looks designed by the AI for these frames (vision) and the artist's direction."""
    from . import ai
    ai._need("colour_assistant")
    payload = {"app": app, "direction": direction or "make it look its best", "frames": stats[:6]}
    text = ai.provider().chat(LOOK_SYSTEM.format(n=n),
                              [{"role": "user", "content": "Frames (JSON):\n" + ai.fit(payload)}],
                              images=[f for f in frames if f and Path(f).exists()][:3] or None, max_tokens=1600,
                              json_mode=True)
    return parse_ai_looks(text)
