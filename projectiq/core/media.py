"""Finished media (videos and image sequences) for Export Check and Convert: reading what a file is, decoding it, and
running ffmpeg with progress. Everything runs on this PC."""
from __future__ import annotations

import os
import re
import subprocess
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .runner import _NO_WINDOW, RunError, ffmpeg_exe

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mxf", ".mts", ".m2ts", ".wmv", ".mpg", ".mpeg", ".gif"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".exr", ".bmp", ".webp", ".tga", ".dpx"}
_NUM = re.compile(r"^(.*?)(\d+)(\.[^.]+)$")


@dataclass
class Media:
    path: str                                  # the video, or the sequence's first file
    kind: str                                  # "video" | "sequence"
    name: str = ""
    width: int = 0
    height: int = 0
    fps: float = 24.0
    duration: float = 0.0
    codec: str = ""
    pix_fmt: str = ""
    audio: str = ""
    channels: str = ""
    rate: int = 0
    bitrate: int = 0                            # kb/s, whole file
    color: str = ""
    size: int = 0
    files: list[str] = field(default_factory=list)
    numbers: list[int] = field(default_factory=list)
    prefix: str = ""
    pad: int = 0
    ext: str = ""

    @property
    def frames(self) -> int:
        return len(self.files) if self.kind == "sequence" else max(1, round(self.duration * self.fps))

    @property
    def missing(self) -> list[int]:
        if not self.numbers:
            return []
        have = set(self.numbers)
        return [n for n in range(self.numbers[0], self.numbers[-1] + 1) if n not in have]

    def inputs(self, tmp: str, fps: float | None = None) -> list[str]:
        """ffmpeg input arguments. A sequence goes in as a list of its files, so gaps and any numbering work."""
        if self.kind == "video":
            return ["-i", self.path]
        rate = fps or self.fps
        lst = os.path.join(tmp, "frames.txt")
        with open(lst, "w", encoding="utf-8") as fh:
            fh.write("ffconcat version 1.0\n")
            for f in self.files:
                q = Path(f).as_posix().replace("'", "'\\''")
                fh.write(f"file '{q}'\n" + ("option apply_trc iec61966_2_1\n" if self.ext == ".exr" else "")
                         + f"duration {1 / rate:.9f}\n")
        return ["-f", "concat", "-safe", "0", "-i", lst]


def ffmpeg() -> str:
    exe = ffmpeg_exe()
    if not exe:
        raise RunError("The video engine is missing. Reinstall ProjectIQ.")
    return exe


def _info(path: str) -> str:
    p = subprocess.run([ffmpeg(), "-hide_banner", "-i", path], capture_output=True, creationflags=_NO_WINDOW, timeout=60)
    return p.stderr.decode("utf-8", "replace")


def _read_stream(m: Media, txt: str) -> None:
    v = re.search(r"Stream #.*?Video: (.*)", txt)
    if not v:
        raise RunError(f"{Path(m.path).name} has no picture ProjectIQ can read. It may be damaged or unfinished.")
    line = v.group(1)
    m.codec = re.split(r"[ ,(]", line)[0]
    pf = re.search(r",\s*([a-z]+[a-z0-9]*(?:le|be)?)(\(([^)]*)\))?,\s*\d{2,5}x\d{2,5}", line)
    if pf:
        m.pix_fmt, m.color = pf.group(1), pf.group(3) or ""
    wh = re.search(r"(\d{2,5})x(\d{2,5})", re.sub(r"\([^)]*\)", "", line))
    if wh:
        m.width, m.height = int(wh.group(1)), int(wh.group(2))
    if re.search(r"rotation of -?90|rotation of -?270", txt):          # phones store vertical video sideways
        m.width, m.height = m.height, m.width


def probe(path: str) -> Media:
    """A video file, one picture of a sequence, or a folder with a sequence in it."""
    p = Path(path)
    if p.is_dir():
        pics = sorted(f for f in p.iterdir() if f.suffix.lower() in IMAGE_EXTS and _NUM.match(f.name))
        if not pics:
            raise RunError("There is no numbered image sequence in this folder.")
        groups = Counter((_NUM.match(f.name).group(1), f.suffix.lower()) for f in pics)
        want = groups.most_common(1)[0][0]
        p = next(f for f in pics if (_NUM.match(f.name).group(1), f.suffix.lower()) == want)
    if not p.is_file():
        raise RunError(f"File not found: {path}")
    ext = p.suffix.lower()
    if ext in IMAGE_EXTS:
        return _sequence(p)
    if ext not in VIDEO_EXTS:
        raise RunError("Choose a video file or an image sequence.")
    m = Media(str(p), "video", p.name, size=p.stat().st_size, ext=ext)
    if not m.size:
        raise RunError(f"{p.name} is empty (0 bytes): the export didn't finish.")
    txt = _info(str(p))
    if "moov atom not found" in txt:
        raise RunError(f"{p.name} is unfinished: the app closed or crashed before the export was complete. Export it "
                       "again.")
    _read_stream(m, txt)
    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", txt)
    if d:
        m.duration = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3))
    f = re.search(r"([\d.]+) fps", txt) or re.search(r"([\d.]+) tbr", txt)
    if f and float(f.group(1)) > 0:
        m.fps = float(f.group(1))
        for std in (23.976, 29.97, 59.94, 119.88):
            if abs(m.fps - std) < 0.02:
                m.fps = {23.976: 24000 / 1001, 29.97: 30000 / 1001, 59.94: 60000 / 1001, 119.88: 120000 / 1001}[std]
    b = re.search(r"bitrate: (\d+) kb/s", txt)
    m.bitrate = int(b.group(1)) if b else 0
    a = re.search(r"Stream #.*?Audio: ([^\s,(]+).*?, (\d+) Hz, ([^,\n]+)", txt)
    if a:
        m.audio, m.rate, m.channels = a.group(1), int(a.group(2)), a.group(3).strip()
    return m


def _sequence(p: Path) -> Media:
    g = _NUM.match(p.name)
    if not g:
        raise RunError(f"{p.name} is a single picture. Choose a video, or a numbered sequence such as shot_0001.png.")
    prefix, ext = g.group(1), g.group(3)
    found = []
    for f in p.parent.iterdir():
        h = _NUM.match(f.name)
        if h and h.group(1) == prefix and h.group(3).lower() == ext.lower():
            found.append((int(h.group(2)), str(f)))
    found.sort()
    if len(found) < 2:
        raise RunError(f"{p.name} is a single picture, not a sequence.")
    m = Media(found[0][1], "sequence", f"{prefix.rstrip('._- ') or p.parent.name} · {len(found)} frames",
              files=[f for _, f in found], numbers=[n for n, _ in found], prefix=prefix, pad=len(g.group(2)),
              ext=ext.lower())
    m.size = sum(os.path.getsize(f) for f in m.files)
    for f in m.files:                                       # the first one that can be read
        if os.path.getsize(f):
            try:
                _read_stream(m, _info(f))
                break
            except RunError:
                continue
    if not m.width:
        raise RunError("None of the pictures in this sequence can be read.")
    m.duration = len(found) / m.fps
    return m


def run(args: list[str], total: float = 0, progress=None, cancel: threading.Event | None = None, text: str = "",
        span: tuple[int, int] = (0, 100)) -> str:
    """Run ffmpeg to the end, reporting progress. Returns its log; raises a readable error."""
    cmd = [ffmpeg(), "-hide_banner", "-y", "-nostdin", "-progress", "pipe:1", "-nostats", *args]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
    log: list[bytes] = []
    th = threading.Thread(target=lambda: log.extend(p.stderr), daemon=True)
    th.start()
    stop = threading.Event()

    def guard():
        while not stop.wait(0.2):
            if cancel is not None and cancel.is_set():
                p.kill()
                return
    threading.Thread(target=guard, daemon=True).start()
    try:
        for raw in p.stdout:
            k, _, v = raw.decode("ascii", "replace").strip().partition("=")
            if k in ("out_time_us", "out_time_ms") and progress and total > 0 and v.lstrip("-").isdigit():
                f = min(1.0, max(0.0, int(v) / 1e6 / total))
                progress(int(span[0] + (span[1] - span[0]) * f), text)
        p.wait()
        th.join(timeout=5)
    finally:
        stop.set()
    if cancel is not None and cancel.is_set():
        raise RunError("Cancelled.")
    out = b"".join(log).decode("utf-8", "replace")
    if p.returncode:
        bad = [ln for ln in out.splitlines() if re.search(r"error|invalid|no space|denied|unable|not ", ln, re.I)]
        if "No space left" in out:
            raise RunError("The drive is full. Free some space and try again.")
        raise RunError("The video engine stopped: " + (bad[-1] if bad else out.strip().splitlines()[-1])[:300])
    return out


def free_name(folder: str, stem: str, ext: str) -> str:
    """A file name that isn't taken: nothing the user has is ever overwritten."""
    stem = " ".join(re.sub(r'[<>:"/\\|?*]+', " ", stem).split()).strip(" .") or "Video"
    out, i = Path(folder) / f"{stem}{ext}", 2
    while out.exists():
        out, i = Path(folder) / f"{stem} {i}{ext}", i + 1
    return str(out)


def fmt_clock(s: float) -> str:
    m, sec = divmod(max(0.0, s), 60)
    h, m = divmod(int(m), 60)
    return f"{h}:{m:02d}:{sec:05.2f}" if h else f"{m}:{sec:05.2f}"
