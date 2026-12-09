"""Talking to a running DaVinci Resolve through its scripting API (Resolve Studio with External scripting = Local,
or Resolve 19+ free for local scripts). Everything here fails soft: no Resolve → None."""
from __future__ import annotations

import os
import sys
import time

_cache = {"resolve": None, "at": 0.0, "failed_at": 0.0}


def _module_path() -> None:
    if sys.platform == "win32":
        mod = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
                           "Blackmagic Design", "DaVinci Resolve", "Support", "Developer", "Scripting", "Modules")
        if mod not in sys.path:
            sys.path.append(mod)
        lib = os.path.join(os.environ.get("PROGRAMFILES", r"C:\Program Files"), "Blackmagic Design",
                           "DaVinci Resolve", "fusionscript.dll")
        if os.path.exists(lib):
            os.environ.setdefault("RESOLVE_SCRIPT_LIB", lib)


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
    try:
        _module_path()
        import DaVinciResolveScript as dvr  # type: ignore
        r = dvr.scriptapp("Resolve")
    except Exception:
        r = None
    if r is None:
        _cache["failed_at"] = now
        return None
    _cache["resolve"], _cache["at"] = r, now
    return r


PAGE_TASKS = {"media": "Media", "cut": "Cut", "edit": "Edit", "fusion": "Fusion", "color": "Color",
              "fairlight": "Fairlight", "deliver": "Deliver"}


def current_task() -> tuple[str | None, str | None]:
    """(task, detail) — the Resolve page in use, or Rendering while a render is running."""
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
        return {"ok": False, "message": "DaVinci Resolve isn't running, or its scripting is off (Preferences › "
                                        "System › General › External scripting using: Local)."}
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
