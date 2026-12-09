"""Detect installed Blender, DaVinci Resolve, After Effects and Unreal Engine (with manual overrides)."""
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
    "unreal": {"label": "Unreal Engine", "exts": [".uproject"]},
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


def _find_unreal() -> list[dict]:
    """Epic Games Launcher installs (LauncherInstalled.dat), the default UE_5.x folders and source builds."""
    import json
    found, seen = [], set()

    def add(root: Path, version: str):
        exe = root / "Engine" / "Binaries" / "Win64" / "UnrealEditor.exe"
        if exe.exists() and str(exe).lower() not in seen:
            seen.add(str(exe).lower())
            found.append({"path": str(exe), "version": version})
    pd = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    try:
        dat = json.loads((pd / "Epic" / "UnrealEngineLauncher" / "LauncherInstalled.dat").read_text(encoding="utf-8"))
        for it in dat.get("InstallationList", []):
            if str(it.get("AppName", "")).startswith("UE_"):
                add(Path(it["InstallLocation"]), it["AppName"][3:])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    for pf in _pf_dirs():
        for root in glob.glob(str(pf / "Epic Games" / "UE_*")):
            add(Path(root), Path(root).name[3:])
    return sorted(found, key=lambda f: _version_key(f["version"] or f["path"]), reverse=True)


def unreal_for(uproject: str | None = None) -> str | None:
    """The editor that matches a project's EngineAssociation (e.g. "5.4"), else the newest one."""
    import json
    info = detect_apps()["unreal"]
    if uproject:
        try:
            want = str(json.loads(Path(uproject).read_text(encoding="utf-8-sig")).get("EngineAssociation", ""))
            for c in info["candidates"]:
                if want and c["version"].startswith(want):
                    return c["path"]
        except (OSError, ValueError):
            pass
    return info["path"]


def unreal_cmd(uproject: str | None = None) -> str | None:
    exe = unreal_for(uproject)
    if not exe:
        return None
    cmd = Path(exe).with_name("UnrealEditor-Cmd.exe")
    return str(cmd) if cmd.exists() else exe


def aerender_exe() -> str | None:
    ae = detect_apps()["aftereffects"]["path"]
    if not ae:
        return None
    exe = Path(ae).with_name("aerender.exe")
    return str(exe) if exe.exists() else None


def detect_apps() -> dict[str, dict]:
    """Return {app_id: {label, path, version, installed, manual, candidates}}."""
    db = get_db()
    finders = {"blender": _find_blender, "resolve": _find_resolve, "aftereffects": _find_ae, "unreal": _find_unreal}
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
