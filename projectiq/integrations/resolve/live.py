"""Talking to a running DaVinci Resolve (19, 20, 21) through its scripting API. Connecting from another app needs
DaVinci Resolve Studio with Preferences › System › General › External scripting using: Local.
Everything here fails soft: no Resolve → None, and why_not_connected() says why."""
from __future__ import annotations

import os
import sys
import time

_cache = {"resolve": None, "at": 0.0, "failed_at": 0.0, "mod": None}
_load_lock = __import__("threading").Lock()

# Background checks ("what is Resolve doing?") never load Resolve's scripting library inside ProjectIQ: that
# library can crash the whole process (an access violation, seen with Resolve open). They run it in a short-lived
# helper process instead (ProjectIQ.exe --resolve-task-cli), so a crash there costs one answer, not the app.
HELPER_ENV = "PROJECTIQ_RESOLVE_HELPER"
HELPER_EVERY = 15.0          # ask at most this often
HELPER_TIMEOUT = 12.0
HELPER_BACKOFF = 300.0       # after the helper crashes or hangs, leave Resolve alone for 5 minutes
_helper = {"at": 0.0, "value": (None, None), "backoff_until": 0.0}
_helper_lock = __import__("threading").Lock()


def _lib_candidates() -> list[str]:
    """Where Resolve keeps its scripting library (fusionscript), newest-first guesses plus the detected install."""
    out = []
    if os.environ.get("RESOLVE_SCRIPT_LIB"):
        out.append(os.environ["RESOLVE_SCRIPT_LIB"])
    if sys.platform == "win32":
        try:
            from ...core.apps import detect_apps
            exe = detect_apps()["resolve"]["path"]
            if exe:
                out.append(os.path.join(os.path.dirname(exe), "fusionscript.dll"))
        except Exception:
            pass
        for var in ("PROGRAMFILES", "PROGRAMW6432"):
            out.append(os.path.join(os.environ.get(var, r"C:\Program Files"), "Blackmagic Design",
                                    "DaVinci Resolve", "fusionscript.dll"))
    elif sys.platform == "darwin":
        out.append("/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so")
    else:
        out += ["/opt/resolve/libs/Fusion/fusionscript.so", "/home/resolve/libs/Fusion/fusionscript.so"]
    seen, uniq = set(), []
    for p in out:
        if p and p.lower() not in seen:
            seen.add(p.lower())
            uniq.append(p)
    return uniq


def _load_fusionscript():
    """Resolve 19, 20 and 21 all ship the same scripting library. Their DaVinciResolveScript.py helper imports the
    old `imp` module, which no longer exists in Python 3.12 — so the library is loaded directly instead."""
    import importlib.machinery
    import importlib.util
    with _load_lock:                        # never two loads at once (that is what crashed)
        if _cache["mod"] is not None:
            return _cache["mod"]
        mod = _load_fusionscript_once(importlib)
        _cache["mod"] = mod
        return mod


def _load_fusionscript_once(importlib):
    for lib in _lib_candidates():
        if not os.path.exists(lib):
            continue
        if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(os.path.dirname(lib))     # its own DLLs sit next to it
            except OSError:
                pass
        try:
            loader = importlib.machinery.ExtensionFileLoader("fusionscript", lib)
            spec = importlib.util.spec_from_file_location("fusionscript", lib, loader=loader)
            mod = importlib.util.module_from_spec(spec)
            loader.exec_module(mod)
            return mod
        except Exception:
            continue
    return None


def resolve_running() -> bool:
    try:
        import psutil
        return any((p.info.get("name") or "").lower() in ("resolve.exe", "resolve")
                   for p in psutil.process_iter(["name"]))
    except Exception:
        return False


def why_not_connected() -> str:
    """A clear reason when ProjectIQ can't talk to Resolve."""
    if not resolve_running():
        return "DaVinci Resolve isn't open."
    if not any(os.path.exists(lib) for lib in _lib_candidates()):
        return ("DaVinci Resolve's scripting library wasn't found — reinstall Resolve or set its location in "
                "Settings › Apps.")
    return ("DaVinci Resolve is open but doesn't accept outside connections (that needs Resolve Studio with "
            "Preferences › System › General › External scripting using set to Local). In any edition you can "
            "choose Workspace › Scripts › Send to ProjectIQ inside Resolve instead.")


def connect(retry_after: float = 60.0):
    """The Resolve scripting object, cached. After a failed attempt it waits `retry_after` seconds before trying
    again so polling never slows the app down."""
    now = time.time()
    r = _cache["resolve"]
    if r is not None:
        try:
            r.GetVersionString()
            return r
        except Exception:
            _cache["resolve"] = None
    if now - _cache["failed_at"] < retry_after:
        return None
    r = None
    try:
        mod = _load_fusionscript()
        if mod is not None:
            r = mod.scriptapp("Resolve")
    except Exception:
        r = None
    if r is None:
        _cache["failed_at"] = now
        return None
    _cache["resolve"], _cache["at"] = r, now
    return r


def version() -> str | None:
    r = connect()
    try:
        return r.GetVersionString() if r else None
    except Exception:
        return None


PAGE_TASKS = {"media": "Media", "cut": "Cut", "edit": "Edit", "fusion": "Fusion", "color": "Color",
              "fairlight": "Fairlight", "deliver": "Deliver"}


def _self_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable]
    from pathlib import Path
    return [sys.executable, str(Path(__file__).resolve().parents[3] / "main.py")]


def current_task() -> tuple[str | None, str | None]:
    """(task, detail) — the Resolve page in use, or Rendering while a render is running. Asked through the helper
    process (see HELPER_ENV); inside the helper itself it talks to Resolve directly."""
    if os.environ.get(HELPER_ENV) == "1":
        return _current_task_here()
    if not resolve_running():
        return None, None
    now = time.time()
    if now < _helper["backoff_until"] or now - _helper["at"] < HELPER_EVERY:
        return _helper["value"]
    if not _helper_lock.acquire(blocking=False):      # another thread is already asking
        return _helper["value"]
    try:
        import json
        import subprocess
        import tempfile
        fd, out = tempfile.mkstemp(prefix="piq_resolve_", suffix=".json")
        os.close(fd)
        env = dict(os.environ, **{HELPER_ENV: "1"})
        flags = 0x08000000 if sys.platform == "win32" else 0          # CREATE_NO_WINDOW
        value, ok = (None, None), False
        try:
            p = subprocess.run(_self_command() + ["--resolve-task-cli", "--out", out], env=env,
                               timeout=HELPER_TIMEOUT, creationflags=flags,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if p.returncode == 0:
                with open(out, encoding="utf-8") as f:
                    d = json.load(f)
                value, ok = (d.get("task"), d.get("detail")), bool(d.get("ok"))
        except Exception:
            ok = False
        finally:
            try:
                os.remove(out)
            except OSError:
                pass
        _helper["at"], _helper["value"] = time.time(), value
        if not ok:
            _helper["backoff_until"] = time.time() + HELPER_BACKOFF
        return value
    finally:
        _helper_lock.release()


def _current_task_here() -> tuple[str | None, str | None]:
    r = connect()
    if r is None:
        return None, None
    try:
        proj = r.GetProjectManager().GetCurrentProject()
        if proj is not None and proj.IsRenderingInProgress():
            return "Rendering", proj.GetName()
        page = (r.GetCurrentPage() or "").lower()
        tl = proj.GetCurrentTimeline() if proj is not None else None
        return PAGE_TASKS.get(page), (tl.GetName() if tl is not None else None)
    except Exception:
        return None, None


def project_name() -> str | None:
    r = connect()
    try:
        proj = r.GetProjectManager().GetCurrentProject() if r else None
        return proj.GetName() if proj else None
    except Exception:
        return None


# ------------------------------------------------------------------ render queue
def timelines() -> list[str]:
    r = connect(retry_after=0)
    try:
        proj = r.GetProjectManager().GetCurrentProject()
        return [proj.GetTimelineByIndex(i).GetName() for i in range(1, proj.GetTimelineCount() + 1)]
    except Exception:
        return []


def render_presets() -> list[str]:
    r = connect(retry_after=0)
    try:
        proj = r.GetProjectManager().GetCurrentProject()
        ps = proj.GetRenderPresetList() or []
        return [p if isinstance(p, str) else str(p) for p in (ps.values() if isinstance(ps, dict) else ps)]
    except Exception:
        return []


def render_timeline(project: str, timeline: str | None, preset: str | None, out_dir: str | None,
                    progress, cancel=None) -> dict:
    """Render a timeline of the project open in Resolve with a render preset, reporting progress until it ends."""
    r = connect(retry_after=0)
    if r is None:
        return {"ok": False, "message": why_not_connected()}
    try:
        pm = r.GetProjectManager()
        proj = pm.GetCurrentProject()
        if proj is None or (project and proj.GetName() != project):
            if not project or not pm.LoadProject(project):
                return {"ok": False, "message": f"Open the project “{project}” in DaVinci Resolve first."}
            proj = pm.GetCurrentProject()
        if timeline:
            tl = next((proj.GetTimelineByIndex(i) for i in range(1, proj.GetTimelineCount() + 1)
                       if proj.GetTimelineByIndex(i).GetName() == timeline), None)
            if tl is None:
                return {"ok": False, "message": f"The timeline “{timeline}” isn't in this project any more."}
            proj.SetCurrentTimeline(tl)
        if preset and not proj.LoadRenderPreset(preset):
            return {"ok": False, "message": f"The render preset “{preset}” wasn't found in Resolve."}
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
            proj.SetRenderSettings({"TargetDir": out_dir})
        jid = proj.AddRenderJob()
        if not jid:
            return {"ok": False, "message": "Resolve didn't accept the render job (check the Deliver page settings)."}
        if not proj.StartRendering([jid], False):
            return {"ok": False, "message": "Resolve couldn't start rendering."}
        while True:
            if cancel is not None and cancel.is_set():
                proj.StopRendering()
                return {"ok": False, "cancelled": True}
            st = proj.GetRenderJobStatus(jid) or {}
            pct = float(st.get("CompletionPercentage") or 0)
            left = st.get("EstimatedTimeRemainingInMs")
            text = f"{pct:.0f}%" + (f" · about {int(left) // 60000} min left" if left else "")
            progress(pct, text)
            status = str(st.get("JobStatus", ""))
            if status in ("Complete", "Failed", "Cancelled") or (not proj.IsRenderingInProgress() and pct >= 100):
                job = next((j for j in (proj.GetRenderJobList() or []) if j.get("JobId") == jid), {})
                out = os.path.join(job.get("TargetDir", ""), job.get("OutputFilename", "")) if job else None
                ok = status == "Complete" or (pct >= 100 and status not in ("Failed", "Cancelled"))
                return {"ok": ok, "output": out, "message": "" if ok else st.get("Error") or status}
            time.sleep(1.0)
    except Exception as exc:
        return {"ok": False, "message": f"Resolve: {exc}"}
