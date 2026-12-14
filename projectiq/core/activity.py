"""Live work-session tracking for Blender, DaVinci Resolve and After Effects, and the statistic
pop-ups built on it ("scene.blend has been open for 2h 00m", "last saved 40 min ago", ...).

Detection is read-only: ProjectIQ looks at running process names, their window titles and the project file's
size and modified time. It never touches the project or talks to the application.
"""
from __future__ import annotations

import glob
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None

from . import livetask
from .db import Database, get_db

# process executable name (lower case) → app id
PROCESS_APPS = {
    "blender.exe": "blender", "blender": "blender",
    "resolve.exe": "resolve", "resolve": "resolve",
    "afterfx.exe": "aftereffects", "afterfx": "aftereffects",
    "unrealeditor.exe": "unreal", "unrealeditor": "unreal", "ue4editor.exe": "unreal",
    "after effects": "aftereffects", "adobe after effects": "aftereffects",       # macOS executable names
    "davinci resolve": "resolve",
}
APP_LABELS = {"blender": "Blender", "resolve": "DaVinci Resolve", "aftereffects": "After Effects",
              "unreal": "Unreal Engine"}
APP_EXTS = {"blender": (".blend",), "resolve": (".drp",), "aftereffects": (".aep", ".aepx"),
            "unreal": (".uproject",)}

POLL_SECONDS = 15
CONFIRM_POLLS = 2       # a project must be seen on this many polls in a row before a session (and pop-up) starts
RESUME_GAP = 600        # re-opening a project within 10 min continues quietly: no second "is open" pop-up
END_GRACE = 40          # a project must be missing this long before its session ends
SLEEP_GAP = 300         # longer gaps between polls (sleep, hibernate) split the session
IDLE_LIMIT = 300        # no keyboard/mouse input for this long → not "worked" time (watching playback or thinking
                        # for a few minutes still counts; walking away doesn't)

DEFAULTS = {
    "activity.tracking": True,
    "notify.session_start": True,
    "notify.session_end": True,
    "notify.milestone_minutes": 60,
    "notify.save_reminder_minutes": 30,
    "notify.memory": True,
    "notify.growth": True,
    "notify.disk": True,
    "notify.dnd": False,
}


def setting(db: Database, key: str):
    return db.get_setting(key, DEFAULTS.get(key))


# ======================================================================= formatting
def fmt_dur(seconds: float) -> str:
    s = int(max(0, seconds))
    if s < 60:
        return "under a minute"
    h, m = divmod(s // 60, 60)
    if h:
        return f"{h}h {m:02d}m"
    return f"{m} min"


def fmt_size(b: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if b < 1024 or unit == "GB":
            return f"{b:.0f} {unit}" if unit in ("B", "KB") else f"{b:.1f} {unit}"
        b /= 1024
    return f"{b:.1f} GB"


# ======================================================================= window titles
# Paths and names may contain spaces, brackets and parentheses ("Shot (v2).blend", "D:\Work (2024)\...").
_BRACKET_RE = {app: re.compile(r"\[([A-Za-z]:[\\/][^\[\]<>\"|?*]*?\.(?:%s))\]" % "|".join(
    e[1:] for e in exts), re.I) for app, exts in APP_EXTS.items()}
_PATH_RE = {app: re.compile(r"([A-Za-z]:[\\/][^<>\"|?*\[\]]*?\.(?:%s))(?=$|[\s\]*]|\)\s*$)" % "|".join(
    e[1:] for e in exts), re.I) for app, exts in APP_EXTS.items()}
_NAME_RE = {app: re.compile(r"([^\\/<>\"|?*\[\]]+?\.(?:%s))(?=$|[\s\]*])" % "|".join(
    e[1:] for e in exts), re.I) for app, exts in APP_EXTS.items()}
_DIR_RE = re.compile(r"([A-Za-z]:[\\/][^<>\"|?*\[\]]*[\\/])(?=\s|$|\])")


def parse_title(app: str, title: str) -> dict | None:
    """Pull the open project out of an application's main-window title.

    Returns {"name", "path" (or None), "unsaved" (True/False/None = unknown)} or None when the window
    doesn't name a project (splash screens, the Resolve project manager, an untitled Blender file)."""
    t = (title or "").strip()
    if not t:
        return None
    if app == "unreal":
        # "MyProject - Unreal Editor" (the project, or the open level in some versions); the .uproject path itself
        # comes from the editor's command line, which ProjectIQ checks first for Unreal
        m = re.match(r"^\*?\s*(.+?)\s+-\s+Unreal Editor", t)
        if not m:
            return None
        return {"name": m.group(1).strip(), "path": None, "unsaved": t.startswith("*") or None}
    if app == "resolve":
        m = re.match(r"^DaVinci Resolve(?: Studio)?(?:\s+[\d.]+)?\s+-\s+(.+)$", t)
        if not m:
            return None
        name = m.group(1).strip()
        if not name or name.lower() in ("project manager", "untitled project"):
            return None
        return {"name": name, "path": None, "unsaved": None}

    unsaved = bool(re.match(r"^\*", t) or re.search(r"Blender\*|\*\s*$|\*\s*\[|\(Unsaved\)|\s\*\s", t))
    pm = _BRACKET_RE[app].search(t) or _PATH_RE[app].search(t)
    if pm:
        path = pm.group(1).strip().lstrip("* ")
        return {"name": Path(path.replace("\\", "/")).name, "path": path, "unsaved": unsaved}
    nm = _NAME_RE[app].search(t)
    if not nm:
        return None
    name = nm.group(1).strip().lstrip("*").strip()
    for prefix in ("Adobe After Effects", "Blender"):  # "Adobe After Effects 2025 - comp.aep"
        if name.startswith(prefix):
            name = re.sub(r"^.*?\s-\s", "", name)
    if not name or name.lower().startswith(("untitled", "(unsaved)")):
        return None
    path = None
    dm = _DIR_RE.search(t)  # Blender 4.0: "*scene.blend [C:\Projects\Shot 01\] - Blender 4.0"
    if dm:
        path = dm.group(1) + name
    return {"name": name, "path": path, "unsaved": unsaved}


def _windows_titles() -> tuple[dict[int, list[str]], int | None, float | None]:
    """{pid: [visible window titles]}, foreground pid, seconds since the last keyboard/mouse input."""
    if sys.platform == "darwin":
        return {}, _mac_front_pid(), _mac_idle()       # macOS hides other apps' window titles; helpers tell instead
    if sys.platform != "win32":
        return {}, None, None
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    titles: dict[int, list[str]] = {}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                titles.setdefault(int(pid.value), []).append(buf.value)
        return True

    user32.EnumWindows(cb, 0)
    fg = None
    hwnd = user32.GetForegroundWindow()
    if hwnd:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        fg = int(pid.value)

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    idle = None
    if user32.GetLastInputInfo(ctypes.byref(lii)):
        idle = ((ctypes.windll.kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000.0
    return titles, fg, idle


def _mac_front_pid() -> int | None:
    """The frontmost app's process id, without any permission prompt (lsappinfo ships with macOS)."""
    import subprocess
    try:
        asn = subprocess.run(["/usr/bin/lsappinfo", "front"], capture_output=True, text=True, timeout=3).stdout.strip()
        out = subprocess.run(["/usr/bin/lsappinfo", "info", "-only", "pid", asn], capture_output=True, text=True,
                             timeout=3).stdout
        m = re.search(r"pid\"?\s*=\s*(\d+)", out)
        return int(m.group(1)) if m else None
    except (OSError, subprocess.SubprocessError):
        return None


def _mac_idle() -> float | None:
    """Seconds since the last keyboard/mouse input (IOKit's HIDIdleTime; no permission needed)."""
    import subprocess
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True,
                             timeout=3).stdout
        m = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', out)
        return int(m.group(1)) / 1e9 if m else None
    except (OSError, subprocess.SubprocessError):
        return None


def _blender_config_root() -> Path:
    if sys.platform == "darwin" and not os.environ.get("APPDATA"):
        return Path.home() / "Library" / "Application Support" / "Blender"
    return Path(os.environ.get("APPDATA", "")) / "Blender Foundation" / "Blender"


def _blender_recent_files() -> list[str]:
    root = _blender_config_root()
    out: list[str] = []
    for f in sorted(glob.glob(str(root / "*" / "config" / "recent-files.txt")), reverse=True):
        try:
            out += [ln.strip() for ln in Path(f).read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
        except OSError:
            pass
    return out


def _ae_recent_project() -> str | None:
    """After Effects 2024+ no longer shows the open project in its window title, so the best available signal is
    the top of AE's own recent-projects list (written to its preferences when a project is opened or saved)."""
    root = (Path.home() / "Library" / "Preferences" / "Adobe" / "After Effects"
            if sys.platform == "darwin" and not os.environ.get("APPDATA")
            else Path(os.environ.get("APPDATA", "")) / "Adobe" / "After Effects")
    files = sorted(glob.glob(str(root / "*" / "Adobe After Effects*Prefs*.txt")),
                   key=lambda f: [int(n) for n in re.findall(r"\d+", Path(f).parent.name)] or [0], reverse=True)
    for f in files:
        try:
            text = Path(f).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        hits = sorted((int(m.group(1)), m.group(2)) for m in re.finditer(
            r'"[^"\n]*MRU[^"\n]*#\s*(\d+)[^"\n]*"\s*=\s*"([^"\n]+?\.aepx?)"', text, re.I))
        for _, p in hits:
            p = p.replace("\\\\", "\\")
            if os.path.exists(p):
                return p
    return None


def resolve_path(app: str, name: str, db: Database | None = None, recent: list[str] | None = None) -> str | None:
    """Find the full path for a project known only by its file name: ProjectIQ's own project list first,
    then Blender's recent-files list."""
    db = db or get_db()
    stem = Path(name).stem
    for row in db.query("SELECT path FROM projects WHERE app=? AND (name=? OR name=?) "
                        "ORDER BY COALESCE(last_opened, added_at) DESC", (app, stem, name)):
        p = row["path"]
        if (Path(p).name.lower() == name.lower() or (app == "unreal" and Path(p).stem.lower() == stem.lower())) \
                and os.path.exists(p):
            return p
    if app == "blender":
        for p in (recent if recent is not None else _blender_recent_files()):
            if Path(p.replace("\\", "/")).name.lower() == name.lower() and os.path.exists(p):
                return p
    return None


def raw_titles() -> list[dict]:
    """Window titles of every running Blender / Resolve / After Effects process (diagnostics)."""
    if psutil is None:
        return []
    titles, _fg, _idle = _windows_titles()
    out = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            app = PROCESS_APPS.get((p.info.get("name") or "").lower())
        except (psutil.Error, OSError):
            continue
        if app:
            out.append({"app": app, "pid": p.info["pid"], "titles": titles.get(p.info["pid"], []),
                        "parsed": [parse_title(app, t) for t in titles.get(p.info["pid"], [])]})
    return out


def _headless(app: str, cmd: list[str]) -> bool:
    """Background processes (ProjectIQ's own analysis / optimise / preview runs, render farms, aerender...)
    have no window and nobody is working in them."""
    low = [c.lower() for c in cmd[1:]]
    if app == "blender":
        return any(c in ("-b", "--background", "--python-exit-code") for c in low) or \
            any(c.startswith("--background") for c in low)
    if app == "resolve":
        return "-nogui" in low or "--nogui" in low
    return False


def _ours(p) -> bool:
    """True for processes started by ProjectIQ itself (its parent chain reaches this process)."""
    me = os.getpid()
    try:
        for parent in p.parents()[:4]:
            if parent.pid == me:
                return True
    except (Exception,):
        pass
    return False


def scan_open_projects(db: Database | None = None, tracking: bool = True) -> dict:
    """Snapshot of every Blender / Resolve / After Effects project that is open right now.

    {"items": [{app, name, path, unsaved, pid, rss, foreground}], "idle": seconds or None,
     "ram_total": bytes}. Safe to call from a worker thread.

    tracking=True (the activity monitor) only reports projects that are really open, so no pop-up fires for
    an app sitting on its splash screen. tracking=False (the Analyse buttons) also reports the app itself,
    so the user can be told "save it first", and trusts After Effects' recent list however old."""
    db = db or get_db()
    snap = {"items": [], "idle": None, "ram_total": psutil.virtual_memory().total if psutil else 0}
    if psutil is None:
        return snap
    procs = []
    for p in psutil.process_iter(["name"]):  # names only: cheap; details just for the three apps
        try:
            app = PROCESS_APPS.get((p.info.get("name") or "").lower())
            if app:
                try:
                    cmd = p.cmdline()
                except (psutil.Error, OSError):
                    cmd = []
                if _headless(app, cmd):
                    continue
                # Apps ProjectIQ opened for the user ("Open in Blender") are real work sessions; only ProjectIQ's
                # own windowless helper runs are skipped (checked below once window titles are known).
                procs.append((p.pid, app, cmd, p.memory_info().rss, _ours(p)))
        except (psutil.Error, OSError):
            continue
    if not procs:
        return snap
    titles, fg, idle = _windows_titles()
    snap["idle"] = idle
    recent = None
    seen = set()
    for pid, app, cmd, rss, ours in procs:
        if ours and sys.platform == "win32" and not any(t.strip() for t in titles.get(pid, [])):
            continue
        found = None
        if app == "unreal":                       # the editor is always started with the .uproject path
            for arg in cmd[1:]:
                if arg.lower().endswith(".uproject") and os.path.exists(arg):
                    found = {"name": Path(arg).name, "path": arg,
                             "unsaved": next((r["unsaved"] for r in (parse_title(app, t) for t in titles.get(pid, []))
                                              if r), None), "basis": "command line"}
                    break
        for t in ([] if found else titles.get(pid, [])):
            found = parse_title(app, t)
            if found:
                found["basis"] = "title"
                break
        if not found:  # opened from the command line or by double-clicking the file
            for arg in cmd[1:]:
                if Path(arg).suffix.lower() in APP_EXTS[app] and os.path.exists(arg):
                    found = {"name": Path(arg).name, "path": arg, "unsaved": None, "basis": "command line"}
                    break
        # the helper inside the app knows the open file exactly (AE 2024+ hides it from window titles)
        # and what's being done inside the app (modelling, Color page, Sequencer…) — see livetask.py
        hb = livetask.heartbeat(app, pid)
        if hb and hb.get("file") and os.path.exists(str(hb["file"])) and (
                not found or not found.get("path") or found.get("basis") in ("estimate", "app")):
            found = {"name": Path(hb["file"]).name, "path": str(hb["file"]),
                     "unsaved": bool(hb.get("dirty")) if hb.get("dirty") is not None else None, "basis": "plugin"}
        if not found and app == "aftereffects":
            visible = [t for t in titles.get(pid, []) if t.strip()]
            mru = _ae_recent_project() if any("after effects" in t.lower() for t in visible) else None
            # AE 2024+ hides the project name; only trust the recent list if that file was touched lately
            st = _file_stat(mru)
            if mru and st and (not tracking or time.time() - st[1] < 12 * 3600):
                found = {"name": Path(mru).name, "path": mru, "unsaved": None, "basis": "estimate"}
        if not found:
            visible = [t for t in titles.get(pid, []) if t.strip()]
            if tracking or not visible or any("project manager" in t.lower() for t in visible):
                continue  # no project open (splash, home screen, project manager, untitled file): nothing to track
            found = {"name": APP_LABELS[app], "path": None, "unsaved": None, "basis": "app"}
        if found is not None:
            task, detail = (hb or {}).get("task"), (hb or {}).get("detail")
            if not task and app == "resolve":
                try:
                    from ..integrations.resolve.live import current_task
                    task, detail = current_task()
                except Exception:
                    task = None
            if not task and fg == pid:
                task = next((x for x in (livetask.from_title(app, t) for t in titles.get(pid, [])) if x), None)
            found["task"], found["task_detail"] = task, detail
        if found["path"] and not os.path.exists(found["path"]):
            found["path"] = None
        if not found["path"] and app != "resolve":
            if app == "blender" and recent is None:
                recent = _blender_recent_files()
            found["path"] = resolve_path(app, found["name"], db, recent)
        k = project_key(app, found["name"], found["path"])
        if k in seen:
            continue
        seen.add(k)
        snap["items"].append({"app": app, "pid": pid, "rss": rss, "foreground": fg == pid, **found})
    return snap


def project_key(app: str, name: str, path: str | None) -> str:
    return os.path.normcase(os.path.normpath(path)) if path else f"{app}:{name.lower()}"


# ======================================================================= notices
@dataclass
class Notice:
    kind: str                 # session_start, milestone, save, session_end, memory, growth, disk
    title: str
    body: str
    app: str = ""
    key: str = ""
    path: str | None = None
    action: str = ""          # "analyse" | "activity" | ""
    level: str = "info"       # info | good | warning | critical
    created_at: float = field(default_factory=time.time)


def _file_stat(path: str | None):
    if not path:
        return None
    try:
        st = os.stat(path)
        return st.st_size, st.st_mtime
    except OSError:
        return None


def _disk_free(path: str | None):
    if not path or psutil is None:
        return None
    try:
        u = psutil.disk_usage(os.path.dirname(path) or path)
        return u.free, u.total
    except Exception:
        return None


class ActivityTracker:
    """Turns successive snapshots into work sessions (stored in the database) and statistic notices."""

    def __init__(self, db: Database | None = None):
        self.db = db or get_db()
        self.live: dict[str, dict] = {}
        self.pending: dict[str, int] = {}   # key → consecutive polls seen, before a session starts
        self.to_backup: list[str] = []      # project files saved (or just opened) since the last drain
        self.last_poll: float | None = None
        # sessions left open by a crash or shutdown end where they were last seen
        self.db.execute("UPDATE work_sessions SET ended_at=last_seen WHERE ended_at IS NULL")

    # ---------------------------------------------------------------- stats
    def totals(self, key: str, exclude_id: int | None = None) -> dict:
        """seconds = time worked on it (in front and in use, or rendering); open = time the project was open."""
        row = self.db.one("SELECT COUNT(*) AS n, COALESCE(SUM(last_seen-started_at),0) AS secs, "
                          "COALESCE(SUM(active_seconds),0) AS active FROM work_sessions WHERE project_key=? AND id<>?",
                          (key, exclude_id or -1))
        return {"sessions": int(row["n"]), "seconds": float(row["active"]), "active": float(row["active"]),
                "open": float(row["secs"])}

    def _live_seconds(self, now: float) -> float:
        return sum(now - s["started"] for s in self.live.values())

    # ---------------------------------------------------------------- polling
    def poll(self, snap: dict, now: float | None = None) -> list[Notice]:
        now = time.time() if now is None else now
        db = self.db
        notices: list[Notice] = []
        gap = (now - self.last_poll) if self.last_poll is not None else 0.0
        self.last_poll = now
        if gap > SLEEP_GAP:  # the PC slept: close everything at the last time it was seen
            for k in list(self.live):
                self._end(k, notify=False)
        idle = snap.get("idle")
        current = {}
        for it in snap.get("items", []):
            current[project_key(it["app"], it["name"], it.get("path"))] = it

        self.pending = {k: n for k, n in self.pending.items() if k in current}
        for k, it in current.items():
            s = self.live.get(k)
            if s is None:
                seen = self.pending.get(k, 0) + 1
                if seen < CONFIRM_POLLS:
                    self.pending[k] = seen
                    continue
                self.pending.pop(k, None)
                recent = self.db.one("SELECT MAX(ended_at) AS t FROM work_sessions WHERE project_key=?", (k,))
                resumed = bool(recent and recent["t"] and now - float(recent["t"]) < RESUME_GAP)
                s = self._start(k, it, now)
                if s["path"] and not resumed:
                    self.to_backup.append(s["path"])      # the project as it was when opened
                if setting(db, "notify.session_start") and not resumed and it.get("basis") != "estimate":
                    notices.append(self._start_notice(s))
                continue
            dt = max(0.0, now - s["last_seen"])
            s["last_seen"] = now
            s["missing_since"] = None
            s["unsaved"] = it.get("unsaved")
            s["rss"] = it.get("rss", 0)
            engaged = bool(it.get("foreground") and (idle is None or idle < IDLE_LIMIT))
            task = it.get("task")
            if engaged or task == "Rendering":    # a render running is work on the project, even unattended
                s["active"] += dt
            if engaged:
                s["active_since_save"] += dt
            s["task"], s["task_detail"] = task, it.get("task_detail")
            # time per activity inside the app: active editing only, except renders, which count while they run
            if task and dt > 0 and (engaged or task == "Rendering"):
                s["tasks"][task] = s["tasks"].get(task, 0.0) + dt
                day = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
                db.execute("INSERT INTO work_tasks(session_id, app, project_key, task, seconds, day) "
                           "VALUES(?,?,?,?,?,?) ON CONFLICT(session_id, task, day) DO UPDATE SET "
                           "seconds = seconds + excluded.seconds", (s["id"], s["app"], k, task, dt, day))
            st = _file_stat(s["path"])
            if st:
                size, mtime = st
                if s["mtime"] is not None and mtime > s["mtime"] + 0.5:
                    s["saves"] += 1
                    self.to_backup.append(s["path"])
                    s["active_since_save"] = 0.0
                    s["last_save_nag"] = None
                s["size"], s["mtime"] = size, mtime
            db.execute("UPDATE work_sessions SET last_seen=?, active_seconds=?, saves=? WHERE id=?",
                       (now, s["active"], s["saves"], s["id"]))
            notices += self._rules(s, snap, now)

        for k in list(self.live):
            if k in current:
                continue
            s = self.live[k]
            if now - s["last_seen"] >= END_GRACE:
                n = self._end(k, notify=bool(setting(db, "notify.session_end")))
                if n:
                    notices.append(n)
        for n in notices:
            n.created_at = now
        if setting(db, "notify.dnd"):
            return []
        return notices

    def drain_backups(self) -> list[str]:
        out, self.to_backup = list(dict.fromkeys(self.to_backup)), []
        return out

    def _start(self, k: str, it: dict, now: float) -> dict:
        st = _file_stat(it.get("path"))
        cur = self.db.execute(
            "INSERT INTO work_sessions(app, name, path, project_key, started_at, last_seen) VALUES(?,?,?,?,?,?)",
            (it["app"], it["name"], it.get("path"), k, now, now))
        s = {"id": int(cur.lastrowid), "key": k, "app": it["app"], "name": it["name"], "path": it.get("path"),
             "started": now, "last_seen": now, "missing_since": None, "active": 0.0, "active_since_save": 0.0,
             "saves": 0, "unsaved": it.get("unsaved"), "rss": it.get("rss", 0),
             "size": st[0] if st else None, "start_size": st[0] if st else None, "mtime": st[1] if st else None,
             "milestones": 0, "last_save_nag": None, "flags": set(), "basis": it.get("basis", "title"),
             "tasks": {}, "task": it.get("task"), "task_detail": it.get("task_detail")}
        self.live[k] = s
        return s

    def _end(self, k: str, notify: bool) -> Notice | None:
        s = self.live.pop(k)
        self.db.execute("UPDATE work_sessions SET ended_at=last_seen, active_seconds=?, saves=? WHERE id=?",
                        (s["active"], s["saves"], s["id"]))
        dur = s["last_seen"] - s["started"]
        if not notify or dur < 300 or s.get("basis") == "estimate":
            return None
        tot = self.totals(k)
        today = today_seconds(self.db, s["last_seen"])
        bits = [f"Worked {fmt_dur(s['active'])}" if s["active"] >= 60 else "Worked under a minute",
                f"open {fmt_dur(dur)}"]
        if s["saves"]:
            bits.append(f"{s['saves']} save{'s' if s['saves'] != 1 else ''}")
        body = " · ".join(bits) + f"\nWorked on this project: {fmt_dur(tot['seconds'])} over {tot['sessions']} " \
                                  f"session{'s' if tot['sessions'] != 1 else ''} · worked today {fmt_dur(today)}"
        return Notice("session_end", f"{s['name']} closed", body, s["app"], k, s["path"], "activity", "good")

    def _start_notice(self, s: dict) -> Notice:
        tot = self.totals(s["key"], exclude_id=s["id"])
        app = APP_LABELS.get(s["app"], s["app"])
        if s.get("basis") == "app":
            body = (f"Timing {app}. It isn't showing the project's name (for example in full-screen mode), so time "
                    f"is counted for the app.")
            if tot["sessions"]:
                body += f" {fmt_dur(tot['seconds'])} in {app} so far."
            return Notice("session_start", f"{app} is open", body, s["app"], s["key"], None, "activity", "info")
        if tot["sessions"]:
            body = f"You've worked {fmt_dur(tot['seconds'])} on it across {tot['sessions']} " \
                   f"session{'s' if tot['sessions'] != 1 else ''}."
            last = self.db.one("SELECT MAX(last_seen) AS t FROM work_sessions WHERE project_key=? AND id<>?",
                               (s["key"], s["id"]))
            if last and last["t"]:
                body += f" Last worked on {_when(last['t'], s['started'])}."
        else:
            body = "First session ProjectIQ has seen — timing starts now."
        level, action = "info", "activity"
        if s.get("basis") == "estimate":
            body += " (Project taken from After Effects' recent list — AE 2024+ hides it from other apps.)"
        if s["path"]:
            row = self.db.one("SELECT last_health FROM projects WHERE path=?", (s["path"],))
            if row and row["last_health"] is not None:
                h = int(row["last_health"])
                body += f"\nLast health score: {h}/100."
                if h < 60:
                    body += " Worth fixing before you go further."
                    level = "warning"
                action = "analyse"
            if s["size"]:
                body += f" File size {fmt_size(s['size'])}."
        return Notice("session_start", f"{app} · {s['name']}", body, s["app"], s["key"], s["path"], action, level)

    def _rules(self, s: dict, snap: dict, now: float) -> list[Notice]:
        db = self.db
        out: list[Notice] = []
        dur = now - s["started"]
        name, app, k = s["name"], s["app"], s["key"]

        every = int(setting(db, "notify.milestone_minutes") or 0)
        worked = s["active"]                 # milestones count real work, not a project left open in the background
        if every > 0 and worked >= (s["milestones"] + 1) * every * 60:
            s["milestones"] = int(worked // (every * 60))
            tot = self.totals(k, exclude_id=s["id"])
            body = f"Worked {fmt_dur(worked)} this session (open {fmt_dur(dur)})"
            body += f"\nWorked today {fmt_dur(today_seconds(db, now))} · all-time on this project " \
                    f"{fmt_dur(tot['seconds'] + worked)}"
            if worked >= 3 * 3600:
                body += "\nA short break helps — your work will be right here."
            out.append(Notice("milestone", f"{name} — {fmt_dur(worked)} of work and counting", body, app, k,
                              s["path"], "activity", "info"))

        save_min = int(setting(db, "notify.save_reminder_minutes") or 0)
        if save_min > 0 and s["path"] and s["unsaved"] is not False and app != "resolve" and s["mtime"]:
            since = now - s["mtime"]
            due = s["active_since_save"] >= save_min * 60 and since >= save_min * 60
            if due and (s["last_save_nag"] is None or now - s["last_save_nag"] >= save_min * 60):
                s["last_save_nag"] = now
                out.append(Notice("save", f"Last saved {fmt_dur(since)} ago",
                                  f"{name} has {fmt_dur(s['active_since_save'])} of active work since its last save. "
                                  f"Press Ctrl+S in {APP_LABELS.get(app, app)} to keep it safe.",
                                  app, k, s["path"], "", "warning"))

        if setting(db, "notify.memory") and snap.get("ram_total") and s["rss"]:
            frac = s["rss"] / snap["ram_total"]
            for lim, lvl in ((0.9, "critical"), (0.7, "warning")):
                tag = f"mem{lim}"
                if frac >= lim and tag not in s["flags"]:
                    s["flags"].update({"mem0.7", tag})
                    out.append(Notice("memory", f"{APP_LABELS.get(app, app)} is using {frac:.0%} of your RAM",
                                      f"{fmt_size(s['rss'])} of {fmt_size(snap['ram_total'])} while {name} is open. "
                                      f"Close other apps or analyse the project for memory-heavy settings.",
                                      app, k, s["path"], "analyse" if s["path"] else "", lvl))
                    break

        if setting(db, "notify.growth") and s["size"] and s["start_size"] and "growth" not in s["flags"]:
            grew = s["size"] - s["start_size"]
            if grew >= 50 * 1024 ** 2 and s["size"] >= s["start_size"] * 1.5:
                s["flags"].add("growth")
                out.append(Notice("growth", f"{name} grew {s['size'] / s['start_size'] - 1:.0%} this session",
                                  f"{fmt_size(s['start_size'])} → {fmt_size(s['size'])}. Re-analyse to see what's "
                                  f"taking the space (packed images, caches, high-poly meshes).",
                                  app, k, s["path"], "analyse", "warning"))

        if setting(db, "notify.disk") and s["path"] and "disk" not in s["flags"]:
            d = _disk_free(s["path"])
            if d and d[1] and (d[0] < 10 * 1024 ** 3 or d[0] / d[1] < 0.08):
                s["flags"].add("disk")
                drive = os.path.splitdrive(s["path"])[0] or os.path.dirname(s["path"])
                out.append(Notice("disk", f"Only {fmt_size(d[0])} free on {drive}",
                                  f"{name} lives on a nearly full drive. Saves, autosaves and render caches can fail "
                                  f"when it runs out.", app, k, s["path"], "", "critical"))
        return out

    def stop(self):
        for k in list(self.live):
            self._end(k, notify=False)


def _when(t: float, now: float) -> str:
    d0 = datetime.fromtimestamp(now).date()
    d = datetime.fromtimestamp(t).date()
    if d == d0:
        return "earlier today"
    if d == d0 - timedelta(days=1):
        return "yesterday"
    days = (d0 - d).days
    return f"{days} days ago" if days < 14 else datetime.fromtimestamp(t).strftime("%d %b %Y")


# ======================================================================= aggregates for the Activity page
def _day_start(t: float) -> float:
    d = datetime.fromtimestamp(t)
    return datetime(d.year, d.month, d.day).timestamp()


def _sessions_in(db: Database, a: float, b: float, key: str | None = None) -> list:
    q = "SELECT started_at, last_seen, active_seconds FROM work_sessions WHERE last_seen > ? AND started_at < ?"
    params: list = [a, b]
    if key:
        q += " AND project_key=?"
        params.append(key)
    return list(db.query(q, params))


def seconds_between(db: Database, a: float, b: float, key: str | None = None) -> float:
    """Time worked between a and b: each session's worked time, shared out over the part of it inside [a, b]."""
    total = 0.0
    for r in _sessions_in(db, a, b, key):
        s, e, act = float(r["started_at"]), float(r["last_seen"]), float(r["active_seconds"] or 0)
        if e <= s or act <= 0:
            continue
        total += min(act, e - s) * max(0.0, min(e, b) - max(s, a)) / (e - s)
    return total


def open_between(db: Database, a: float, b: float, key: str | None = None) -> float:
    """Time any project was open between a and b — overlapping sessions (two apps, two files) count once."""
    spans = sorted((max(float(r["started_at"]), a), min(float(r["last_seen"]), b))
                   for r in _sessions_in(db, a, b, key))
    total, cur_s, cur_e = 0.0, None, None
    for s, e in spans:
        if e <= s:
            continue
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                total += cur_e - cur_s
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    if cur_e is not None:
        total += cur_e - cur_s
    return total


def today_seconds(db: Database, now: float | None = None) -> float:
    now = time.time() if now is None else now
    return seconds_between(db, _day_start(now), now + 1)


def daily_totals(db: Database, days: int = 7, now: float | None = None) -> list[tuple[str, float]]:
    now = time.time() if now is None else now
    start = _day_start(now)
    out = []
    for i in range(days - 1, -1, -1):
        a = (datetime.fromtimestamp(start) - timedelta(days=i)).timestamp()
        b = (datetime.fromtimestamp(a) + timedelta(days=1)).timestamp()
        out.append((datetime.fromtimestamp(a).strftime("%a"), seconds_between(db, a, b)))
    return out


def project_summary(db: Database, since: float | None = None, limit: int = 50) -> list[dict]:
    q = ("SELECT project_key, app, name, MAX(path) AS path, COUNT(*) AS sessions, "
         "SUM(active_seconds) AS seconds, SUM(last_seen-started_at) AS open, SUM(active_seconds) AS active, "
         "SUM(saves) AS saves, "
         "MAX(last_seen) AS last FROM work_sessions")
    params: list = []
    if since:
        q += " WHERE last_seen > ?"
        params.append(since)
    q += " GROUP BY project_key ORDER BY seconds DESC LIMIT ?"
    params.append(limit)
    return [dict(r) for r in db.query(q, params)]


def task_breakdown(db: Database, key: str | None = None, since: float | None = None,
                   app: str | None = None) -> list[dict]:
    """Time per activity inside the apps (Modelling, Color page, Sequencer…), largest first."""
    q = "SELECT app, task, SUM(seconds) AS seconds FROM work_tasks WHERE 1=1"
    params: list = []
    if key:
        q += " AND project_key=?"
        params.append(key)
    if app:
        q += " AND app=?"
        params.append(app)
    if since:
        q += " AND day >= ?"
        params.append(datetime.fromtimestamp(since).strftime("%Y-%m-%d"))
    q += " GROUP BY app, task HAVING SUM(seconds) > 0 ORDER BY SUM(seconds) DESC"
    return [dict(r) for r in db.query(q, params)]


def week_stats(db: Database, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    week_ago = now - 7 * 86400
    row = db.one("SELECT COUNT(*) AS n, COALESCE(SUM(active_seconds),0) AS active FROM work_sessions "
                 "WHERE last_seen > ?", (week_ago,))
    top = project_summary(db, week_ago, 1)
    return {"seconds": seconds_between(db, week_ago, now + 1), "open": open_between(db, week_ago, now + 1),
            "sessions": int(row["n"]),
            "active": float(row["active"]), "top": top[0] if top else None}


# ======================================================================= notification history
def save_notice(db: Database, n: Notice) -> int:
    cur = db.execute("INSERT INTO notifications(created_at, kind, title, body, app, project_key, path, action, level) "
                     "VALUES(?,?,?,?,?,?,?,?,?)",
                     (n.created_at, n.kind, n.title, n.body, n.app, n.key, n.path, n.action, n.level))
    db.execute("DELETE FROM notifications WHERE id NOT IN (SELECT id FROM notifications ORDER BY id DESC LIMIT 300)")
    return int(cur.lastrowid)


def notices(db: Database, limit: int = 50) -> list[dict]:
    return [dict(r) for r in db.query("SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,))]


def unread_count(db: Database) -> int:
    return int(db.one("SELECT COUNT(*) AS n FROM notifications WHERE read=0")["n"])


def mark_all_read(db: Database) -> None:
    db.execute("UPDATE notifications SET read=1 WHERE read=0")


def clear_notices(db: Database) -> None:
    db.execute("DELETE FROM notifications")
