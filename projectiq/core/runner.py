"""Safe subprocess execution of host applications (Blender, After Effects) and ffmpeg."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class RunError(RuntimeError):
    pass


def _env() -> dict:
    env = os.environ.copy()
    # Make sure Blender never picks up a user Python that could interfere
    for k in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"):
        env.pop(k, None)
    return env


def run_blender(blender: str, blend: str | None, script: Path, script_args: list[str], timeout: int = 900,
                on_line: Callable[[str], None] | None = None, cancel: threading.Event | None = None,
                factory: bool = True, on_start: Callable[[int], None] | None = None) -> str:
    """Run Blender headless with auto-run scripts DISABLED and factory settings (no user add-ons).
    factory=False keeps the user's own preferences (only used to add ProjectIQ's asset library to them)."""
    if not blender or not Path(blender).exists():
        raise RunError("Blender was not found. Set its location in Settings › Connected apps.")
    cmd = [blender, "--background", *(["--factory-startup"] if factory else []), "--disable-autoexec",
           *([blend] if blend else []), "--python", str(script), "--", *script_args]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            errors="replace", creationflags=_NO_WINDOW, env=_env())
    if on_start:
        on_start(proc.pid)
    out_lines: list[str] = []
    start = time.time()

    def reader():
        for line in proc.stdout:  # type: ignore[union-attr]
            out_lines.append(line)
            if on_line:
                on_line(line.rstrip())

    th = threading.Thread(target=reader, daemon=True)
    th.start()
    while proc.poll() is None:
        if cancel is not None and cancel.is_set():
            proc.kill()
            raise RunError("Cancelled.")
        if time.time() - start > timeout:
            proc.kill()
            raise RunError(f"Blender did not finish within {timeout // 60} minutes.")
        time.sleep(0.1)
    th.join(timeout=2)
    return "".join(out_lines[-200:])


def blender_json(blender: str, blend: str | None, script: Path, extra: list[str] | None = None, **kw) -> dict:
    with tempfile.TemporaryDirectory(prefix="piq_") as td:
        out = os.path.join(td, "out.json")
        log = run_blender(blender, blend, script, [*(extra or []), out] if extra else [out], **kw)
        if not os.path.exists(out):
            tail = "\n".join(log.strip().splitlines()[-12:])
            raise RunError("Blender closed without producing results. This can happen with files from a newer "
                           f"Blender version or a corrupted file.\n\n{tail}")
        with open(out, encoding="utf-8") as fh:
            res = json.load(fh)
    if not res.get("ok"):
        raise RunError(res.get("error") or "Blender reported an error.")
    return res


def ffmpeg_exe() -> str | None:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        from shutil import which
        return which("ffmpeg")


def run_hidden(cmd: list[str], timeout: int = 3600, cancel: threading.Event | None = None) -> int:
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=_NO_WINDOW)
    start = time.time()
    while proc.poll() is None:
        if cancel is not None and cancel.is_set():
            proc.kill()
            raise RunError("Cancelled.")
        if time.time() - start > timeout:
            proc.kill()
            raise RunError("Timed out.")
        time.sleep(0.2)
    return proc.returncode
