"""What the user is doing INSIDE each app right now (modelling, shading, the Color page, Sequencer…).

Sources, most exact first:
  * heartbeats written every few seconds by ProjectIQ's small helpers that run inside the apps
    (Blender add-on, After Effects startup script, Unreal Editor startup script) into  <data>/live/<app>-<pid>.json;
  * DaVinci Resolve's scripting API (the page in use, or Rendering);
  * the title of the app window in front (floating editors such as Blender's Shader Editor or UE asset editors).
Nothing here changes a project.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .paths import data_dir

FRESH = 20          # a heartbeat older than this is ignored (app frozen, helper not installed…)

TASKS = {
    "blender": ["Modelling", "Sculpting", "UV editing", "Texturing", "Shading", "Geometry Nodes", "Animation",
                "Rigging", "Compositing", "Video editing", "Scripting", "Rendering", "Layout"],
    "resolve": ["Media", "Cut", "Edit", "Fusion", "Color", "Fairlight", "Deliver", "Rendering"],
    "aftereffects": ["Compositing", "Animation", "Expressions", "Text", "Shapes", "3D & cameras", "Effects",
                     "Rendering"],
    "unreal": ["Level design", "Materials", "Blueprints", "Niagara VFX", "Animation", "Sequencer", "Landscape",
               "Modeling", "Play testing", "Rendering"],
}
TASK_COLORS = ["#E87D0D", "#3D8FE0", "#7E7EF2", "#3FB8A9", "#E2738C", "#D7B54A", "#8FBF5A", "#C77DDB", "#5CC2E8",
               "#E06C5A", "#9AA3B5", "#F0A35E", "#6E8BF5"]

# window-title hints for editors that float in their own window
TITLE_HINTS = {
    "blender": [(r"Shader Editor", "Shading"), (r"Geometry Node", "Geometry Nodes"), (r"UV Editor", "UV editing"),
                (r"Image Editor|Texture Paint", "Texturing"), (r"Graph Editor|Dope Sheet|Timeline|NLA", "Animation"),
                (r"Compositor", "Compositing"), (r"Video Sequencer|Sequencer", "Video editing"),
                (r"Text Editor|Python Console", "Scripting"), (r"Blender Render|Render\b", "Rendering")],
    "unreal": [(r"Material|MaterialInstance", "Materials"), (r"Blueprint|BP_", "Blueprints"),
               (r"Niagara|NS_|NE_", "Niagara VFX"), (r"Sequencer|LevelSequence|Sequence", "Sequencer"),
               (r"Movie Render", "Rendering"), (r"Anim|Skeleton|Control ?Rig", "Animation"),
               (r"Landscape", "Landscape")],
    "aftereffects": [(r"Render Queue", "Rendering"), (r"Graph Editor", "Animation")],
}


def live_dir() -> Path:
    p = data_dir() / "live"
    p.mkdir(parents=True, exist_ok=True)
    return p


def heartbeat(app: str, pid: int, now: float | None = None) -> dict | None:
    """The newest heartbeat from the helper inside `app` (process `pid`), if it's fresh."""
    now = time.time() if now is None else now
    f = live_dir() / f"{app}-{pid}.json"
    if not f.exists():
        f = live_dir() / f"{app}-any.json"      # After Effects scripts can't read their own process id
    try:
        st = f.stat()
        if now - st.st_mtime > FRESH:
            return None
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("task") not in TASKS.get(app, []):
        data["task"] = None
    return data


def any_heartbeat(app: str, now: float | None = None) -> list[dict]:
    """All fresh heartbeats for an app (used when the helper's process id differs, e.g. UE's child processes)."""
    now = time.time() if now is None else now
    out = []
    for f in live_dir().glob(f"{app}-*.json"):
        try:
            if now - f.stat().st_mtime <= FRESH:
                d = json.loads(f.read_text(encoding="utf-8"))
                if isinstance(d, dict):
                    out.append(d)
        except (OSError, ValueError):
            continue
    return out


def from_title(app: str, title: str) -> str | None:
    for rx, task in TITLE_HINTS.get(app, []):
        if re.search(rx, title or "", re.I):
            return task
    return None


def cleanup(max_age: float = 3600) -> None:
    """Remove heartbeats of apps that have closed."""
    now = time.time()
    for f in live_dir().glob("*.json"):
        try:
            if now - f.stat().st_mtime > max_age:
                f.unlink()
        except OSError:
            pass


def color_for(app: str, task: str) -> str:
    tasks = TASKS.get(app, [])
    i = tasks.index(task) if task in tasks else sum(map(ord, task or ""))
    return TASK_COLORS[i % len(TASK_COLORS)]
