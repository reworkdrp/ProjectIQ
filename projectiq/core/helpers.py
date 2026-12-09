"""Installs ProjectIQ's small helpers into the creative apps:

  Blender        scripts/startup/projectiq_helper.py (per Blender version, in the user's Blender config — no admin,
                 no preferences changed): activity per task, Node Library panel, Ctrl+Shift+V paste.
  After Effects  Scripts/Startup/ProjectIQ_Helper.jsx (inside the AE install — Windows asks for permission once),
                 and turns on "Allow Scripts to Write Files" while AE is closed.
  Unreal Editor  init_unreal.py in a ProjectIQ folder added to the user's UE_PYTHONPATH (no admin).
DaVinci Resolve needs nothing: ProjectIQ asks Resolve for the current page through its scripting API.
"""
from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .apps import detect_apps
from .paths import data_dir, integration_script

BLENDER_FILE = "projectiq_helper.py"
AE_FILE = "ProjectIQ_Helper.jsx"
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _same(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and a.read_bytes() == b.read_bytes()
    except OSError:
        return False


# ------------------------------------------------------------------ Blender
def blender_config_root() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", "")) / "Blender Foundation" / "Blender"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Blender"
    return Path.home() / ".config" / "blender"


def blender_versions() -> list[str]:
    """Blender versions in use: folders in the user config plus every detected Blender install."""
    vers = set()
    root = blender_config_root()
    if root.is_dir():
        vers |= {p.name for p in root.iterdir() if p.is_dir() and re.fullmatch(r"\d+\.\d+", p.name)}
    for c in (detect_apps().get("blender") or {}).get("candidates", []):
        m = re.search(r"(\d+\.\d+)", c.get("version") or c.get("path") or "")
        if m:
            vers.add(m.group(1))
    return sorted(vers, key=lambda v: tuple(int(x) for x in v.split(".")))


def install_blender() -> list[str]:
    src = integration_script("blender", "startup/" + BLENDER_FILE)
    done = []
    for v in blender_versions():
        dst = blender_config_root() / v / "scripts" / "startup" / BLENDER_FILE
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not _same(src, dst):
                shutil.copy2(src, dst)
            done.append(str(dst))
        except OSError:
            continue
    return done


def blender_status() -> dict:
    vers = blender_versions()
    inst = [v for v in vers if (blender_config_root() / v / "scripts" / "startup" / BLENDER_FILE).exists()]
    return {"versions": vers, "installed": inst, "ok": bool(vers) and len(inst) == len(vers)}


# ------------------------------------------------------------------ After Effects
def ae_startup_dirs() -> list[Path]:
    out = []
    for c in (detect_apps().get("aftereffects") or {}).get("candidates", []):
        d = Path(c["path"]).parent / "Scripts" / "Startup"
        if d.parent.is_dir():
            out.append(d)
    return out


def ae_prefs_files() -> list[Path]:
    root = Path(os.environ.get("APPDATA", "")) / "Adobe" / "After Effects"
    return [Path(f) for f in glob.glob(str(root / "*" / "Adobe After Effects * Prefs.txt"))
            if "indep" not in Path(f).name.lower()]


def allow_ae_scripts_to_write() -> int:
    """Turn on Preferences › Scripting & Expressions › Allow Scripts to Write Files (only while AE is closed, or
    AE would write its old preferences back). Returns how many preference files were changed."""
    from .ae_live import ae_running
    if ae_running():
        return 0
    n = 0
    for f in ae_prefs_files():
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        key = '"Pref_SCRIPTING_FILE_NETWORK_SECURITY"'
        if key in text:
            new = re.sub(r'("Pref_SCRIPTING_FILE_NETWORK_SECURITY"\s*=\s*)\d+', r"\g<1>01", text)
        elif '["Main Pref Section v2"]' in text:
            new = text.replace('["Main Pref Section v2"]', '["Main Pref Section v2"]\n\t' + key + ' = 01', 1)
        else:
            continue
        if new != text:
            try:
                f.write_text(new, encoding="utf-8")
                n += 1
            except OSError:
                pass
    return n


def install_ae(elevate: bool = False) -> dict:
    """Copy the helper into every After Effects' Scripts/Startup. Program Files needs administrator rights: with
    elevate=True Windows shows its permission prompt once for all versions."""
    src = integration_script("aftereffects", AE_FILE)
    done, need = [], []
    for d in ae_startup_dirs():
        dst = d / AE_FILE
        if _same(src, dst):
            done.append(str(dst))
            continue
        try:
            d.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            done.append(str(dst))
        except OSError:
            need.append(d)
    if need and elevate and sys.platform == "win32":
        cmds = " & ".join(f'mkdir "{d}" 2>nul & copy /Y "{src}" "{d / AE_FILE}"' for d in need)
        ps = ("Start-Process -FilePath cmd.exe -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList "
              + "'/c " + cmds.replace("'", "''") + "'")
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=180, creationflags=_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            pass
        for d in need:
            if _same(src, d / AE_FILE):
                done.append(str(d / AE_FILE))
        need = [d for d in need if not _same(src, d / AE_FILE)]
    prefs = allow_ae_scripts_to_write()
    return {"installed": done, "needs_admin": [str(d) for d in need], "prefs_changed": prefs}


def ae_status() -> dict:
    dirs = ae_startup_dirs()
    inst = [str(d) for d in dirs if (d / AE_FILE).exists()]
    return {"versions": [str(d) for d in dirs], "installed": inst, "ok": bool(dirs) and len(inst) == len(dirs)}


# ------------------------------------------------------------------ Unreal
def unreal_python_dir() -> Path:
    return data_dir() / "Unreal Python"


def _user_env(name: str) -> str:
    if sys.platform != "win32":
        return os.environ.get(name, "")
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, name)[0])
    except OSError:
        return ""


def _set_user_env(name: str, value: str) -> None:
    if sys.platform != "win32":
        return
    import ctypes
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_EXPAND_SZ, value)
    try:   # tell running programs (Explorer, the Epic launcher after a restart) about the new variable
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 3000, None)
    except Exception:
        pass


def install_unreal() -> str:
    d = unreal_python_dir()
    d.mkdir(parents=True, exist_ok=True)
    src = integration_script("unreal", "python/init_unreal.py")
    dst = d / "init_unreal.py"
    if not _same(src, dst):
        shutil.copy2(src, dst)
    cur = _user_env("UE_PYTHONPATH")
    parts = [p for p in cur.split(";") if p.strip()]
    if not any(os.path.normcase(p) == os.path.normcase(str(d)) for p in parts):
        _set_user_env("UE_PYTHONPATH", ";".join(parts + [str(d)]))
    return str(dst)


def unreal_status() -> dict:
    d = unreal_python_dir()
    on_path = any(os.path.normcase(p) == os.path.normcase(str(d)) for p in _user_env("UE_PYTHONPATH").split(";"))
    return {"ok": (d / "init_unreal.py").exists() and on_path, "folder": str(d)}


# ------------------------------------------------------------------ all
def auto_install() -> dict:
    """Quiet install of everything that needs no permission prompt (run in the background at startup)."""
    out = {}
    apps = detect_apps()
    try:
        if apps["blender"]["installed"] or blender_config_root().is_dir():
            out["blender"] = install_blender()
    except Exception as e:      # never block the app over a helper
        out["blender_error"] = str(e)
    try:
        if apps.get("unreal", {}).get("installed"):
            out["unreal"] = install_unreal()
    except Exception as e:
        out["unreal_error"] = str(e)
    try:
        if apps["aftereffects"]["installed"]:
            out["aftereffects"] = install_ae(elevate=False)
    except Exception as e:
        out["aftereffects_error"] = str(e)
    return out
