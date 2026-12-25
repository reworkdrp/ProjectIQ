"""Space Saver: finds the caches Blender, DaVinci Resolve, After Effects and Unreal Engine leave behind, shows what
each holds and how recently its project was used, and clears them safely.

Only places the apps rebuild on their own are offered as "safe": Blender simulation/fluid caches, Resolve render
cache and optimised media, After Effects disk and media caches, Unreal DerivedDataCache / Intermediate / crash logs.
Two kinds are offered but never ticked by default, because they are not rebuilt automatically: Blender's .blend1
backup copies and Resolve proxy media.

Every deletion is checked again just before it happens: the folder must still have a cache's name, must not be a
link, must not be a drive or home folder, and must not contain a project file (.blend, .drp, .aep, .uproject…). A
cache whose app is running is skipped, so nothing is pulled from under an open project.

Free: scan and clean by hand. Pro ("space_saver_pro"): automatic weekly cleanup of caches whose project hasn't been
used for N days, and a warning when a drive runs low on space.
"""
from __future__ import annotations

import os
import shutil
import stat
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from .db import get_db
from .licensing import get_license

PRO = "space_saver_pro"
Progress = Callable[[int, str], None]

PROJECT_EXTS = {".blend", ".drp", ".aep", ".aepx", ".uproject", ".prproj"}
APP_NAMES = {"blender": "Blender", "resolve": "DaVinci Resolve", "aftereffects": "After Effects",
             "unreal": "Unreal Engine"}
PROCESSES = {"blender": ("blender",), "resolve": ("resolve",), "aftereffects": ("afterfx", "after effects"),
             "unreal": ("unrealeditor", "ue4editor", "unrealeditor-cmd")}
SKIP_DIRS = {"windows", "program files", "program files (x86)", "programdata", "$recycle.bin", "system volume "
             "information", "node_modules", ".git", ".svn", "appdata", "library", "applications", "system", "private",
             "dev", "proc", "sys", "usr", "bin", "sbin", "etc", "var", "opt", "snap", ".cache", ".trash", "__pycache__"}

# kind → (app, title, what happens when it's cleared, safe by default)
KINDS = {
    "blender_sim": ("blender", "Simulation cache", "Blender bakes it again the next time the simulation plays or "
                    "renders.", True),
    "blender_fluid": ("blender", "Fluid cache", "Blender re-simulates the fluid the next time it's baked.", True),
    "blender_backup": ("blender", "Backup copies (.blend1)", "Older saves Blender keeps as backups. They are not "
                       "rebuilt — only clear them if you don't need to go back.", False),
    "resolve_cache": ("resolve", "Render cache", "Resolve renders it again in the background when needed.", True),
    "resolve_optimized": ("resolve", "Optimised media", "Resolve can regenerate it from the original clips.", True),
    "resolve_proxy": ("resolve", "Proxy media", "Proxies are not rebuilt automatically; generate them again if "
                      "you edit with proxies.", False),
    "ae_disk": ("aftereffects", "Disk cache", "After Effects rebuilds it as you preview.", True),
    "ae_media": ("aftereffects", "Media cache", "Rebuilt when footage is imported or opened again.", True),
    "unreal_ddc": ("unreal", "Derived data cache", "Unreal rebuilds it the next time the project opens (the first "
                   "open is slower).", True),
    "unreal_intermediate": ("unreal", "Build files (Intermediate)", "Regenerated when the project is opened or "
                            "built.", True),
    "unreal_logs": ("unreal", "Crash reports and logs", "Only useful when reporting a crash.", True),
}


def pro() -> bool:
    try:
        return get_license().has(PRO)
    except Exception:
        return False


# ------------------------------------------------------------------ what counts as a cache
def classify(path: Path) -> str | None:
    """The cache kind of a folder, by its name and surroundings; None if it isn't one."""
    n = path.name.lower()
    if n.startswith("blendcache_"):
        return "blender_sim"
    if n.startswith("cache_fluid"):
        return "blender_fluid"
    if n == "cacheclip":
        return "resolve_cache"
    if n == "optimizedmedia":
        return "resolve_optimized"
    if n == "proxymedia":
        return "resolve_proxy"
    if n in ("deriveddatacache", "intermediate") and _has_uproject(path.parent):
        return "unreal_ddc" if n == "deriveddatacache" else "unreal_intermediate"
    if n in ("crashes", "logs") and path.parent.name.lower() == "saved" and _has_uproject(path.parent.parent):
        return "unreal_logs"
    return None


def _has_uproject(d: Path) -> bool:
    try:
        return any(e.name.lower().endswith(".uproject") for e in os.scandir(d) if e.is_file())
    except OSError:
        return False


def global_locations() -> list[tuple[str, Path]]:
    """Caches that live in fixed places per computer (not next to projects)."""
    home = Path.home()
    out: list[tuple[str, Path]] = []
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        roaming = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        temp = Path(os.environ.get("TEMP", local / "Temp"))
        adobe_tmp = temp / "Adobe"
        try:
            out += [("ae_disk", p) for p in adobe_tmp.iterdir() if p.name.lower().startswith("after effects disk cache")]
        except OSError:
            pass
        out += [("ae_media", roaming / "Adobe" / "Common" / "Media Cache Files"),
                ("ae_media", roaming / "Adobe" / "Common" / "Media Cache"),
                ("unreal_ddc", local / "UnrealEngine" / "Common" / "DerivedDataCache")]
    elif sys.platform == "darwin":
        lib = home / "Library"
        try:
            out += [("ae_disk", p) for p in (lib / "Caches" / "Adobe" / "After Effects").iterdir() if p.is_dir()]
        except OSError:
            pass
        out += [("ae_media", lib / "Application Support" / "Adobe" / "Common" / "Media Cache Files"),
                ("ae_media", lib / "Application Support" / "Adobe" / "Common" / "Media Cache"),
                ("unreal_ddc", lib / "Application Support" / "Epic" / "UnrealEngine" / "Common" / "DerivedDataCache")]
    else:
        out += [("unreal_ddc", home / ".config" / "Epic" / "UnrealEngine" / "Common" / "DerivedDataCache")]
    return [(k, p) for k, p in out if p.is_dir()]


# ------------------------------------------------------------------ where to look
def user_folders() -> list[str]:
    return [f for f in (get_db().get_setting("space.folders", []) or []) if f]


def set_user_folders(folders: list[str]) -> None:
    get_db().set_setting("space.folders", sorted(set(folders)))


def search_roots() -> list[str]:
    """Folders worth searching: where the user's projects are (from ProjectIQ's history), library folders, and
    folders they added. With nothing known yet, the usual home folders."""
    db = get_db()
    seen: list[str] = []

    def add(p):
        if not p:
            return
        p = os.path.normpath(p)
        if os.path.isdir(p) and not any(_inside(p, s) for s in seen):
            for s in [s for s in seen if _inside(s, p)]:
                seen.remove(s)
            seen.append(p)
    for q in ("SELECT path FROM projects", "SELECT DISTINCT path FROM work_sessions WHERE path IS NOT NULL",
              "SELECT path FROM library_roots"):
        try:
            for r in db.query(q):
                p = r["path"]
                add(p if os.path.isdir(p) else os.path.dirname(p))
        except Exception:
            pass
    for f in user_folders():
        add(f)
    if not seen:
        h = Path.home()
        for sub in ("Documents", "Desktop", "Videos", "Movies", "Downloads", "Projects"):
            add(str(h / sub))
    return seen


def _inside(child: str, parent: str) -> bool:
    try:
        return os.path.commonpath([os.path.abspath(child), os.path.abspath(parent)]) == os.path.abspath(parent)
    except ValueError:
        return False


# ------------------------------------------------------------------ measuring
def measure(path: str) -> tuple[int, int, float]:
    """Bytes, file count and newest modification time under a folder (links are not followed)."""
    total = files = 0
    newest = 0.0
    stack = [path]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            st = e.stat(follow_symlinks=False)
                            total += st.st_size
                            files += 1
                            newest = max(newest, st.st_mtime)
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files, newest


def _owner(kind: str, path: Path) -> str | None:
    """The project file a cache belongs to, if it can be told."""
    if kind == "blender_sim":
        b = path.parent / (path.name[len("blendcache_"):] + ".blend")
        return str(b) if b.exists() else None
    if kind == "blender_fluid":
        bl = sorted(path.parent.glob("*.blend"), key=lambda p: p.stat().st_mtime, reverse=True)
        return str(bl[0]) if bl else None
    if kind.startswith("unreal"):
        base = path.parent.parent if kind == "unreal_logs" else path.parent
        up = list(base.glob("*.uproject"))
        return str(up[0]) if up else None
    return None


def _item(kind: str, paths: list[str], owner: str | None = None, label: str | None = None) -> dict | None:
    size = files = 0
    newest = 0.0
    for p in paths:
        if os.path.isdir(p):
            s, f, n = measure(p)
        else:
            try:
                st = os.stat(p)
                s, f, n = st.st_size, 1, st.st_mtime
            except OSError:
                continue
        size, files, newest = size + s, files + f, max(newest, n)
    if size <= 0:
        return None
    app, title, note, safe = KINDS[kind]
    used = newest
    if owner:
        try:
            used = max(used, os.path.getmtime(owner))
        except OSError:
            pass
    return {"id": f"{kind}:{paths[0]}", "kind": kind, "app": app, "title": label or title, "note": note,
            "safe": safe, "paths": paths, "size": size, "files": files, "last_used": used or None,
            "project": owner, "where": paths[0] if len(paths) == 1 else os.path.dirname(paths[0])}


# ------------------------------------------------------------------ scanning
def scan(progress: Progress | None = None, cancel: threading.Event | None = None, roots: list[str] | None = None,
         max_depth: int = 9) -> dict:
    """Every cache found: in the fixed per-computer places and under the search folders."""
    progress = progress or (lambda *_: None)
    roots = roots if roots is not None else search_roots()
    items: list[dict] = []
    found: set[str] = set()
    for kind, p in global_locations():
        it = _item(kind, [str(p)])
        if it:
            items.append(it)
            found.add(os.path.normcase(str(p)))
    visited = 0
    for ri, root in enumerate(roots):
        stack = [(root, 0)]
        backups: dict[str, list[str]] = {}
        while stack:
            if cancel is not None and cancel.is_set():
                break
            d, depth = stack.pop()
            visited += 1
            if visited % 200 == 0:
                progress(int(100 * ri / max(1, len(roots))), f"Looking in {d}")
            try:
                with os.scandir(d) as it:
                    entries = list(it)
            except OSError:
                continue
            for e in entries:
                try:
                    if e.is_symlink():
                        continue
                    if e.is_dir():
                        p = Path(e.path)
                        kind = classify(p)
                        if kind:
                            key = os.path.normcase(e.path)
                            if key not in found:
                                found.add(key)
                                it2 = _item(kind, [e.path], _owner(kind, p))
                                if it2:
                                    items.append(it2)
                            continue
                        low = e.name.lower()
                        if depth < max_depth and not low.startswith(".") and low not in SKIP_DIRS:
                            stack.append((e.path, depth + 1))
                    elif e.is_file():
                        low = e.name.lower()
                        if ".blend" in low and low.rsplit(".blend", 1)[1].isdigit():
                            backups.setdefault(d, []).append(e.path)
                except OSError:
                    continue
        for folder, files in backups.items():
            it3 = _item("blender_backup", sorted(files), None,
                        f"Backup copies (.blend1) — {len(files)} file{'s' if len(files) != 1 else ''}")
            if it3:
                items.append(it3)
    items.sort(key=lambda i: (list(APP_NAMES).index(i["app"]), -i["size"]))
    progress(100, "Done")
    return {"items": items, "roots": roots, "at": time.time(),
            "safe_bytes": sum(i["size"] for i in items if i["safe"]),
            "total_bytes": sum(i["size"] for i in items)}


# ------------------------------------------------------------------ cleaning
def app_states() -> dict[str, dict]:
    """{app: {"state": "open" | "rendering" | "left over", "pids": [...]}} for the creative apps with a process.

    A process alone doesn't mean an app is open: Resolve and Blender can stay behind, unseen, after they're closed. So
    "open" needs a window on the screen, "rendering" is Blender working without one, and the rest is left over."""
    try:
        import psutil
    except Exception:                                          # noqa: BLE001
        return {}
    import sys
    windows = None
    if sys.platform == "win32":
        try:
            from .activity import _windows_titles
            windows = set(_windows_titles()[0])
        except Exception:                                      # noqa: BLE001 — can't look: be careful, call it open
            windows = None
    out: dict[str, dict] = {}
    rank = {"open": 0, "rendering": 1, "left over": 2}
    for p in psutil.process_iter(["name", "pid", "cmdline"]):
        n = (p.info.get("name") or "").lower().replace(".exe", "")
        app = next((a for a, names in PROCESSES.items() if n in names), None)
        if app is None:
            continue
        args = [str(a).lower() for a in p.info.get("cmdline") or []]
        if windows is None or p.info["pid"] in windows:
            st = "open"
        elif {"-b", "--background", "-run=pythonscript"} & set(args) or any(a.startswith("-run=") for a in args):
            st = "rendering"
            if any("projectiq" in a for a in args):            # one of ours, whose ProjectIQ has gone: nobody's waiting for it
                try:
                    if p.parent() is None:
                        st = "left over"
                except psutil.Error:
                    continue
        else:
            st = "left over"
        cur = out.setdefault(app, {"state": st, "pids": []})
        if rank[st] < rank[cur["state"]]:
            cur["state"], cur["pids"] = st, []
        if cur["state"] == st:
            cur["pids"].append(p.info["pid"])
    return out


def running_apps() -> dict[str, str]:
    """Apps whose caches must be left alone right now, and why."""
    why = {"open": "is open. Close it, then clear again", "rendering": "is rendering in the background. Clear again when it's done",
           "left over": "was closed but part of it is still running"}
    return {a: why[s["state"]] for a, s in app_states().items()}


def end_leftovers(apps) -> list[str]:
    """End what closed apps left running (only after the user agreed). Looks again first: an app that has a window by now,
    or is still busy finishing (saving), is not touched. Returns the apps that couldn't be ended."""
    import psutil
    left = []
    for app in apps:
        st = app_states().get(app)
        if st is None:
            continue
        procs = []
        for pid in st["pids"] if st["state"] == "left over" else []:
            try:
                p = psutil.Process(pid)
                if p.cpu_percent(1.0) > 25:                    # still working: let it finish
                    procs = []
                    break
                procs.append(p)
            except psutil.Error:
                continue
        if st["state"] != "left over" or not procs:
            if app in app_states():
                left.append(app)
            continue
        for p in procs:
            try:
                p.terminate()
            except psutil.Error:
                pass
        _gone, alive = psutil.wait_procs(procs, timeout=6)
        for p in alive:
            try:
                p.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(alive, timeout=3)
        if app in app_states():
            left.append(app)
    return left


def _protected(path: str) -> bool:
    """Never a drive root, the home folder or a top-level system folder."""
    ap = os.path.abspath(path)
    parts = Path(ap).parts
    return len(parts) <= 2 or os.path.normcase(ap) == os.path.normcase(str(Path.home()))


def check_target(item: dict, path: str) -> str | None:
    """Why this path must not be deleted, or None if it's fine. Run just before deleting."""
    if not os.path.lexists(path):
        return "already gone"
    if os.path.islink(path):
        return "is a link"
    if _protected(path):
        return "is a top-level folder"
    if os.path.isdir(path):
        kind = item["kind"]
        if kind not in ("ae_disk", "ae_media") and not (kind == "unreal_ddc" and "common" in path.lower()):
            if classify(Path(path)) != kind:
                return "no longer looks like a cache"
        for dp, dns, fns in os.walk(path):
            for f in fns:
                if os.path.splitext(f)[1].lower() in PROJECT_EXTS:
                    return f"contains a project file ({f})"
    else:
        low = os.path.basename(path).lower()
        if not (".blend" in low and low.rsplit(".blend", 1)[1].isdigit()):
            return "is not a backup copy"
    return None


def _rm_readonly(func, path, _):
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def clean(items: list[dict], progress: Progress | None = None, cancel: threading.Event | None = None) -> dict:
    """Delete the given caches. Returns bytes freed, what was skipped and why."""
    progress = progress or (lambda *_: None)
    busy = running_apps()
    freed, done, skipped = 0, [], []
    for n, it in enumerate(items):
        if cancel is not None and cancel.is_set():
            break
        progress(int(100 * n / max(1, len(items))), f"Clearing {it['title']}")
        if it["app"] in busy:
            skipped.append((it, f"{APP_NAMES[it['app']]} {busy[it['app']]}"))
            continue
        for p in it["paths"]:
            why = check_target(it, p)
            if why:
                if why != "already gone":
                    skipped.append((it, f"{p} {why}"))
                continue
            before = measure(p)[0] if os.path.isdir(p) else os.path.getsize(p)
            try:
                if os.path.isdir(p):
                    shutil.rmtree(p, onerror=_rm_readonly)
                else:
                    os.remove(p)
            except OSError as exc:
                skipped.append((it, f"{p}: {exc.strerror or exc}"))
            after = (measure(p)[0] if os.path.isdir(p) else 0) if os.path.lexists(p) else 0
            freed += max(0, before - after)
        done.append(it["id"])
    db = get_db()
    db.set_setting("space.freed_total", float(db.get_setting("space.freed_total", 0) or 0) + freed)
    db.set_setting("space.last_clean", time.time())
    progress(100, "Done")
    return {"freed": freed, "cleaned": done, "skipped": [(i["id"], why) for i, why in skipped],
            "left": [(i["title"], i["size"], why) for i, why in skipped]}


# ------------------------------------------------------------------ drives
def drives() -> list[dict]:
    out = []
    try:
        import psutil
        parts = [p for p in psutil.disk_partitions(all=False)
                 if "cdrom" not in (p.opts or "") and p.fstype and not p.mountpoint.startswith(("/System", "/private",
                                                                                                "/snap", "/boot"))]
        mounts = [p.mountpoint for p in parts]
    except Exception:
        mounts = [str(Path.home().anchor or "/")]
    for m in mounts:
        try:
            u = shutil.disk_usage(m)
        except OSError:
            continue
        if u.total < 2 * 1024 ** 3:
            continue
        out.append({"mount": m, "total": u.total, "used": u.used, "free": u.free})
    return out


def low_drives(min_free_gb: float) -> list[dict]:
    return [d for d in drives() if d["free"] < min_free_gb * 1024 ** 3]


# ------------------------------------------------------------------ Pro: automatic cleanup
def settings() -> dict:
    db = get_db()
    return {"auto": bool(db.get_setting("space.auto", False)), "days": int(db.get_setting("space.auto_days", 60)),
            "warn": bool(db.get_setting("space.warn", True)), "low_gb": int(db.get_setting("space.low_gb", 20)),
            "last_auto": float(db.get_setting("space.last_auto", 0) or 0),
            "freed_total": float(db.get_setting("space.freed_total", 0) or 0)}


def auto_candidates(items: list[dict], days: int) -> list[dict]:
    """Safe caches whose project hasn't been used for `days` days."""
    cut = time.time() - days * 86400
    return [i for i in items if i["safe"] and (i["last_used"] or 0) < cut]


def auto_due(now: float | None = None) -> bool:
    s = settings()
    return pro() and s["auto"] and (now or time.time()) - s["last_auto"] > 7 * 86400


def run_auto(progress: Progress | None = None, cancel: threading.Event | None = None) -> dict:
    s = settings()
    res = scan(progress, cancel)
    todo = auto_candidates(res["items"], s["days"])
    out = clean(todo, progress, cancel) if todo else {"freed": 0, "cleaned": [], "skipped": []}
    get_db().set_setting("space.last_auto", time.time())
    return out
