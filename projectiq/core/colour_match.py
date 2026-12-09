"""Colour consistency across shots (Colour Assistant).

Free: measures every frame (brightness, contrast, saturation, warmth, tint, clipping) and flags the shots that don't
match the rest, with plain-language directions to fix them. Pro: the AI Colour Grading Assistant adds exact Resolve
steps per shot and a look for the whole piece (core.ai.colour_advice).

Frames come from images you add (exported stills / renders) or straight from the timeline open in DaVinci Resolve
(one still per clip, via Resolve's scripting API).
"""
from __future__ import annotations

import os
import statistics
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

METRICS = {
    "brightness": ("Brightness", 0.06, "brighter", "darker", "Gain / Offset"),
    "contrast": ("Contrast", 0.035, "more contrast", "flatter", "Contrast"),
    "saturation": ("Saturation", 0.06, "more saturated", "less saturated", "Saturation"),
    "warmth": ("Warmth", 0.035, "warmer", "cooler", "Temp"),
    "tint": ("Tint", 0.025, "greener", "more magenta", "Tint"),
}


def frame_stats(path: str) -> dict:
    im = Image.open(path).convert("RGB")
    im.thumbnail((480, 480))
    a = np.asarray(im, dtype=np.float32) / 255.0
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    mx, mn = a.max(-1), a.min(-1)
    sat = np.where(mx > 1e-4, (mx - mn) / np.maximum(mx, 1e-4), 0)
    return {"file": path, "name": Path(path).name,
            "brightness": float(lum.mean()), "contrast": float(lum.std()), "saturation": float(sat.mean()),
            "warmth": float((r - b).mean()), "tint": float((g - (r + b) / 2).mean()),
            "clip_high": float((lum > 0.985).mean()), "clip_low": float((lum < 0.015).mean())}


def consistency(frames: list[dict]) -> dict:
    """Score 0–100 and, per frame, how it differs from the group (median) and what to do about it."""
    if len(frames) < 2:
        return {"score": None, "frames": frames, "reference": {}}
    ref = {k: statistics.median(f[k] for f in frames) for k in METRICS}
    out, penalties = [], []
    for f in frames:
        notes, worst = [], 0.0
        for k, (label, tol, more, less, tool) in METRICS.items():
            d = f[k] - ref[k]
            z = abs(d) / tol
            worst = max(worst, z)
            if z >= 1:
                amount = "noticeably" if z >= 2 else "a little"
                if k == "warmth":
                    fix = f"move {tool} {'cooler' if d > 0 else 'warmer'}"
                elif k == "tint":
                    fix = f"move {tool} {'towards magenta' if d > 0 else 'towards green'}"
                else:
                    fix = f"bring {tool} {'down' if d > 0 else 'up'}"
                notes.append({"metric": k, "label": label, "delta": d, "severity": "strong" if z >= 2 else "mild",
                              "text": f"{amount} {more if d > 0 else less} than the rest — {fix}"})
        if f["clip_high"] > 0.02:
            notes.append({"metric": "clip_high", "label": "Highlights", "delta": f["clip_high"], "severity": "mild",
                          "text": f"{f['clip_high'] * 100:.1f}% of the frame is clipped white — bring Gain or "
                                  "Highlights down"})
        if f["clip_low"] > 0.05:
            notes.append({"metric": "clip_low", "label": "Shadows", "delta": f["clip_low"], "severity": "mild",
                          "text": f"{f['clip_low'] * 100:.1f}% is crushed black — lift Lift / Shadows"})
        penalties.append(min(worst, 4.0))
        out.append({**f, "outlier": worst >= 1.5, "notes": notes, "distance": worst})
    score = max(0.0, 100.0 - 18.0 * statistics.mean(penalties))
    return {"score": round(score), "frames": out, "reference": ref,
            "outliers": [f["name"] for f in out if f["outlier"]]}


def resolve_frames(folder: str | None = None, limit: int = 24) -> list[str]:
    """Grab one still per clip of the timeline open in DaVinci Resolve and export them as images."""
    import sys
    if sys.platform == "win32":
        mod = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Blackmagic Design", "DaVinci Resolve",
                           "Support", "Developer", "Scripting", "Modules")
        if mod not in sys.path:
            sys.path.append(mod)
    try:
        import DaVinciResolveScript as dvr  # type: ignore
    except Exception as exc:
        raise RuntimeError("DaVinci Resolve's scripting module wasn't found. Is Resolve installed?") from exc
    resolve = dvr.scriptapp("Resolve")
    if not resolve:
        raise RuntimeError("Couldn't connect to DaVinci Resolve. Open your project, and set Preferences › System › "
                           "General › External scripting using to 'Local'.")
    proj = resolve.GetProjectManager().GetCurrentProject()
    tl = proj.GetCurrentTimeline() if proj else None
    if not tl:
        raise RuntimeError("Open a timeline in DaVinci Resolve first.")
    folder = folder or tempfile.mkdtemp(prefix="piq_stills_")
    resolve.OpenPage("color")
    stills = tl.GrabAllStills(2) or []          # 2 = middle frame of each clip
    if not stills:
        raise RuntimeError("Resolve didn't grab any stills — make sure the timeline has clips.")
    album = proj.GetGallery().GetCurrentStillAlbum()
    album.ExportStills(stills[:limit], folder, "piq", "png")
    try:
        album.DeleteStills(stills)              # keep the user's gallery tidy
    except Exception:
        pass
    files = sorted(str(p) for p in Path(folder).glob("*.png"))
    if not files:
        raise RuntimeError("Resolve grabbed the stills but didn't export them.")
    return files[:limit]
