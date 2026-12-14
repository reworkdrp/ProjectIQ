"""Render Boost: render an animation in about half the time.

Blender renders every other frame. For each one it also keeps where every pixel is going (motion vectors) and how
far away it is (depth) — exact numbers from the 3D scene, not a guess from the pictures. ProjectIQ then builds each
missing frame by moving the pixels of the frames on either side to where they are half-way, nearer surfaces winning
where things cross, and fills what neither side saw from the closest neighbours.

That is exact for anything that moves: objects, characters, the camera. It is weaker for things that change without
moving — flickering lights, moving shadows and reflections, smoke, refraction — so before a full render, a Check
renders a few real in-between frames and compares them with boosted ones. You see the score and the pictures side
by side, and decide.

Frames are rendered to scene-linear OpenEXR first; the missing frames are made in that same light-linear space, and
finally every frame is written in the scene's own output format with its own colour management (view transform,
look, exposure) — the same result as rendering it directly.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from .paths import data_dir, integration_script
from .runner import RunError, run_blender

Progress = Callable[[int, str], None]
SCRIPT = "boost_blender.py"
CHECK_PERCENT = 50                 # the check renders at half size (a quarter of the pixels)
GOOD, OK = 0.985, 0.965            # SSIM of boosted vs real in-between frames: same / small differences
LAYERS = ("Composite", "ViewLayer")


# ------------------------------------------------------------------ EXR in and out
def _exr():
    try:
        import OpenEXR  # noqa: F401
        return OpenEXR
    except ImportError as exc:      # bundled with ProjectIQ; only a broken install gets here
        raise RunError("Render Boost needs the OpenEXR module, which is missing from this installation. "
                       "Reinstall ProjectIQ.") from exc


def read_exr(path: str) -> dict[str, np.ndarray]:
    """Every channel of a (multi-part, multi-layer) EXR as float32 arrays, by full name."""
    OpenEXR = _exr()
    out = {}
    f = OpenEXR.File(str(path), separate_channels=True)
    for p in f.parts:
        for k, c in p.channels.items():
            out[k] = np.asarray(c.pixels, dtype=np.float32)
    return out


def frame_layers(rgba_path: str, data_path: str | None = None) -> dict:
    """The finished image (the compositor's result when there is one) plus motion vectors and depth."""
    ch = read_exr(rgba_path)
    layer = next((l for l in LAYERS if f"{l}.Combined.R" in ch), None)
    if layer is None:
        raise RunError(f"{Path(rgba_path).name} has no image in it.")
    rgba = np.stack([ch[f"{layer}.Combined.{c}"] if f"{layer}.Combined.{c}" in ch else
                     np.ones_like(ch[f"{layer}.Combined.R"]) for c in "RGBA"], -1)
    d = read_exr(data_path) if data_path else ch
    vec = next((k[:-2] for k in d if k.endswith(".Vector.X")), None)
    dep = next((k for k in d if k.endswith(".Depth.Z")), None)
    if vec is None or dep is None:
        raise RunError("Blender didn't write motion vectors for this frame.")
    return {"rgba": rgba, "vec": np.stack([d[f"{vec}.{c}"] for c in "XYZW"], -1), "depth": d[dep]}


def write_exr(path: str, rgba: np.ndarray) -> None:
    OpenEXR = _exr()
    hdr = {"compression": OpenEXR.ZIP_COMPRESSION, "type": OpenEXR.scanlineimage}
    OpenEXR.File(hdr, {"RGBA": np.ascontiguousarray(rgba, dtype=np.float32)}).write(str(path))


# ------------------------------------------------------------------ the missing frame
def _splat(values: np.ndarray, depth: np.ndarray, tx: np.ndarray, ty: np.ndarray):
    """Move each pixel's values to (tx, ty), nearest pixel; where several land on one pixel the nearest surface
    wins. Used for the motion field only — the colours are then fetched sharply with _sample()."""
    h, w = depth.shape
    xi, yi = np.rint(tx).astype(np.int64), np.rint(ty).astype(np.int64)
    ok = (xi >= 0) & (xi < w) & (yi >= 0) & (yi < h) & np.isfinite(tx) & np.isfinite(ty)
    src = np.flatnonzero(ok)
    dst = yi.ravel()[src] * w + xi.ravel()[src]
    dz = depth.ravel()[src]
    order = np.lexsort((dz, dst))
    dst, src, dz = dst[order], src[order], dz[order]
    first = np.ones(len(dst), bool)
    first[1:] = dst[1:] != dst[:-1]
    ch = values.shape[-1]
    out = np.zeros((h * w, ch), np.float32)
    zbuf = np.full(h * w, np.inf, np.float32)
    have = np.zeros(h * w, bool)
    out[dst[first]] = values.reshape(-1, ch)[src[first]]
    zbuf[dst[first]] = dz[first]
    have[dst[first]] = True
    return out.reshape(h, w, ch), zbuf.reshape(h, w), have.reshape(h, w)


def _sample(img: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Bilinear look-up of img at (x, y), clamped to the frame."""
    h, w = img.shape[:2]
    x = np.clip(x, 0, w - 1)
    y = np.clip(y, 0, h - 1)
    x0, y0 = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    x1, y1 = np.minimum(x0 + 1, w - 1), np.minimum(y0 + 1, h - 1)
    fx, fy = (x - x0)[..., None], (y - y0)[..., None]
    return ((img[y0, x0] * (1 - fx) + img[y0, x1] * fx) * (1 - fy) +
            (img[y1, x0] * (1 - fx) + img[y1, x1] * fx) * fy).astype(np.float32)


def _fill(img: np.ndarray, have: np.ndarray, rounds: int = 6):
    """Fill small gaps (where surfaces stretch) from the neighbouring pixels."""
    img, have = img.copy(), have.copy()
    for _ in range(rounds):
        if have.all():
            break
        acc = np.zeros_like(img)
        n = np.zeros(have.shape, np.float32)
        p = np.pad(img, ((1, 1), (1, 1), (0, 0)))
        ph = np.pad(have, 1)
        h, w = have.shape
        for dy in (0, 1, 2):
            for dx in (0, 1, 2):
                if dy == dx == 1:
                    continue
                m = ph[dy:dy + h, dx:dx + w]
                acc += p[dy:dy + h, dx:dx + w] * m[..., None]
                n += m
        grow = (~have) & (n > 0)
        img[grow] = acc[grow] / n[grow, None]
        have |= grow
    return img, have


def between(a: dict, c: dict) -> np.ndarray:
    """The frame half-way between a (frame f) and c (frame f+2), each with rgba, vec and depth.

    Blender's vector pass, per pixel at (x, row): X, Y = the step to the previous frame, Z, W = the step from the
    next frame, in pixels with y pointing up. So a pixel of frame f is at (x - Z, row + W) on frame f+1, and a pixel
    of frame f+2 is at (x + X, row - Y) on frame f+1."""
    h, w = a["depth"].shape
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    va, vc = a["vec"], c["vec"]
    # where each pixel of the new frame came from: carry the motion to the new frame (nearest surface wins), then
    # fetch the colour from that exact spot — sharp, no gaps
    back_a = np.stack([va[..., 2], -va[..., 3]], -1)          # new frame → frame f
    back_c = np.stack([-vc[..., 0], vc[..., 1]], -1)          # new frame → frame f+2
    fa, za, ha = _splat(back_a, a["depth"], xs - va[..., 2], ys + va[..., 3])
    fc, zc, hc = _splat(back_c, c["depth"], xs + vc[..., 0], ys - vc[..., 1])
    fa_full, _ = _fill(fa, ha, rounds=4)
    fc_full, _ = _fill(fc, hc, rounds=4)
    ia = _sample(a["rgba"], xs + fa_full[..., 0], ys + fa_full[..., 1])
    ic = _sample(c["rgba"], xs + fc_full[..., 0], ys + fc_full[..., 1])
    # which side saw each pixel: both (same surface) → mix; one nearer → that one; one only → that one
    wa = np.full((h, w), 0.5, np.float32)
    both = ha & hc
    wa[both & (za < zc * 0.97)] = 1.0
    wa[both & (zc < za * 0.97)] = 0.0
    wa[ha & ~hc] = 1.0
    wa[hc & ~ha] = 0.0
    # pixels neither side saw directly (gaps): the side whose motion was carried closest decides, 50/50 if unsure
    return ia * wa[..., None] + ic * (1 - wa[..., None])


# ------------------------------------------------------------------ how close is it?
def _display(rgba: np.ndarray) -> np.ndarray:
    lum = rgba[..., 0] * 0.2126 + rgba[..., 1] * 0.7152 + rgba[..., 2] * 0.0722
    return np.clip(lum, 0, 1) ** (1 / 2.2)


def _box(img: np.ndarray, r: int = 3) -> np.ndarray:
    c = np.pad(img, r, mode="edge").cumsum(0).cumsum(1)
    c = np.pad(c, ((1, 0), (1, 0)))
    k = 2 * r + 1
    h, w = img.shape
    return (c[k:k + h, k:k + w] - c[:h, k:k + w] - c[k:k + h, :w] + c[:h, :w]) / (k * k)


def ssim(x: np.ndarray, y: np.ndarray) -> float:
    """Structural similarity of two pictures as seen on screen (1.0 = identical)."""
    x, y = _display(x).astype(np.float64), _display(y).astype(np.float64)
    c1, c2 = 0.01 ** 2, 0.03 ** 2
    mx, my = _box(x), _box(y)
    sxx, syy, sxy = _box(x * x) - mx * mx, _box(y * y) - my * my, _box(x * y) - mx * my
    s = ((2 * mx * my + c1) * (2 * sxy + c2)) / ((mx * mx + my * my + c1) * (sxx + syy + c2))
    return float(s.mean())


def psnr(x: np.ndarray, y: np.ndarray) -> float:
    m = float(((_display(x) - _display(y)) ** 2).mean())
    return 99.0 if m <= 1e-12 else float(10 * np.log10(1 / m))


def verdict(score: float) -> tuple[str, str]:
    if score >= GOOD:
        return "great", "Boosted frames look the same as real ones for this shot."
    if score >= OK:
        return "ok", "Small differences — look at the comparison before using it for a final render."
    return "poor", ("This shot changes in ways motion can't follow (lighting, shadows, reflections, smoke or "
                    "very fast motion), so boosted frames would differ visibly. Render it normally.")


def comparison_png(real: np.ndarray, boosted: np.ndarray, path: str) -> str:
    """Real | boosted | difference (×4), as the user sees them."""
    from PIL import Image
    to8 = lambda a: (np.clip(a[..., :3], 0, 1) ** (1 / 2.2) * 255 + 0.5).astype(np.uint8)
    diff = np.clip(np.abs(_display(real) - _display(boosted)) * 4, 0, 1)
    heat = np.stack([diff, diff * 0.35, diff * 0.9], -1)
    row = np.concatenate([to8(real), to8(boosted), (heat * 255).astype(np.uint8)], 1)
    Image.fromarray(row).save(path)
    return path


# ------------------------------------------------------------------ Blender
def _blender_exe(blender: str | None) -> str:
    if blender:
        return blender
    from .apps import detect_apps
    exe = detect_apps()["blender"]["path"]
    if not exe:
        raise RunError("Blender was not found. Set its location in Settings › Connected apps.")
    return exe


def info(blend: str, blender: str | None = None) -> dict:
    exe = _blender_exe(blender)
    with tempfile.TemporaryDirectory(prefix="piq_boost_") as td:
        out = os.path.join(td, "info.json")
        log = run_blender(exe, blend, integration_script("blender", SCRIPT), ["info", out], timeout=300,
                          factory=False)
        if not os.path.exists(out):
            raise RunError("Blender couldn't open the file.\n\n" + "\n".join(log.strip().splitlines()[-8:]))
        return json.loads(open(out, encoding="utf-8").read())


def _render(exe: str, blend: str, out_dir: str, frames: list[int], percent: int, progress=None, cancel=None,
            base: int = 0, span: int = 100, total: int | None = None) -> dict:
    report = os.path.join(out_dir, "render.json")
    done = {"n": 0}
    total = total or len(frames)

    def line(ln: str):
        if ln.startswith("PIQ_FRAME") and progress:
            done["n"] += 1
            progress(base + int(span * done["n"] / max(1, total)), f"Rendered frame {ln.split()[1]} "
                                                                   f"({done['n']} of {total})")
    log = run_blender(exe, blend, integration_script("blender", SCRIPT),
                      ["render", out_dir, ",".join(str(f) for f in frames), str(percent), report],
                      timeout=24 * 3600, on_line=line, cancel=cancel, factory=False)
    if not os.path.exists(report):
        raise RunError("Blender stopped while rendering.\n\n" + "\n".join(log.strip().splitlines()[-12:]))
    return json.loads(open(report, encoding="utf-8").read())


def _layers(work: str, f: int, one_pass: bool) -> dict:
    key = os.path.join(work, "keys", f"f{f:06d}.exr")
    data = None if one_pass else os.path.join(work, "data", f"f{f:06d}.exr")
    return frame_layers(key, data)


def keyframes(start: int, end: int) -> list[int]:
    """Every other frame, always including the last one."""
    ks = list(range(start, end + 1, 2))
    if ks[-1] != end:
        ks.append(end)
    return ks


def check(blend: str, progress: Progress | None = None, cancel: threading.Event | None = None,
          blender: str | None = None, points: int = 3) -> dict:
    """Render real in-between frames at a few places in the shot and compare them with boosted ones."""
    p = progress or (lambda *_: None)
    exe = _blender_exe(blender)
    p(2, "Reading the shot")
    inf = info(blend, exe)
    start, end = int(inf["start"]), int(inf["end"])
    if end - start < 2:
        raise RunError("Render Boost is for animations — this file renders fewer than 3 frames.")
    if inf["output"].get("video"):
        inf["note"] = "Your output is a video; Render Boost writes a 16-bit PNG sequence you can put in any editor."
    span = end - start - 2
    starts = sorted({start + round(span * i / max(1, points - 1)) for i in range(points)})
    frames = sorted({f + d for f in starts for d in (0, 1, 2)})
    work = tempfile.mkdtemp(prefix="piq_boost_check_", dir=_work_root())
    try:
        res = _render(exe, blend, work, frames, CHECK_PERCENT, p, cancel, 5, 80)
        p(88, "Comparing real and boosted frames")
        results, worst = [], None
        for f in starts:
            a, b, c = (_layers(work, x, res["one_pass"]) for x in (f, f + 1, f + 2))
            guess = between(a, c)
            s, q = ssim(b["rgba"], guess), psnr(b["rgba"], guess)
            results.append({"frame": f + 1, "ssim": round(s, 4), "psnr": round(q, 1)})
            if worst is None or s < worst[0]:
                worst = (s, b["rgba"], guess, f + 1)
        out = _results_dir() / f"boost-check-{int(time.time())}.png"
        comparison_png(worst[1], worst[2], str(out))
        score = min(r["ssim"] for r in results)
        level, text = verdict(score)
        t = [float(v) for v in res["times"].values()]
        td = [float(v) for v in res["data_times"].values()] or [0.0]
        per, per_data = sum(t) / len(t), sum(td) / len(td)
        n = end - start + 1
        nk = len(keyframes(start, end))
        normal = n * per
        boosted = nk * (per + per_data) + (n - nk) * 0.05 * per
        saving = max(0.0, 1 - boosted / normal) if normal > 0 else 0.0
        p(100, "Done")
        return {"blend": blend, "info": inf, "score": round(score, 4), "level": level, "verdict": text,
                "points": results, "preview": str(out), "worst_frame": worst[3], "frames": n, "keyframes": nk,
                "saving": round(saving, 3), "check_seconds_per_frame": round(per, 2),
                "extra_pass": not res["one_pass"]}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def run(blend: str, out_dir: str | None = None, progress: Progress | None = None,
        cancel: threading.Event | None = None, blender: str | None = None) -> dict:
    """The full boosted render: real keyframes, built in-between frames, every frame in the scene's own format."""
    p = progress or (lambda *_: None)
    exe = _blender_exe(blender)
    p(1, "Reading the shot")
    inf = info(blend, exe)
    start, end = int(inf["start"]), int(inf["end"])
    if end - start < 2:
        raise RunError("Render Boost is for animations — this file renders fewer than 3 frames.")
    out_dir = out_dir or str(Path(blend).with_name(f"{Path(blend).stem} - Render Boost"))
    os.makedirs(out_dir, exist_ok=True)
    keys = keyframes(start, end)
    work = tempfile.mkdtemp(prefix="piq_boost_", dir=_work_root())
    t0 = time.time()
    try:
        res = _render(exe, blend, work, keys, 100, p, cancel, 2, 78)
        lin = os.path.join(work, "linear")
        os.makedirs(lin, exist_ok=True)
        cache: dict[int, dict] = {}

        def lay(f):
            if f not in cache:
                cache.clear() if len(cache) > 2 else None
                cache[f] = _layers(work, f, res["one_pass"])
            return cache[f]
        for f in keys:
            write_exr(os.path.join(lin, f"{f:06d}.exr"), lay(f)["rgba"])
        mids = [f for f in range(start, end + 1) if f not in keys]
        for i, f in enumerate(mids):
            if cancel is not None and cancel.is_set():
                raise RunError("Cancelled.")
            write_exr(os.path.join(lin, f"{f:06d}.exr"), between(lay(f - 1), lay(f + 1)))
            p(78 + int(12 * (i + 1) / max(1, len(mids))), f"Built frame {f} ({i + 1} of {len(mids)})")
        p(90, "Writing every frame in your output format")
        ext = inf["output"]["ext"] or ".png"
        jobs = [[os.path.join(lin, f"{f:06d}.exr"), os.path.join(out_dir, f"{f:04d}{ext}")]
                for f in range(start, end + 1)]
        lst = os.path.join(work, "convert.json")
        with open(lst, "w", encoding="utf-8") as fh:
            json.dump(jobs, fh)
        rep = os.path.join(work, "convert_out.json")
        log = run_blender(exe, blend, integration_script("blender", SCRIPT), ["convert", lst, rep],
                          timeout=6 * 3600, cancel=cancel, factory=False)
        if not os.path.exists(rep):
            raise RunError("Blender couldn't write the finished frames.\n\n" +
                           "\n".join(log.strip().splitlines()[-12:]))
        p(100, "Done")
        return {"out_dir": out_dir, "frames": end - start + 1, "rendered": len(keys), "built": len(mids),
                "seconds": round(time.time() - t0, 1), "ext": ext, "video": bool(inf["output"].get("video"))}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _work_root() -> str:
    d = data_dir() / "boost-work"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def _results_dir() -> Path:
    d = data_dir() / "boost"
    d.mkdir(parents=True, exist_ok=True)
    return d
