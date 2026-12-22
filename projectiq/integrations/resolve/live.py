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


class NotConnected(RuntimeError):
    """Resolve isn't open, or doesn't let other programs in (the free version)."""


def _op_looks(chosen):
    from ...core.looks_apply import resolve_timelines_here
    return resolve_timelines_here(chosen)


def _op_analyse():
    from .analyze_drp import analyse_live_here
    return analyse_live_here()


def _op_export(folder):
    """The open project as a .drp file in `folder` (with its stills and LUTs)."""
    pm = connect(retry_after=0).GetProjectManager()
    name = pm.GetCurrentProject().GetName()
    pm.SaveProject()
    out = os.path.join(folder, "resolve-project.drp")
    if not pm.ExportProject(name, out, True) or not os.path.exists(out):
        raise RuntimeError("Resolve couldn't export the project.")
    return out


def _op_open(path):
    """'' when done, or what went wrong."""
    pm = connect(retry_after=0).GetProjectManager()
    if str(path).startswith("resolve://"):
        return "" if pm.LoadProject(path[len("resolve://"):]) else "load"
    if not pm.ImportProject(path):
        return "import"
    pm.LoadProject(os.path.splitext(os.path.basename(path))[0])
    return ""


def _op_page(page, refresh_luts=False):
    r = connect(retry_after=0)
    proj = r.GetProjectManager().GetCurrentProject()
    if refresh_luts and proj is not None:
        proj.RefreshLUTList()
    r.OpenPage(page)
    return True


OPS = {"looks": _op_looks, "analyse": _op_analyse, "export": _op_export, "open": _op_open, "page": _op_page}


def run_op(op: str, args: dict):
    """Inside the helper process: do one thing in the open Resolve."""
    if connect(retry_after=0) is None:
        raise NotConnected(why_not_connected())
    return OPS[op](**args)


def ask(op: str, args: dict | None = None, timeout: float = 120.0):
    """Do something in the open Resolve, in a helper process (see HELPER_ENV): if Resolve's library crashes, this
    raises NotConnected and ProjectIQ carries on."""
    if not resolve_running():
        raise NotConnected("DaVinci Resolve isn't open.")
    import json
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory(prefix="piq_resolve_") as td:
        inp, out = os.path.join(td, "in.json"), os.path.join(td, "out.json")
        with open(inp, "w", encoding="utf-8") as f:
            json.dump(args or {}, f)
        flags = 0x08000000 if sys.platform == "win32" else 0
        try:
            subprocess.run(_self_command() + ["--resolve-op-cli", op, "--args", inp, "--out", out],
                           env=dict(os.environ, **{HELPER_ENV: "1"}), timeout=timeout, creationflags=flags,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            with open(out, encoding="utf-8") as f:
                res = json.load(f)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            raise NotConnected(why_not_connected()) from exc
    if res.get("not_connected"):
        raise NotConnected(res.get("error") or why_not_connected())
    if not res.get("ok"):
        raise RuntimeError(res.get("error") or "DaVinci Resolve reported a problem.")
    return res.get("value")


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
