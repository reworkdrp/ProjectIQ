"""Render queue: line up renders from Blender, After Effects, DaVinci Resolve and Unreal Engine and let them run
one after another in the background, with live progress, time left and a pop-up when done.

  Blender        blender -b (your own preferences, so your GPU settings apply)
  After Effects  aerender.exe — a composition, or everything queued in the project's Render Queue
  Resolve        the running DaVinci Resolve renders a timeline of the open project with a render preset
  Unreal         UnrealEditor-Cmd renders a Level Sequence (Movie Render Queue preset, or the built-in capture)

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


COLUMNS = ("ALTER TABLE render_jobs ADD COLUMN app TEXT DEFAULT 'blender'",
           "ALTER TABLE render_jobs ADD COLUMN target TEXT",          # AE comp · UE sequence · Resolve timeline
           "ALTER TABLE render_jobs ADD COLUMN preset TEXT",          # AE templates · UE MRQ preset · Resolve preset
           "ALTER TABLE render_jobs ADD COLUMN level TEXT")           # UE map
APP_EXTS = {".blend": "blender", ".aep": "aftereffects", ".aepx": "aftereffects", ".uproject": "unreal"}
def _db():
    db = get_db()
    if not getattr(db, "_render_jobs_ready", False):      # marked on the database itself (ids get reused)
        db.conn.executescript(SCHEMA)
        for sql in COLUMNS:
            try:
                db.conn.execute(sql)
            except Exception:
                pass
        db.conn.commit()
        db._render_jobs_ready = True
    return db


def app_of(file: str) -> str | None:
    if str(file).startswith("resolve://"):
        return "resolve"
    return APP_EXTS.get(Path(file).suffix.lower())


def jobs(include_finished: bool = True) -> list[dict]:
    sql = "SELECT * FROM render_jobs" + ("" if include_finished else " WHERE status IN ('queued','rendering')")
    return [dict(r) for r in _db().query(sql + " ORDER BY position, id")]


def waiting() -> list[dict]:
    return [j for j in jobs(False) if j["status"] == "queued"]


def add(file: str, mode: str = "animation", frame: int | None = None, frame_start: int | None = None,
        frame_end: int | None = None, output_dir: str | None = None, fmt: str = "file",
        allow_scripts: bool = False, target: str | None = None, preset: str | None = None,
        level: str | None = None) -> int:
    app = app_of(file)
    if app is None or (app != "resolve" and not os.path.isfile(file)):
        raise ValueError("Choose a saved .blend, .aep / .aepx or .uproject file (or a Resolve timeline).")
    if app == "unreal" and not target:
        raise ValueError("Choose the Level Sequence to render.")
    if app == "unreal" and not level:
        raise ValueError("Choose the map (level) the sequence plays in.")
    if len(waiting()) >= FREE_QUEUE and not get_license().has("render_queue_pro"):
        require("render_queue_pro")      # raises ProRequired: the Free plan queues up to FREE_QUEUE at once
    if mode not in ("animation", "frame"):
        raise ValueError("mode must be animation or frame")
    if app == "blender" and fmt not in FORMATS:
        raise ValueError("unknown output format")
    pos = (_db().one("SELECT MAX(position) AS m FROM render_jobs")["m"] or 0) + 1
    cur = _db().execute(
        "INSERT INTO render_jobs(file, mode, frame, frame_start, frame_end, output_dir, format, allow_scripts, "
        "position, created_at, app, target, preset, level) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (file, mode, frame, frame_start, frame_end, output_dir or None, fmt, int(allow_scripts), pos, time.time(),
         app, target or None, preset or None, level or None))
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
# Blender 5 puts a timestamp and a category in front of log lines: "00:01.520  render  | Saved: '…'"
LOG_PREFIX_RE = re.compile(r"^(?:\d+:)?\d{1,2}:\d{2}\.\d{1,3}\s+[\w.:-]+\s*\|\s?")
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
        line = LOG_PREFIX_RE.sub("", line.strip())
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


# ------------------------------------------------------------------ After Effects (aerender)
def ae_command(aerender: str, job: dict) -> list[str]:
    cmd = [aerender, "-project", job["file"]]
    if job.get("target"):                       # one composition; without it AE renders its own Render Queue
        cmd += ["-comp", job["target"]]
        if job.get("preset"):
            rs, _, om = job["preset"].partition("|")
            if rs:
                cmd += ["-RStemplate", rs]
            if om:
                cmd += ["-OMtemplate", om]
        if job.get("output_dir"):
            os.makedirs(job["output_dir"], exist_ok=True)
            ext = ".mov" if "mov" in (job.get("preset") or "").lower() else ".mp4" if "264" in \
                (job.get("preset") or "") else ""
            cmd += ["-output", os.path.join(job["output_dir"],
                                            safe_stem(job["target"]) + (ext or "_[#####].png"))]
        if job["mode"] == "frame":
            cmd += ["-s", str(int(job.get("frame") or 0)), "-e", str(int(job.get("frame") or 0))]
        else:
            if job.get("frame_start") is not None:
                cmd += ["-s", str(int(job["frame_start"]))]
            if job.get("frame_end") is not None:
                cmd += ["-e", str(int(job["frame_end"]))]
    cmd += ["-sound", "OFF", "-continueOnMissingFootage"]
    return cmd


def safe_stem(name: str) -> str:
    return re.sub(r"[^\w .-]+", "_", name or "render").strip() or "render"


TC_RE = re.compile(r"(\d+)[;:](\d+)[;:](\d+)[;:](\d+)")


def _tc_frames(tc: str, fps: float) -> int | None:
    m = TC_RE.search(tc)
    if not m:
        return None
    h, mi, se, fr = (int(x) for x in m.groups())
    return int(round(((h * 60 + mi) * 60 + se) * fps)) + fr


class AEProgress(Progress):
    """aerender: 'PROGRESS:  Duration: 0;00;10;00', 'PROGRESS:  Frame Rate: 30.00', then one
    'PROGRESS:  0;00;00;05 (6): 0 Seconds' line per finished frame."""
    DUR = re.compile(r"PROGRESS:\s+Duration:\s*(\S+)")
    FPS = re.compile(r"PROGRESS:\s+Frame Rate:\s*([\d.]+)")
    FRAME = re.compile(r"PROGRESS:\s+\S+\s+\((\d+)\):\s*\d+\s*Second")
    OUT = re.compile(r"PROGRESS:\s+Output To:\s*(.+)$")

    def __init__(self, job):
        super().__init__(job)
        self.fps = None
        self.dur = None

    def feed(self, line: str) -> bool:
        line = line.strip()
        m = self.FPS.search(line)
        if m:
            self.fps = float(m.group(1))
        m = self.DUR.search(line)
        if m:
            self.dur = m.group(1)
        if self.fps and self.dur and not self.total:
            self.total = max(1, _tc_frames(self.dur, self.fps) or 0)
            return True
        m = self.OUT.search(line)
        if m:
            self.last_output = m.group(1).strip()
        m = self.FRAME.search(line)
        if m:
            now = time.time()
            if self._frame_started:
                self.frame_times.append(now - self._frame_started)
            self._frame_started = now
            self.done += 1
            if self.total and self.done > self.total:
                self.total = self.done
            return True
        if "aerender ERROR" in line or "AE ERROR" in line.upper():
            self.errors.append(line[:300])
        return False


# ------------------------------------------------------------------ Unreal (Movie Render Queue / capture)
def ue_command(editor_cmd: str, job: dict) -> list[str]:
    cmd = [editor_cmd, job["file"], job["level"], "-game", f"-LevelSequence={job['target']}",
           "-windowed", "-log", "-stdout", "-FullStdOutLogOutput", "-unattended", "-nosplash", "-NoLoadingScreen",
           "-NoTextureStreaming", "-RenderOffscreen"]
    if job.get("preset"):                       # a Movie Render Queue preset saved in the project
        cmd += [f"-MoviePipelineConfig={job['preset']}"]
    else:                                       # Sequencer's built-in capture: PNG frames
        out = job.get("output_dir") or os.path.join(os.path.dirname(job["file"]), "Saved", "VideoCaptures")
        os.makedirs(out, exist_ok=True)
        cmd += ["-MovieSceneCaptureType=/Script/MovieSceneCapture.AutomatedLevelSequenceCapture",
                f"-MovieFolder={out}", "-MovieName={sequence}.{frame}", "-MovieFormat=PNG", "-MovieQuality=100",
                "-MovieCinematicMode=yes", "-NoScreenMessages", "-ResX=1920", "-ResY=1080", "-ForceRes"]
    cmd = list(dict.fromkeys(cmd))
    return cmd


class UEProgress(Progress):
    FR = re.compile(r"(?:[Ff]rame|Output Frame)\D{0,12}(\d+)\s*(?:/|of)\s*(\d+)")
    PCT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%\s*(?:complete|Complete)")

    def feed(self, line: str) -> bool:
        m = self.FR.search(line)
        if m:
            done, total = int(m.group(1)), int(m.group(2))
            if total and (done != self.done or total != self.total):
                now = time.time()
                if self._frame_started and done > self.done:
                    self.frame_times.append((now - self._frame_started) / max(1, done - self.done))
                self._frame_started = now
                self.done, self.total = min(done, total), total
                return True
        m = self.PCT.search(line)
        if m and not self.total:
            self.total = 100
            self.done = int(float(m.group(1)))
            return True
        if re.search(r"Error:|Fatal error|LogWindows: Error", line):
            self.errors.append(line.strip()[:300])
        return False


# ------------------------------------------------------------------ run one job
def _run_process(job_id: int, cmd: list[str], prog: Progress, on_progress, cancel, env=None) -> tuple[int, list]:
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                            creationflags=_NO_WINDOW, env=env)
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
    return proc.returncode, tail


def _finish(job_id: int, prog: Progress, ok: bool, msg: str) -> dict:
    update(job_id, status="done" if ok else "failed", frames_done=prog.done, frames_total=prog.total,
           last_output=prog.last_output, message=(msg or "")[:500], finished_at=time.time())
    return {"ok": ok, "frames": prog.done, "total": prog.total, "output": prog.last_output, "message": msg}


def render(job_id: int, on_progress=None, cancel: threading.Event | None = None) -> dict:
    """Render one job to the end (blocking; run it on a worker thread). ProjectIQ AI steps aside meanwhile, so the
    graphics card is all the render's."""
    from . import localai
    localai.pause_for_render(True)
    try:
        return _render_job(job_id, on_progress, cancel)
    finally:
        localai.pause_for_render(False)


def _render_job(job_id: int, on_progress=None, cancel: threading.Event | None = None) -> dict:
    job = get(job_id)
    if not job:
        raise RunError("That render job no longer exists.")
    app = job.get("app") or app_of(job["file"]) or "blender"
    if app != "resolve" and not os.path.isfile(job["file"]):
        update(job_id, status="failed", message="File not found", finished_at=time.time())
        raise RunError(f"File not found: {job['file']}")
    if app == "aftereffects":
        from .apps import aerender_exe
        exe = aerender_exe()
        if not exe:
            raise RunError("aerender.exe (After Effects' command-line renderer) wasn't found. Set After Effects' "
                           "location in Settings › Connected apps.")
        update(job_id, status="rendering", started_at=time.time(), frames_done=0, message="")
        prog = AEProgress(job)
        code, tail = _run_process(job_id, ae_command(exe, job), prog, on_progress, cancel)
        ok = code == 0 and not prog.errors
        if ok and not prog.total:
            prog.total = prog.done = max(1, prog.done)
        return _finish(job_id, prog, ok, "" if ok else (prog.errors[-1] if prog.errors else "\n".join(tail[-6:])
                                                         or "After Effects stopped"))
    if app == "unreal":
        from .apps import unreal_cmd
        exe = unreal_cmd(job["file"])
        if not exe:
            raise RunError("The Unreal Editor wasn't found. Set its location in Settings › Connected apps.")
        update(job_id, status="rendering", started_at=time.time(), frames_done=0, message="")
        prog = UEProgress(job)
        code, tail = _run_process(job_id, ue_command(exe, job), prog, on_progress, cancel)
        ok = code == 0 and not [e for e in prog.errors if "Fatal" in e]
        if ok and not prog.total:
            prog.total = prog.done = 1
        return _finish(job_id, prog, ok, "" if ok else (prog.errors[-1] if prog.errors else "\n".join(tail[-6:])
                                                         or "Unreal stopped"))
    if app == "resolve":
        from ..integrations.resolve.live import render_timeline
        update(job_id, status="rendering", started_at=time.time(), frames_done=0, message="")
        prog = Progress({**job, "mode": "frame"})
        prog.total = 100

        def step(pct, text):
            prog.done = int(pct)
            update(job_id, frames_done=prog.done, frames_total=100)
            if on_progress:
                on_progress(int(pct), text)
        res = render_timeline(job["file"][len("resolve://"):], job.get("target"), job.get("preset"),
                              job.get("output_dir"), step, cancel)
        if res.get("cancelled"):
            update(job_id, status="cancelled", message="Stopped", finished_at=time.time())
            raise RunError("Cancelled.")
        prog.last_output = res.get("output")
        return _finish(job_id, prog, bool(res.get("ok")), res.get("message", ""))
    exe = detect_apps()["blender"]["path"]
    if not exe or not Path(exe).exists():
        raise RunError("Blender was not found. Set its location in Settings › Connected apps.")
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
    if action not in ("sleep", "shutdown"):
        return
    if sys.platform == "darwin":
        if action == "shutdown":      # the normal macOS shut down (apps can still ask to save)
            subprocess.Popen(["/usr/bin/osascript", "-e", 'tell application "System Events" to shut down'])
        else:
            subprocess.Popen(["/usr/bin/pmset", "sleepnow"])
        return
    if sys.platform != "win32":
        return
    if action == "shutdown":
        subprocess.Popen(["shutdown", "/s", "/t", "60", "/c", "ProjectIQ: renders finished — shutting down in 1 "
                                                             "minute. Run 'shutdown /a' to cancel."],
                         creationflags=_NO_WINDOW)
    else:
        subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], creationflags=_NO_WINDOW)
