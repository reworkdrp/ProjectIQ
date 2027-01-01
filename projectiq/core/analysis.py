"""Top-level analysis pipeline: file → host-specific data → findings → stored report."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Callable

from . import deep, rules_blender, rules_unreal, rules_video
from .apps import app_for_file, detect_apps
from .db import get_db
from .coverage import coverage
from .findings import build_report
from .hardware import detect_hardware
from .paths import integration_script
from .runner import RunError, blender_json

Progress = Callable[[int, str], None]

_hw_cache: dict | None = None


def hardware(refresh: bool = False) -> tuple[dict, int]:
    global _hw_cache
    if _hw_cache is None or refresh:
        _hw_cache = detect_hardware()
        override = get_db().get_setting("hw.vram_override")
        if override:
            gpus = _hw_cache.setdefault("gpus", [])
            if gpus:
                best = max(gpus, key=lambda g: g.get("vram_gb") or 0)
                best["vram_gb"] = float(override)
            else:
                gpus.append({"name": "GPU (manual)", "vram_gb": float(override), "vendor": "Other", "cuda": False})
    hw_id = get_db().save_hardware(_hw_cache)
    return _hw_cache, hw_id


def _insights(app: str, found: dict | None) -> list:
    try:
        return deep.insights(app, found) if found else []
    except Exception:                       # a node in an unexpected shape must not cost the report
        return []


def _keep_deep(report: dict, path: str, found: dict | None) -> None:
    """Every node, layer and effect goes into the project's own file; the report keeps the counts."""
    if found:
        try:
            report["deep"] = deep.save(path, found)
        except OSError:
            pass


def analyse_file(path: str, progress: Progress | None = None, cancel: threading.Event | None = None,
                 nodes: bool = False) -> tuple[int, int, dict]:
    """Returns (project_id, report_id, report). nodes: for Unreal, also read every node (takes minutes, because the
    engine has to open the assets); the other apps' nodes and layers are always read."""
    p = progress or (lambda *_: None)
    path = str(Path(path).resolve())
    if not Path(path).exists():
        raise RunError("The file no longer exists at this location.")
    app = app_for_file(path)
    if path.lower().endswith(".projectiq.json"):
        app = "aftereffects"
    if not app:
        raise RunError("Unsupported file type. ProjectIQ analyses .blend, .drp, .aep/.aepx and .uproject projects.")
    db = get_db()
    p(5, "Profiling hardware")
    hw, hw_id = hardware()

    if app == "blender":
        exe = detect_apps()["blender"]["path"]
        p(12, "Opening project in Blender (scripts disabled)")
        lines = [0]

        def on_line(line: str):
            lines[0] += 1
            p(min(80, 12 + lines[0]), "Reading scene data")
        res = blender_json(exe, path, integration_script("blender", "analyze_blend.py"),
                           on_line=on_line, cancel=cancel)
        data = res["data"]
        found = data.pop("deep", None)
        p(85, "Evaluating geometry, shading and render settings")
        findings, bottleneck, summary = rules_blender.analyse(data, hw)
        enh = rules_blender.enhance(data)
    elif app == "resolve":
        from ..integrations.resolve import analyze_drp
        p(20, "Reading Resolve project archive")
        data = analyze_drp.analyse_drp(path)
        found = None
        p(70, "Evaluating media, effects and caching")
        findings, bottleneck, summary = rules_video.analyse_resolve(data, hw)
        enh = rules_video.enhance_resolve(data)
    elif app == "unreal":
        from ..integrations.unreal import analyze_uproject
        p(15, "Reading the Unreal project, its settings and content")
        try:
            data = analyze_uproject.analyse(path)
        except ValueError as e:
            raise RunError(str(e)) from e
        if nodes:
            from ..integrations.unreal import graphs
            found = graphs.read(path, p, cancel)
        else:
            found = deep.load(path)             # from an earlier "Read every node"
        data["deep_read"] = bool(found)
        p(88 if nodes else 75, "Evaluating rendering settings, caches and content")
        findings, bottleneck, summary = rules_unreal.analyse(data, hw)
        enh = rules_unreal.enhance(data)
    else:
        from ..integrations.aftereffects import analyze_aep
        p(20, "Reading After Effects project structure")
        data = analyze_aep.analyse(path)
        found = data.pop("deep", None)
        if path.lower().endswith(".json") and data.get("file") and os.path.exists(str(data["file"])):
            path = str(Path(data["file"]).resolve())   # an export from After Effects: file it under the project
        p(70, "Evaluating compositions, effects and footage")
        findings, bottleneck, summary = rules_video.analyse_ae(data, hw)
        enh = rules_video.enhance_ae(data)

    if cancel is not None and cancel.is_set():
        raise RunError("Cancelled.")
    p(92, "Saving report")
    findings += _insights(app, found)
    report = build_report(app, path, data, findings, hw, bottleneck, summary, enh)
    report["coverage"] = coverage(app, data)
    if app == "unreal" and not nodes and found:
        report["deep"] = {"groups": deep.count(found), "notes": found.get("notes") or [], "at": found.get("at")}
    else:
        _keep_deep(report, path, found)
    pid = db.upsert_project(path, app)
    rid = db.save_report(pid, report, hardware_id=hw_id)
    p(100, "Done")
    return pid, rid, report


def analyse_ae_live(progress: Progress | None = None, cancel: threading.Event | None = None) -> tuple[int, int, dict]:
    """Read the project open in After Effects (ProjectIQ runs its export script inside AE) and analyse it."""
    from . import ae_live
    p = progress or (lambda *_: None)
    p(10, "Asking After Effects for the open project")
    out = ae_live.export_open_project(cancel=cancel)
    p(55, "Reading compositions, expressions and the render queue")
    return analyse_file(out, p, cancel)


RESOLVE_WAIT = 180          # seconds to wait for "Send to ProjectIQ" to be run inside Resolve


def resolve_sent_file() -> Path:
    """Where the "Send to ProjectIQ" script inside Resolve writes the open project."""
    from .paths import data_dir
    return data_dir() / "live" / "resolve-project.json"


def _take_resolve_sent(newer_than: float = 0.0) -> dict | None:
    f = resolve_sent_file()
    try:
        if f.stat().st_mtime <= newer_than:
            return None
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        f.unlink()                              # each send is analysed once
    except OSError:
        pass
    return data if isinstance(data, dict) and data.get("file") else None


def resolve_project_data(progress: Progress | None = None, cancel: threading.Event | None = None,
                         wait: float = RESOLVE_WAIT, need_drp: bool = False) -> dict:
    """The project open in Resolve. Resolve Studio with external scripting: read directly. Otherwise (the free
    DaVinci Resolve, or scripting set to None): the user runs Workspace › Scripts › Send to ProjectIQ inside
    Resolve, which works in every edition, and ProjectIQ picks the project up from there. With need_drp the result
    also has "drp": the project exported as a file (Pack & share)."""
    from ..integrations.resolve import analyze_drp
    p = progress or (lambda *_: None)
    p(10, "Connecting to DaVinci Resolve")
    data = _take_resolve_sent(time.time() - 600)          # sent from Resolve in the last 10 minutes
    if data and need_drp and not data.get("drp"):
        data = None                                        # sent with an older script: ask again
    if not data:
        data = analyze_drp.analyse_live()
        if data and need_drp:
            from ..integrations.resolve import live
            try:
                folder = resolve_sent_file().parent
                folder.mkdir(parents=True, exist_ok=True)
                data["drp"] = live.ask("export", {"folder": str(folder)})
            except RuntimeError as exc:
                raise RunError(str(exc)) from exc
    if not data:
        from .helpers import install_resolve
        try:
            install_resolve()
        except OSError:
            pass
        start = time.time()
        while time.time() - start < wait:
            if cancel is not None and cancel.is_set():
                raise RunError("Cancelled.")
            left = int(wait - (time.time() - start))
            p(-1, f"In DaVinci Resolve choose Workspace › Scripts › Send to ProjectIQ (waiting {left} s)")
            data = _take_resolve_sent(start - 1)
            if data:
                break
            time.sleep(0.5)
    if not data:
        raise RunError("ProjectIQ didn't hear from DaVinci Resolve.\n\nIn Resolve, choose Workspace › Scripts › "
                       "Send to ProjectIQ — it works in the free DaVinci Resolve and in Studio. (If it isn't in "
                       "that menu, restart Resolve once.) You can also export the project as .drp (File › Export "
                       "Project) and analyse that file.")
    return data


def analyse_resolve_live(progress: Progress | None = None, cancel: threading.Event | None = None,
                         wait: float = RESOLVE_WAIT) -> tuple[int, int, dict]:
    """Analyse the project open in Resolve (see resolve_project_data)."""
    p = progress or (lambda *_: None)
    data = resolve_project_data(progress, cancel, wait)
    data.pop("pool_files", None)                           # only Pack & share needs these
    data.pop("drp", None)
    found = data.pop("deep", None)
    data["deep_read"] = bool(found)
    hw, hw_id = hardware()
    findings, bottleneck, summary = rules_video.analyse_resolve(data, hw)
    findings += _insights("resolve", found)
    report = build_report("resolve", f"resolve://{data['file']}", data, findings, hw, bottleneck, summary,
                          rules_video.enhance_resolve(data))
    report["coverage"] = coverage("resolve", data)
    _keep_deep(report, f"resolve://{data['file']}", found)
    db = get_db()
    pid = db.upsert_project(f"resolve://{data['file']}", "resolve")
    rid = db.save_report(pid, report, hardware_id=hw_id)
    p(100, "Done")
    return pid, rid, report
