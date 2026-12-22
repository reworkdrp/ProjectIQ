"""Colour looks for every app. One look is a short, exact recipe, always in this order on display (sRGB) values:

  1. fit      optional CDL that evens out exposure and white balance of the user's own footage first
  2. CDL      slope / offset / power per channel (ASC-CDL, the industry's way to describe a primary grade)
  3. tone     one smooth curve per channel: an S-curve for contrast, colour in the shadows and in the highlights,
              a faded black — or points measured from a reference picture. Pure black and white stay neutral, so a
              look never tints blacks, never goes muddy and never blows out highlights
  4. sat      saturation around Rec.709 luma

The same recipe drives the previews, a .cube 3D LUT (Resolve, After Effects, Premiere…), Unreal's LUT texture and the
graded copy of the project (Blender: the same steps as compositor nodes; Resolve: LUT on every clip; After Effects:
Lumetri; Unreal: post-process volume).

Free: every built-in look, all adjustments, reference matching, previews and LUT export. Pro: looks picked and tuned
by the AI for the user's frames and direction, and graded copies of the project.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np

LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
PIVOT = 0.42                 # the S-curve turns around this display value (about middle grey)
_N = 1025
_X = np.linspace(0.0, 1.0, _N, dtype=np.float64)

CATEGORIES = ["Cinematic", "Film", "Natural", "Warm", "Cool", "Moody", "Vintage", "Vivid", "Black & white"]

# name: (category, description, words the user might use, recipe). Recipe keys, all optional:
#   c contrast  f faded black  g brightness (gamma, + is brighter)  t warmth  m magenta(+)/green(-)
#   sh colour in the shadows  hi colour in the highlights  s saturation  mix (r,g,b) black-and-white filter weights
_L = {
    "Clean & natural": ("Natural", "Neutral balance with a touch more depth and colour", "clean natural neutral simple",
                        dict(c=.10, s=1.05)),
    "Teal & orange": ("Cinematic", "Warm skin and highlights against teal shadows", "teal orange blockbuster action "
                      "cinematic movie", dict(c=.14, sh=(-.042, -.002, .036), hi=(.036, .003, -.038), s=1.06)),
    "Golden hour": ("Warm", "Soft late-afternoon sun", "golden hour sunset sunrise warm summer romantic glow",
                    dict(c=.05, g=.05, t=.045, sh=(.012, .000, -.012), hi=(.030, .008, -.045), s=1.07)),
    "Cool night": ("Cool", "Moonlit blue with clear shadows", "night moon blue cold dark",
                   dict(c=.10, g=-.06, t=-.045, sh=(-.030, -.004, .040), hi=(-.012, .002, .016), s=.90)),
    "Blockbuster": ("Cinematic", "Deep contrast, steel shadows, warm faces", "blockbuster action trailer epic hero",
                    dict(c=.22, sh=(-.034, .004, .028), hi=(.022, .004, -.022), s=.98)),
    "Soft cinema": ("Cinematic", "Gentle contrast and creamy highlights", "soft cinema drama romantic indie gentle",
                    dict(c=.06, f=.018, sh=(-.012, .000, .014), hi=(.020, .008, -.020), s=.95)),
    "Desert epic": ("Cinematic", "Sun-baked sand and dusty shadows", "desert sand dust epic heat western",
                    dict(c=.14, t=.040, sh=(.014, .002, -.016), hi=(.030, .010, -.045), s=.92)),
    "Neon city": ("Cinematic", "Magenta highlights over cyan shadows", "neon city cyberpunk club synth futuristic",
                  dict(c=.16, sh=(-.036, -.006, .055), hi=(.034, -.016, .022), s=1.14)),
    "Sci-fi steel": ("Cinematic", "Clean, cold and metallic", "sci-fi scifi space steel tech futuristic metal",
                     dict(c=.16, t=-.025, sh=(-.024, .004, .026), hi=(-.010, .004, .010), s=.80)),
    "Film emulation": ("Film", "Soft blacks, gentle roll-off, filmic palette", "film filmic analog celluloid kodak",
                       dict(c=.12, f=.022, sh=(-.010, .008, .008), hi=(.022, .008, -.022), s=.96)),
    "Portrait film": ("Film", "Kind to skin, low contrast, warm mids", "portrait skin wedding people soft pastel",
                      dict(c=.02, f=.014, g=.05, sh=(.004, .002, .004), hi=(.018, .004, -.012), s=.96)),
    "Rich slide film": ("Film", "Deep, dense colour like slide film", "slide velvia landscape rich dense nature",
                        dict(c=.20, sh=(-.008, .000, .012), hi=(.012, .004, -.012), s=1.18)),
    "Cool print": ("Film", "Crisp print stock with cooler greens", "print cool green film stock",
                   dict(c=.14, f=.010, m=-.010, sh=(-.018, .010, .012), hi=(.004, .008, -.004), s=.96)),
    "16mm": ("Film", "Lifted blacks, warm mids, handmade feel", "16mm super8 documentary handheld grain retro",
             dict(c=.10, f=.035, t=.018, sh=(.006, .006, -.004), hi=(.020, .008, -.030), s=.90)),
    "Bright & airy": ("Natural", "Light, open and fresh", "bright airy light fresh wedding lifestyle product white",
                      dict(c=-.03, g=.13, f=.012, hi=(.006, .004, .002), s=.98)),
    "True contrast": ("Natural", "Neutral colour, more punch", "contrast punch neutral crisp",
                      dict(c=.22, s=1.02)),
    "Soft daylight": ("Natural", "Even, gentle, slightly warm", "daylight soft even gentle interior architecture",
                      dict(c=.03, g=.05, t=.014, s=1.02)),
    "Forest": ("Natural", "Deep greens and calm light", "forest green nature woods garden plants",
               dict(c=.12, m=-.012, sh=(-.014, .012, .000), hi=(.012, .008, -.018), s=1.02)),
    "Candlelight": ("Warm", "Amber glow with dark corners", "candle fire amber cosy cozy intimate temple diya",
                    dict(c=.16, t=.055, sh=(.018, .000, -.022), hi=(.034, .010, -.050), s=1.00)),
    "Honey": ("Warm", "Sweet golden highlights, neutral shadows", "honey warm golden cosy autumn nostalgic",
              dict(c=.08, g=.03, hi=(.036, .012, -.045), s=1.02)),
    "Autumn": ("Warm", "Rust, amber and brown", "autumn fall rust brown earthy",
               dict(c=.12, t=.030, sh=(.016, -.002, -.012), hi=(.026, .004, -.036), s=1.05)),
    "Arctic": ("Cool", "Pale, icy and clean", "arctic ice snow winter cold frozen",
               dict(c=.06, g=.05, t=-.040, sh=(-.016, .002, .022), hi=(-.012, .004, .014), s=.84)),
    "Ocean": ("Cool", "Blue-green depth with clean whites", "ocean sea water underwater blue aqua",
              dict(c=.12, sh=(-.042, .008, .036), hi=(-.010, .006, .006), s=1.04)),
    "Overcast": ("Cool", "Grey-blue daylight, quiet colour", "overcast rain cloudy grey melancholy",
                 dict(c=.04, t=-.022, sh=(-.010, .000, .012), s=.82)),
    "Moody desaturated": ("Moody", "Muted colour and heavier shadows", "moody muted desaturated dark serious drama",
                          dict(c=.18, g=-.04, sh=(-.010, .002, .012), s=.72)),
    "Thriller": ("Moody", "Green-cyan unease, dark but readable", "thriller horror tense dark scary mystery suspense",
                 dict(c=.20, g=-.05, m=-.014, sh=(-.028, .012, .012), hi=(.004, .012, -.012), s=.76)),
    "Bleach bypass": ("Moody", "Hard contrast, silver colour, gritty", "bleach bypass gritty war hard",
                      dict(c=.30, s=.50)),
    "Dark academia": ("Moody", "Brown shadows and old gold", "academia library gothic old brown antique",
                      dict(c=.16, g=-.04, t=.028, sh=(.014, .002, -.016), hi=(.018, .008, -.026), s=.80)),
    "Vintage fade": ("Vintage", "Faded blacks and warm highlights", "vintage faded retro old nostalgic memory",
                     dict(c=.02, f=.060, sh=(.004, .000, .010), hi=(.022, .010, -.030), s=.84)),
    "70s summer": ("Vintage", "Sun-faded and golden", "70s seventies summer retro nostalgic hippie",
                   dict(c=.06, f=.045, t=.036, sh=(.016, .000, -.006), hi=(.026, .012, -.045), s=.96)),
    "80s video": ("Vintage", "Pink highlights, blue shadows", "80s eighties vhs video retro pop",
                  dict(c=.10, f=.030, sh=(-.012, -.006, .032), hi=(.028, -.010, .012), s=1.10)),
    "Vivid commercial": ("Vivid", "Bright, saturated, punchy", "vivid commercial advert colourful bright product pop",
                         dict(c=.16, g=.05, s=1.22)),
    "Pop colour": ("Vivid", "Big clean colour for cartoons and motion graphics", "pop cartoon animation kids fun motion "
                   "graphics colourful", dict(c=.12, g=.06, s=1.34)),
    "Tropical": ("Vivid", "Warm sun, turquoise shadows", "tropical beach holiday travel summer island",
                 dict(c=.12, g=.05, sh=(-.036, .010, .030), hi=(.022, .008, -.022), s=1.18)),
    "Noir": ("Black & white", "Rich black and white with deep contrast", "noir black white bw monochrome dramatic",
             dict(c=.28, s=0)),
    "Silver": ("Black & white", "Soft, silvery grey tones", "silver soft black white bw monochrome elegant",
               dict(c=.08, f=.014, g=.04, s=0)),
    "Selenium": ("Black & white", "Black and white with cool plum shadows", "selenium toned black white bw print",
                 dict(c=.18, s=0, tone=((.010, -.006, .018), (.004, .000, .000)))),
    "Sepia": ("Black & white", "Warm toned print", "sepia old antique black white bw toned vintage",
              dict(c=.10, f=.020, s=0, tone=((.036, .004, -.040), (.030, .006, -.045)))),
}


def _build(name: str) -> dict:
    cat, desc, words, r = _L[name]
    t, m = r.get("t", 0.0), r.get("m", 0.0)
    slope = [1 + t, 1 - 0.18 * t - m, 1 - t]
    power = [2.0 ** (-1.6 * r.get("g", 0.0))] * 3
    lk = make_look(name, slope, 0.0, power, r.get("s", 1.0), desc, "preset", contrast=r.get("c", 0.0),
                   fade=r.get("f", 0.0), shadows=r.get("sh"), highlights=r.get("hi"), toning=r.get("tone"))
    lk["category"], lk["words"] = cat, words
    return lk


def preset_looks() -> list[dict]:
    return [_build(n) for n in _L]


def _three(v, lo, hi, default):
    try:
        vals = [float(x) for x in (v if isinstance(v, (list, tuple)) else [v, v, v])][:3]
    except (TypeError, ValueError):
        vals = [default] * 3
    while len(vals) < 3:
        vals.append(vals[-1] if vals else default)
    return [round(min(hi, max(lo, x)), 4) for x in vals]


def _num(v, lo, hi, default=0.0):
    try:
        v = float(v)
    except (TypeError, ValueError):
        v = default
    return round(min(hi, max(lo, v if v == v else default)), 4)


def make_look(name: str, slope, offset, power, sat: float, description: str = "", source: str = "ai", *,
              contrast=0.0, fade=0.0, shadows=None, highlights=None, toning=None, points=None) -> dict:
    """A validated look. `toning` = (shadow, highlight) colour added after saturation (toned black and white);
    `points` = per-channel curve points [[x, y], …] measured from a reference picture."""
    lk = {"name": str(name)[:60] or "Look", "slope": _three(slope, 0.3, 2.5, 1.0),
          "offset": _three(offset, -0.25, 0.25, 0.0), "power": _three(power, 0.4, 2.5, 1.0),
          "sat": _num(sat if sat is not None else 1.0, 0.0, 2.0, 1.0),
          "contrast": _num(contrast, -0.35, 0.35), "fade": _num(fade, 0.0, 0.12),
          "shadows": _three(shadows or 0.0, -0.1, 0.1, 0.0), "highlights": _three(highlights or 0.0, -0.1, 0.1, 0.0),
          "description": str(description)[:160], "source": source}
    if toning:
        lk["toning"] = [_three(toning[0], -0.1, 0.1, 0.0), _three(toning[1], -0.1, 0.1, 0.0)]
    if points:
        lk["points"] = points
    return lk


def adjust(look: dict, strength: float = 1.0, brightness: float = 0.0, contrast: float = 0.0, warmth: float = 0.0,
           tint: float = 0.0, saturation: float = 0.0, fade: float = 0.0, fit: dict | None = None) -> dict:
    """The look at a strength (0–1.5) with the user's own changes on top (each −1…1, fade 0…1). Returns a new look;
    everything stays inside ranges that can't break the picture."""
    k = min(1.5, max(0.0, float(strength)))
    lk = dict(look)
    t, m = 0.09 * warmth, 0.05 * tint
    chan = (1 + t, 1 - 0.18 * t - m, 1 - t)
    gamma = 2.0 ** (-0.55 * brightness)
    lk["slope"] = _three([(1 + (s - 1) * k) * c for s, c in zip(look["slope"], chan)], 0.3, 2.5, 1.0)
    lk["offset"] = _three([o * k for o in look["offset"]], -0.25, 0.25, 0.0)
    lk["power"] = _three([(p ** k) * gamma for p in look["power"]], 0.4, 2.5, 1.0)
    lk["sat"] = _num((1 + (look["sat"] - 1) * k) * (1 + 0.6 * saturation), 0.0, 2.0, 1.0)
    lk["contrast"] = _num(look.get("contrast", 0) * k + 0.25 * contrast, -0.35, 0.35)
    lk["fade"] = _num(look.get("fade", 0) * k + 0.09 * fade, 0.0, 0.12)
    for key in ("shadows", "highlights"):
        lk[key] = _three([v * k for v in look.get(key) or (0, 0, 0)], -0.1, 0.1, 0.0)
    if look.get("toning"):
        lk["toning"] = [[round(v * k, 4) for v in part] for part in look["toning"]]
    if look.get("points"):
        lk["points"] = [[[x, x + (y - x) * min(1.0, k)] for x, y in ch] for ch in look["points"]]
    if fit:
        lk["fit"] = fit
    return lk


# ------------------------------------------------------------------ the grade itself
def _shape(x, shadow: float, highlight: float):
    """Colour for the shadows (peaks at 1/3) and highlights (2/3); zero at pure black and pure white."""
    return 6.75 * (shadow * x * (1 - x) ** 2 + highlight * x * x * (1 - x))


def has_tone(look: dict) -> bool:
    return bool(look.get("points") or abs(look.get("contrast", 0)) > 1e-6 or look.get("fade", 0) > 1e-6 or
                any(abs(v) > 1e-6 for k in ("shadows", "highlights") for v in look.get(k) or ()))


def tone_curves(look: dict) -> np.ndarray:
    """Step 3 as three curves sampled at 1025 points, always rising (no banding or inverted tones)."""
    out = []
    c, f = look.get("contrast", 0.0), look.get("fade", 0.0)
    sh, hi = look.get("shadows") or (0, 0, 0), look.get("highlights") or (0, 0, 0)
    for ch in range(3):
        y = _X.copy()
        if look.get("points"):
            pts = np.asarray(look["points"][ch], np.float64)
            y = _smooth_curve(pts[:, 0], pts[:, 1], y)
        y = y + 4 * c * y * (1 - y) * (y - PIVOT)
        y = y + _shape(y, sh[ch], hi[ch]) + f * (1 - y) ** 3
        out.append(np.maximum.accumulate(np.clip(y, 0.0, 1.0)))
    return np.stack(out)


def curve_points(look: dict, n: int = 33) -> dict:
    """The look's curves as points for apps with a curves tool: {"tone": 3 × [[x, y]…] or None, "toning": same}."""
    x = np.linspace(0.0, 1.0, n)

    def pts(cur):
        return [[[round(float(a), 5), round(float(np.interp(a, _X, cur[c])), 5)] for a in x] for c in range(3)]
    toning = None
    if look.get("toning"):
        a, b = look["toning"]
        toning = pts(np.stack([np.clip(_X + _shape(_X, a[c], b[c]), 0, 1) for c in range(3)]))
    return {"tone": pts(tone_curves(look)) if has_tone(look) else None, "toning": toning}


def _smooth_curve(px, py, x):
    """Monotone cubic (Fritsch–Carlson) through points: smooth, no overshoot."""
    d = np.diff(py) / np.maximum(np.diff(px), 1e-6)
    m = np.concatenate([[d[0]], (d[:-1] + d[1:]) / 2, [d[-1]]])
    for i, dk in enumerate(d):
        if dk <= 1e-9:
            m[i] = m[i + 1] = 0.0
        else:
            r = math.hypot(m[i] / dk, m[i + 1] / dk)
            if r > 3:
                m[i], m[i + 1] = 3 * m[i] / r, 3 * m[i + 1] / r
    i = np.clip(np.searchsorted(px, x, side="right") - 1, 0, len(px) - 2)
    h = np.maximum(px[i + 1] - px[i], 1e-6)
    t = (x - px[i]) / h
    return ((1 + 2 * t) * (1 - t) ** 2 * py[i] + t * (1 - t) ** 2 * h * m[i] +
            t * t * (3 - 2 * t) * py[i + 1] + t * t * (t - 1) * h * m[i + 1])


def _cdl(x: np.ndarray, g: dict) -> np.ndarray:
    return np.clip(x * np.array(g["slope"], x.dtype) + np.array(g["offset"], x.dtype), 0.0, 1.0) ** \
        np.array(g["power"], x.dtype)


def _finish(y: np.ndarray, look: dict) -> np.ndarray:
    """Steps after the per-channel ones: saturation, then the toning of black-and-white looks."""
    sat = float(look["sat"])
    if abs(sat - 1.0) > 1e-6:
        luma = (y @ LUMA)[..., None]
        y = luma + (y - luma) * sat
    if look.get("toning"):
        y = np.clip(y, 0.0, 1.0)
        a, b = look["toning"]
        y = y + _shape(y, np.array(a, np.float32), np.array(b, np.float32))
    return np.clip(y, 0.0, 1.0)


def apply(rgb: np.ndarray, look: dict) -> np.ndarray:
    """The whole recipe on display RGB in 0..1, for any (..., 3) float array."""
    x = np.asarray(rgb, dtype=np.float32)
    if look.get("fit"):
        x = _cdl(x, look["fit"])
    y = _cdl(x, look)
    if has_tone(look):
        cur = tone_curves(look)
        y = np.stack([np.interp(y[..., c], _X, cur[c]) for c in range(3)], -1).astype(np.float32)
    return _finish(y, look)


def apply8(img: np.ndarray, look: dict) -> np.ndarray:
    """The same grade on an 8-bit picture, through a 256-step table per channel: fast enough to run while a slider
    moves."""
    ramp = np.repeat((np.arange(256, dtype=np.float32) / 255)[:, None], 3, 1)
    table = apply(ramp, {**look, "sat": 1.0, "toning": None})
    y = np.stack([table[:, c][img[..., c]] for c in range(3)], -1)
    return (_finish(y, look) * 255 + 0.5).astype(np.uint8)


def load8(path: str, max_side: int) -> np.ndarray:
    from PIL import Image
    im = Image.open(path)
    if im.format == "JPEG":
        im.draft("RGB", (max_side, max_side))           # decode a smaller JPEG straight away: much faster
    im = im.convert("RGB")
    im.thumbnail((max_side, max_side))
    return np.asarray(im)


def preview(src: str, look: dict, out: str, max_side: int = 960) -> str:
    from PIL import Image
    Image.fromarray(apply8(load8(src, max_side), look)).save(out)
    return out


# ------------------------------------------------------------------ fitting to the user's pictures
def fit_to(frames: list[np.ndarray]) -> dict | None:
    """A gentle correction for the user's own frames, put before every look: brings a too-dark or too-bright picture
    part of the way to normal and takes out part of a colour cast. Night scenes stay night scenes."""
    if not frames:
        return None
    px = np.concatenate([f.reshape(-1, 3)[::max(1, f.size // 60000)] for f in frames]).astype(np.float32) / 255
    luma = px @ LUMA
    med = float(np.clip(np.median(luma[luma > 0.01]) if (luma > 0.01).any() else 0.4, 0.04, 0.92))
    power = min(1.12, max(0.72, 1 + (math.log(0.40) / math.log(med) - 1) * 0.35))
    mx, mn = px.max(-1), px.min(-1)
    grey = px[(mx - mn < 0.25) & (mx > 0.08) & (mx < 0.95)]         # near-neutral pixels show the cast
    slope = [1.0, 1.0, 1.0]
    if len(grey) > 200:
        mean = grey.mean(0)
        slope = [float(np.clip((mean.mean() / max(m, 1e-3)) ** 0.4, 0.94, 1.06)) for m in mean]
    return {"slope": [round(s, 4) for s in slope], "offset": [0.0] * 3, "power": [round(power, 4)] * 3}


def match_look(src: np.ndarray, ref: np.ndarray, name: str = "Reference match", amount: float = 0.75) -> dict:
    """A look that moves `src` towards the colours of `ref` (any still: a film frame, a photo, another shot): each
    channel's tones are lined up with the reference's, limited so the picture can't fall apart."""
    q = np.array([2, 10, 25, 50, 75, 90, 98], np.float64)
    s8, r8 = src.reshape(-1, 3), ref.reshape(-1, 3)
    pts = []
    for c in range(3):
        a, b = np.percentile(s8[:, c], q) / 255, np.percentile(r8[:, c], q) / 255
        xs, ys = [0.0], [0.0]
        for x, y in zip(a, b):
            y = x + np.clip(y - x, -0.22, 0.22) * amount
            if x > xs[-1] + 0.02 and x < 0.98:
                xs.append(float(x))
                ys.append(float(np.clip(max(y, ys[-1] + 0.25 * (x - xs[-2])), 0, 1)))
        xs.append(1.0)
        ys.append(max(1.0 if b[-1] > 0.9 else 0.92, ys[-1]))
        pts.append([[round(x, 4), round(min(1.0, y), 4)] for x, y in zip(xs, ys)])

    def chroma(p):
        p = p.astype(np.float32) / 255
        return float(np.abs(p - (p @ LUMA)[:, None]).mean())
    lk = make_look(name, 1, 0, 1, 1.0, "Matched to your reference picture", "reference", points=pts)
    now = apply(s8[::max(1, len(s8) // 40000)].astype(np.float32) / 255, lk)
    have = float(np.abs(now - (now @ LUMA)[:, None]).mean())
    lk["sat"] = _num(1 + (min(1.7, max(0.3, chroma(r8) / max(have, 1e-3))) - 1) * amount, 0.2, 1.6, 1.0)
    lk["category"] = "Reference"
    return lk


def suggest(stats: list[dict], direction: str = "", n: int = 8) -> list[str]:
    """Names of the looks that suit these frames (measured) and the direction (words), best first. Instant."""
    words = set(re.findall(r"[a-z0-9-]{3,}", (direction or "").lower()))
    avg = {k: float(np.mean([f.get(k, d) for f in stats])) if stats else d
           for k, d in (("brightness", .4), ("contrast", .2), ("saturation", .3), ("warmth", 0.0))}
    order = []
    for i, (name, (cat, desc, tags, r)) in enumerate(_L.items()):
        vocab = set((tags + " " + desc + " " + name + " " + cat).lower().replace(",", " ").split())
        sc = 4.0 * sum(1 for w in words if w in vocab) + \
            2.0 * sum(1 for w in words if w not in vocab and any(v.startswith(w[:5]) for v in vocab if len(w) > 4))
        c, s, g, t = r.get("c", 0), r.get("s", 1), r.get("g", 0), r.get("t", 0) + (r.get("hi") or (0, 0, 0))[0]
        sc += -6 * max(0, c - .12) * (avg["contrast"] > .26) + 5 * c * (avg["contrast"] < .16)     # don't over-cook
        sc += -8 * max(0, s - 1.05) * (avg["saturation"] > .45) + 2 * (s - 1) * (avg["saturation"] < .2) * (s > 1)
        sc += -10 * max(0, -g) * (avg["brightness"] < .25) + 4 * g * (avg["brightness"] < .25)
        sc += 6 * t * (1 if avg["warmth"] > .03 else -.5 if avg["warmth"] < -.03 else .3)          # go with the scene
        sc -= .8 * (cat in ("Black & white", "Vintage")) + .01 * i
        order.append((sc, name))
    out, seen = [], {}
    for _s, name in sorted(order, reverse=True):                    # best first, but varied
        cat = _L[name][0]
        if seen.get(cat, 0) < (3 if words else 2):
            out.append(name)
            seen[cat] = seen.get(cat, 0) + 1
    return out[:n]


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
    lines = [f'TITLE "{look["name"]}"', "# Made with ProjectIQ ("
             f"slope {look['slope']} offset {look['offset']} power {look['power']} sat {look['sat']} + tone curve)",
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
    """The closest Lumetri Color 'Basic' settings for a look (After Effects can't load a LUT from a script). The
    exact look is always also delivered as a .cube."""
    f = look.get("fit") or {"slope": [1, 1, 1], "power": [1, 1, 1]}
    s = np.array(look["slope"]) * np.array(f["slope"])
    p = np.array(look["power"]) * np.array(f["power"])
    grey = apply(np.array([[0.18] * 3, [PIVOT] * 3, [0.75] * 3], np.float32), {**look, "sat": 1.0, "toning": None})
    exposure = math.log2(max(1e-3, float(s.mean()))) - (float(p.mean()) - 1.0) * 0.9
    contrast = look.get("contrast", 0.0) * 150 + float((p.mean() - 1.0) * 40)
    temp = float((grey[1:, 0] - grey[1:, 2]).mean() * 260)
    tint = float(((grey[1:, 0] + grey[1:, 2]) / 2 - grey[1:, 1]).mean() * 300)
    blacks = float(np.mean(look["offset"]) * 400 + look.get("fade", 0.0) * 500)
    return {"Exposure": round(max(-4, min(4, exposure)), 3), "Contrast": round(max(-100, min(100, contrast)), 1),
            "Temperature": round(max(-100, min(100, temp)), 1), "Tint": round(max(-100, min(100, tint)), 1),
            "Blacks": round(max(-100, min(100, blacks)), 1), "Saturation": round(look["sat"] * 100, 1)}


# ------------------------------------------------------------------ AI looks (Pro)
# The AI chooses from ProjectIQ's own looks and tunes them with the same controls the user has, instead of inventing
# raw numbers: the answer is short (so it's quick on the user's own computer) and can't come out broken.
LOOK_SYSTEM = """You are a senior colourist. You see frame(s) of one project, with measurements and the artist's
direction. Pick {n} different looks from this list that suit these frames and the direction, and tune each one.
Looks: {names}
Tuning: strength 0.5-1.2; brightness, contrast, warmth, saturation each -0.4 to 0.4 (0 = leave as it is).
Reply with JSON only, no other text:
{{"looks":[{{"base":"<name from the list>","name":"<2-3 word title>","why":"<max 12 words>","strength":1,"brightness":0,"contrast":0,"warmth":0,"saturation":0}}]}}"""


def _from_library(lk: dict) -> dict | None:
    want = re.sub(r"[^a-z0-9]", "", str(lk.get("base", "")).lower())
    name = next((n for n in _L if re.sub(r"[^a-z0-9]", "", n.lower()) == want), None) if want else None
    if not name:
        return None

    def v(key, lim=0.4):
        return _num(lk.get(key), -lim, lim)
    out = adjust(_build(name), _num(lk.get("strength", 1), 0.5, 1.2, 1.0), v("brightness"), v("contrast"), v("warmth"),
                 0.0, v("saturation"))
    out.update(name=str(lk.get("name") or name)[:60], source="ai", category="AI",
               description=(str(lk.get("why") or _L[name][1])[:120] + f" (from {name})"))
    return out


def parse_ai_looks(text: str) -> list[dict]:
    s = text.strip()
    if "```" in s:
        s = s.split("```")[1]
        s = s[4:] if s.lower().startswith("json") else s
    start, end = s.find("{"), s.rfind("}")
    if start < 0:
        raise ValueError("The AI didn't return looks.")
    try:
        data = json.loads(s[start:end + 1])
    except ValueError:                       # cut off mid-answer: keep every look that is complete
        data = {"looks": []}
        for m in re.finditer(r"\{[^{}]*\}", s):
            try:
                data["looks"].append(json.loads(m.group(0)))
            except ValueError:
                pass
    out, names = [], set()
    for lk in (data.get("looks") or [])[:8]:
        try:
            made = _from_library(lk)
            if made is None and "slope" in lk:
                made = make_look(lk.get("name", "Look"), lk.get("slope"), lk.get("offset"), lk.get("power"),
                                 lk.get("sat", 1.0), lk.get("description", ""), "ai")
                made["category"] = "AI"
            if made and made["name"].lower() not in names:
                names.add(made["name"].lower())
                out.append(made)
        except (TypeError, ValueError, AttributeError):
            continue
    if not out:
        raise ValueError("The AI didn't return any usable looks.")
    return out


def ai_looks(frames: list[str], stats: list[dict], app: str, direction: str = "", n: int = 6) -> list[dict]:
    """Pro: looks the AI picks and tunes for these frames (it sees one small picture) and the artist's direction."""
    import tempfile
    from . import ai
    ai._need("colour_assistant")
    keep = ("brightness", "contrast", "saturation", "warmth")
    payload = {"app": app, "direction": direction or "make it look its best",
               "frames": [{k: round(float(f[k]), 2) for k in keep if k in f} for f in stats[:3]]}
    have = [f for f in frames if f and Path(f).exists()][:2]
    first = suggest(stats, direction, 24)
    names = ", ".join(first + [x for x in _L if x not in first][:max(0, 24 - len(first))])
    with tempfile.TemporaryDirectory(prefix="piq_ai_look_") as td:
        img = None
        if have:
            from PIL import Image
            parts = [load8(f, 384) for f in have]
            sheet = Image.new("RGB", (max(p.shape[1] for p in parts), sum(p.shape[0] for p in parts)))
            y = 0
            for p in parts:
                sheet.paste(Image.fromarray(p), (0, y))
                y += p.shape[0]
            img = str(Path(td) / "frames.jpg")
            sheet.save(img, quality=88)
        text = ai.provider().chat(LOOK_SYSTEM.format(n=n, names=names),
                                  [{"role": "user", "content": json.dumps(payload)}],
                                  images=[img] if img else None, max_tokens=80 + 95 * n, json_mode=True)
    return parse_ai_looks(text)[:n]
