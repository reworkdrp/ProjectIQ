"""Export Check: finds what's wrong with a finished video or image sequence before a client or an audience does.

Every frame is decoded once, small, and compared with its neighbours (black, frozen, repeated, flash and torn frames,
flicker); the sound is measured with the broadcast loudness standard (EBU R128); a sequence is also checked for
missing, unfinished and odd-sized pictures and for fireflies; and the file is held against where it's going.

Pro: repair() writes a fixed copy — bad frames rebuilt from their neighbours, black ends cut, loudness set, and a file
the platform accepts. The original is never changed.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path

import numpy as np

from .licensing import require
from .media import _NO_WINDOW, Media, ffmpeg, fmt_clock, free_name, probe, run
from .runner import RunError

W, H = 160, 90
# aspect (w, h) or None = any · seconds: hard limit, advised limit · loudness LUFS · limits last checked December 2026
TARGETS = {
    "youtube": {"name": "YouTube", "aspect": (16, 9), "min": 1080, "max_s": 12 * 3600, "lufs": -14},
    "shorts": {"name": "YouTube Shorts", "aspect": (9, 16), "min": 1080, "max_s": 180, "lufs": -14},
    "reels": {"name": "Instagram Reels", "aspect": (9, 16), "min": 1080, "max_s": 1200, "soft_s": 180, "lufs": -14,
              "soft": "Reels over 3 minutes aren't recommended to people who don't follow you"},
    "tiktok": {"name": "TikTok", "aspect": (9, 16), "min": 1080, "max_s": 3600, "soft_s": 600, "lufs": -14,
               "soft": "many accounts can't post over 10 minutes"},
    "feed": {"name": "Instagram post (4:5)", "aspect": (4, 5), "min": 1080, "max_s": 3600, "lufs": -14},
    "master": {"name": "Client master / archive", "aspect": None, "min": 0, "max_s": 0, "lufs": None},
}
UPLOAD_CODECS = {"h264", "hevc", "vp9", "av1", "prores", "dnxhd"}


def issue(sev: str, title: str, text: str, times=(), fix: str = "", frames=()) -> dict:
    return {"severity": sev, "title": title, "text": text, "times": [round(t, 3) for t in list(times)[:12]],
            "frames": [int(f) for f in frames], "fix": fix}


# ------------------------------------------------------------------ measuring
def _decode(m: Media, tmp: str, progress, cancel) -> tuple[np.ndarray, str]:
    """Every frame as a small grey picture (uint8), and ffmpeg's log (with the sound measurements)."""
    args = [ffmpeg(), "-hide_banner", "-nostdin", "-nostats", *m.inputs(tmp)]
    args += ["-map", "0:v:0", "-vf", f"scale={W}:{H}:flags=area,format=gray", "-fps_mode", "passthrough", "-f", "rawvideo",
             "pipe:1"]
    if m.audio:
        args += ["-map", "0:a:0", "-af", "ebur128=peak=true:framelog=quiet,astats=measure_perchannel=RMS_level+Peak_count:"
                 "measure_overall=none,silencedetect=n=-55dB:d=2", "-f", "null", "-"]
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
    log: list[bytes] = []
    th = threading.Thread(target=lambda: log.extend(p.stderr), daemon=True)
    th.start()
    size, frames, n = W * H, [], 0
    total = max(1, m.frames)
    while True:
        b = p.stdout.read(size)
        if len(b) < size:
            break
        frames.append(np.frombuffer(b, np.uint8))
        n += 1
        if n % 24 == 0:
            if cancel is not None and cancel.is_set():
                p.kill()
                raise RunError("Cancelled.")
            if progress:
                progress(min(90, int(90 * n / total)), f"Watching every frame… {n} of {total}")
    p.wait()
    th.join(timeout=5)
    if not frames:
        raise RunError("The picture can't be decoded: the file is damaged or the export didn't finish.")
    return np.stack(frames), b"".join(log).decode("utf-8", "replace")


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """[(first, last)] of each stretch of True."""
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0] - 1))


def picture_issues(a: np.ndarray, fps: float) -> tuple[list[dict], dict]:
    """Problems visible in the frames. a: (frames, W*H) uint8."""
    out: list[dict] = []
    n = len(a)
    mean = a.mean(1)
    black = (mean < 18) & (np.percentile(a, 99, axis=1) < 26)          # also video-range black (16)
    t = lambda f: f / fps                                              # noqa: E731
    lead = trail = 0
    if black.all():
        return [issue("critical", "The whole picture is black", "Every frame is black. Check the camera, the lights and "
                      "that the right layers are switched on.")], {}
    for s, e in _runs(black):
        length = e - s + 1
        if s == 0:
            lead = length
            if length > fps * 0.5:
                out.append(issue("info", f"Starts with {length / fps:.1f} s of black", "Viewers scroll past a black "
                                 "start, and the first frame is often used as the cover.", [0], "trim"))
        elif e == n - 1:
            trail = length
            if length > fps * 1.5:
                out.append(issue("info", f"Ends with {length / fps:.1f} s of black", "The export range probably runs past "
                                 "the end of the edit.", [t(s)], "trim"))
        elif length <= max(3, fps * 0.2):
            out.append(issue("critical", f"Black flash: {length} frame{'s' if length > 1 else ''}", "A short black gap "
                             "between shots: usually a hole between two clips, or a frame that failed to render.", [t(s)],
                             "rebuild", range(s, e + 1)))
    small = a.astype(np.int16)
    step = np.zeros(n)                                                 # how much each frame differs from the one before
    most = np.zeros(n)
    shape = np.zeros(n)                                                # the same, leaving overall brightness out
    for i in range(1, n, 256):
        d = small[i:i + 256] - small[i - 1:min(n - 1, i + 255)]
        shape[i:i + 256] = d.std(1)
        d = np.abs(d)
        step[i:i + 256], most[i:i + 256] = d.mean(1), d.max(1)
    same = (most <= 5) & (step < 0.3)                                 # encoders leave a trace of noise in still pictures
    same[0] = False
    still = [(s - 1, e) for s, e in _runs(same & ~black)]
    long = [(s, e) for s, e in still if e - s + 1 >= max(12, fps * 0.7)]
    if n > 3 and same[1:].all():
        out.append(issue("warning", "The picture never moves", "Every frame is identical. Fine for a still, otherwise the "
                         "animation didn't export."))
    elif long:
        total = sum(e - s + 1 for s, e in long) / fps
        out.append(issue("warning", f"Picture freezes {len(long)}×" if len(long) > 1 else "Picture freezes",
                         f"{total:.1f} s in total without any change. Intended for titles and still images; otherwise a "
                         "clip ran out or the render stopped updating.", [t(s) for s, _ in long]))
    single = np.array([s for s, e in _runs(same & ~black) if e - s + 1 <= 2])
    if len(single) >= 6 and not same[1:].all():
        gaps = np.diff(single)
        g = int(np.median(gaps))
        if g <= 12 and (np.abs(gaps - g) <= 1).mean() > 0.7:
            out.append(issue("warning", f"Every {g}th frame is a repeat", f"The movement stutters: the material was made at "
                             f"about {fps * (g - 1) / g:.0f} frames a second and exported at {fps:.0f}. Export at the frame "
                             "rate of your project.", [t(f) for f in single[:3]]))
        elif len(single) > n * 0.02:
            out.append(issue("info", f"{len(single)} repeated frames", "Single frames shown twice cause small stutters. "
                             "Common with screen recordings and variable frame rate.", [t(f) for f in single[:6]]))
    # one frame that fits neither neighbour, while the neighbours fit each other: a flash, a glitch or a stray frame
    flash = []
    for i in range(1, n - 1):
        if step[i] > 9 and step[i + 1] > 9 and not black[i]:
            across = np.abs(small[i + 1] - small[i - 1]).mean()
            if across < 0.30 * min(step[i], step[i + 1]) and not black[i - 1] and not black[i + 1]:
                flash.append(i)
    strobe = sum(1 for x, y in zip(flash, flash[1:]) if y - x <= 4)
    if flash and strobe <= len(flash) * 0.4:                            # a run of them is an effect, not a mistake
        out.append(issue("critical", f"{len(flash)} glitched frame{'s' if len(flash) > 1 else ''}", "A single frame that "
                         "doesn't belong with the ones around it: a render glitch, or one stray frame left between cuts.",
                         [t(f) for f in flash], "rebuild", flash))
    # flicker: brightness going up and down every frame or two while the picture itself stays put
    if n > 24:
        dm = np.diff(mean)
        calm = shape[1:] < np.maximum(2.5, 0.6 * np.abs(dm))
        flips = (np.sign(dm[1:]) * np.sign(dm[:-1]) < 0) & (np.minimum(abs(dm[1:]), abs(dm[:-1])) > 0.7) & calm[1:]
        k = max(12, int(fps))
        dens = np.convolve(flips, np.ones(k) / k, "same")
        parts = _runs(dens > 0.55)
        if parts:
            out.append(issue("warning", "Brightness flickers", "The picture gets lighter and darker from frame to frame. In "
                             "renders this is usually too few samples, the denoiser, or light cache settings; in footage, "
                             "lights out of step with the shutter.", [t(s) for s, _ in parts]))
    return out, {"lead": lead, "trail": trail, "frames": n}


def sound_facts(log: str) -> dict:
    f: dict = {}
    s = log[log.rfind("Summary:"):] if "Summary:" in log else ""
    for key, pat in (("lufs", r"I:\s+(-?[\d.]+) LUFS"), ("peak", r"Peak:\s+(-?[\d.]+|-inf) dBFS"),
                     ("range", r"LRA:\s+(-?[\d.]+) LU")):
        g = re.search(pat, s)
        if g:
            f[key] = -99.0 if g.group(1) == "-inf" else float(g.group(1))
    f["rms"] = [-99.0 if x in ("-inf", "nan") else float(x) for x in re.findall(r"RMS level dB: (-?[\d.]+|-inf|nan)", log)]
    f["silence"] = [(float(a), float(b)) for a, b in re.findall(r"silence_start: (-?[\d.]+)[\s\S]*?silence_duration: ([\d.]+)",
                                                             log)]
    return f


def sound_issues(m: Media, f: dict, target: dict) -> list[dict]:
    if not m.audio:
        return [issue("info", "No sound", "There is no audio track. Fine if that's intended.")] if m.kind == "video" else []
    if f.get("lufs", 0) <= -65 or all(r < -80 for r in f.get("rms") or [0]):
        return [issue("critical", "The sound is silent", "There is an audio track but nothing in it. Check that the tracks "
                      "aren't muted and the right output was exported.")]
    out = []
    want = target["lufs"]
    if want is not None and "lufs" in f:
        d = f["lufs"] - want
        if d < -4:
            out.append(issue("warning", f"Quiet: {f['lufs']:.0f} LUFS", f"{target['name']} plays most videos at about "
                             f"{want} LUFS and doesn't turn quiet ones up, so yours will sound weak next to others.", [],
                             "loudness"))
        elif d > 3:
            out.append(issue("info", f"Loud: {f['lufs']:.0f} LUFS", f"{target['name']} will turn it down to about {want} LUFS. "
                             "It loses punch without gaining loudness.", [], "loudness"))
    if f.get("peak", -9) > -0.1:
        out.append(issue("warning", f"The sound clips ({f['peak']:+.1f} dB)", "Peaks go over the limit and will crackle, more so "
                         "after a platform re-encodes them. Keep peaks at -1 dB or below.", [], "loudness"))
    rms = f.get("rms") or []
    if len(rms) == 2 and abs(rms[0] - rms[1]) > 20:
        out.append(issue("critical", f"Sound only on the {'left' if rms[0] > rms[1] else 'right'}", "The other side is silent, so "
                         "headphones play it in one ear. Usually a mono microphone on a stereo track.", [], "mono"))
    gaps = [(a, b) for a, b in f.get("silence", []) if a > 0.5 and a + b < m.duration - 0.5 and b > 3]
    if gaps:
        out.append(issue("info", f"{len(gaps)} silent stretch{'es' if len(gaps) > 1 else ''}", "Longer than 3 seconds with no sound "
                         "at all, not even room tone.", [a for a, _ in gaps]))
    return out


def file_issues(m: Media, key: str, log: str = "") -> list[dict]:
    t = TARGETS[key]
    out = []
    bad = [ln for ln in log.splitlines() if re.search(r"error while decoding|corrupt|Invalid NAL|concealing|"
                                                      r"Error submitting packet|Invalid data found", ln)]
    if bad:
        out.append(issue("critical", "The file is damaged", f"{len(bad)} decoding error(s): parts of the picture or sound are "
                         "broken. Export it again; if it keeps happening, check the drive's free space."))
    if t["aspect"]:
        want, got = t["aspect"][0] / t["aspect"][1], m.width / max(1, m.height)
        if abs(got / want - 1) > 0.02:
            sideways = (got > 1) != (want > 1)
            out.append(issue("warning" if sideways else "info", f"Wrong shape for {t['name']}",
                             f"It's {m.width}×{m.height}; {t['name']} is made for {t['aspect'][0]}:{t['aspect'][1]}. It will be "
                             "shown small with bars around it." if sideways else
                             f"It's {m.width}×{m.height}, not exactly {t['aspect'][0]}:{t['aspect'][1]}. It will get thin bars or "
                             "lose its edges.", [], "shape"))
    if t["min"] and min(m.width, m.height) < t["min"] * 0.98:
        out.append(issue("warning", f"Low resolution: {m.width}×{m.height}", f"{t['name']} looks sharp from {t['min']} pixels on the "
                         "short side. Export larger from your project; enlarging this file won't add detail."))
    if m.width % 2 or m.height % 2:
        out.append(issue("warning", "Odd number of pixels", f"{m.width}×{m.height}: most players and encoders need even "
                         "numbers.", [], "encode"))
    if t["max_s"] and m.duration > t["max_s"] + 0.5:
        out.append(issue("critical", f"Too long for {t['name']}", f"{fmt_clock(m.duration)}; the limit is "
                         f"{fmt_clock(t['max_s'])}."))
    elif t.get("soft_s") and m.duration > t["soft_s"] + 0.5:
        out.append(issue("info", "Longer than advised", f"{fmt_clock(m.duration)}: {t['soft']}."))
    if m.kind == "sequence":
        return out
    if key != "master":
        if m.codec not in UPLOAD_CODECS or m.ext not in (".mp4", ".mov", ".m4v", ".webm", ".mkv"):
            out.append(issue("warning", f"{m.codec.upper()} in {m.ext} may be refused", "Upload an MP4 (H.264) to be safe.", [],
                             "encode"))
        elif m.codec == "h264" and re.search(r"422|444|10", m.pix_fmt):
            out.append(issue("warning", "Won't play everywhere", f"H.264 with {m.pix_fmt} colour doesn't play on many phones and "
                             "browsers. Use 4:2:0, 8-bit.", [], "encode"))
        px = m.width * m.height * m.fps
        need = px * 0.045 / 1000                                        # about 5.6 Mb/s for 1080p60, 2.2 for 1080p24
        if m.bitrate and m.codec in ("h264", "hevc") and m.bitrate < need * (0.6 if m.codec == "hevc" else 1):
            out.append(issue("info", f"Low quality export: {m.bitrate / 1000:.1f} Mb/s", "The platform compresses it again, so it "
                             "will show blocks. Export again from the project at a higher bitrate."))
        if m.fps > 61:
            out.append(issue("info", f"{m.fps:.0f} frames a second", "Platforms show 60 at most.", [], "encode"))
    elif m.codec in ("h264", "hevc", "vp9", "av1"):
        out.append(issue("info", f"{m.codec.upper()} is a delivery format", "For a master that will be edited or archived, ProRes or "
                         "DNxHR keeps more quality. Convert can't add back what's already lost, so export it from the "
                         "project."))
    return out


def sequence_issues(m: Media, progress=None, cancel=None) -> list[dict]:
    from PIL import Image
    out = []
    miss = m.missing
    if miss:
        runs = _runs(np.isin(np.arange(m.numbers[0], m.numbers[-1] + 1), miss))
        text = ", ".join(str(m.numbers[0] + s) if s == e else f"{m.numbers[0] + s}-{m.numbers[0] + e}" for s, e in runs[:10])
        out.append(issue("critical", f"{len(miss)} missing frame{'s' if len(miss) > 1 else ''}", f"Not in the folder: {text}"
                         + ("…" if len(runs) > 10 else "") + ". Render these frames again.", [], "fill", miss))
    sizes = np.array([os.path.getsize(f) for f in m.files])
    bad = [m.numbers[i] for i in np.where(sizes < max(64, np.median(sizes) * 0.02))[0]]
    odd = []
    pick = set(np.linspace(0, len(m.files) - 1, min(12, len(m.files))).astype(int))
    flies = []
    for i, f in enumerate(m.files):
        if cancel is not None and cancel.is_set():
            raise RunError("Cancelled.")
        if m.ext in (".exr", ".dpx") or m.numbers[i] in bad:
            continue
        try:
            with Image.open(f) as im:
                if im.size != (m.width, m.height):
                    odd.append(m.numbers[i])
                if m.ext != ".jpg" and m.ext != ".jpeg":
                    im.load() if i in pick or len(m.files) < 400 else None      # a cut-off file fails here
                if i in pick and m.ext in (".png", ".tif", ".tiff", ".bmp", ".tga"):
                    c = fireflies(np.asarray(im.convert("L")))
                    if c > 6:
                        flies.append((c, m.numbers[i]))
        except Exception:                                  # noqa: BLE001
            bad.append(m.numbers[i])
    if bad:
        bad = sorted(set(bad))
        out.insert(0, issue("critical", f"{len(bad)} broken picture{'s' if len(bad) > 1 else ''}", "Empty or cut off: "
                            + ", ".join(map(str, bad[:12])) + ("…" if len(bad) > 12 else "") + ". The render was stopped or the "
                            "drive filled up. Delete them and render those frames again.", [], "fill", bad))
    if odd:
        out.append(issue("critical", "Pictures of different sizes", f"{len(odd)} aren't {m.width}×{m.height} (first: "
                         f"{odd[0]}). The resolution was changed between renders."))
    if len(flies) >= max(1, len(pick) // 4):
        c, n = max(flies)
        out.append(issue("warning", "Fireflies (bright dots)", f"Up to {c} stray bright pixels, for example in frame {n}. In Cycles: "
                         "turn on denoising, set Clamping › Indirect Light to about 10, or turn off caustics."))
    return out


def fireflies(g: np.ndarray) -> int:
    """Single pixels far brighter than all eight around them."""
    g = g.astype(np.int16)
    if min(g.shape) < 5:
        return 0
    c = g[1:-1, 1:-1]
    around = np.zeros_like(c)
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            if (dy, dx) != (1, 1):
                np.maximum(around, g[dy:g.shape[0] - 2 + dy, dx:g.shape[1] - 2 + dx], out=around)
    return int(((c - around > 70) & (c > 150)).sum())


def check(path: str, target: str = "youtube", fps: float | None = None, progress=None, cancel=None) -> dict:
    """Everything: {"media", "issues", "score", "facts", ...}."""
    m = probe(path)
    if m.kind == "sequence" and fps:
        m.fps = fps
        m.duration = m.frames / fps
    issues: list[dict] = []
    if m.kind == "sequence":
        issues += sequence_issues(m, progress, cancel)
        broken = {f for i in issues if i["title"].endswith(("broken picture", "broken pictures")) for f in i["frames"]}
        if broken:                                          # they can't be decoded; the rest still gets checked
            keep = [k for k, n in enumerate(m.numbers) if n not in broken]
            view = Media(**{**m.__dict__, "files": [m.files[k] for k in keep], "numbers": [m.numbers[k] for k in keep]})
        else:
            view = m
    else:
        view = m
    with tempfile.TemporaryDirectory(prefix="piq_chk_") as tmp:
        a, log = _decode(view, tmp, progress, cancel)
    if progress:
        progress(94, "Comparing frames and measuring the sound…")
    pic, facts = picture_issues(a, m.fps)
    if m.kind == "video" and m.duration > 1 and len(a) < m.frames * 0.9 - 2 and m.ext != ".gif":
        issues.append(issue("critical", "The video is cut short", f"The picture ends after {fmt_clock(len(a) / m.fps)}, but the file "
                            f"says it lasts {fmt_clock(m.duration)}. The export or the copy didn't finish: do it again."))
    if m.kind == "sequence":                                 # say the picture's own number, not its place in the list
        for i in pic:
            i["frames"] = [view.numbers[f] for f in i["frames"] if f < len(view.numbers)]
    f = sound_facts(log)
    issues += pic + sound_issues(m, f, TARGETS[target]) + file_issues(m, target, log)
    order = {"critical": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda i: order[i["severity"]])
    n = {s: sum(i["severity"] == s for i in issues) for s in order}
    return {"media": m, "target": target, "issues": issues, "facts": {**facts, **f}, "counts": n,
            "score": max(0, 100 - 30 * n["critical"] - 10 * n["warning"] - 2 * n["info"]),
            "fixable": [i for i in issues if i["fix"]]}


def thumb(m: Media, seconds: float, out: str) -> str | None:
    """The frame at a time, to show next to a problem."""
    with tempfile.TemporaryDirectory(prefix="piq_th_") as tmp:
        if m.kind == "sequence":
            src = m.files[min(len(m.files) - 1, max(0, round(seconds * m.fps)))]
            pre = ["-apply_trc", "iec61966_2_1"] if m.ext == ".exr" else []
            args = [*pre, "-i", src]
        else:
            args = ["-ss", f"{max(0, seconds - 0.25 / m.fps):.4f}", "-i", m.path]
        try:
            run([*args, "-frames:v", "1", "-vf", "scale=320:-2", "-update", "1", out])
        except RunError:
            return None
    return out if os.path.exists(out) else None


# ------------------------------------------------------------------ repair (Pro)
def repair(res: dict, out_dir: str, shape: bool = True, progress=None, cancel=None) -> dict:
    """A fixed copy. Returns {"out", "done": [what was fixed], "left": [what needs the project]}."""
    require("check_pro")
    from . import convert as CV
    m: Media = res["media"]
    want = {i["fix"] for i in res["issues"] if i["fix"]}
    done, left = [], [i["title"] for i in res["issues"] if not i["fix"] and i["severity"] != "info"]
    os.makedirs(out_dir, exist_ok=True)
    if m.kind == "sequence":
        return _repair_sequence(res, out_dir, progress, cancel)
    t = TARGETS[res["target"]]
    with tempfile.TemporaryDirectory(prefix="piq_fix_") as tmp:
        frames = sorted({f for i in res["issues"] if i["fix"] == "rebuild" for f in i["frames"]})
        extra, chain, last = [], [], "0:v"
        if frames:
            groups = _groups(frames)[:20]
            for k, (s, e) in enumerate(groups):
                if progress:
                    progress(int(15 * k / len(groups)), "Rebuilding bad frames…")
                for j, (n, img) in enumerate(_between(m, s, e, tmp)):
                    extra += ["-i", img]
                    lab = f"r{len(chain)}"
                    chain.append(f"[{last}][{len(extra) // 2}:v]overlay=enable='eq(n,{n})':eof_action=repeat[{lab}]")
                    last = lab
            done.append(f"{sum(e - s + 1 for s, e in groups)} bad frame(s) rebuilt from their neighbours")
        start, end = 0.0, m.duration
        if "trim" in want:
            fc = res["facts"]
            if fc.get("lead", 0) > m.fps * 0.5:
                start = fc["lead"] / m.fps
            if fc.get("trail", 0) > m.fps * 1.5:
                end = m.duration - (fc["trail"] - m.fps * 0.5) / m.fps
            done.append("Black at the start or end removed")
        vf = []
        if "shape" in want and shape and t["aspect"]:
            crop = CV.reframe_filter(m, t["aspect"], tmp, follow=True, progress=progress, cancel=cancel)
            vf += crop
            done.append(f"Cropped to {t['aspect'][0]}:{t['aspect'][1]}, following the subject")
        elif "shape" in want:
            left.append("Shape")
        vf.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
        if m.fps > 61:
            vf.append("fps=60")
        chain.append(f"[{last}]trim=start={start:.4f}:end={end:.4f},setpts=PTS-STARTPTS,{','.join(vf)},format=yuv420p[v]")
        args = ["-i", m.path, *extra]
        maps = ["-map", "[v]"]
        if m.audio:
            af = [f"atrim=start={start:.4f}:end={end:.4f}", "asetpts=PTS-STARTPTS"]
            if "mono" in want:
                rms = res["facts"]["rms"]
                src = "c0" if rms[0] > rms[1] else "c1"
                af.append(f"pan=stereo|c0={src}|c1={src}")
                done.append("Sound put on both sides")
            if "loudness" in want or "mono" in want:
                aim = t["lufs"] if t["lufs"] is not None else -14
                af.append(CV.loudness_filter(m.path, af, aim, progress, cancel))
                done.append(f"Loudness set to {aim} LUFS, peaks under -1 dB")
            chain.append(f"[0:a]{','.join(af)},aresample=48000[a]")
            maps += ["-map", "[a]", "-c:a", "aac", "-b:a", "320k"]
        if "encode" in want:
            done.append("Saved in a format every platform accepts")
        out = free_name(out_dir, f"{Path(m.path).stem} fixed", ".mp4")
        script = os.path.join(tmp, "graph.txt")
        Path(script).write_text(";\n".join(chain), encoding="utf-8")
        try:
            run([*args, "-/filter_complex" if CV.new_ffmpeg() else "-filter_complex_script", script, *maps,
                 *CV.h264(m, quality=16), out], end - start, progress, cancel, "Writing the fixed copy…", (30, 100))
        except RunError:
            Path(out).unlink(missing_ok=True)
            raise
    return {"out": out, "done": done, "left": left}


def _groups(frames: list[int]) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for f in frames:
        if out and f == out[-1][1] + 1:
            out[-1][1] = f
        else:
            out.append([f, f])
    return [(a, b) for a, b in out]


def _blend(a: str, b: str, k: float, out: str) -> None:
    from PIL import Image
    x, y = Image.open(a), Image.open(b)
    if x.mode not in ("RGB", "RGBA", "L", "LA"):              # 16-bit pictures: keep them, take the nearer neighbour
        (x if k < 0.5 else y).save(out)
        return
    if y.size != x.size:
        y = y.resize(x.size)
    Image.blend(x, y.convert(x.mode), k).save(out)


def _between(m: Media, s: int, e: int, tmp: str) -> list[tuple[int, str]]:
    """Pictures for frames s..e of a video, blended from the good frames on both sides."""
    a, b = os.path.join(tmp, f"a{s}.png"), os.path.join(tmp, f"b{s}.png")
    for n, f in ((max(0, s - 1), a), (e + 1, b)):
        run(["-ss", f"{max(0.0, (n - 0.25) / m.fps):.5f}", "-i", m.path, "-frames:v", "1", "-update", "1", f])
    out = []
    for n in range(s, e + 1):
        img = os.path.join(tmp, f"n{n}.png")
        _blend(a, b, (n - s + 1) / (e - s + 2), img)
        out.append((n, img))
    return out


def _repair_sequence(res: dict, out_dir: str, progress, cancel) -> dict:
    """A copy of the sequence with missing, broken and glitched pictures blended from their neighbours."""
    import shutil
    m: Media = res["media"]
    bad = sorted({f for i in res["issues"] if i["fix"] in ("fill", "rebuild") for f in i["frames"]})
    left = [i["title"] for i in res["issues"] if i["fix"] not in ("fill", "rebuild") and i["severity"] != "info"]
    if not bad:
        raise RunError("There is nothing in this sequence that can be repaired without rendering again.")
    if m.ext in (".exr", ".dpx"):
        raise RunError(f"{m.ext[1:].upper()} pictures hold more than a picture can be blended from. Render these frames again: "
                       + ", ".join(map(str, bad[:20])))
    good = {n: f for n, f in zip(m.numbers, m.files) if n not in set(bad)}
    keys = sorted(good)
    folder = Path(free_name(out_dir, f"{m.prefix.rstrip('._- ') or 'Sequence'} fixed", ""))
    folder.mkdir(parents=True)
    done = 0
    for k, n in enumerate(keys):
        if cancel is not None and cancel.is_set():
            raise RunError("Cancelled.")
        shutil.copy2(good[n], folder / Path(good[n]).name)
        if progress and k % 10 == 0:
            progress(int(80 * k / len(keys)), "Copying the good frames…")
    for s, e in _groups(bad):
        a, b = max((n for n in keys if n < s), default=None), min((n for n in keys if n > e), default=None)
        for n in range(s, e + 1):
            out = str(folder / f"{m.prefix}{n:0{m.pad}d}{Path(m.path).suffix}")
            if a is None or b is None:
                shutil.copy2(good[a if b is None else b], out)
            else:
                _blend(good[a], good[b], (n - a) / (b - a), out)
            done += 1
    longest = max(e - s + 1 for s, e in _groups(bad))
    note = [f"{done} frame(s) rebuilt from their neighbours"]
    if longest > 3:
        left.append(f"A gap of {longest} frames was filled, which looks like a slow blend. Render those frames again if you can")
    return {"out": str(folder), "done": note, "left": left}
