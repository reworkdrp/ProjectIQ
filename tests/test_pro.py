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


def test_image_intent_detection():
    from projectiq.core import ai
    for t in ("/image a mossy rock texture", "Generate an image of a neon city", "make a seamless wood texture",
              "Create a poster for my short film", "please draw a concept sketch of a robot", "/img sunset hdri"):
        assert ai.wants_image(t), t
    for t in ("why is my render slow?", "generate proxies for my timeline", "how do I make textures load faster?",
              "create a new timeline in Resolve"):
        assert not ai.wants_image(t), t
    assert ai.clean_image_prompt("/image  a red cube") == "a red cube"


def test_scene_doctor_reads_render_on_this_computer(fresh_db, tmp_path, local_ai):
    out = ai.scene_critique(_report(), {"stats": {"mean": 0.4}}, _png(tmp_path))
    assert out.startswith("## Summary")
    c = local_ai[-1]
    assert c["system"] == ai.SCENE_DOCTOR and len(c["images"]) == 1
    text = c["messages"][0]["content"]
    assert "Secret Folder" not in text                                  # no folder paths, even locally


def test_scene_compare_sends_both_renders(fresh_db, tmp_path, local_ai):
    a, b = _png(tmp_path), _png(tmp_path)
    ai.scene_compare({"mean": 0.3}, {"mean": 0.45}, a, b)
    assert local_ai[-1]["system"] == ai.SCENE_COMPARE and len(local_ai[-1]["images"]) == 2


def test_local_ai_errors_and_setup_message(fresh_db, monkeypatch):
    from projectiq.core import localai
    monkeypatch.setattr(localai, "installed", lambda: False)
    with pytest.raises(ai.AIError, match="one-time download"):
        ai.provider().chat("s", [{"role": "user", "content": "hi"}])
    reason = ai.provider().unavailable_reason()
    assert "api key" not in reason.lower() and "paste" not in reason.lower() and "GB" in reason
    assert ai.provider().key_name == "local"
    cloud = ai.provider("cloud")
    assert not cloud.available()
    with pytest.raises(ai.AIError):
        cloud.chat("s", [])


def test_assistant_history_context_and_hardware(fresh_db, local_ai):
    from test_core import HW_SMALL
    fresh_db.save_hardware(HW_SMALL)
    fresh_db.upsert_project("C:/p/hero.blend", "blender")
    hist = [{"role": "assistant", "content": "stray"}, {"role": "user", "content": "Why slow?"}]
    ai.assistant_reply(hist, {"app": "blender"})
    msgs = local_ai[-1]["messages"]
    assert msgs[0]["role"] == "user" and len(msgs) == 1                  # leading assistant turn dropped
    first = msgs[0]["content"]
    assert "Context (JSON)" in first and first.endswith("Why slow?") and "hero" in first and "ram_gb" in first
    assert len(first) < ai.MAX_JSON + 500                                 # fits the local model's reading window
    with pytest.raises(ai.AIError):
        ai.assistant_reply([{"role": "assistant", "content": "x"}], None)


def test_assistant_sees_attached_images(fresh_db, local_ai, tmp_path):
    from PIL import Image
    imgs = []
    for i in range(5):
        p = tmp_path / f"r{i}.png"
        Image.new("RGB", (8, 8), (200, 10, 10)).save(p)
        imgs.append(str(p))
    ai.assistant_reply([{"role": "user", "content": "what colour is this?"}], None, imgs)
    assert local_ai[-1]["images"] == imgs[:3]                            # at most three per question

