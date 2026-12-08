"""End-to-end UI flows for the Pro tabs (AI calls mocked; consent prompt turned off for the test)."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp(prefix="piq_test_"))

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from test_pro import _report, fresh_db  # noqa: E402,F401
from projectiq.core import ai  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _wait(app, cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end and not cond():
        app.processEvents()
        time.sleep(0.02)
    return cond()


@pytest.fixture
def mocked_ai(fresh_db, monkeypatch):
    from projectiq.core.credentials import set_secret
    set_secret(fresh_db, "ai.anthropic_key", "k")
    fresh_db.set_setting("ai.provider", "anthropic")
    fresh_db.set_setting("ai.ask_before_sending", False)
    calls = []

    def fake_post(url, headers, body, timeout=180):
        calls.append(body)
        return {"content": [{"type": "text", "text": "## Summary\nReply number %d" % len(calls)}]}
    monkeypatch.setattr(ai, "_post", fake_post)
    return calls


def test_ai_analysis_flow(app, fresh_db, mocked_ai):
    from projectiq.ui.pages.ai_analysis import AIAnalysisPage
    rep = _report()
    pid = fresh_db.upsert_project(rep["path"], "blender")
    rid = fresh_db.save_report(pid, rep)
    page = AIAnalysisPage()
    page.resize(1200, 900)
    page.show()
    page.load(rid)
    assert page.ai_btn.isEnabled()
    page.run_ai()
    assert _wait(app, lambda: page.worker is None and page.ai_view.isVisible())
    assert "Reply number 1" in page.ai_view.toPlainText()
    saved = fresh_db.one("SELECT data FROM reports WHERE kind='ai_analysis'")
    assert saved and "Reply number 1" in json.loads(saved["data"])["ai"]
    sent = mocked_ai[0]["messages"][0]["content"][0]["text"]
    assert "predicted_slowdowns" in sent and "priorities" in sent
    page2 = AIAnalysisPage()                     # reopening shows the saved analysis
    page2.load(rid)
    assert "Reply number 1" in page2.ai_view.toPlainText() and page2.ai_btn.text() == "Run again"


def test_assistant_flow(app, fresh_db, mocked_ai):
    from projectiq.ui.pages.assistant import AssistantPage
    rep = _report()
    pid = fresh_db.upsert_project(rep["path"], "blender")
    rid = fresh_db.save_report(pid, rep)
    page = AssistantPage()
    page.resize(1200, 900)
    page.show()
    page.on_show()
    page.project.setCurrentIndex(page.project.findData(rid))
    page._ask("Why is it slow?")
    assert _wait(app, lambda: page.worker is None and len(page.messages) == 2)
    assert page.messages[1]["content"].endswith("Reply number 1")
    assert "selected_project" in mocked_ai[0]["messages"][0]["content"][0]["text"]
    page._ask("And the textures?")
    assert _wait(app, lambda: page.worker is None and len(page.messages) == 4)
    assert [m["role"] for m in mocked_ai[1]["messages"]] == ["user", "assistant", "user"]
    row = fresh_db.one("SELECT * FROM conversations")
    assert row["title"] == "Why is it slow?" and len(json.loads(row["messages"])) == 4
    page.new_chat()
    assert page.conv_id is None and page.messages == []
    page.open_conv(row["id"])
    assert len(page.messages) == 4
    texts = [l.text() for l in page.findChildren(QLabel)]
    assert any("Reply number 2" in t for t in texts)


def test_scene_doctor_compare_flow(app, fresh_db, mocked_ai, tmp_path, monkeypatch):
    from PIL import Image
    from projectiq.core.preview import image_stats
    from projectiq.ui.pages import enhance as enh
    before, after = tmp_path / "before.png", tmp_path / "after.png"
    Image.new("RGB", (64, 36), (20, 20, 30)).save(before)
    Image.new("RGB", (64, 36), (120, 110, 100)).save(after)
    rep = _report()
    pid = fresh_db.upsert_project(rep["path"], "blender")
    rid = fresh_db.save_report(pid, rep)
    page = enh.EnhancePage("doctor")
    page.resize(1200, 900)
    page.show()
    page.load(rid)
    page._inspect(str(before))                                 # free measured check
    res = json.loads(fresh_db.one("SELECT data FROM reports WHERE kind='scene_doctor'")["data"])
    assert res["stats"]["mean"] == image_stats(str(before))["mean"]
    page.ask_ai(res)
    assert _wait(app, lambda: page.worker is None and page.ai_box.isVisible())
    assert mocked_ai[0]["messages"][0]["content"][0]["type"] == "image"
    monkeypatch.setattr(enh.QFileDialog, "getOpenFileName", lambda *a, **k: (str(after), ""))
    page.compare_with(res)
    labels = [l.text() for l in page.findChildren(QLabel)]
    assert "Before and after" in labels and "Brightness" in labels


def test_assistant_creates_and_sees_images(app, fresh_db, mocked_ai, tmp_path, monkeypatch):
    from PIL import Image
    from projectiq.core import ai
    from projectiq.core.credentials import set_secret
    from projectiq.ui.pages.assistant import AssistantPage, ImageTile
    set_secret(fresh_db, "ai.openai_key", "sk-img")
    out = tmp_path / "made.png"
    Image.new("RGB", (64, 64), (20, 120, 200)).save(out)
    calls = []
    monkeypatch.setattr(ai, "generate_image", lambda prompt, size="1024x1024", reference=None, quality="auto":
                        calls.append((prompt, size, reference)) or {"path": str(out), "prompt": prompt, "model": "m"})
    page = AssistantPage()
    page.on_show()
    page.size.setCurrentIndex(1)                                    # Landscape
    page._ask("/image a blue glass sphere")
    assert _wait(app, lambda: page.worker is None and calls, 5)
    assert calls[0] == ("a blue glass sphere", "1536x1024", None)
    assert page.messages[-1]["images"] == [str(out)] and page.findChildren(ImageTile)
    # attach that image and ask about it: it goes to the chat model with the question
    page.attach(str(out))
    page._ask("What colour is this?")
    assert _wait(app, lambda: page.worker is None and len(page.messages) >= 4, 5)
    sent = mocked_ai[-1]["messages"][-1]["content"]
    assert any(p.get("type") == "image" for p in sent)
    assert page.attached == []                                       # attachments clear after sending
