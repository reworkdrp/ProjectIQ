"""Render Forecast: how long a Blender project will really take on this PC, from a short real test render.

Free: one frame → time per frame, the whole animation, finish time, and the memory really used.
Pro:  frames across the whole animation (so slow shots count, and the slowest are named), and the setting finder:
      several quality settings rendered on the slowest frame, each with its time and how far it is from the current
      picture; one click saves a copy of the project with the chosen setting.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from .licensing import require
from .runner import RunError, run_blender

SCRIPT = Path(__file__).resolve().parents[1] / "integrations" / "blender" / "forecast.py"
MB = 1024 ** 2


def fmt_time(s: float) -> str:
    s = max(0, float(s))
    if s < 10:
        return f"{s:.1f} s"
    if s < 90:
        return f"{s:.0f} s"
    m = round(s / 60)
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h < 48:
        return f"{h} h {m} min" if m else f"{h} h"
    d, h = divmod(h, 24)
    return f"{d} days {h} h" if h else f"{d} days"


def _run(blend: str, job: dict, progress=None, cancel: threading.Event | None = None, timeout: int = 5400) -> dict:
    from .apps import blender_exe
    blender = blender_exe()
    peak = {"rss": 0}
    stop = threading.Event()

    def watch(pid: int):
        """The most RAM Blender held during the test."""
        import psutil
        try:
            p = psutil.Process(pid)
            while not stop.wait(0.15):
                mi = p.memory_info()
                peak["rss"] = max(peak["rss"], getattr(mi, "peak_wset", 0) or mi.rss)
        except Exception:                                  # noqa: BLE001 — Blender finished
            pass

    def line(t: str):
        m = re.match(r"PIQ_PROGRESS (\d+) (.*)", t)
        if m and progress:
            progress(int(m.group(1)), m.group(2))
    with tempfile.TemporaryDirectory(prefix="piq_fc_") as td:
        jp, out = os.path.join(td, "job.json"), os.path.join(td, "out.json")
        Path(jp).write_text(json.dumps(job), encoding="utf-8")
        try:
            log = run_blender(blender, blend, SCRIPT, [jp, out], timeout=timeout, on_line=line, cancel=cancel,
                              on_start=lambda pid: threading.Thread(target=watch, args=(pid,), daemon=True).start())
        finally:
            stop.set()
        if not os.path.exists(out):
            low = log.lower()
            if "out of memory" in low or "out of gpu memory" in low:
                raise RunError("The test ran out of memory: this scene doesn't fit on this PC as it is. Open Analyse "
                               "to see what takes the space.")
            raise RunError("Blender closed during the test render. This is what it said last:\n\n"
                           + "\n".join(log.strip().splitlines()[-6:]))
        res = json.loads(Path(out).read_text(encoding="utf-8"))
    if not res.get("ok"):
        raise RunError(res.get("error") or "Blender reported an error.")
    if peak["rss"]:
        res["ram_mb"] = round(peak["rss"] / MB)
    return res


def total_seconds(res: dict) -> tuple[float, int]:
    """(seconds for the whole animation, frames): test frames joined by straight lines, plus loading once."""
    frames = np.arange(res["frame_start"], res["frame_end"] + 1, res.get("frame_step") or 1)
    pts = sorted({t["frame"]: t["seconds"] for t in res["tests"]}.items())
    each = np.interp(frames, [p[0] for p in pts], [p[1] for p in pts])
    load = max(0.0, res.get("first", 0) - min(t["prep"] for t in res["tests"]))
    return float(each.sum() + load), len(frames)


def summarise(res: dict) -> dict:
    total, n = total_seconds(res)
    tests = res["tests"]
    avg = total / max(1, n)
    prep = sum(t["prep"] for t in tests) / len(tests)
    slow = max(tests, key=lambda t: t["seconds"])
    share = prep / max(1e-6, sum(t["seconds"] for t in tests) / len(tests))
    tips = []
    if res.get("wants_gpu") and res["device"] == "CPU":
        tips.append("The scene is set to render on the graphics card, but Blender found no usable one, so this test ran "
                    "on the processor.")
    if share > 0.5 and avg > 3:
        tips.append(f"{share:.0%} of each frame is preparation (modifiers, Geometry Nodes, loading), not rendering. Fewer "
                    "samples won't help much here."
                    + ("" if res.get("persistent") or n < 2 else " Turn on Render Properties › Performance › Persistent "
                                                                 "Data so Blender keeps unchanged objects between "
                                                                 "frames."))
    if len(tests) > 2:
        fast = min(tests, key=lambda t: t["seconds"])
        if slow["seconds"] > fast["seconds"] * 1.5:
            tips.append(f"Frame {slow['frame']} is the slowest at {fmt_time(slow['seconds'])}: "
                        f"{slow['seconds'] / fast['seconds']:.1f}× frame {fast['frame']}.")
    return {"total": total, "frames": n, "per_frame": avg, "prep": prep, "prep_share": share, "slowest": slow["frame"],
            "tips": tips}


def test_frames(start: int, end: int, count: int) -> list[int]:
    if end <= start:
        return [start]
    return sorted({int(round(f)) for f in np.linspace(start, end, max(2, count))})


def forecast(blend: str, out_dir: str, frames: int = 1, frame_range: tuple[int, int] | None = None, progress=None,
             cancel: threading.Event | None = None) -> dict:
    """frames > 1 needs Pro. frame_range: from the last analysis, else read by a first one-frame test."""
    if frames > 1:
        require("forecast_pro")
    job = {"frames": test_frames(*frame_range, frames) if frames > 1 and frame_range else None, "img": out_dir}
    res = _run(blend, job, progress, cancel)
    if frames > 1 and not frame_range and res["frame_end"] > res["frame_start"]:
        job["frames"] = test_frames(res["frame_start"], res["frame_end"], frames)
        res = _run(blend, job, progress, cancel)
    res["summary"] = summarise(res)
    res["path"], res["when"] = blend, time.time()
    remember(blend, res)
    return res


# ------------------------------------------------------------------ the setting finder (Pro)
def variants_for(s: dict) -> list[dict]:
    """Settings worth trying on top of the scene's own: each keeps the rest as it is."""
    out = [{"name": "Your settings now", "set": {}}]
    if "taa_render_samples" in s:
        n = s.get("taa_render_samples") or 64
        return out + [{"name": f"{k} samples", "set": {"taa_render_samples": k}}
                      for k in sorted({max(8, n // 2), max(8, n // 4)}, reverse=True) if k < n]
    n, thr = s["samples"], s["adaptive_threshold"] or 0.01
    dn = {"use_denoising": True}
    ad = {"use_adaptive_sampling": True}
    if not s["use_adaptive_sampling"]:
        out.append({"name": "Noise threshold 0.01", "set": {**ad, "adaptive_threshold": 0.01, **dn}})
    for t in (0.02, 0.05, 0.1):
        if n > 32 and (not s["use_adaptive_sampling"] or t > thr * 1.3):    # needs samples to save
            out.append({"name": f"Noise threshold {t:g}", "set": {**ad, "adaptive_threshold": t, **dn}})
    for k in (n // 2, n // 4):
        if k >= 16:
            out.append({"name": f"{k} samples", "set": {"samples": k, **dn}})
    b = {}
    if s["max_bounces"] > 6:
        b["max_bounces"] = 6
    if s["caustics_reflective"] or s["caustics_refractive"]:
        b.update(caustics_reflective=False, caustics_refractive=False)
    if b:
        out.append({"name": "Fewer bounces, no caustics" if "max_bounces" in b else "No caustics", "set": b})
        t = max(0.05, thr)
        out.append({"name": "All of it: fastest", "set": {**b, **ad, "adaptive_threshold": t, "samples": max(16, n // 2),
                                                          **dn}})
    return out[:9]


def picture_diff(a: str, b: str) -> float:
    """How different two renders look, 0-100: average colour difference after a light blur, so invisible grain counts
    little and lost light, shadow or detail counts fully. Below 1 is hard to see even side by side."""
    from PIL import Image, ImageFilter
    x, y = (np.asarray(Image.open(p).convert("RGB").filter(ImageFilter.GaussianBlur(1.2)), np.float32) for p in (a, b))
    if x.shape != y.shape:
        return 100.0
    d = np.abs(x - y).mean(-1)
    return round(float(d.mean() * 0.6 + np.percentile(d, 98) * 0.4) / 2.55, 2)


def verdict(diff: float) -> str:
    return ("Looks the same" if diff < 0.8 else "Tiny difference" if diff < 1.6 else "Small difference" if diff < 3 else
            "Visible difference")


def find_settings(blend: str, out_dir: str, res: dict, progress=None, cancel=None) -> dict:
    """Try the settings on the slowest frame found. Returns {"frame", "variants": [...], "best": index}."""
    require("forecast_pro")
    r = _run(blend, {"frames": [res["summary"]["slowest"]], "img": out_dir, "variants": variants_for(res["settings"])},
             progress, cancel)
    vs = r["variants"]
    now = vs[0]
    ratio = res["summary"]["total"] / max(1e-6, max(t["seconds"] for t in res["tests"]))
    for v in vs:
        v["diff"] = picture_diff(now["image"], v["image"])
        v["verdict"] = verdict(v["diff"]) if v is not now else "Your picture"
        v["faster"] = now["seconds"] / max(1e-6, v["seconds"])
        v["total"] = v["seconds"] * ratio
    good = [i for i, v in enumerate(vs) if i and v["diff"] < 1.6 and v["faster"] > 1.08]
    return {"frame": r["variant_frame"], "variants": vs,
            "best": max(good, key=lambda i: vs[i]["faster"]) if good else 0}


def save_copy(blend: str, variant: dict, progress=None, cancel=None) -> str:
    """A copy of the project with one of the settings, next to the original (which is never changed)."""
    require("forecast_pro")
    src = Path(blend)
    tag = " ".join(re.sub(r"[^\w.]+", " ", variant["name"].split(":")[0]).split())
    out, i = src.with_name(f"{src.stem} ({tag}).blend"), 2
    while out.exists():
        out, i = src.with_name(f"{src.stem} ({tag} {i}).blend"), i + 1
    _run(blend, {"copy": {"set": variant["set"], "out": str(out)}}, progress, cancel, timeout=900)
    if not out.exists():
        raise RunError("The copy couldn't be saved. Is the project's folder read-only?")
    return str(out)


# ------------------------------------------------------------------ kept for Analyse
def _store() -> Path:
    from .paths import data_dir
    return data_dir() / "forecasts.json"


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def remember(path: str, res: dict) -> None:
    try:
        old = json.loads(_store().read_text(encoding="utf-8")) if _store().exists() else {}
    except (OSError, ValueError):
        old = {}
    s = res["summary"]
    old[_key(path)] = {"when": res["when"], "mtime": os.path.getmtime(path), "memory_mb": res.get("memory_mb"),
                       "ram_mb": res.get("ram_mb"), "device": res["device"], "per_frame": s["per_frame"],
                       "total": s["total"], "frames": s["frames"], "range": [res["frame_start"], res["frame_end"]]}
    keep = dict(sorted(old.items(), key=lambda kv: -kv[1]["when"])[:200])
    try:
        _store().write_text(json.dumps(keep), encoding="utf-8")
    except OSError:
        pass


def last(path: str) -> dict | None:
    """The last measurement of this file, if the file hasn't changed since."""
    try:
        got = json.loads(_store().read_text(encoding="utf-8")).get(_key(path))
        return got if got and abs(os.path.getmtime(path) - got["mtime"]) < 1 else None
    except (OSError, ValueError):
        return None
