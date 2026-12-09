"""ProjectIQ AI without a key: the relay, the one-time Connect AI, and which AI features are free."""
import pytest

import time

from PySide6.QtWidgets import QApplication

from projectiq.core import ai, store
from projectiq.core import db as dbmod
from projectiq.core.licensing import ProRequired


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


@pytest.fixture
def relay(fresh_db, monkeypatch):
    fresh_db.set_setting("store.service_url", "https://piq.example.workers.dev")
    sent = []

    def fake_call(path, params=None, body=None, timeout=20):
        sent.append((path, body))
        if path == "/ai/image":
            return {"ok": True, "b64": "iVBORw0KGgo=", "prompt": body["prompt"]}
        return {"ok": True, "text": f"answer for {body['feature']}"}
    monkeypatch.setattr(store, "_call", fake_call)
    return sent


def _plan(db, plan):
    from projectiq.core.licensing import get_license
    import time
    db.set_setting("license_key", None)
    db.set_setting("store_token", None)
    db.set_setting("trial_started", time.time() if plan == "trial" else time.time() - 30 * 86400)
    assert get_license().plan in (plan, "free")


def test_no_key_uses_projectiq_ai(fresh_db, relay):
    fresh_db.set_setting("ai.provider", "anthropic")
    p = ai.provider()
    assert p.key_name == "relay" and p.available() and p.unavailable_reason() == ""
    assert ai.perf_advice({"name": "s", "peaks": {}, "avg": {}}) == "answer for perf_advice"
    path, body = relay[-1]
    assert path == "/ai" and body["install"].startswith("piq_") and body["feature"] == "perf_advice"
    assert "api" not in str(body).lower().replace("api.", "")      # no key travels from the app


def test_free_ai_never_needs_pro(fresh_db, relay):
    _plan(fresh_db, "free")
    assert ai.palette_mood([{"hex": "#ff0000", "share": 1.0, "name": "red"}], {"warmth": 1}) == "answer for palette_mood"
    assert ai.perf_advice({"name": "s"}) == "answer for perf_advice"
    with pytest.raises(ProRequired):
        ai.colour_advice([], [], "")
    with pytest.raises(ProRequired):
        ai.assistant_reply([{"role": "user", "content": "hi"}], None)


def test_pro_feature_goes_with_licence(fresh_db, relay):
    _plan(fresh_db, "trial")
    ai.expression_fixes([{"code": "x"}])
    path, body = relay[-1]
    assert body["feature"] == "expression_ai" and body["trial"] is True


def test_own_key_wins_over_relay(fresh_db, relay):
    from projectiq.core.credentials import set_secret
    set_secret(fresh_db, "ai.anthropic_key", "sk-ant-x")
    fresh_db.set_setting("ai.provider", "anthropic")
    assert ai.provider().key_name == "anthropic"


def test_images_through_relay(fresh_db, relay):
    _plan(fresh_db, "trial")
    res = ai.generate_image("a red cube")
    assert relay[-1][0] == "/ai/image" and res["path"].endswith(".png")


def test_connect_stores_and_tests_key(fresh_db, monkeypatch):
    seen = []
    monkeypatch.setattr(ai, "test_connection", lambda name=None: seen.append(name) or "OK")
    assert ai.connect("  sk-ant-abc  ") == "Anthropic Claude"
    assert seen == ["anthropic"] and fresh_db.get_setting("ai.provider") == "anthropic"
    assert ai.provider().available()

    def bad(name=None):
        raise ai.AIError("invalid x-api-key")
    monkeypatch.setattr(ai, "test_connection", bad)
    with pytest.raises(ai.AIError):
        ai.connect("sk-wrong")
    assert fresh_db.get_setting("ai.provider") == "anthropic"     # a failed key changes nothing


def test_run_ai_never_asks_for_a_key(app, fresh_db, monkeypatch):
    from projectiq.ui import ai_ui
    fresh_db.set_setting("ai.provider", "anthropic")
    assert not hasattr(ai_ui, "connect_ai")                          # the paste-a-key box is gone
    errs = []
    ai_ui.run_ai(None, lambda: "x", lambda t: None, errs.append)
    assert errs and "key" not in errs[0].lower()                     # a customer: plain "unavailable"
    monkeypatch.setattr("projectiq.core.licensing.get_license",
                        lambda: type("L", (), {"plan": "owner"})())
    errs.clear()
    ai_ui.run_ai(None, lambda: "x", lambda t: None, errs.append)
    assert "Cloudflare" in errs[0] and "never asks for a key" in errs[0]   # the owner: what to finish, once
