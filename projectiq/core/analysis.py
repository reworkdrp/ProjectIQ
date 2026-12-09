"""Top-level analysis pipeline: file → host-specific data → findings → stored report."""
from __future__ import annotations

import threading
import os
from pathlib import Path
from typing import Callable

from . import rules_blender, rules_unreal, rules_video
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


def analyse_file(path: str, progress: Progress | None = None,
                 cancel: threading.Event | None = None) -> tuple[int, int, dict]:
    """Returns (project_id, report_id, report)."""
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
        p(85, "Evaluating geometry, shading and render settings")
        findings, bottleneck, summary = rules_blender.analyse(data, hw)
        enh = rules_blender.enhance(data)
    elif app == "resolve":
        from ..integrations.resolve import analyze_drp
        p(20, "Reading Resolve project archive")
        data = analyze_drp.analyse_drp(path)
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
        p(75, "Evaluating rendering settings, caches and content")
        findings, bottleneck, summary = rules_unreal.analyse(data, hw)
        enh = rules_unreal.enhance(data)
    else:
        from ..integrations.aftereffects import analyze_aep
        p(20, "Reading After Effects project structure")
        data = analyze_aep.analyse(path)
        if path.lower().endswith(".json") and data.get("file") and os.path.exists(str(data["file"])):
            path = str(Path(data["file"]).resolve())   # an export from After Effects: file it under the project
        p(70, "Evaluating compositions, effects and footage")
        findings, bottleneck, summary = rules_video.analyse_ae(data, hw)
        enh = rules_video.enhance_ae(data)

    if cancel is not None and cancel.is_set():
        raise RunError("Cancelled.")
    p(92, "Saving report")
    report = build_report(app, path, data, findings, hw, bottleneck, summary, enh)
    report["coverage"] = coverage(app, data)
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


def analyse_resolve_live(progress: Progress | None = None) -> tuple[int, int, dict]:
    from ..integrations.resolve import analyze_drp
    p = progress or (lambda *_: None)
    p(10, "Connecting to DaVinci Resolve")
    data = analyze_drp.analyse_live()
    if not data:
        raise RunError("Couldn't connect to a running DaVinci Resolve. Open your project in Resolve and make "
                       "sure Preferences › System › General › External scripting using is set to 'Local'. "
                       "(External scripting requires DaVinci Resolve Studio.) Alternatively export the project "
                       "as .drp (File › Export Project) and analyse that file.")
    hw, hw_id = hardware()
    findings, bottleneck, summary = rules_video.analyse_resolve(data, hw)
    report = build_report("resolve", f"resolve://{data['file']}", data, findings, hw, bottleneck, summary,
                          rules_video.enhance_resolve(data))
    report["coverage"] = coverage("resolve", data)
    db = get_db()
    pid = db.upsert_project(f"resolve://{data['file']}", "resolve")
    rid = db.save_report(pid, report, hardware_id=hw_id)
    p(100, "Done")
    return pid, rid, report
