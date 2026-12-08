"""Detect installed Blender, DaVinci Resolve and After Effects (with manual overrides)."""
from __future__ import annotations

import glob
import os
import re
import shutil
import sys
from pathlib import Path

from .db import get_db

APPS = {
    "blender": {"label": "Blender", "exts": [".blend"]},
    "resolve": {"label": "DaVinci Resolve", "exts": [".drp"]},
    "aftereffects": {"label": "After Effects", "exts": [".aep", ".aepx"]},
}

EXT_TO_APP = {ext: app for app, info in APPS.items() for ext in info["exts"]}


def _pf_dirs() -> list[Path]:
    dirs = []
    for var in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        v = os.environ.get(var)
        if v and Path(v) not in dirs:
            dirs.append(Path(v))
    if not dirs and sys.platform == "win32":
        dirs = [Path(r"C:\Program Files")]
    return dirs


def _version_key(path: str) -> tuple:
    nums = re.findall(r"\d+", path)
    return tuple(int(n) for n in nums[-3:]) if nums else (0,)


def _find_blender() -> list[dict]:
    found = []
    for pf in _pf_dirs():
        for exe in glob.glob(str(pf / "Blender Foundation" / "Blender*" / "blender.exe")):
            ver = re.search(r"Blender\s*([\d.]+)", exe)
            found.append({"path": exe, "version": ver.group(1) if ver else ""})
    steam = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam/steamapps/common/Blender/blender.exe"
    if steam.exists():
        found.append({"path": str(steam), "version": "Steam"})
    which = shutil.which("blender")
    if which and not any(f["path"] == which for f in found):
        found.append({"path": which, "version": ""})
    return sorted(found, key=lambda f: _version_key(f["path"]), reverse=True)


def _find_resolve() -> list[dict]:
    found = []
    for pf in _pf_dirs():
        exe = pf / "Blackmagic Design" / "DaVinci Resolve" / "Resolve.exe"
        if exe.exists():
            found.append({"path": str(exe), "version": ""})
    mac = Path("/Applications/DaVinci Resolve/DaVinci Resolve.app")
    if mac.exists():
        found.append({"path": str(mac), "version": ""})
    return found


def _find_ae() -> list[dict]:
    found = []
    for pf in _pf_dirs():
        for exe in glob.glob(str(pf / "Adobe" / "Adobe After Effects*" / "Support Files" / "AfterFX.exe")):
            ver = re.search(r"After Effects\s*(\d{4}|CC \d{4}|\d+)", exe)
            found.append({"path": exe, "version": ver.group(1) if ver else ""})
    return sorted(found, key=lambda f: _version_key(f["path"]), reverse=True)


def detect_apps() -> dict[str, dict]:
    """Return {app_id: {label, path, version, installed, manual, candidates}}."""
    db = get_db()
    finders = {"blender": _find_blender, "resolve": _find_resolve, "aftereffects": _find_ae}
    result = {}
    for app_id, info in APPS.items():
        manual = db.get_setting(f"app_path.{app_id}")
        candidates = finders[app_id]()
        if manual and Path(manual).exists():
            path, version, is_manual = manual, "", True
        elif candidates:
            path, version, is_manual = candidates[0]["path"], candidates[0]["version"], False
        else:
            path, version, is_manual = None, "", False
        result[app_id] = {
            "label": info["label"], "path": path, "version": version,
            "installed": bool(path), "manual": is_manual, "candidates": candidates,
            "enabled": db.get_setting(f"app_enabled.{app_id}", True),
        }
    return result


def set_app_path(app_id: str, path: str | None) -> None:
    get_db().set_setting(f"app_path.{app_id}", path)


def blender_exe() -> str | None:
    return detect_apps()["blender"]["path"]


def app_for_file(path: str) -> str | None:
    return EXT_TO_APP.get(Path(path).suffix.lower())
