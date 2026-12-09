"""Filesystem locations used by ProjectIQ (works from source and from a frozen build)."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def apple_silicon() -> bool:
    """True on an Apple Silicon Mac, also when ProjectIQ itself runs through Rosetta (Intel build)."""
    import platform
    if sys.platform != "darwin":
        return False
    if platform.machine() == "arm64":
        return True
    try:
        import subprocess
        out = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], capture_output=True,
                             text=True, timeout=5).stdout.strip()
        return out == "1"
    except (OSError, subprocess.SubprocessError):
        return False


def resource_root() -> Path:
    """Folder that holds bundled resources (integration scripts, assets)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "projectiq"
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    """Per-user writable data folder: %LOCALAPPDATA%\\ProjectIQ on Windows, ~/Library/Application Support/ProjectIQ
    on macOS."""
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    if not base:
        if sys.platform == "darwin":
            base = str(Path.home() / "Library" / "Application Support")
        else:
            base = str(Path.home() / (".local/share" if sys.platform != "win32" else "AppData/Local"))
    path = Path(base) / "ProjectIQ"
    path.mkdir(parents=True, exist_ok=True)
    return path


def thumbs_dir() -> Path:
    p = data_dir() / "thumbnails"
    p.mkdir(parents=True, exist_ok=True)
    return p


def reports_dir() -> Path:
    p = data_dir() / "reports"
    p.mkdir(parents=True, exist_ok=True)
    return p


def optimised_dir() -> Path:
    p = Path.home() / "Documents" / "ProjectIQ Optimised"
    p.mkdir(parents=True, exist_ok=True)
    return p


def integration_script(app: str, name: str) -> Path:
    return resource_root() / "integrations" / app / name
