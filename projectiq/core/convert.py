"""Convert: a video or image sequence into what the next step needs. Runs on this PC, never touches the original.

Free: one file at a time — MP4 (H.264 / H.265), ProRes, DNxHR, light editing proxies, GIF, image sequence, WAV; and
      vertical, square or 4:5 with a centred crop.
Pro:  many files at once, the crop follows the subject, a target file size, and loudness set for the web.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

import numpy as np

from .licensing import require
from .media import _NO_WINDOW, Media, ffmpeg, free_name, probe, run
from .runner import RunError

FORMATS = {
    "mp4": ("MP4 · H.264", "Plays everywhere: uploads, clients, phones", ".mp4"),
    "mp4_small": ("MP4 · small", "H.265, about half the size at the same quality", ".mp4"),
    "prores": ("ProRes 422 HQ", "Master or grading file for Resolve, After Effects and Premiere", ".mov"),
    "prores4444": ("ProRes 4444", "Keeps transparency: titles and effects over footage", ".mov"),
    "dnxhr": ("DNxHR HQ", "Editing file that runs smoothly on Windows", ".mov"),
    "proxy": ("Editing proxy", "Small, smooth stand-in at half size (up to 1080p)", ".mov"),
    "gif": ("GIF", "Short loops for chats and portfolios (640 px, 15 fps)", ".gif"),
    "png": ("Image sequence", "One PNG per frame, in a folder", ""),
    "wav": ("Sound only", "WAV, 48 kHz, 24-bit", ".wav"),
}
SHAPES = {"keep": ("Keep the shape", None), "9:16": ("Vertical 9:16", (9, 16)), "1:1": ("Square 1:1", (1, 1)),
          "4:5": ("Portrait 4:5", (4, 5)), "16:9": ("Wide 16:9", (16, 9))}


@lru_cache(1)
def new_ffmpeg() -> bool:
    """ffmpeg 7+ reads filter graphs from a file with "-/filter_complex"; older ones with -filter_complex_script."""
    v = subprocess.run([ffmpeg(), "-version"], capture_output=True, text=True, creationflags=_NO_WINDOW).stdout
    g = re.search(r"version n?(\d+)", v)
    return bool(g and int(g.group(1)) >= 7)


def h264(m: Media, quality: int = 18) -> list[str]:
    return ["-c:v", "libx264", "-preset", "medium", "-crf", str(quality), "-pix_fmt", "yuv420p", *bt709(m),
            "-movflags", "+faststart"]


def bt709(m: Media) -> list[str]:
    """Colour labels, so players don't guess. HDR and other tagged footage keeps its own."""
    if re.search(r"bt2020|smpte2084|arib|bt601|smpte170m|bt470", m.color):
        return []
    return ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]


def loudness_filter(path: str, before: list[str], aim: float, progress=None, cancel=None) -> str:
    """Two-pass loudness: measure first, then a steady gain (no pumping) to the target."""
    log = run(["-i", path, "-map", "0:a:0", "-af", ",".join([*before, f"loudnorm=I={aim}:TP=-1.5:LRA=11:print_format=json"]),
               "-f", "null", "-"], 0, None, cancel)
    try:
        d = json.loads(log[log.rindex("{"):log.rindex("}") + 1])
        if d["input_i"] in ("-inf", "inf"):
            return "anull"
        return (f"loudnorm=I={aim}:TP=-1.5:LRA=20:measured_I={d['input_i']}:measured_TP={d['input_tp']}:"
                f"measured_LRA={d['input_lra']}:measured_thresh={d['input_thresh']}:offset={d['target_offset']}:linear=true")
    except (ValueError, KeyError):
        return f"loudnorm=I={aim}:TP=-1.5:LRA=11"


# ------------------------------------------------------------------ reframing
def crop_size(w: int, h: int, aspect: tuple[int, int]) -> tuple[int, int]:
    a = aspect[0] / aspect[1]
    cw, ch = (h * a, h) if w / h > a else (w, w / a)
    return int(cw // 2 * 2), int(ch // 2 * 2)


def subject_path(a: np.ndarray, fps: float, share: tuple[float, float]) -> np.ndarray:
    """Where to look, per sampled frame: (x, y) centres 0..1. a: (n, h, w, 3) uint8 small pictures.
    Interest = movement + detail + strong or skin-like colour; the window that holds most of it wins. Within a shot the
    camera moves slowly; at a cut it jumps."""
    n, h, w, _ = a.shape
    f = a.astype(np.float32) / 255
    grey = f @ np.array([.299, .587, .114], np.float32)
    gx = np.abs(np.diff(grey, axis=2, append=grey[:, :, -1:])) + np.abs(np.diff(grey, axis=1, append=grey[:, -1:, :]))
    mv = np.zeros_like(grey)
    d = np.abs(np.diff(grey, axis=0))
    jump = d.mean((1, 2))
    pad = np.pad(jump, 4, "reflect") if len(jump) > 4 else np.pad(jump, 4, "edge")
    usual = np.median(np.lib.stride_tricks.sliding_window_view(pad, 9), axis=1)
    cut = np.concatenate([[True], (jump > 0.045) & (jump > usual * 3)])   # stands out from the movement around it
    mv[1:] = np.where(cut[1:, None, None], 0, d)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    sat = f.max(-1) - f.min(-1)
    skin = ((r > .35) & (r > g * 1.08) & (g > b * 0.95) & (r - b > .06) & (r - b < .5)).astype(np.float32)

    def norm(x):
        return x / (x.mean((1, 2), keepdims=True) + 1e-3)
    s = norm(gx) + 1.6 * norm(mv) * (mv.mean((1, 2), keepdims=True) > .002) + 0.5 * norm(sat) + 0.9 * norm(skin) * (
        (skin.mean((1, 2), keepdims=True) > .004) & (skin.mean((1, 2), keepdims=True) < .45))
    s = np.minimum(s, 12) ** 1.3
    yy, xx = np.mgrid[0:h, 0:w]
    s = s * (1 - 0.25 * np.abs(xx / (w - 1) - .5) * 2)                  # a slight pull to the middle
    out = np.full((n, 2), .5, np.float32)
    for axis, frac in ((0, share[0]), (1, share[1])):
        if frac >= .999:
            continue
        prof = s.sum(1) if axis == 0 else s.sum(2)
        size = prof.shape[1]
        k = max(1, int(round(size * frac)))
        win = np.hanning(k + 2)[1:-1] + .35
        score = np.stack([np.convolve(p, win, "valid") for p in prof])
        starts = np.where(cut)[0].tolist() + [n]
        for i0, i1 in zip(starts, starts[1:]):
            seg = score[i0:i1]
            m = i1 - i0
            pos = np.arange(seg.shape[1])
            # the best smooth path through the shot (dynamic programming), then softened
            gain = seg / (seg.max() + 1e-6)
            cost = 9.0 * (np.abs(pos[:, None] - pos[None]) / size) ** 1.0
            best, back = gain[0].copy(), []
            for j in range(1, m):
                tot = best[None] - cost
                arg = tot.argmax(1)
                back.append(arg)
                best = tot[pos, arg] + gain[j]
            p = [int(best.argmax())]
            for arg in reversed(back):
                p.append(int(arg[p[-1]]))
            c = (np.array(p[::-1], np.float32) + k / 2) / size
            if m > 3:
                r_ = min(m // 2, max(1, int(fps)))
                ker = np.hanning(2 * r_ + 3)[1:-1]
                c = np.convolve(np.pad(c, r_, "edge"), ker / ker.sum(), "valid")
            if np.ptp(c) < .04:                                       # hardly moves: hold still, like a tripod
                c[:] = np.median(c)
            out[i0:i1, axis] = np.clip(c, frac / 2, 1 - frac / 2)
    return out


def reframe_filter(m: Media, aspect: tuple[int, int], tmp: str, follow: bool, progress=None, cancel=None) -> list[str]:
    cw, ch = crop_size(m.width, m.height, aspect)
    if (cw, ch) == (m.width, m.height):
        return []
    x, y = (m.width - cw) // 2, (m.height - ch) // 2
    if not follow:
        return [f"crop={cw}:{ch}:{x}:{y}"]
    if progress:
        progress(18, "Finding the subject…")
    rate, w = min(6.0, m.fps), 96
    h = max(16, int(round(w * m.height / m.width / 2)) * 2)
    p = subprocess.run([ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", *m.inputs(tmp), "-map", "0:v:0", "-vf",
                        f"fps={rate},scale={w}:{h}:flags=area", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
                       capture_output=True, creationflags=_NO_WINDOW)
    a = np.frombuffer(p.stdout[:len(p.stdout) // (w * h * 3) * (w * h * 3)], np.uint8).reshape(-1, h, w, 3)
    if len(a) < 2:
        return [f"crop={cw}:{ch}:{x}:{y}"]
    path = subject_path(a, rate, (cw / m.width, ch / m.height))
    t = np.arange(len(path)) / rate
    n = max(1, round(m.duration * m.fps))
    ft = np.arange(n) / m.fps
    px = np.interp(ft, t, path[:, 0]) * m.width - cw / 2
    py = np.interp(ft, t, path[:, 1]) * m.height - ch / 2
    jump = np.where((np.abs(np.diff(path[:, 0])) > .08) | (np.abs(np.diff(path[:, 1])) > .08))[0]
    if len(jump):                                                       # a cut: switch on exactly that frame
        q = subprocess.run([ffmpeg(), "-hide_banner", "-nostdin", "-v", "error", *m.inputs(tmp), "-map", "0:v:0", "-vf",
                            "scale=32:18:flags=area,format=gray", "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"],
                           capture_output=True, creationflags=_NO_WINDOW).stdout
        tiny = np.frombuffer(q[:len(q) // 576 * 576], np.uint8).reshape(-1, 576).astype(np.int16)
        diff = np.concatenate([[0], np.abs(np.diff(tiny, axis=0)).mean(1)])
    for j in jump:
        sel = np.where((ft > t[j] - 1 / rate) & (ft < t[j + 1] + 1 / rate))[0]
        near = sel[sel < len(diff)]
        if not len(near):
            continue
        c = near[diff[near].argmax()]
        for arr, k, full, part in ((px, 0, m.width, cw), (py, 1, m.height, ch)):
            arr[sel[sel < c]] = path[j, k] * full - part / 2
            arr[sel[sel >= c]] = path[j + 1, k] * full - part / 2
    lines, last = [], None
    for i in range(n):
        now = (int(min(max(0, px[i]), m.width - cw)), int(min(max(0, py[i]), m.height - ch)))
        if now != last:
            lines.append(f"{max(0, ft[i] - .25 / m.fps):.4f} crop@re x {now[0]}, crop@re y {now[1]};")
            last = now
    cmd = os.path.join(tmp, "follow.txt")
    Path(cmd).write_text("\n".join(lines), encoding="utf-8")
    x0, y0 = re.match(r".*? x (\d+), .*? y (\d+);", lines[0]).groups()
    q = Path(cmd).as_posix().replace("\\", "/").replace(":", "\\\\:").replace("'", "\\\\\\'").replace(" ", "\\ ")
    return [f"sendcmd=f={q}", f"crop@re={cw}:{ch}:{x0}:{y0}"]


# ------------------------------------------------------------------ converting
def convert(path: str, fmt: str, out_dir: str, shape: str = "keep", fps: float | None = None, follow: bool = False,
            target_mb: float | None = None, loud: bool = False, sound: str | None = None, progress=None,
            cancel=None) -> dict:
    if follow or target_mb or loud:
        require("convert_pro")
    if fmt not in FORMATS:
        raise RunError("Unknown format.")
    m = probe(path)
    if m.kind == "sequence":
        m.fps = fps or m.fps
        m.duration = m.frames / m.fps
    os.makedirs(out_dir, exist_ok=True)
    stem = Path(m.path).stem if m.kind == "video" else (m.prefix.rstrip("._- ") or Path(m.path).parent.name)
    aspect = SHAPES[shape][1]
    ext = FORMATS[fmt][2]
    label = {"mp4": "", "mp4_small": " small", "prores": " ProRes", "prores4444": " ProRes 4444", "dnxhr": " DNxHR",
             "proxy": " proxy", "gif": "", "png": " frames", "wav": ""}[fmt] + (f" {shape.replace(':', 'x')}" if aspect else "")
    has_sound = bool(m.audio) or bool(sound)
    if fmt == "wav" and not has_sound:
        raise RunError("This file has no sound.")
    with tempfile.TemporaryDirectory(prefix="piq_cv_") as tmp:
        args = m.inputs(tmp)
        a_in = "0:a:0"
        if sound:
            args += ["-i", sound]
            a_in = "1:a:0"
        if fmt == "wav":
            out = free_name(out_dir, stem, ext)
            run([*args, "-map", a_in, "-c:a", "pcm_s24le", "-ar", "48000", out], m.duration, progress, cancel, "Saving the sound…")
            return _result(out, m)
        vf = []
        if m.kind == "sequence":
            vf.append(f"fps={m.fps:.6f}")
        w, h = m.width, m.height
        if aspect:
            vf += reframe_filter(m, aspect, tmp, follow, progress, cancel)
            w, h = crop_size(m.width, m.height, aspect)
        if fmt == "proxy":
            k = min(0.5, 1920 / max(w, h)) if max(w, h) > 1280 else 1
            vf.append(f"scale={int(w * k) // 2 * 2}:{int(h * k) // 2 * 2}:flags=bicubic")
        elif fmt == "gif":
            vf.append(f"fps={min(15, m.fps):g},scale='min(640,iw)':-2:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];"
                      "[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle")
        elif fmt != "png" and (w % 2 or h % 2):
            vf.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
        if fmt.startswith("mp4") and m.codec in ("png", "tiff", "exr", "mjpeg", "bmp", "targa", "webp"):
            vf.append("scale=out_color_matrix=bt709:out_range=tv")      # pictures are RGB: say exactly how they become video
        af = []
        if has_sound and loud:
            af.append(loudness_filter(sound or m.path, [], -14, progress, cancel))
        vargs, aargs = {
            "mp4": (h264(m), ["-c:a", "aac", "-b:a", "256k"]),
            "mp4_small": (["-c:v", "libx265", "-preset", "medium", "-crf", "23", "-tag:v", "hvc1", "-pix_fmt", "yuv420p",
                           "-x265-params", "log-level=error", *bt709(m), "-movflags", "+faststart"],
                          ["-c:a", "aac", "-b:a", "192k"]),
            "prores": (["-c:v", "prores_ks", "-profile:v", "3", "-vendor", "apl0", "-pix_fmt", "yuv422p10le", *bt709(m)],
                       ["-c:a", "pcm_s24le"]),
            "prores4444": (["-c:v", "prores_ks", "-profile:v", "4", "-vendor", "apl0", "-pix_fmt", "yuva444p10le", *bt709(m)],
                           ["-c:a", "pcm_s24le"]),
            "dnxhr": (["-c:v", "dnxhd", "-profile:v", "dnxhr_hq", "-pix_fmt", "yuv422p", *bt709(m)], ["-c:a", "pcm_s24le"]),
            "proxy": (["-c:v", "prores_ks", "-profile:v", "0", "-vendor", "apl0", "-pix_fmt", "yuv422p10le", *bt709(m)],
                      ["-c:a", "pcm_s16le"]),
            "gif": (["-loop", "0"], []), "png": (["-start_number", "1"], []),
        }[fmt]
        sound_args = (["-map", a_in, *(["-af", ",".join(af)] if af else []), *aargs, "-ar", "48000"]
                      + (["-shortest"] if sound else [])) if has_sound and aargs else ["-an"]
        text = f"Converting {m.name}…"
        if fmt == "png":
            folder = free_name(out_dir, stem + label, "")
            os.makedirs(folder)
            out, target = folder, os.path.join(folder, f"{stem.replace('%', '_')}_%05d.png")
        else:
            out = target = free_name(out_dir, stem + label, ext)
        base = [*args, "-map", "0:v:0", *(["-vf", ",".join(vf)] if vf else [])]
        try:
            if target_mb and fmt.startswith("mp4"):
                _to_size(base, m, target_mb, fmt, w, h, sound_args, has_sound, target, tmp, progress, cancel)
            else:
                run([*base, *vargs, *sound_args, target], m.duration, progress, cancel, text, (20, 100) if follow else (0, 100))
        except RunError:
            if fmt != "png":
                Path(target).unlink(missing_ok=True)
            raise
    return _result(out, m)


def _to_size(base, m, mb, fmt, w, h, sound_args, has_sound, target, tmp, progress, cancel) -> None:
    """Two passes at the bitrate that fits, a little under. Too long for the size: the picture gets smaller, not blocky."""
    a_k = 128 if has_sound else 0
    v_k = mb * 8192 * 0.955 / max(0.1, m.duration) - a_k
    if v_k < 90:
        raise RunError(f"{m.duration / 60:.0f} minutes don't fit in {mb:g} MB at a watchable quality. Choose a larger size or cut "
                       "it shorter.")
    codec = "libx265" if fmt == "mp4_small" else "libx264"
    need = 0.055 * (0.6 if codec == "libx265" else 1)                  # bits per pixel that still look clean
    k = min(1.0, (v_k * 1000 / (w * h * m.fps * need)) ** 0.5)
    base = list(base)
    if k < 0.95:
        sc = f"scale={max(160, int(w * k)) // 2 * 2}:{max(90, int(h * k)) // 2 * 2}:flags=lanczos"
        if "-vf" in base:
            i = base.index("-vf") + 1
            base[i] += "," + sc
        else:
            base += ["-vf", sc]
    log = os.path.join(tmp, "pass")
    rate = ["-b:v", f"{v_k:.0f}k", "-maxrate", f"{v_k * 1.6:.0f}k", "-bufsize", f"{v_k * 3:.0f}k"]
    common = ["-c:v", codec, "-preset", "medium", *rate, "-pix_fmt", "yuv420p", *bt709(m)]

    def two(n):
        if codec == "libx265":
            return ["-x265-params", f"log-level=error:pass={n}:stats={Path(log).as_posix().replace(':', chr(92) + ':')}"]
        return ["-pass", str(n), "-passlogfile", log]
    run([*base, *common, *two(1), "-an", "-f", "null", "-"], m.duration, progress, cancel, "Measuring…", (5, 45))
    snd = [("128k" if x in ("256k", "192k") else x) for x in sound_args]
    run([*base, *common, *two(2), *snd, *(["-tag:v", "hvc1"] if codec == "libx265" else []), "-movflags", "+faststart", target],
        m.duration, progress, cancel, "Fitting it into the size…", (45, 100))


def _result(out: str, m: Media) -> dict:
    p = Path(out)
    size = sum(f.stat().st_size for f in p.iterdir()) if p.is_dir() else p.stat().st_size
    return {"out": out, "bytes": size, "before": m.size, "source": m.path}


def batch(paths: list[str], progress=None, cancel=None, **kw) -> list[dict]:
    """Several files with the same settings (Pro). One that fails doesn't stop the rest."""
    if len(paths) > 1:
        require("convert_pro")
    out = []
    for i, p in enumerate(paths):
        def part(v, t="", i=i):
            if progress:
                progress(int((i + v / 100) * 100 / len(paths)), (f"{i + 1} of {len(paths)}: " if len(paths) > 1 else "") + t)
        try:
            out.append(convert(p, progress=part, cancel=cancel, **kw))
        except RunError as e:
            if str(e) == "Cancelled." or len(paths) == 1:
                raise
            out.append({"source": p, "error": str(e)})
    return out
