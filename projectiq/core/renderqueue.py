"""Render queue: line up Blender files and render them one after another in the background (with your own
Blender preferences, so your GPU settings apply), with live progress, time left and a pop-up when done.

Free: up to FREE_QUEUE jobs waiting at once. Pro: unlimited jobs, a scheduled start time and an action when
the queue finishes (sleep / shut down).
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from .apps import detect_apps
from .db import get_db
from .licensing import get_license, require
from .runner import RunError, _env

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
FREE_QUEUE = 3
FORMATS = {"file": "As set in the file", "PNG": "PNG images", "OPEN_EXR": "OpenEXR images", "JPEG": "JPEG images",
           "FFMPEG": "Video (as set in the file)"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS render_jobs (
    id INTEGER PRIMARY KEY,
    file TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'animation',     -- animation | frame
    frame INTEGER,
    frame_start INTEGER,
    frame_end INTEGER,
    output_dir TEXT,
    format TEXT DEFAULT 'file',
    allow_scripts INTEGER DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'queued',      -- queued | rendering | done | failed | cancelled
    frames_done INTEGER DEFAULT 0,
    frames_total INTEGER DEFAULT 0,
    message TEXT DEFAULT '',
    last_output TEXT,
    position REAL NOT NULL,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);
"""


def _db():
    db = get_db()
    db.conn.executescript(SCHEMA)
    return db


def jobs(include_finished: bool = True) -> list[dict]:
    sql = "SELECT * FROM render_jobs" + ("" if include_finished else " WHERE status IN ('queued','rendering')")
    return [dict(r) for r in _db().query(sql + " ORDER BY position, id")]


def waiting() -> list[dict]:
    return [j for j in jobs(False) if j["status"] == "queued"]


def add(file: str, mode: str = "animation", frame: int | None = None, frame_start: int | None = None,
        frame_end: int | None = None, output_dir: str | None = None, fmt: str = "file",
        allow_scripts: bool = False) -> int:
    if not os.path.isfile(file) or Path(file).suffix.lower() != ".blend":
        raise ValueError("Choose a saved Blender .blend file.")
    if len(waiting()) >= FREE_QUEUE and not get_license().has("render_queue_pro"):
        require("render_queue_pro")      # raises ProRequired: the Free plan queues up to FREE_QUEUE at once
    if mode not in ("animation", "frame"):
        raise ValueError("mode must be animation or frame")
    if fmt not in FORMATS:
        raise ValueError("unknown output format")
    pos = (_db().one("SELECT MAX(position) AS m FROM render_jobs")["m"] or 0) + 1
    cur = _db().execute(
        "INSERT INTO render_jobs(file, mode, frame, frame_start, frame_end, output_dir, format, allow_scripts, "
        "position, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (file, mode, frame, frame_start, frame_end, output_dir or None, fmt, int(allow_scripts), pos, time.time()))
    return int(cur.lastrowid)


def remove(job_id: int) -> None:
    _db().execute("DELETE FROM render_jobs WHERE id=? AND status<>'rendering'", (job_id,))


def clear_finished() -> None:
    _db().execute("DELETE FROM render_jobs WHERE status IN ('done','failed','cancelled')")


def move(job_id: int, delta: int) -> None:
    q = waiting()
    ids = [j["id"] for j in q]
    if job_id not in ids:
        return
    i = ids.index(job_id)
    k = max(0, min(len(ids) - 1, i + delta))
    ids.insert(k, ids.pop(i))
    for n, jid in enumerate(ids):
        _db().execute("UPDATE render_jobs SET position=? WHERE id=?", (n + 1, jid))


def retry(job_id: int) -> None:
    _db().execute("UPDATE render_jobs SET status='queued', frames_done=0, message='', started_at=NULL, "
                  "finished_at=NULL WHERE id=?", (job_id,))


def update(job_id: int, **kw) -> None:
    if not kw:
        return
    cols = ", ".join(f"{k}=?" for k in kw)
    _db().execute(f"UPDATE render_jobs SET {cols} WHERE id=?", (*kw.values(), job_id))


def get(job_id: int) -> dict | None:
    r = _db().one("SELECT * FROM render_jobs WHERE id=?", (job_id,))
    return dict(r) if r else None


def build_command(blender: str, job: dict) -> list[str]:
    cmd = [blender, "-b", job["file"], "--enable-autoexec" if job.get("allow_scripts") else "--disable-autoexec",
           "--python-expr", "import bpy;s=bpy.context.scene;print('PIQ_RANGE',s.frame_start,s.frame_end,"
                            "s.frame_step,flush=True)"]
    if job.get("output_dir"):
        os.makedirs(job["output_dir"], exist_ok=True)
        cmd += ["-o", os.path.join(job["output_dir"], Path(job["file"]).stem + "_####")]
    if job.get("format") and job["format"] != "file":
        cmd += ["-F", job["format"]]
    if job["mode"] == "frame":
        cmd += ["-f", str(int(job.get("frame") or 1))]
    else:
        if job.get("frame_start") is not None:
            cmd += ["-s", str(int(job["frame_start"]))]
        if job.get("frame_end") is not None:
            cmd += ["-e", str(int(job["frame_end"]))]
        cmd += ["-a"]
    return cmd


RANGE_RE = re.compile(r"PIQ_RANGE (-?\d+) (-?\d+) (\d+)")
FRA_RE = re.compile(r"^Fra:(-?\d+)\b")
SAVED_RE = re.compile(r"^Saved: '(.+)'")
APPEND_RE = re.compile(r"^Append frame (-?\d+)")          # video output: one line per encoded frame
ERROR_RE = re.compile(r"(Error:|Traceback|EXCEPTION_ACCESS_VIOLATION|Error: Cannot read file)", re.I)


class Progress:
    """Parses Blender's render log into frames done / total."""

    def __init__(self, job: dict):
        self.job = job
        self.total = 1 if job["mode"] == "frame" else 0
        self.done = 0
        self.frame = None
        self.last_output = None
        self.errors: list[str] = []
        self.frame_times: list[float] = []
        self._frame_started = None

    def feed(self, line: str) -> bool:
        """Returns True when the counts changed."""
        line = line.strip()
        m = RANGE_RE.search(line)
        if m and self.job["mode"] != "frame":
            start = self.job.get("frame_start") if self.job.get("frame_start") is not None else int(m.group(1))
            end = self.job.get("frame_end") if self.job.get("frame_end") is not None else int(m.group(2))
            step = max(1, int(m.group(3)))
            self.total = max(1, (int(end) - int(start)) // step + 1)
            return True
        m = FRA_RE.match(line)
        if m:
            f = int(m.group(1))
            if f != self.frame:
                self.frame = f
                self._frame_started = time.time()
            return False
        m = SAVED_RE.match(line) or APPEND_RE.match(line)
        if m:
            self.done += 1
            if line.startswith("Saved"):
                self.last_output = m.group(1)
            if self._frame_started:
                self.frame_times.append(time.time() - self._frame_started)
            return True
        if ERROR_RE.search(line):
            self.errors.append(line[:300])
        return False

    def eta(self) -> float | None:
        if not self.frame_times or not self.total:
            return None
        avg = sum(self.frame_times[-10:]) / len(self.frame_times[-10:])
        return max(0.0, (self.total - self.done) * avg)


def render(job_id: int, on_progress=None, cancel: threading.Event | None = None) -> dict:
    """Render one job to the end (blocking; run it on a worker thread)."""
    job = get(job_id)
    if not job:
        raise RunError("That render job no longer exists.")
    exe = detect_apps()["blender"]["path"]
    if not exe or not Path(exe).exists():
        raise RunError("Blender was not found. Set its location in Settings › Connected apps.")
    if not os.path.isfile(job["file"]):
        update(job_id, status="failed", message="File not found", finished_at=time.time())
        raise RunError(f"File not found: {job['file']}")
    update(job_id, status="rendering", started_at=time.time(), frames_done=0, message="")
    prog = Progress(job)
    proc = subprocess.Popen(build_command(exe, job), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            errors="replace", creationflags=_NO_WINDOW, env=_env())
    tail: list[str] = []

    def reader():
        for line in proc.stdout:  # type: ignore[union-attr]
            tail.append(line.rstrip())
            del tail[:-60]
            if prog.feed(line):
                update(job_id, frames_done=prog.done, frames_total=prog.total, last_output=prog.last_output)
                if on_progress:
                    on_progress(int(100 * prog.done / max(1, prog.total)), _status_text(prog))
    th = threading.Thread(target=reader, daemon=True)
    th.start()
    while proc.poll() is None:
        if cancel is not None and cancel.is_set():
            proc.kill()
            th.join(timeout=2)
            update(job_id, status="cancelled", message="Stopped", finished_at=time.time())
            raise RunError("Cancelled.")
        time.sleep(0.2)
    th.join(timeout=3)
    ok = proc.returncode == 0 and prog.done > 0
    msg = "" if ok else (prog.errors[-1] if prog.errors else ("\n".join(tail[-6:]) or "Blender stopped"))
    update(job_id, status="done" if ok else "failed", frames_done=prog.done, frames_total=prog.total,
           last_output=prog.last_output, message=msg[:500], finished_at=time.time())
    return {"ok": ok, "frames": prog.done, "total": prog.total, "output": prog.last_output, "message": msg}


def _status_text(p: Progress) -> str:
    eta = p.eta()
    left = ""
    if eta is not None:
        m, s = divmod(int(eta), 60)
        h, m = divmod(m, 60)
        left = f" · about {h}h {m:02d}m left" if h else f" · about {m}m {s:02d}s left" if m else f" · {s}s left"
    return f"Frame {p.done}/{p.total}{left}"


def after_queue_action(action: str) -> None:
    """Pro: what to do once everything has rendered."""
    require("render_queue_pro")
    if sys.platform != "win32" or action not in ("sleep", "shutdown"):
        return
    if action == "shutdown":
        subprocess.Popen(["shutdown", "/s", "/t", "60", "/c", "ProjectIQ: renders finished — shutting down in 1 "
                                                             "minute. Run 'shutdown /a' to cancel."],
                         creationflags=_NO_WINDOW)
    else:
        subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], creationflags=_NO_WINDOW)
