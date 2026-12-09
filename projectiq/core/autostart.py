"""Start ProjectIQ in the background when you log in. Windows: the current user's Run key. macOS: a LaunchAgent in
~/Library/LaunchAgents. Installed builds only."""
from __future__ import annotations

import os
import plistlib
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "ProjectIQ"
AGENT_LABEL = "com.projectiq.app"


def supported() -> bool:
    return sys.platform in ("win32", "darwin") and bool(getattr(sys, "frozen", False))


def command() -> str:
    return f'"{sys.executable}" --background'


def _agent() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{AGENT_LABEL}.plist"


def enabled() -> bool:
    if sys.platform == "darwin":
        return _agent().exists()
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            val, _ = winreg.QueryValueEx(k, VALUE)
            return bool(val)
    except OSError:
        return False


def set_enabled(on: bool) -> bool:
    """Returns True when the change was applied."""
    if not supported():
        return False
    if sys.platform == "darwin":
        try:
            if on:
                _agent().parent.mkdir(parents=True, exist_ok=True)
                with open(_agent(), "wb") as f:
                    plistlib.dump({"Label": AGENT_LABEL, "ProgramArguments": [sys.executable, "--background"],
                                   "RunAtLoad": True, "ProcessType": "Interactive"}, f)
            elif _agent().exists():
                os.remove(_agent())
            return True
        except OSError:
            return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, command())
            else:
                try:
                    winreg.DeleteValue(k, VALUE)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False
