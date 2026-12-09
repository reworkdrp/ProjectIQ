"""ProjectIQ AI, running on this computer: no key, no account, nothing leaves the PC.

* Engine: llama.cpp's `llama-server` (Vulkan build on Windows — NVIDIA, AMD and Intel graphics, falling back to the
  processor; Metal on Apple Silicon Macs). It sizes itself to the graphics card's free memory (`--fit`, on by default).
* Model: Qwen3-VL 4B Instruct (Apache-2.0), which also reads images (renders, previews, screenshots).
* Both are downloaded once, the first time an AI feature is used, with resume and SHA-256 checks (MANIFEST).
* The server starts on demand on 127.0.0.1 with a random per-session key, stops after IDLE_STOP seconds without use,
  and is stopped while ProjectIQ's render queue renders so the graphics card is free for the render.
"""
from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from .paths import data_dir

ENGINE_TAG = "b13095"
_GH = f"https://github.com/ggml-org/llama.cpp/releases/download/{ENGINE_TAG}/"
_HF = "https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/resolve/main/"
MODEL_FILE = "Qwen3VL-4B-Instruct-Q4_K_M.gguf"
VISION_FILE = "mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf"

# name -> (url, size in bytes, sha256). Sizes/checksums pinned from the files on the official release pages.
MANIFEST: dict[str, dict[str, tuple[str, int, str]]] = {
    "model": {
        MODEL_FILE: (_HF + MODEL_FILE, 2497281664,
                     "66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a"),
        VISION_FILE: (_HF + VISION_FILE, 453974304,
                      "30ba2c7dd3127a4561b6cba9d13d0f711c91bdb38742e2f56d73c8cb596bd06d"),
    },
    "win32": {f"llama-{ENGINE_TAG}-bin-win-vulkan-x64.zip": (_GH + f"llama-{ENGINE_TAG}-bin-win-vulkan-x64.zip", 38728938,
                                                              "395ef4423a89f14d61bf835a731425fc1bbc762c5698ce06cc5611564227e88d")},
    "darwin": {f"llama-{ENGINE_TAG}-bin-macos-arm64.tar.gz":
               (_GH + f"llama-{ENGINE_TAG}-bin-macos-arm64.tar.gz", 17239380,
                "7b601373bd62645d9020adc6b254e82d39c37eb6ce2432627acd2cecab2275e6")},
    "linux": {f"llama-{ENGINE_TAG}-bin-ubuntu-x64.tar.gz": (_GH + f"llama-{ENGINE_TAG}-bin-ubuntu-x64.tar.gz", 0, "")},
}
CONTEXT = 16384
IDLE_STOP = 600
LABEL = "ProjectIQ AI (on this computer)"


class LocalAIError(Exception):
    pass


def ai_dir() -> Path:
    d = data_dir() / "AI"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _platform() -> str:
    return "win32" if sys.platform == "win32" else "darwin" if sys.platform == "darwin" else "linux"


def downloads() -> dict[str, tuple[str, int, str]]:
    return {**MANIFEST[_platform()], **MANIFEST["model"]}


def download_size() -> int:
    return sum(s for _, s, _ in downloads().values())


def _marker() -> Path:
    return ai_dir() / f"ready-{ENGINE_TAG}.json"


def installed() -> bool:
    try:
        info = json.loads(_marker().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return all((ai_dir() / n).exists() for n in MANIFEST["model"]) and Path(info.get("server", "")).exists()


def supported() -> tuple[bool, str]:
    """Can this computer run it? Apple Silicon or 64-bit Windows, and enough disk space."""
    import platform
    from .paths import apple_silicon
    if sys.platform == "darwin" and not apple_silicon():
        return False, "ProjectIQ AI needs a Mac with Apple Silicon (M1 or newer)."
    if sys.platform == "win32" and platform.machine().lower() not in ("amd64", "x86_64"):
        return False, "ProjectIQ AI needs 64-bit Windows on an Intel or AMD processor."
    need = download_size() * 2 + (1 << 30)
    try:
        free = shutil.disk_usage(ai_dir()).free
    except OSError:
        free = need
    if free < need:
        return False, f"ProjectIQ AI needs about {need / 1e9:.0f} GB of free disk space for its one-time download."
    return True, ""


# ------------------------------------------------------------------ one-time download
def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _fetch(name: str, url: str, size: int, sha: str, progress, done_before: int, total: int, cancel) -> None:
    dst = ai_dir() / name
    if dst.exists() and (not size or dst.stat().st_size == size) and (not sha or _sha256(dst) == sha):
        return
    part = dst.with_name(name + ".part")
    have = part.stat().st_size if part.exists() else 0
    if size and have > size:
        part.unlink()
        have = 0
    headers = {"User-Agent": "ProjectIQ"}
    if have:
        headers["Range"] = f"bytes={have}-"
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 416 and size and have == size:       # the partial file is already complete
            r = None
        else:
            raise LocalAIError(f"Couldn't download {name} (HTTP {e.code}). Check your internet connection and try "
                               f"again — the download resumes where it stopped.") from e
    except (urllib.error.URLError, OSError) as e:
        raise LocalAIError("Couldn't reach the download server. Check your internet connection and try again — the "
                           "download resumes where it stopped.") from e
    if r is not None:
        if have and r.status != 206:                   # server ignored the range: start over
            have = 0
        with r, open(part, "ab" if have else "wb") as f:
            got = have
            last = 0.0
            while True:
                if cancel is not None and cancel.is_set():
                    raise LocalAIError("Cancelled — the download resumes from here next time.")
                b = r.read(1 << 20)
                if not b:
                    break
                f.write(b)
                got += len(b)
                if progress and time.time() - last > 0.25:
                    last = time.time()
                    progress(done_before + got, total)
    if size and part.stat().st_size != size:
        raise LocalAIError(f"The download of {name} was incomplete. Try again — it resumes where it stopped.")
    if sha and _sha256(part) != sha:
        part.unlink()
        raise LocalAIError(f"{name} didn't match its checksum, so it was deleted. Try again.")
    os.replace(part, dst)


def _unpack_engine(archive: Path) -> Path:
    eng = ai_dir() / f"engine-{ENGINE_TAG}"
    if eng.exists():
        shutil.rmtree(eng, ignore_errors=True)
    eng.mkdir(parents=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for m in z.infolist():
                target = (eng / m.filename).resolve()
                if eng.resolve() not in target.parents and target != eng.resolve():
                    raise LocalAIError("The AI engine download looks damaged.")
            z.extractall(eng)
    else:
        with tarfile.open(archive) as t:
            for m in t.getmembers():
                target = (eng / m.name).resolve()
                if (eng.resolve() not in target.parents and target != eng.resolve()) or m.issym() and \
                        os.path.isabs(m.linkname):
                    raise LocalAIError("The AI engine download looks damaged.")
            t.extractall(eng)
    names = ("llama-server.exe",) if sys.platform == "win32" else ("llama-server",)
    srv = next((Path(dp) / f for dp, _, fs in os.walk(eng) for f in fs if f in names), None)
    if srv is None:
        raise LocalAIError("The AI engine download didn't contain the server.")
    if sys.platform != "win32":
        for dp, _, fs in os.walk(srv.parent):
            for f in fs:
                p = Path(dp) / f
                if p.is_file() and not p.is_symlink():
                    p.chmod(p.stat().st_mode | 0o755 if f.startswith("llama") else p.stat().st_mode)
    return srv


def install(progress=None, cancel=None) -> None:
    """Download (resumable, checksummed) and unpack everything once. progress(done_bytes, total_bytes)."""
    ok, why = supported()
    if not ok:
        raise LocalAIError(why)
    files = downloads()
    total = download_size() or 1
    done = 0
    for name, (url, size, sha) in files.items():
        _fetch(name, url, size, sha, progress, done, total, cancel)
        done += size or (ai_dir() / name).stat().st_size
    engine_archive = next(ai_dir() / n for n in MANIFEST[_platform()])
    srv = _unpack_engine(engine_archive)
    _marker().write_text(json.dumps({"server": str(srv), "tag": ENGINE_TAG, "model": MODEL_FILE,
                                     "at": time.time()}), encoding="utf-8")
    if progress:
        progress(total, total)


def remove() -> None:
    stop()
    shutil.rmtree(ai_dir(), ignore_errors=True)


# ------------------------------------------------------------------ the local server
_lock = threading.RLock()
_sink = threading.local()          # stream_to(): where the text goes while it's being written


class stream_to:
    """with stream_to(cb): every AI answer on this thread is passed to cb(text_so_far) as it's written."""

    def __init__(self, cb):
        self.cb = cb

    def __enter__(self):
        self.prev = getattr(_sink, "cb", None)
        _sink.cb = self.cb
        return self

    def __exit__(self, *a):
        _sink.cb = self.prev
_srv: dict = {"proc": None, "port": 0, "key": "", "last": 0.0, "cpu_only": False, "log": None}
_paused = threading.Event()


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _healthy(port: int, key: str) -> bool:
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/health", headers={"Authorization": f"Bearer {key}"})
        return urllib.request.urlopen(req, timeout=3).status == 200
    except Exception:
        return False


def _launch(cpu_only: bool) -> None:
    info = json.loads(_marker().read_text(encoding="utf-8"))
    srv = Path(info["server"])
    port, key = _free_port(), secrets.token_urlsafe(24)
    args = [str(srv), "-m", str(ai_dir() / MODEL_FILE), "--mmproj", str(ai_dir() / VISION_FILE),
            "--host", "127.0.0.1", "--port", str(port), "-c", str(CONTEXT), "--no-webui", "--api-key", key,
            "--parallel", "1"]
    if cpu_only:
        args += ["--device", "none", "--no-mmproj-offload"]
    log = open(ai_dir() / "server.log", "w", encoding="utf-8", errors="replace")
    flags = 0x08000000 if sys.platform == "win32" else 0            # CREATE_NO_WINDOW
    proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, cwd=str(srv.parent), creationflags=flags,
                            stdin=subprocess.DEVNULL)
    _srv.update(proc=proc, port=port, key=key, cpu_only=cpu_only, log=log, last=time.time())
    t0 = time.time()
    while time.time() - t0 < 240:
        if proc.poll() is not None:
            break
        if _healthy(port, key):
            return
        time.sleep(0.5)
    _kill()
    raise LocalAIError("start")


def _kill() -> None:
    p = _srv.get("proc")
    if p is not None and p.poll() is None:
        p.terminate()
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
    if _srv.get("log"):
        try:
            _srv["log"].close()
        except Exception:
            pass
    _srv.update(proc=None, port=0, key="", log=None)


def _server_tail() -> str:
    try:
        return (ai_dir() / "server.log").read_text(encoding="utf-8", errors="replace")[-1500:]
    except OSError:
        return ""


def ensure_running() -> tuple[int, str]:
    if _paused.is_set():
        raise LocalAIError("ProjectIQ AI is paused while your render runs, so the graphics card is free for it. "
                           "It's back as soon as the render queue finishes.")
    if not installed():
        raise LocalAIError("needs-setup")
    with _lock:
        p = _srv.get("proc")
        if p is not None and p.poll() is None and _healthy(_srv["port"], _srv["key"]):
            _srv["last"] = time.time()
            return _srv["port"], _srv["key"]
        _kill()
        for cpu in ((_srv["cpu_only"],) if _srv["cpu_only"] else (False, True)):
            try:
                _launch(cpu)
                _start_idle_watch()
                return _srv["port"], _srv["key"]
            except LocalAIError:
                continue
        raise LocalAIError("ProjectIQ AI couldn't start on this computer.\n\n" + _server_tail())


def stop() -> None:
    with _lock:
        _kill()


def pause_for_render(on: bool) -> None:
    """The render queue calls this: the AI steps aside (frees the graphics card) while ProjectIQ renders."""
    if on:
        _paused.set()
        stop()
    else:
        _paused.clear()


_watch = {"on": False}


def _start_idle_watch() -> None:
    if _watch["on"]:
        return
    _watch["on"] = True

    def loop():
        while True:
            time.sleep(30)
            with _lock:
                if _srv.get("proc") is not None and time.time() - _srv["last"] > IDLE_STOP:
                    _kill()
    threading.Thread(target=loop, daemon=True, name="projectiq-ai-idle").start()


def _image_part(img) -> dict:
    if isinstance(img, (bytes, bytearray)):
        data, mime = bytes(img), "image/png"
    else:
        p = Path(img)
        data = p.read_bytes()
        mime = mimetypes.guess_type(p.name)[0] or "image/png"
    if mime not in ("image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp"):
        mime = "image/png"
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64," + base64.b64encode(data).decode()}}


def chat(system: str, messages: list[dict], images: list | None = None, max_tokens: int = 1200,
         temperature: float = 0.3, json_mode: bool = False) -> str:
    """json_mode: the engine can only produce valid JSON (grammar-constrained), for features that parse the answer."""
    port, key = ensure_running()
    msgs = [{"role": "system", "content": system}]
    for m in messages:
        msgs.append({"role": m["role"], "content": m["content"]})
    if images:
        last = max(i for i, m in enumerate(msgs) if m["role"] == "user") if any(m["role"] == "user" for m in msgs) \
            else None
        if last is None:
            msgs.append({"role": "user", "content": ""})
            last = len(msgs) - 1
        text = msgs[last]["content"] if isinstance(msgs[last]["content"], str) else ""
        msgs[last]["content"] = [{"type": "text", "text": text}] + [_image_part(i) for i in images]
    body = {"messages": msgs, "max_tokens": max_tokens, "temperature": temperature}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    sink = None if json_mode else getattr(_sink, "cb", None)
    if sink is not None:
        body["stream"] = True
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=900) as r:
            if sink is not None:
                return _read_stream(r, sink)
            j = json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:400]
        if e.code == 400 and "context" in detail.lower():
            raise LocalAIError("That was too much for ProjectIQ AI to read at once. Try a shorter question or fewer "
                               "images.") from e
        raise LocalAIError(f"ProjectIQ AI couldn't answer (error {e.code}). Try again.") from e
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        stop()
        raise LocalAIError("ProjectIQ AI stopped while answering. Try again.") from e
    _srv["last"] = time.time()
    text = (j.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    if isinstance(text, list):
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    return text.strip()


def _read_stream(r, sink) -> str:
    """Server-sent events from llama-server: 'data: {json}' lines with choices[0].delta.content, then [DONE]."""
    parts: list[str] = []
    last = 0.0
    for raw in r:
        line = raw.decode("utf-8", "replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            delta = (json.loads(data).get("choices") or [{}])[0].get("delta", {}).get("content") or ""
        except ValueError:
            continue
        if delta:
            parts.append(delta)
            if time.time() - last > 0.15:
                last = time.time()
                try:
                    sink("".join(parts))
                except Exception:
                    pass
    _srv["last"] = time.time()
    text = "".join(parts).strip()
    try:
        sink(text)
    except Exception:
        pass
    return text


def status() -> dict:
    run = _srv.get("proc") is not None and _srv["proc"].poll() is None
    return {"installed": installed(), "running": run, "cpu_only": _srv.get("cpu_only", False),
            "paused": _paused.is_set(), "size": download_size()}
