"""Read the project that's open in After Effects, without the user running any script by hand.

ProjectIQ writes a small script (ProjectIQ_Export.jsx with an output path) and asks the running After Effects to
run it (`AfterFX.exe -r <script>`); the script writes JSON that the Composition Inspector, Expression Debugger,
Memory check, Precomp map and Render Queue check read.

After Effects only lets scripts write files when Preferences › Scripting & Expressions › "Allow Scripts to Write
Files and Access Network" is on; if it's off the export never appears and we say exactly that.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .apps import detect_apps
from .paths import integration_script
from .runner import RunError

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
PREF_HINT = ("In After Effects open Edit › Preferences › Scripting & Expressions and turn on “Allow Scripts to Write "
             "Files and Access Network”, then try again.")


def ae_running() -> bool:
    try:
        import psutil
        return any((p.info.get("name") or "").lower() in ("afterfx.exe", "afterfx", "after effects")
                   for p in psutil.process_iter(["name"]))
    except Exception:
        return False


def build_script(out_json: str) -> str:
    body = integration_script("aftereffects", "ProjectIQ_Export.jsx").read_text(encoding="utf-8")
    out = out_json.replace("\\", "/").replace('"', '\\"')
    return f'var PIQ_OUT = "{out}";\nvar PIQ_SILENT = true;\n' + body


def export_open_project(timeout: float = 90.0, cancel=None) -> str:
    """Returns the path of the JSON written by After Effects for its open project."""
    info = detect_apps().get("aftereffects") or {}
    exe = info.get("path")
    if not exe or not Path(exe).exists():
        raise RunError("After Effects wasn't found on this PC. Set its location in Settings › Connected apps.")
    if not ae_running():
        raise RunError("After Effects isn't running. Open your project in After Effects, then try again.")
    folder = Path(tempfile.mkdtemp(prefix="piq_ae_"))
    out_json = folder / "export.projectiq.json"
    script = folder / "projectiq_export.jsx"
    script.write_text(build_script(str(out_json)), encoding="utf-8")
    subprocess.Popen([exe, "-r", str(script)], creationflags=_NO_WINDOW,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cancel is not None and cancel.is_set():
            raise RunError("Cancelled.")
        if out_json.exists() and out_json.stat().st_size > 0:
            time.sleep(0.5)           # let After Effects finish writing
            return str(out_json)
        time.sleep(0.5)
    raise RunError("After Effects didn't answer. If it showed a message about scripts writing files: " + PREF_HINT +
                   " Also make sure no dialog is open in After Effects.")
