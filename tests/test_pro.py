"""ProjectIQ Pro features: AI providers (network mocked), prioritisation and predictions, Premium Library,
batch optimisation, Pro Insights, Smart Optimizer controls, Scene Doctor comparison, motion graphics, PDF export."""
import io
import json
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
    with pytest.raises(ai.AIError, match="API key"):
        ai.provider().chat("s", [{"role": "user", "content": "hi"}])         # no key configured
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
    assert "Project context" in msgs[0]["content"][0]["text"] and "Why slow?" in msgs[0]["content"][0]["text"]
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


def test_advanced_search_bulk_tags_smart_collections(fresh_db, tmp_path):
    root, before = _seed_library(tmp_path)
    names = lambda rows: sorted(r["name"] for r in rows)  # noqa: E731
    assert names(lib.advanced_search({"exts": ["png"]})) == ["big_4k.png", "copy.png"]
    assert names(lib.advanced_search({"min_width": 4096})) == ["big_4k.png", "copy.png"]
    assert names(lib.advanced_search({"categories": ["Audio"]})) == ["song.wav"]
    assert names(lib.advanced_search({"duplicates_only": True})) == ["big_4k.png", "copy.png"]
    assert lib.advanced_search({"sort": "resolution"})[0]["width"] == 4096
    ids = [r["id"] for r in lib.advanced_search({"exts": ["png"]})]
    assert lib.bulk_tag(ids, add=["Hero", "4K"]) == 2
    assert names(lib.advanced_search({"tags_all": ["hero", "4k"]})) == ["big_4k.png", "copy.png"]
    assert names(lib.advanced_search({"tags_any": ["hero", "nothing"]})) == ["big_4k.png", "copy.png"]
    assert "small.jpg" in names(lib.advanced_search({"untagged": True}))
    assert lib.bulk_tag(ids[:1], remove=["hero"]) == 1
    assert len(lib.advanced_search({"tags_all": ["hero"]})) == 1
    cid = lib.save_smart_collection("Big textures", {"min_width": 4096})
    assert lib.save_smart_collection("Big textures", {"min_width": 2048}) == cid     # same name updates
    sc = lib.smart_collections()
    assert [s["name"] for s in sc] == ["Big textures"] and sc[0]["rules"] == {"min_width": 2048}
    lib.delete_smart_collection(cid)
    assert lib.smart_collections() == []
    with pytest.raises(ValueError):
        lib.save_smart_collection("  ", {})
    # nothing on disk was touched
    after = {p: (p.stat().st_mtime, p.read_bytes()) for p in root.rglob("*") if p.is_file()}
    assert after == before


# ================================================================ batch optimisation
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


# ================================================================ Pro Insights
def test_insights_versions_optimisations_and_advice(fresh_db):
    from projectiq.core.insights import hardware_advice, insights_html, optimisation_records, project_versions
    r1, r2 = _report(samples=4096, tris=51e6), _report(samples=256, tris=2e6)
    pid = fresh_db.upsert_project(r1["path"], "blender")
    a = fresh_db.save_report(pid, r1)
    time.sleep(0.01)
    b = fresh_db.save_report(pid, r2)
    vs = project_versions(pid)
    assert [v["report_id"] for v in vs] == [a, b] and vs[1]["tris"] < vs[0]["tris"]
    fresh_db.save_optimisation(pid, r1["path"], "C:/out/x.blend", a, b, [{"action": "x"}])
    rec = optimisation_records()[0]
    assert rec["health_gain"] == r2["health"] - r1["health"] and rec["changes"] == 1
    assert rec["tris_saved_pct"] > 90
    hw = dict(HW_SMALL, storage=[{"mount": "D:\\", "media_type": "HDD", "bus": "SATA", "total_gb": 1000,
                                  "free_gb": 20}], cpu_threads=6)
    advice = {x["title"]: x for x in hardware_advice(hw, [r1])}
    assert any("Render on your GPU" == t for t in advice)
    assert "Keep active media on an SSD" in advice and "Low disk space" in advice and "6-thread CPU" in advice
    html = insights_html("scene", vs, [rec], list(advice.values()), hw)
    assert "Version history" in html and "Optimisation results" in html and "Recommendations for this hardware" in html


# ================================================================ Smart Optimizer controls
def test_param_editors_feed_the_optimiser(app, fresh_db):
    from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QSpinBox
    from projectiq.ui.pages.fix import FixPage, param_editors
    w, get = param_editors({"kind": "downscale_textures", "params": {"max_size": 4096, "images": ["a"]}})
    w.findChild(QComboBox).setCurrentIndex(0)
    assert get() == {"max_size": 1024}
    w, get = param_editors({"kind": "decimate", "params": {"ratio": 0.5, "objects": ["Hero"]}})
    w.findChild(QDoubleSpinBox).setValue(0.3)
    assert get() == {"ratio": 0.3}
    assert param_editors({"kind": "purge_unused", "params": {}}) == (None, None)
    rep = _report()
    pid = fresh_db.upsert_project(rep["path"], "blender")
    rid = fresh_db.save_report(pid, rep)
    page = FixPage("optimizer")
    page.load(rid)
    for cb, fx in page.checks:
        cb.setChecked(fx["kind"] == "cap_subdivision")
    spins = [s for s in page.findChildren(QSpinBox) if s.maximum() == 6]
    spins[0].setValue(1)                     # render level ≤ 1
    sel = page.selected_fixes()
    assert len(sel) == 1 and sel[0]["params"]["render_max"] == 1
    assert next(fx for _, fx in page.checks if fx["kind"] == "cap_subdivision")["params"]["render_max"] != 1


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
