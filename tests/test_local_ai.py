"""ProjectIQ AI on this computer: one-time download (resume + checksum), starting the engine (graphics card, then
processor), chatting with images, pausing during renders, and which AI features are free."""
import hashlib
import http.server
import io
import json
import os
import socketserver
import sys
import tarfile
import threading
import time
import zipfile

import pytest

from projectiq.core import ai, localai
from projectiq.core.licensing import ProRequired

from PySide6.QtWidgets import QApplication
from projectiq.core import db as dbmod


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    old = dbmod._db
    dbmod._db = dbmod.Database(tmp_path / "t.db")
    dbmod._db.set_setting("trial_started", time.time())
    monkeypatch.setattr("projectiq.core.licensing._trial_marker_get", lambda: None)
    yield dbmod._db
    dbmod._db = old


FAKE_SERVER = r'''#!/usr/bin/env python3
import json, sys, os
from http.server import BaseHTTPRequestHandler, HTTPServer
a = sys.argv
port, key = int(a[a.index("--port") + 1]), a[a.index("--api-key") + 1]
cpu = "--device" in a and a[a.index("--device") + 1] == "none"
if os.environ.get("PIQ_FAKE_GPU_FAILS") and not cpu:
    sys.exit(3)                                   # the graphics card can't start it: ProjectIQ retries on the CPU
log = os.environ.get("PIQ_FAKE_LOG")
if log:
    open(log, "a").write(json.dumps(a[1:]) + "\n")
class H(BaseHTTPRequestHandler):
    def log_message(self, *x): pass
    def _ok(self, obj):
        b = json.dumps(obj).encode(); self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        self._ok({"status": "ok"}) if self.path == "/health" else self.send_error(404)
    def do_POST(self):
        if self.headers.get("Authorization") != "Bearer " + key:
            self.send_error(401); return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        last = body["messages"][-1]["content"]
        n_img = sum(1 for p in last if isinstance(p, dict) and p.get("type") == "image_url") if isinstance(last, list) else 0
        text = f"seen {n_img} image(s); system={body['messages'][0]['content'][:8]}; cpu={cpu}"
        if body.get("stream"):
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
            for word in text.split(" "):
                chunk = {"choices": [{"delta": {"content": word + " "}}]}
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode()); self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n"); return
        self._ok({"choices": [{"message": {"content": text}}]})
HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "data"))
    localai.stop()
    localai._srv.update(cpu_only=False)
    localai._paused.clear()
    yield tmp_path
    localai.stop()


def _files_server(files: dict):
    """A local web server that serves files and honours Range requests (resume)."""
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            data = files.get(self.path.lstrip("/"))
            if data is None:
                self.send_error(404)
                return
            start = 0
            rng = self.headers.get("Range")
            if rng:
                start = int(rng.split("=")[1].split("-")[0])
                self.send_response(206)
            else:
                self.send_response(200)
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            self.wfile.write(data[start:])
    srv = socketserver.TCPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/"


def _engine_tgz() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        data = FAKE_SERVER.encode()
        info = tarfile.TarInfo("build/bin/llama-server")
        info.size, info.mode = len(data), 0o644
        t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _manifest(monkeypatch, base, files):
    plat = localai._platform()
    eng = next(n for n in files if "llama" in n)
    m = {"model": {n: (base + n, len(d), hashlib.sha256(d).hexdigest()) for n, d in files.items() if n != eng},
         plat: {eng: (base + eng, len(files[eng]), hashlib.sha256(files[eng]).hexdigest())}}
    monkeypatch.setattr(localai, "MANIFEST", m)
    monkeypatch.setattr(localai, "MODEL_FILE", "model.gguf")
    monkeypatch.setattr(localai, "VISION_FILE", "vision.gguf")


@pytest.mark.skipif(sys.platform == "win32", reason="the fake engine is a Python script (Unix shebang)")
def test_download_resume_checksum_start_chat_and_pause(home, monkeypatch, tmp_path):
    files = {"model.gguf": os.urandom(300_000), "vision.gguf": os.urandom(50_000),
             "llama-test-bin.tar.gz": _engine_tgz()}
    srv, base = _files_server(files)
    _manifest(monkeypatch, base, files)
    assert not localai.installed() and localai.download_size() == sum(len(d) for d in files.values())
    # an interrupted earlier download resumes from where it stopped
    part = localai.ai_dir() / "model.gguf.part"
    part.write_bytes(files["model.gguf"][:120_000])
    seen = []
    localai.install(lambda d, t: seen.append((d, t)))
    assert localai.installed() and seen[-1][0] == seen[-1][1]
    assert (localai.ai_dir() / "model.gguf").read_bytes() == files["model.gguf"]
    # chat: starts the engine on demand, sends images, uses a random per-session key
    log = tmp_path / "args.log"
    monkeypatch.setenv("PIQ_FAKE_LOG", str(log))
    img = tmp_path / "r.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n0000")
    out = localai.chat("SYSTEMPROMPT", [{"role": "user", "content": "hi"}], images=[str(img), str(img)])
    assert out.startswith("seen 2 image(s); system=SYSTEMPR") and "cpu=False" in out
    args = json.loads(log.read_text().splitlines()[-1])
    assert args[args.index("--host") + 1] == "127.0.0.1" and "--no-webui" in args and "--api-key" in args
    assert args[args.index("-c") + 1] == str(localai.CONTEXT) and "--mmproj" in args
    assert localai.status()["running"]
    # answers stream in while they're written
    pieces = []
    with localai.stream_to(pieces.append):
        out2 = localai.chat("s", [{"role": "user", "content": "x"}])
    assert out2.startswith("seen 0 image(s)") and pieces and pieces[-1] == out2 and len(pieces[0]) <= len(out2)
    # JSON answers are never streamed (the feature parses the whole answer)
    pieces.clear()
    with localai.stream_to(pieces.append):
        localai.chat("s", [{"role": "user", "content": "x"}], json_mode=True)
    assert pieces == []
    # a render pauses it (frees the graphics card), then it comes back
    localai.pause_for_render(True)
    assert not localai.status()["running"]
    with pytest.raises(localai.LocalAIError, match="paused while your render"):
        localai.chat("s", [{"role": "user", "content": "x"}])
    localai.pause_for_render(False)
    assert localai.chat("s", [{"role": "user", "content": "x"}]).startswith("seen 0")
    localai.remove()
    assert not localai.installed()
    srv.shutdown()


@pytest.mark.skipif(sys.platform == "win32", reason="the fake engine is a Python script (Unix shebang)")
def test_falls_back_to_the_processor(home, monkeypatch):
    files = {"model.gguf": b"m" * 1000, "vision.gguf": b"v" * 100, "llama-test-bin.tar.gz": _engine_tgz()}
    srv, base = _files_server(files)
    _manifest(monkeypatch, base, files)
    localai.install()
    monkeypatch.setenv("PIQ_FAKE_GPU_FAILS", "1")
    assert "cpu=True" in localai.chat("s", [{"role": "user", "content": "x"}])
    assert localai.status()["cpu_only"]
    srv.shutdown()


def test_damaged_download_is_rejected(home, monkeypatch):
    files = {"model.gguf": b"good" * 1000, "vision.gguf": b"v" * 100, "llama-test-bin.tar.gz": _engine_tgz()}
    srv, base = _files_server(files)
    _manifest(monkeypatch, base, files)
    m = dict(localai.MANIFEST["model"])
    m["model.gguf"] = (m["model.gguf"][0], m["model.gguf"][1], "0" * 64)     # wrong checksum
    monkeypatch.setitem(localai.MANIFEST, "model", m)
    with pytest.raises(localai.LocalAIError, match="checksum"):
        localai.install()
    assert not (localai.ai_dir() / "model.gguf").exists() and not localai.installed()
    srv.shutdown()


def test_unsafe_archive_paths_are_refused(home):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("../../evil.txt", "x")
    p = localai.ai_dir() / "bad.zip"
    p.write_bytes(buf.getvalue())
    with pytest.raises(localai.LocalAIError):
        localai._unpack_engine(p)


def test_pinned_downloads_are_complete():
    for plat in ("win32", "darwin"):
        for name, (url, size, sha) in localai.MANIFEST[plat].items():
            assert url.startswith("https://github.com/ggml-org/llama.cpp/releases/download/") and name in url
    for name, (url, size, sha) in localai.MANIFEST["model"].items():
        assert url.startswith("https://huggingface.co/Qwen/") and size > 1e8 and len(sha) == 64


# ------------------------------------------------------------------ free vs Pro, and never a key
def _plan(db, plan):
    from projectiq.core.licensing import get_license
    db.set_setting("license_key", None)
    db.set_setting("store_token", None)
    db.set_setting("trial_started", time.time() if plan == "trial" else time.time() - 30 * 86400)
    assert get_license().plan in (plan, "free")


def test_free_ai_works_without_pro_and_pro_ai_needs_it(fresh_db, local_ai):
    _plan(fresh_db, "free")
    assert ai.perf_advice({"session": 1}).startswith("## Summary")           # free for everyone
    with pytest.raises(ProRequired):
        ai.assistant_reply([{"role": "user", "content": "hi"}], None)
    _plan(fresh_db, "trial")
    assert ai.assistant_reply([{"role": "user", "content": "hi"}], None).startswith("## Summary")


def test_run_ai_never_asks_for_a_key(app, fresh_db, monkeypatch):
    from projectiq.ui import ai_ui
    assert not hasattr(ai_ui, "connect_ai")                                  # the paste-a-key box is gone
    monkeypatch.setattr(localai, "installed", lambda: False)
    errs = []
    ai_ui.run_ai(None, lambda: "x", lambda t: None, errs.append)          # setup declined in tests
    assert errs and "api key" not in errs[0].lower() and "paste" not in errs[0].lower() and "GB" in errs[0]


@pytest.mark.real_arch
def test_intel_mac_is_told_ai_needs_apple_silicon(monkeypatch):
    from projectiq.core import paths
    monkeypatch.setattr(localai.sys, "platform", "darwin")
    monkeypatch.setattr(paths, "apple_silicon", lambda: False)
    ok, why = localai.supported()
    assert not ok and "Apple Silicon" in why


@pytest.mark.real_arch
def test_rosetta_counts_as_apple_silicon(monkeypatch):
    from projectiq.core import paths
    import platform, subprocess
    monkeypatch.setattr(paths.sys, "platform", "darwin")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "1\n", ""))
    assert paths.apple_silicon() is True
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "0\n", ""))
    assert paths.apple_silicon() is False


def _drive_setup_window(actions):
    """Clicks buttons in the modal setup window by their text, in order, as a person would."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QDialog, QPushButton
    seen = []

    def step():
        dlg = next((w for w in QApplication.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible()), None)
        if dlg is None or not actions:
            if actions:
                QTimer.singleShot(50, step)
            return
        want, cond = actions[0]
        btn = next((b for b in dlg.findChildren(QPushButton) if b.text() == want and b.isEnabled()), None)
        if btn is None or (cond and not cond(dlg)):
            QTimer.singleShot(50, step)
            return
        seen.append(want)
        actions.pop(0)
        btn.click()
        QTimer.singleShot(50, step)
    QTimer.singleShot(50, step)
    return seen


@pytest.mark.real_ai_setup
def test_setup_window_downloads_with_progress_and_can_cancel_and_retry(monkeypatch):
    """The real window, real background worker: Download → Cancel → Try again → finished."""
    import threading
    import time as _t
    from PySide6.QtWidgets import QApplication, QLabel
    from projectiq.ui import ai_ui
    QApplication.instance() or QApplication([])
    calls, state = [], {"done": False}

    def fake_install(progress=None, cancel=None):
        calls.append(cancel)
        assert isinstance(cancel, threading.Event)
        for i in range(1, 41):
            if cancel.is_set():
                raise localai.LocalAIError("Cancelled — the download resumes from here next time.")
            progress(i * 75_000_000, 3_000_000_000)
            _t.sleep(0.02 if len(calls) > 1 else 0.1)
        state["done"] = True

    monkeypatch.setattr(localai, "installed", lambda: state["done"])
    monkeypatch.setattr(localai, "supported", lambda: (True, ""))
    monkeypatch.setattr(localai, "install", fake_install)

    def msg_has(text):
        return lambda d: any(text in l.text() for l in d.findChildren(QLabel))
    seen = _drive_setup_window([("Download and set up", None), ("Cancel", msg_has("GB")),
                                ("Try again", msg_has("Cancelled"))])
    assert ai_ui.setup_ai(None) is True
    assert seen == ["Download and set up", "Cancel", "Try again"]
    assert len(calls) == 2 and state["done"]
