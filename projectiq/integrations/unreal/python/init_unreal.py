"""ProjectIQ helper for the Unreal Editor. ProjectIQ installs it as projectiq_ue_helper.py in the user's
Documents/UnrealEngine/Python folder, which the editor puts on its Python path, and an init_unreal.py there imports
it at startup (needs the Python Editor Script Plugin enabled in the project — ProjectIQ switches it on).

Every few seconds it writes a tiny status file for ProjectIQ — the open project and what you're doing (level
design, materials, Blueprints, Niagara, Sequencer, play testing, rendering…) — to
    %LOCALAPPDATA%/ProjectIQ/live/unreal-<pid>.json
It never changes your project.
"""
import json
import os
import sys
import time

import unreal  # type: ignore

BEAT = 3.0
_state = {"last": 0.0}
CLASS_TASKS = (("Material", "Materials"), ("Blueprint", "Blueprints"), ("Niagara", "Niagara VFX"),
               ("LevelSequence", "Sequencer"), ("Anim", "Animation"), ("Skeleton", "Animation"),
               ("ControlRig", "Animation"), ("Landscape", "Landscape"), ("MoviePipeline", "Rendering"))


def _sub(cls_name):
    cls = getattr(unreal, cls_name, None)
    if cls is None:
        return None
    try:
        return unreal.get_editor_subsystem(cls)
    except Exception:
        return None


def current_task():
    mrq = _sub("MoviePipelineQueueSubsystem")
    try:
        if mrq is not None and mrq.is_rendering():
            return "Rendering", None
    except Exception:
        pass
    les = _sub("LevelEditorSubsystem")
    try:
        if les is not None and les.is_in_play_in_editor():
            return "Play testing", None
    except Exception:
        pass
    try:
        seq = unreal.LevelSequenceEditorBlueprintLibrary.get_current_level_sequence()
        if seq is not None:
            return "Sequencer", seq.get_name()
    except Exception:
        pass
    aes = _sub("AssetEditorSubsystem")
    try:
        assets = list(aes.get_all_edited_assets()) if aes is not None else []
    except Exception:
        assets = []
    for a in reversed(assets):                    # the most recently opened editor first
        cname = a.get_class().get_name()
        for key, task in CLASS_TASKS:
            if key in cname:
                return task, a.get_name()
    try:
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        return "Level design", world.get_name() if world else None
    except Exception:
        return "Level design", None


def beat(_delta):
    now = time.time()
    if now - _state["last"] < BEAT:
        return
    _state["last"] = now
    try:
        base = os.environ.get("LOCALAPPDATA") or (
            os.path.join(os.path.expanduser("~"), "Library", "Application Support") if sys.platform == "darwin"
            else os.path.join(os.path.expanduser("~"), "AppData", "Local"))
        folder = os.path.join(base, "ProjectIQ", "live")
        os.makedirs(folder, exist_ok=True)
        task, detail = current_task()
        proj = unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path())
        data = {"app": "unreal", "pid": os.getpid(), "file": proj, "dirty": None, "task": task, "detail": detail,
                "version": unreal.SystemLibrary.get_engine_version(), "helper": 2, "t": now}
        path = os.path.join(folder, f"unreal-{os.getpid()}.json")
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(path + ".tmp", path)
    except Exception:
        pass


if not getattr(unreal, "_projectiq_helper", False):
    unreal._projectiq_helper = True
    try:
        unreal.register_slate_post_tick_callback(beat)
    except Exception:
        pass
