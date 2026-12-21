"""Shared test setup: isolated data folder, no registry writes, and Pro features available through the trial
(tests that need the Free plan set it explicitly)."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["PROJECTIQ_TEST"] = "1"
os.environ.setdefault("PROJECTIQ_EARLY_ACCESS", "0")   # tests check the Free/Pro split; early access has its own test
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# always a throwaway data folder: never touch the real %LOCALAPPDATA%\\ProjectIQ of the PC running the tests
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="piq_test_")
# and a throwaway home folder, so Documents/ProjectIQ Versions, Enhanced, Packs… are never the real ones
_HOME = tempfile.mkdtemp(prefix="piq_home_")
os.environ["HOME"] = os.environ["USERPROFILE"] = _HOME
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from projectiq.core.db import get_db  # noqa: E402

if get_db().get_setting("trial_started") is None:
    get_db().set_setting("trial_started", time.time())


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _project_files_exist(request, monkeypatch):
    """Most tests use made-up project paths; AI features refuse projects whose file isn't real, so those checks
    are switched off unless a test is marked real_validation (tests/test_validation.py covers them)."""
    if request.node.get_closest_marker("real_validation"):
        return
    from projectiq.core import ai
    monkeypatch.setattr(ai, "validate_project_file", lambda *a, **k: None)
    monkeypatch.setattr(ai, "require_valid", lambda *a, **k: None)


def pytest_configure(config):
    config.addinivalue_line("markers", "real_validation: run the real project-file checks")
    config.addinivalue_line("markers", "real_arch: use the computer's real processor type (no Apple Silicon stand-in)")
    config.addinivalue_line("markers", "real_ai_setup: run the real local-AI setup steps")


@pytest.fixture(autouse=True)
def _settle_background_work():
    """Background workers (previews, analysis) from one test must not run on into the next test's database."""
    yield
    try:
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().waitForDone(30000)
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture(autouse=True)
def _no_ai_setup_window(request, monkeypatch):
    """The one-time ProjectIQ AI download window is modal; tests never download 3 GB, so it reports 'not set up'."""
    if "real_ai_setup" in request.keywords:
        return
    try:
        import projectiq.ui.ai_ui as ai_ui
        monkeypatch.setattr(ai_ui, "setup_ai", lambda parent=None: False)
    except Exception:
        pass


@pytest.fixture
def local_ai(monkeypatch):
    """Stands in for the local model: marks ProjectIQ AI as set up and records what each request would read."""
    from projectiq.core import localai
    calls = []

    def fake_chat(system, messages, images=None, max_tokens=1200, temperature=0.3, json_mode=False):
        calls.append({"system": system, "messages": messages, "images": list(images or []),
                      "max_tokens": max_tokens})
        return "## Summary\nReply number %d" % len(calls)
    monkeypatch.setattr(localai, "installed", lambda: True)
    monkeypatch.setattr(localai, "chat", fake_chat)
    return calls


@pytest.fixture(autouse=True)
def _pretend_apple_silicon(monkeypatch, request):
    """Tests run on Intel Macs too; the AI tests need the Apple Silicon path unless a test says otherwise."""
    if "real_arch" in request.keywords:
        return
    from projectiq.core import paths
    monkeypatch.setattr(paths, "apple_silicon", lambda: True)

