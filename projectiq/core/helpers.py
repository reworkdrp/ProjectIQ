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
    """Scripts/Startup of every After Effects: beside AfterFX.exe on Windows (…/Support Files/Scripts), beside the .app
    on macOS (/Applications/Adobe After Effects 2026/Scripts)."""
    out = []
    for c in (detect_apps().get("aftereffects") or {}).get("candidates", []):
        exe = Path(c["path"])
        app = next((p for p in exe.parents if p.suffix == ".app"), None)
        d = (app.parent if app else exe.parent) / "Scripts" / "Startup"
        if d.parent.is_dir():
            out.append(d)
    return out


def ae_prefs_files() -> list[Path]:
    root = (Path.home() / "Library" / "Preferences" / "Adobe" / "After Effects"
            if sys.platform == "darwin" and not os.environ.get("APPDATA")
            else Path(os.environ.get("APPDATA", "")) / "Adobe" / "After Effects")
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
    """Copy the helper into every After Effects' Scripts/Startup. Program Files / Applications may need administrator
    rights: with elevate=True Windows (or macOS) asks for permission once for all versions."""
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
    if need and elevate and sys.platform == "darwin":
        # one macOS password prompt for all versions
        import shlex
        sh = " && ".join(f"mkdir -p {shlex.quote(str(d))} && cp -f {shlex.quote(str(src))} "
                         f"{shlex.quote(str(d / AE_FILE))}" for d in need)
        script = f'do shell script "{sh.replace(chr(92), chr(92) * 2).replace(chr(34), chr(92) + chr(34))}" ' \
                 f'with administrator privileges'
        try:
            subprocess.run(["/usr/bin/osascript", "-e", script], timeout=300)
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
UE_HELPER = "projectiq_ue_helper.py"
UE_IMPORT = "import projectiq_ue_helper  # ProjectIQ helper (activity timing) — safe to remove"


def documents_dir() -> Path:
    """The user's Documents folder as Unreal sees it (Windows may move it, e.g. into OneDrive)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            buf = ctypes.c_wchar_p()
            guid = (ctypes.c_byte * 16).from_buffer_copy(            # FOLDERID_Documents
                bytes.fromhex("D0 9A D3 FD 8F 23 AF 46 AD B4 6C 85 48 03 69 C7".replace(" ", "")))
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(buf)) == 0:
                path = buf.value
                ctypes.windll.ole32.CoTaskMemFree(buf)
                if path:
                    return Path(path)
        except Exception:
            pass
    return Path.home() / "Documents"


def unreal_python_dir() -> Path:
    """Documents/UnrealEngine/Python — Unreal adds it to its Python path on Windows and macOS (Epic's docs)."""
    return documents_dir() / "UnrealEngine" / "Python"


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
        if value:
            winreg.SetValueEx(k, name, 0, winreg.REG_EXPAND_SZ, value)
        else:
            try:
                winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass
    try:   # tell running programs about the change
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 3000, None)
    except Exception:
        pass


def _remove_old_ue_path() -> None:
    """ProjectIQ 2.0.0 added its own folder to UE_PYTHONPATH; Epic asks tools not to touch that variable."""
    old = str(data_dir() / "Unreal Python")
    cur = _user_env("UE_PYTHONPATH")
    parts = [p for p in cur.split(";") if p.strip()]
    keep = [p for p in parts if os.path.normcase(p) != os.path.normcase(old)]
    if keep != parts:
        _set_user_env("UE_PYTHONPATH", ";".join(keep))


def install_unreal() -> str:
    """The helper module next to an init_unreal.py that imports it. A user's own init_unreal.py is kept: ProjectIQ only
    adds its one marked line."""
    d = unreal_python_dir()
    d.mkdir(parents=True, exist_ok=True)
    src = integration_script("unreal", "python/init_unreal.py")
    dst = d / UE_HELPER
    if not _same(src, dst):
        shutil.copy2(src, dst)
    init = d / "init_unreal.py"
    try:
        text = init.read_text(encoding="utf-8") if init.exists() else ""
    except OSError:
        text = ""
    if UE_IMPORT.split("  #")[0] not in text:
        new = (text.rstrip("\n") + "\n\n" if text.strip() else "") + UE_IMPORT + "\n"
        init.write_text(new, encoding="utf-8")
    try:
        _remove_old_ue_path()
    except Exception:
        pass
    return str(dst)


def unreal_status() -> dict:
    d = unreal_python_dir()
    try:
        hooked = UE_IMPORT.split("  #")[0] in (d / "init_unreal.py").read_text(encoding="utf-8")
    except OSError:
        hooked = False
    return {"ok": (d / UE_HELPER).exists() and hooked, "folder": str(d)}


# ------------------------------------------------------------------ all
# ------------------------------------------------------------------ DaVinci Resolve
RESOLVE_SCRIPT = "Send to ProjectIQ.lua"


def resolve_fusion_dir() -> Path | None:
    """Resolve's per-user Fusion folder (Scripts, Macros…): %APPDATA%\\Blackmagic Design\\DaVinci Resolve\\Support\\Fusion
    on Windows, ~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion on a Mac."""
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "Blackmagic Design" / "DaVinci Resolve"
        return base / "Fusion" if base.exists() else None
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    base = Path(appdata) / "Blackmagic Design" / "DaVinci Resolve"
    if not base.exists():
        return None
    return base / "Support" / "Fusion" if (base / "Support").exists() or not (base / "Fusion").exists() \
        else base / "Fusion"


def install_resolve() -> str | None:
    """Workspace › Scripts › Send to ProjectIQ inside Resolve (Lua, so it runs in the free DaVinci Resolve and in
    Studio without external scripting or Python). It writes the open project for ProjectIQ to analyse."""
    root = resolve_fusion_dir()
    if root is None:
        return None
    from .analysis import resolve_sent_file
    out = resolve_sent_file()
    out.parent.mkdir(parents=True, exist_ok=True)
    text = integration_script("resolve", RESOLVE_SCRIPT).read_text(encoding="utf-8")
    text = text.replace("__PIQ_OUT__", str(out))
    dst = root / "Scripts" / "Utility" / RESOLVE_SCRIPT
    if not (dst.exists() and dst.read_text(encoding="utf-8", errors="replace") == text):
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text, encoding="utf-8")
    return str(dst)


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
        if apps.get("resolve", {}).get("installed") or resolve_fusion_dir() is not None:
            out["resolve"] = install_resolve()
    except Exception as e:
        out["resolve_error"] = str(e)
    try:
        if apps["aftereffects"]["installed"]:
            out["aftereffects"] = install_ae(elevate=False)
    except Exception as e:
        out["aftereffects_error"] = str(e)
    return out
