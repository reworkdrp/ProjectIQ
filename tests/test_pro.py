"""ProjectIQ Pro features: AI providers (network mocked), prioritisation and predictions, Premium Library,
batch optimisation, Smart Optimizer controls, Scene Doctor comparison, motion graphics, PDF export."""
import io
import os
import sys
import tempfile
import time
import urllib.error
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp(prefix="piq_test_"))

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from test_core import HW_SMALL, blend_data  # noqa: E402
from projectiq.core import ai, db as dbmod, library as lib, rules_blender  # noqa: E402
from projectiq.core.findings import build_report  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def fresh_db(tmp_path):
    """An isolated database for tests that count rows."""
    old = dbmod._db
    dbmod._db = dbmod.Database(tmp_path / "t.db")
    dbmod._db.set_setting("trial_started", time.time())
    yield dbmod._db
    dbmod._db = old


def _report(samples=4096, tris=51e6, device="CPU"):
    d = blend_data()
    d["render"]["samples"] = samples
    d["render"]["device"] = device
    d["totals"]["tris_evaluated"] = int(tris)
    F, b, s = rules_blender.analyse(d, HW_SMALL)
    return build_report("blender", "C:/Projects/Secret Folder/scene.blend", d, F, HW_SMALL, b, s,
                        rules_blender.enhance(d))


# ================================================================ AI providers
def _png(tmp_path) -> str:
    from PIL import Image
    p = tmp_path / "r.png"
    Image.new("RGB", (8, 8), (200, 10, 10)).save(p)
    return str(p)


def test_anthropic_request_and_parse(fresh_db, tmp_path, monkeypatch):
    from projectiq.core.credentials import set_secret
    set_secret(fresh_db, "ai.anthropic_key", "sk-ant-test")
    fresh_db.set_setting("ai.provider", "anthropic")
    seen = {}

    def fake_post(url, headers, body, timeout=180):
        seen.update(url=url, headers=headers, body=body)
        return {"content": [{"type": "text", "text": "Looks great."}]}
    monkeypatch.setattr(ai, "_post", fake_post)
    out = ai.scene_critique(_report(), {"stats": {"mean": 0.4}}, _png(tmp_path))
    assert out == "Looks great."
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["headers"]["x-api-key"] == "sk-ant-test" and seen["headers"]["anthropic-version"] == "2023-06-01"
    b = seen["body"]
    assert b["model"] == ai.PROVIDERS["anthropic"]["default_model"] and b["system"] == ai.SCENE_DOCTOR
    content = b["messages"][0]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["media_type"] == "image/png"
    assert content[1]["type"] == "text" and "Secret Folder" not in content[1]["text"]   # no folder paths sent


def test_openai_request_and_parse(fresh_db, tmp_path, monkeypatch):
    from projectiq.core.credentials import set_secret
    set_secret(fresh_db, "ai.openai_key", "sk-openai")
    fresh_db.set_setting("ai.provider", "openai")
    fresh_db.set_setting("ai.model.openai", "my-model")
    seen = {}

    def fake_post(url, headers, body, timeout=180):
        seen.update(url=url, headers=headers, body=body)
        return {"choices": [{"message": {"content": "Hello"}}]}
    monkeypatch.setattr(ai, "_post", fake_post)
    a, b = _png(tmp_path), _png(tmp_path)
    assert ai.scene_compare({"mean": 0.3}, {"mean": 0.45}, a, b) == "Hello"
    assert seen["url"] == "https://api.openai.com/v1/chat/completions"
    assert seen["headers"]["authorization"] == "Bearer sk-openai"
    body = seen["body"]
    assert body["model"] == "my-model" and "max_completion_tokens" in body and "max_tokens" not in body
    assert body["messages"][0] == {"role": "system", "content": ai.SCENE_COMPARE}
    parts = body["messages"][1]["content"]
    assert parts[0]["type"] == "text" and [p["type"] for p in parts[1:]] == ["image_url", "image_url"]
    assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_ai_errors_and_cloud_placeholder(fresh_db, monkeypatch):
    fresh_db.set_setting("ai.provider", "anthropic")
    with pytest.raises(ai.AIError, match="connect your own AI key"):
        ai.provider().chat("s", [{"role": "user", "content": "hi"}])         # no key, no ProjectIQ AI service
    assert "API key in Settings" not in ai.provider().unavailable_reason()
    cloud = ai.provider("cloud")
    assert not cloud.available() and "isn't available yet" in cloud.unavailable_reason()
    with pytest.raises(ai.AIError):
        cloud.chat("s", [])

    def raise_401(*a, **k):
        raise urllib.error.HTTPError("u", 401, "bad", {}, io.BytesIO(b'{"error":{"message":"invalid x-api-key"}}'))
    monkeypatch.setattr(ai.urllib.request, "urlopen", raise_401)
    with pytest.raises(ai.AIError, match="rejected the API key"):
        ai._post("https://example.invalid", {}, {})


def test_assistant_history_and_context(fresh_db, monkeypatch):
    from projectiq.core.credentials import set_secret
    set_secret(fresh_db, "ai.anthropic_key", "k")
    fresh_db.set_setting("ai.provider", "anthropic")
    captured = {}
    monkeypatch.setattr(ai, "_post", lambda url, h, body, timeout=180: captured.update(body=body) or
                        {"content": [{"type": "text", "text": "ok"}]})
    hist = [{"role": "assistant", "content": "stray"}, {"role": "user", "content": "Why slow?"}]
    assert ai.assistant_reply(hist, {"app": "blender"}) == "ok"
    msgs = captured["body"]["messages"]
    assert msgs[0]["role"] == "user" and len(msgs) == 1                  # leading assistant turn dropped
    assert "Context (JSON)" in msgs[0]["content"][0]["text"] and "Why slow?" in msgs[0]["content"][0]["text"]
    with pytest.raises(ai.AIError):
        ai.assistant_reply([{"role": "assistant", "content": "x"}], None)


def test_payload_preview_lists_everything(tmp_path):
    prev = ai.payload_preview({"report": ai.summarise_for_ai(_report())}, [_png(tmp_path)])
    assert '"health"' in prev and "Images: r.png" in prev and "Secret Folder" not in prev


# ================================================================ predictions
def test_prioritise_critical_first_and_hardware_reasons():
    from projectiq.core.predict import prioritise
    items = prioritise(_report())
    levels = [i["level"] for i in items]
    assert levels[0] == "critical" and "critical" not in levels[levels.count("critical"):]
    dev = next(i for i in items if i["finding"]["id"] == "render.device")
    assert "RTX 3060" in dev["why_first"]


def test_predictions_and_render_recs():
    from projectiq.core.predict import predict_slowdowns, render_recommendations
    preds = predict_slowdowns(_report())
    areas = {p["area"]: p for p in preds}
    assert areas["Viewport"]["risk"] == "High" and areas["Viewport"]["basis"] == "measured"
    assert areas["Render time"]["basis"] == "estimate"
    assert [p["risk"] for p in preds] == sorted([p["risk"] for p in preds], key=["High", "Medium", "Low"].index)
    recs = {r["setting"]: r for r in render_recommendations(_report())}
    assert recs["Device"]["recommended"] == "GPU Compute"
    assert recs["Render samples"]["recommended"] == "512"
    clean = {r["setting"] for r in render_recommendations(_report(samples=256, device="GPU"))}
    assert "Device" not in clean and "Render samples" not in clean


# ================================================================ Premium Asset Library
def _seed_library(tmp_path):
    from PIL import Image
    root = tmp_path / "assets"
    (root / "tex").mkdir(parents=True)
    Image.new("RGB", (4096, 4096), (10, 20, 30)).save(root / "tex" / "big_4k.png")
    Image.new("RGB", (512, 512), (40, 50, 60)).save(root / "tex" / "small.jpg")
    (root / "copy.png").write_bytes((root / "tex" / "big_4k.png").read_bytes())
    (root / "song.wav").write_bytes(b"RIFF0000WAVE")
    before = {p: (p.stat().st_mtime, p.read_bytes()) for p in root.rglob("*") if p.is_file()}
    lib.scan_root(lib.add_root(str(root)))
    return root, before


def test_batch_continues_after_failure(fresh_db, monkeypatch):
    from projectiq.core import optimizer
    rep = _report()
    pids, rids = [], []
    for name in ("a.blend", "b.blend"):
        r = dict(rep, path=f"C:/p/{name}")
        pid = fresh_db.upsert_project(r["path"], "blender")
        pids.append(pid)
        rids.append(fresh_db.save_report(pid, r))
    calls = []

    def fake_optimise(pid, rid, report, fixes, compare_renders=False, progress=None, cancel=None):
        calls.append((rid, [f["kind"] for f in fixes]))
        if len(calls) == 1:
            raise RuntimeError("Blender crashed")
        return {"output": "C:/out/b_optimised.blend", "changes": [1, 2], "before_health": 30, "after_health": 70,
                "after_report_id": 99}
    monkeypatch.setattr(optimizer, "optimise", fake_optimise)
    res = optimizer.batch_optimise(list(zip(pids, rids)))
    assert len(res) == 2 and not res[0]["ok"] and "Blender crashed" in res[0]["error"]
    assert res[1]["ok"] and res[1]["after_health"] == 70 and res[1]["changes"] == 2
    defaults = optimizer.default_fixes(rep)
    assert calls[0][1] == [f["kind"] for f in defaults] and len({(f["kind"], f["label"]) for f in defaults}) == \
        len(defaults)


# ================================================================ Smart Optimizer controls
def test_param_editors_feed_the_optimiser(app, fresh_db):
    """No number boxes anywhere: choices stay as drop-downs, numbers are picked automatically and only shown."""
    from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QLabel
    from projectiq.ui.pages.fix import FixPage, param_editors
    w, get = param_editors({"kind": "downscale_textures", "params": {"max_size": 4096, "images": ["a"]}})
    w.findChild(QComboBox).setCurrentIndex(0)
    assert get() == {"max_size": 1024}
    w, get = param_editors({"kind": "decimate", "params": {"ratio": 0.5, "objects": ["Hero"]}})
    assert not w.findChildren(QAbstractSpinBox) and get() == {}
    assert any("50%" in lb.text() for lb in w.findChildren(QLabel))
    assert param_editors({"kind": "purge_unused", "params": {}}) == (None, None)
    rep = _report()
    pid = fresh_db.upsert_project(rep["path"], "blender")
    rid = fresh_db.save_report(pid, rep)
    page = FixPage("optimizer")
    page.load(rid)
    assert not page.findChildren(QAbstractSpinBox)
    for cb, fx in page.checks:
        cb.setChecked(fx["kind"] == "cap_subdivision")
    sel = page.selected_fixes()
    orig = next(fx for _, fx in page.checks if fx["kind"] == "cap_subdivision")
    assert len(sel) == 1 and sel[0]["params"]["render_max"] == orig["params"]["render_max"]


def test_free_fix_keeps_proxies_pro_only(app, fresh_db):
    from projectiq.ui.pages.fix import FixPage
    d = {"source": "drp", "file": "x.drp", "media_files": [], "missing_media": [], "codecs": {"Long-GOP H.264": 3},
         "resolutions": {"3840x2160": 3}, "video_clips": 3}
    from projectiq.core import rules_video
    F, b, s = rules_video.analyse_resolve(d, HW_SMALL)
    rep = build_report("resolve", "D:/x.drp", d, F, HW_SMALL, b, s)
    pid = fresh_db.upsert_project(rep["path"], "resolve")
    rid = fresh_db.save_report(pid, rep)
    free = FixPage("fix")
    free.load(rid)
    prox = [cb for cb, fx in free.checks if fx["kind"] == "make_proxies"]
    assert prox and not prox[0].isEnabled() and not prox[0].isChecked()
    pro = FixPage("optimizer")
    pro.load(rid)
    assert [cb for cb, fx in pro.checks if fx["kind"] == "make_proxies"][0].isEnabled()


# ================================================================ Scene Doctor comparison
def test_compare_image_stats():
    from projectiq.core.preview import compare_image_stats
    a = {"mean": 0.15, "contrast": 0.08, "clip_high": 0.05, "clip_low": 0.2, "saturation": 0.1, "cast": "blue / cool",
         "cast_strength": 0.2}
    b = {"mean": 0.44, "contrast": 0.2, "clip_high": 0.0, "clip_low": 0.01, "saturation": 0.4, "cast": "neutral",
         "cast_strength": 0.01}
    rows = {r["label"]: r["verdict"] for r in compare_image_stats(a, b)}
    assert set(rows.values()) == {"better"}
    assert {r["verdict"] for r in compare_image_stats(b, a)} == {"worse"}
    assert {r["verdict"] for r in compare_image_stats(a, a)} == {"same"}


# ================================================================ motion graphics, PDF
def test_motion_widgets(app):
    from PySide6.QtWidgets import QLabel, QWidget
    from projectiq.ui.motion import LiquidProgress, ThinkingDrops, _Burst, burst, count_up, css_color
    assert css_color("rgba(22,24,40,0.5)").alpha() in (127, 128) and css_color("#FF0000").red() == 255
    p = LiquidProgress()
    p.resize(200, 14)
    p.setRange(0, 100)
    p.setValue(60)
    assert p.value() == 60
    p.grab()
    p.setRange(0, 0)               # indeterminate
    p.grab()
    t = ThinkingDrops("Thinking…")
    t.resize(200, 34)
    t.grab()
    host = QWidget()
    host.resize(300, 200)
    host.show()
    burst(host, "Done")
    bursts = host.findChildren(_Burst)
    assert len(bursts) == 1
    bursts[0].grab()
    lbl = QLabel()
    count_up(lbl, 42)
    deadline = time.time() + 3
    while time.time() < deadline and lbl.text() != "42":
        app.processEvents()
    assert lbl.text() == "42"


def test_pdf_export(app, tmp_path):
    from projectiq.core.reporting import report_html
    from projectiq.ui.report_export import markdown_to_html, pro_extras, write_pdf
    rep = _report()
    html = report_html(rep, pro=True, extras=pro_extras(rep, "## Plan\n1. **Fix** textures"))
    assert "<b>Fix</b>" in html or "font-weight" in markdown_to_html("**Fix**")
    out = tmp_path / "r.pdf"
    write_pdf(html, str(out))
    data = out.read_bytes()
    assert data[:4] == b"%PDF" and len(data) > 5000


def test_ai_payload_fit_keeps_valid_json():
    import json as _j
    from projectiq.core import ai
    big = {"report": {"materials": [{"name": f"m{i}", "nodes": "x" * 200} for i in range(900)],
                      "textures": [{"name": f"t{i}"} for i in range(500)], "health": 40}}
    text = ai.fit(big, 20000)
    data = _j.loads(text)                     # never cut mid-way
    assert len(text) <= 20000 and data["report"]["health"] == 40
    assert 3 <= len(data["report"]["materials"]) < 900


def test_ai_retries_temporary_errors(monkeypatch):
    from projectiq.core import ai
    calls = []

    def flaky(url, headers, body, timeout):
        calls.append(1)
        if len(calls) < 3:
            raise ai._Retryable("busy", wait=0.01)
        return {"content": [{"type": "text", "text": "fine"}]}
    monkeypatch.setattr(ai, "_post_once", flaky)
    assert ai._post("u", {}, {})["content"][0]["text"] == "fine" and len(calls) == 3
    calls.clear()
    monkeypatch.setattr(ai, "_post_once", lambda *a: (_ for _ in ()).throw(ai._Retryable("busy", wait=0.01)))
    import pytest as _pt
    with _pt.raises(ai.AIError, match="busy"):
        ai._post("u", {}, {}, retries=1)


def test_assistant_knows_hardware_and_projects(fresh_db, monkeypatch):
    from test_core import HW_SMALL
    from projectiq.core import ai
    fresh_db.save_hardware(HW_SMALL)
    fresh_db.upsert_project("C:/p/hero.blend", "blender")
    sent = {}
    monkeypatch.setattr(ai.AnthropicProvider, "chat",
                        lambda self, system, msgs, images=None, max_tokens=0: sent.update(msgs=msgs) or "ok")
    monkeypatch.setattr(ai.AnthropicProvider, "available", lambda self: True)
    fresh_db.set_setting("ai.provider", "anthropic")
    assert ai.assistant_reply([{"role": "user", "content": "why so slow?"}], None) == "ok"
    first = sent["msgs"][-1]["content"]
    assert "hero" in first and "ram_gb" in first and first.endswith("why so slow?")


def test_image_intent_detection():
    from projectiq.core import ai
    for t in ("/image a mossy rock texture", "Generate an image of a neon city", "make a seamless wood texture",
              "Create a poster for my short film", "please draw a concept sketch of a robot", "/img sunset hdri"):
        assert ai.wants_image(t), t
    for t in ("why is my render slow?", "generate proxies for my timeline", "how do I make textures load faster?",
              "create a new timeline in Resolve"):
        assert not ai.wants_image(t), t
    assert ai.clean_image_prompt("/image  a red cube") == "a red cube"


def test_generate_and_edit_image(fresh_db, monkeypatch, tmp_path):
    import base64 as _b
    from projectiq.core import ai
    from projectiq.core.credentials import set_secret
    sent = []
    png = _b.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()

    def fake(url, key, body=None, files=None, timeout=240):
        sent.append((url, dict(body), files))
        return {"data": [{"b64_json": png, "revised_prompt": "a red cube, studio light"}]}
    monkeypatch.setattr(ai, "_image_request", fake)
    with pytest.raises(ai.AIError, match="needs an OpenAI key"):
        ai.generate_image("a red cube")
    set_secret(fresh_db, "ai.openai_key", "sk-x")
    fresh_db.set_setting("ai.provider", "anthropic")           # chat stays on Claude; images use OpenAI
    res = ai.generate_image("/image a red cube", "1536x1024")
    assert Path(res["path"]).read_bytes().startswith(b"\x89PNG") and res["prompt"] == "a red cube, studio light"
    assert sent[-1][0].endswith("/images/generations") and sent[-1][1]["model"] == ai.IMAGE_MODEL
    assert sent[-1][1]["size"] == "1536x1024" and sent[-1][1]["prompt"] == "a red cube"
    ref = tmp_path / "ref.png"
    ref.write_bytes(b"\x89PNG\r\n\x1a\nref")
    ai.generate_image("make it blue", reference=str(ref))
    assert sent[-1][0].endswith("/images/edits") and sent[-1][2] == [("image[]", str(ref))]
    body, ctype = ai._multipart({"model": "m", "prompt": "p"}, [("image[]", str(ref))])
    assert b'name="prompt"' in body and b'filename="ref.png"' in body and ctype.startswith("multipart/form-data")


def test_assistant_sends_attached_images(fresh_db, monkeypatch, tmp_path):
    from projectiq.core import ai
    from projectiq.core.credentials import set_secret
    set_secret(fresh_db, "ai.anthropic_key", "k")
    fresh_db.set_setting("ai.provider", "anthropic")
    img = tmp_path / "render.png"
    from PIL import Image
    Image.new("RGB", (8, 8), (200, 10, 10)).save(img)
    cap = {}
    monkeypatch.setattr(ai, "_post", lambda url, h, body, timeout=180: cap.update(body=body) or
                        {"content": [{"type": "text", "text": "It's red."}]})
    hist = [{"role": "user", "content": "what colour is this?", "images": [str(img)]}]
    assert ai.assistant_reply(hist, None, [str(img)]) == "It's red."
    parts = cap["body"]["messages"][-1]["content"]
    assert parts[0]["type"] == "image" and parts[0]["source"]["media_type"] == "image/png"
