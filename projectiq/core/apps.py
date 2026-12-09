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


def _mac_version(app: Path) -> str:
    """CFBundleShortVersionString of a .app (e.g. "5.3.1")."""
    import plistlib
    try:
        with open(app / "Contents" / "Info.plist", "rb") as f:
            return str(plistlib.load(f).get("CFBundleShortVersionString", ""))
    except (OSError, Exception):
        return ""


def _mac_apps(pattern: str) -> list[Path]:
    out = []
    for root in (Path("/Applications"), Path.home() / "Applications"):
        out += [Path(p) for p in glob.glob(str(root / pattern))]
    return out


def _find_blender() -> list[dict]:
    found = []
    if sys.platform == "darwin":
        for app in _mac_apps("Blender*.app") + _mac_apps("Blender*/Blender*.app"):
            exe = app / "Contents" / "MacOS" / "Blender"
            if exe.exists():
                found.append({"path": str(exe), "version": _mac_version(app)})
        return sorted(found, key=lambda f: _version_key(f["version"] or f["path"]), reverse=True)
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
    for mac in _mac_apps("DaVinci Resolve*/DaVinci Resolve*.app") + _mac_apps("DaVinci Resolve*.app"):
        exe = mac / "Contents" / "MacOS" / "Resolve"
        if exe.exists() and not any(f["path"] == str(exe) for f in found):
            found.append({"path": str(exe), "version": _mac_version(mac)})
    return found


def _find_ae() -> list[dict]:
    found = []
    for pf in _pf_dirs():
        for exe in glob.glob(str(pf / "Adobe" / "Adobe After Effects*" / "Support Files" / "AfterFX.exe")):
            ver = re.search(r"After Effects\s*(\d{4}|CC \d{4}|\d+)", exe)
            found.append({"path": exe, "version": ver.group(1) if ver else ""})
    if sys.platform == "darwin":
        for app in _mac_apps("Adobe After Effects*/Adobe After Effects*.app"):
            exe = app / "Contents" / "MacOS" / "After Effects"
            if exe.exists():
                ver = re.search(r"After Effects\s*(\d{4}|\(Beta\))", app.name)
                found.append({"path": str(exe), "version": ver.group(1) if ver else _mac_version(app)})
    return sorted(found, key=lambda f: _version_key(f["path"]), reverse=True)


def _find_unreal() -> list[dict]:
    """Epic Games Launcher installs (LauncherInstalled.dat), the default UE_5.x folders and source builds."""
    import json
    found, seen = [], set()

    def add(root: Path, version: str):
        exe = (root / "Engine" / "Binaries" / "Mac" / "UnrealEditor.app" / "Contents" / "MacOS" / "UnrealEditor"
               if sys.platform == "darwin" else root / "Engine" / "Binaries" / "Win64" / "UnrealEditor.exe")
        if exe.exists() and str(exe).lower() not in seen:
            seen.add(str(exe).lower())
            found.append({"path": str(exe), "version": version})
    pd = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    dat_file = (Path.home() / "Library" / "Application Support" / "Epic" / "UnrealEngineLauncher" /
                "LauncherInstalled.dat") if sys.platform == "darwin" else \
        pd / "Epic" / "UnrealEngineLauncher" / "LauncherInstalled.dat"
    try:
        dat = json.loads(dat_file.read_text(encoding="utf-8"))
        for it in dat.get("InstallationList", []):
            if str(it.get("AppName", "")).startswith("UE_"):
                add(Path(it["InstallLocation"]), it["AppName"][3:])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    for pf in _pf_dirs():
        for root in glob.glob(str(pf / "Epic Games" / "UE_*")):
            add(Path(root), Path(root).name[3:])
    if sys.platform == "darwin":                       # the Epic launcher's default on macOS
        for root in glob.glob("/Users/Shared/Epic Games/UE_*"):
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
    if sys.platform == "darwin":                       # UnrealEditor.app/Contents/MacOS/UnrealEditor runs headless too
        return exe
    cmd = Path(exe).with_name("UnrealEditor-Cmd.exe")
    return str(cmd) if cmd.exists() else exe


def aerender_exe() -> str | None:
    ae = detect_apps()["aftereffects"]["path"]
    if not ae:
        return None
    if sys.platform == "darwin":       # …/Adobe After Effects 2026/aerender, beside the .app
        app = next((p for p in Path(ae).parents if p.suffix == ".app"), None)
        exe = app.parent / "aerender" if app else None
        return str(exe) if exe and exe.exists() else None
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
