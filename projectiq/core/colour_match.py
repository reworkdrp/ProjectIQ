"""Colour consistency across shots (Colour Assistant).

Free: measures every frame (brightness, contrast, saturation, warmth, tint, clipping) and flags the shots that don't
match the rest, with plain-language directions to fix them. Pro: the AI Colour Grading Assistant adds exact Resolve
steps per shot and a look for the whole piece (core.ai.colour_advice).

Frames come from images you add (exported stills / renders) or straight from the timeline open in DaVinci Resolve
(one still per clip, read from the clips themselves).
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


def resolve_frames(progress=None, cancel=None, limit: int = 24) -> list[str]:
    """One still per clip of the project open in DaVinci Resolve, taken from the middle of each clip's own media.
    Works in the free version and in Studio (see analysis.resolve_project_data), and leaves Resolve's gallery alone."""
    from .analysis import resolve_project_data
    data = resolve_project_data(progress, cancel)
    clips: dict = {}
    for c in data.get("clips") or []:
        if c.get("path") and c["path"] not in clips and os.path.isfile(c["path"]):
            clips[c["path"]] = c
    if not clips:
        raise RuntimeError("None of this project's clips could be read from disk. Export a few stills from Resolve "
                           "(Color page, right-click the viewer › Grab Still, then Export) and add them here.")
    return stills(list(clips)[:limit], progress, cancel)


def stills(videos: list[str], progress=None, cancel=None) -> list[str]:
    """A frame from the middle of each video (images pass straight through), four at a time."""
    import re
    import subprocess
    import sys
    from concurrent.futures import ThreadPoolExecutor
    from .runner import ffmpeg_exe
    exe = ffmpeg_exe()
    folder = tempfile.mkdtemp(prefix="piq_stills_")
    flags = 0x08000000 if sys.platform == "win32" else 0
    done = [0]

    def one(job):
        i, v = job
        if cancel is not None and cancel.is_set():
            return None
        try:
            if Path(v).suffix.lower() in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"):
                return v
            if not exe:
                return None
            info = subprocess.run([exe, "-hide_banner", "-i", v], capture_output=True, text=True, errors="replace",
                                  timeout=30, creationflags=flags).stderr
            m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", info)
            mid = (int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])) / 2 if m else 0
            out = os.path.join(folder, f"{i:02d}_{Path(v).stem[:60]}.jpg")
            subprocess.run([exe, "-loglevel", "error", "-ss", f"{mid:.2f}", "-i", v, "-frames:v", "1", "-vf",
                            "scale='min(1280,iw)':-2", "-q:v", "2", "-y", out], capture_output=True, timeout=60,
                           creationflags=flags)
            return out if os.path.exists(out) else None
        except (OSError, subprocess.SubprocessError):
            return None
        finally:
            done[0] += 1
            if progress:
                progress(int(100 * done[0] / max(1, len(videos))), f"Reading clip {done[0]} of {len(videos)}")
    with ThreadPoolExecutor(4) as ex:
        files = [f for f in ex.map(one, enumerate(videos)) if f]
    if not files:
        raise RuntimeError("ProjectIQ couldn't read a picture from these clips (camera RAW needs Resolve itself). "
                           "Export a few stills from Resolve and add them here.")
    return files


def load_frame(path: str, out_dir: str) -> dict:
    """A picture once, for everything the page needs: its measurements, a 1280 px copy, and small pixel arrays for
    instant previews. Full-size renders are only opened here, off the UI thread."""
    from .looks import load8
    big = load8(path, 1280)
    im = Image.fromarray(big)
    proxy = os.path.join(out_dir, f"frame_{abs(hash((path, os.path.getmtime(path)))) % 10 ** 12}.jpg")
    if not os.path.exists(proxy):
        im.save(proxy, quality=93)
    view = im.copy()
    view.thumbnail((960, 960))
    small = im.copy()
    small.thumbnail((300, 300))
    st = frame_stats(proxy)
    st.update(file=path, name=Path(path).name)
    return {"path": path, "stats": st, "proxy": proxy, "view": np.asarray(view), "small": np.asarray(small)}


def load_frames(paths: list[str], out_dir: str) -> list[dict]:
    from concurrent.futures import ThreadPoolExecutor

    def one(p):
        try:
            return load_frame(p, out_dir)
        except Exception:                                # noqa: BLE001 — an unreadable picture is left out
            return None
    with ThreadPoolExecutor(4) as ex:
        return [f for f in ex.map(one, paths) if f]
