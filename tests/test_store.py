"""Payments and Pro gating, end to end.

* the real licence service (licence-service/worker.js) runs in Node against a simulated Dodo Payments API;
* the tokens it issues are checked by the app's own licensing code (signed with a throwaway test key);
* the in-app purchase flow runs against a local stand-in for the licence service;
* every Pro action is attempted on the Free plan and must be blocked (paywall shown, nothing runs).
"""
import base64
import json
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from PySide6.QtWidgets import QApplication

from test_pro import fresh_db  # noqa: F401
from projectiq.core import licensing, store

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def test_key(monkeypatch):
    """A throwaway signing key; the app is pointed at its public half for the test."""
    k = Ed25519PrivateKey.generate()
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    monkeypatch.setattr(licensing, "PUBLIC_KEY_B64", base64.b64encode(pub).decode())
    return k


def _sign(k, payload: dict) -> str:
    body = json.dumps(payload).encode()
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    return "PIQ-" + b64(body) + "." + b64(k.sign(body))


def _free(db):
    db.set_setting("trial_started", None)
    db.set_setting("license_key", None)
    db.set_setting("store_token", None)


def _wait(app, cond, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end and not cond():
        app.processEvents()
        time.sleep(0.02)
    return cond()


# ============================================================ plans, trial, owner key
def test_new_install_is_free_and_trial_is_opt_in_once(fresh_db):
    _free(fresh_db)
    lic = licensing.get_license()
    assert lic.plan == "free" and not lic.has("ai_analysis") and lic.has("analysis")
    assert lic.can_start_trial() and lic.trial_days_left() == 0
    assert lic.start_trial()
    assert lic.plan == "trial" and lic.trial_days_left() == 7 and lic.has("assistant")
    assert not lic.start_trial()                       # once only
    fresh_db.set_setting("trial_started", time.time() - 8 * 86400)
    assert lic.plan == "free" and not lic.can_start_trial()
    with pytest.raises(licensing.ProRequired):
        licensing.require("ai_analysis")


def test_owner_key_unlocks_everything_forever(fresh_db, test_key):
    _free(fresh_db)
    lic = licensing.get_license()
    ok, msg = lic.activate(_sign(test_key, {"plan": "owner", "name": "Vamshi", "iat": time.time()}))
    assert ok and "Owner licence" in msg
    assert lic.plan == "owner" and lic.is_paid() and all(lic.has(f) for f in licensing.PRO_FEATURES)
    assert "no expiry" in lic.describe()
    other = Ed25519PrivateKey.generate()               # a key not signed by ProjectIQ is refused
    ok, _ = lic.activate(_sign(other, {"plan": "owner"}))
    assert not ok and lic.plan == "owner"
    lic.deactivate()
    assert lic.plan == "free"


def test_expired_and_store_tokens_cannot_be_pasted_as_keys(fresh_db, test_key):
    _free(fresh_db)
    lic = licensing.get_license()
    assert not lic.activate(_sign(test_key, {"plan": "pro", "exp": time.time() - 10}))[0]
    assert not lic.activate(_sign(test_key, {"type": "store", "install": store.install_id(), "plan": "yearly",
                                             "exp": time.time() + 999}))[0]


def test_purchase_token_only_unlocks_the_pc_that_paid(fresh_db, test_key):
    _free(fresh_db)
    lic = licensing.get_license()
    mine = store.install_id()
    good = _sign(test_key, {"type": "store", "install": mine, "plan": "yearly", "exp": time.time() + 86400,
                            "renews": time.time() + 300 * 86400})
    other = _sign(test_key, {"type": "store", "install": "piq_" + "f" * 32, "plan": "lifetime",
                             "exp": time.time() + 86400})
    expired = _sign(test_key, {"type": "store", "install": mine, "plan": "monthly", "exp": time.time() - 5})
    assert not lic.set_store_token(other) and not lic.set_store_token(expired)
    assert lic.plan == "free"
    assert lic.set_store_token(good) and lic.plan == "pro" and "Yearly" in lic.describe()
    fresh_db.set_setting("install_id", "piq_" + "e" * 32)   # copying the data to another PC doesn't move Pro
    assert lic.plan == "free"


# ============================================================ the real licence service
@pytest.mark.skipif(not shutil.which("node"), reason="Node.js not installed")
def test_licence_service_end_to_end(fresh_db, test_key):
    pk8 = base64.b64encode(test_key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                                  serialization.NoEncryption())).decode()
    r = subprocess.run(["node", str(ROOT / "tests" / "licence_service_test.mjs"), pk8], capture_output=True,
                       text=True, cwd=str(ROOT), timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    failing = [k for k, v in out["checks"].items() if not v]
    assert not failing, failing
    assert len(out["checks"]) >= 20
    _free(fresh_db)
    lic = licensing.get_license()
    for name in ("A", "B", "D"):                         # tokens the service issued are accepted by the app…
        fresh_db.set_setting("install_id", out["installs"][name])
        assert lic.set_store_token(out["token_" + name]), name
        assert lic.plan == "pro"
        fresh_db.set_setting("store_token", None)
    fresh_db.set_setting("install_id", out["installs"]["C"])  # …but only on the PC they were issued for
    assert not lic.set_store_token(out["token_A"])


# ============================================================ in-app purchase against a local service
class _Svc:
    def __init__(self, key):
        self.key, self.paid, self.cancelled, self.checkouts = key, set(), set(), []
        svc = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                if u.path == "/checkout":
                    svc.checkouts.append(q)
                    return self._send(200, {"checkout_url": "https://test.checkout.dodopayments.com/session/x"})
                if u.path == "/status":
                    iid = q["install"]
                    if iid in svc.paid:
                        return self._send(200, {"status": "active", "plan": "yearly", "token": _sign(svc.key, {
                            "type": "store", "install": iid, "plan": "yearly", "exp": time.time() + 8 * 86400,
                            "renews": time.time() + 365 * 86400})})
                    return self._send(200, {"status": "cancelled" if iid in svc.cancelled else "none"})
                self._send(404, {"error": "nope"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])) or b"{}")
                if self.path == "/activate" and body.get("key") == "LIC-GOOD":
                    return self._send(200, {"status": "active", "token": _sign(svc.key, {
                        "type": "store", "install": body["install"], "plan": "key", "exp": time.time() + 86400})})
                self._send(400, {"error": "That licence key isn't valid."})

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self):
        self.httpd.shutdown()


@pytest.fixture
def svc(fresh_db, test_key):
    s = _Svc(test_key)
    fresh_db.set_setting("store.service_url", s.url)
    yield s
    s.close()


def test_store_client_flow(fresh_db, svc):
    _free(fresh_db)
    lic = licensing.get_license()
    assert store.configured()
    url = store.start_checkout("monthly", "me@x.co")
    assert url.startswith("https://") and svc.checkouts[-1] == {"install": store.install_id(), "plan": "monthly",
                                                                "email": "me@x.co"}
    assert store.check_purchase() is False and lic.plan == "free"
    svc.paid.add(store.install_id())                    # the payment provider confirms the payment
    assert store.check_purchase() is True and lic.plan == "pro"
    svc.paid.discard(store.install_id())                # subscription ended → the service stops backing it
    svc.cancelled.add(store.install_id())
    assert store.check_purchase() is False and lic.plan == "free"
    with pytest.raises(store.StoreError):
        store.activate_key("LIC-BAD")
    assert store.activate_key("LIC-GOOD") and lic.plan == "pro"


def test_store_not_configured_says_so(fresh_db, monkeypatch):
    fresh_db.set_setting("store.service_url", None)
    monkeypatch.setattr(store, "config", lambda: {"service_url": ""})
    assert not store.configured()
    with pytest.raises(store.StoreError, match="aren't set up"):
        store.start_checkout("yearly")


def test_paywall_purchase_unlocks_instantly(app, fresh_db, svc, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from projectiq.ui.paywall import PaywallDialog
    from projectiq.ui.state import state
    _free(fresh_db)
    opened, changed = [], []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda u: opened.append(u.toString()) or True)
    state.license_changed.connect(lambda: changed.append(1))
    dlg = PaywallDialog(None, "ai_analysis")
    dlg.timer.setInterval(150)
    dlg.show()
    assert [c.key for c in dlg.cards] == ["monthly", "yearly", "lifetime"] and dlg.plan == "yearly"
    dlg._pick("lifetime")
    dlg.checkout()
    assert _wait(app, lambda: dlg.pages.currentIndex() == 1)          # waiting for payment
    assert opened and "checkout.dodopayments.com" in opened[0]
    assert svc.checkouts[-1]["plan"] == "lifetime"
    _wait(app, lambda: False, 0.5)
    assert dlg.pages.currentIndex() == 1 and licensing.get_license().plan == "free"
    svc.paid.add(store.install_id())                                  # payment confirmed
    assert _wait(app, lambda: dlg.pages.currentIndex() == 2, 6)       # unlocked by itself
    assert licensing.get_license().plan == "pro" and changed and dlg.unlocked
    assert fresh_db.get_setting("store.pending_since") is None
    dlg.close()


def test_paywall_trial_and_key(app, fresh_db, test_key, svc):
    from projectiq.ui.paywall import PaywallDialog
    _free(fresh_db)
    dlg = PaywallDialog(None)
    dlg.show()
    dlg.start_trial()
    assert dlg.pages.currentIndex() == 2 and licensing.get_license().plan == "trial"
    dlg.close()
    _free(fresh_db)
    fresh_db.set_setting("trial_started", time.time() - 30 * 86400)   # trial used up: no trial button
    dlg = PaywallDialog(None)
    assert not hasattr(dlg, "trial_btn")
    dlg.key.setText(_sign(test_key, {"plan": "owner", "name": "Owner"}))
    dlg.activate_key()
    assert dlg.pages.currentIndex() == 2 and licensing.get_license().plan == "owner"
    dlg.close()


# ============================================================ every Pro action is blocked on Free
@pytest.fixture
def free_plan(fresh_db, monkeypatch):
    _free(fresh_db)
    fresh_db.set_setting("trial_started", time.time() - 30 * 86400)
    shown = []
    from projectiq.ui import paywall
    monkeypatch.setattr(paywall.PaywallDialog, "exec", lambda self: shown.append(self) or 0)
    return shown


def _report(fresh_db):
    from test_pro import _report as rep
    r = rep()
    pid = fresh_db.upsert_project(r["path"], "blender")
    return fresh_db.save_report(pid, r), r


def test_free_plan_blocks_every_pro_action(app, fresh_db, free_plan, monkeypatch):
    from projectiq.core import ai, optimizer
    real = {n: getattr(ai, n) for n in ("deep_analysis", "scene_critique", "assistant_reply")}
    real_batch = optimizer.batch_optimise
    calls = []
    for name in ("deep_analysis", "scene_critique", "scene_compare", "assistant_reply"):
        monkeypatch.setattr(ai, name, lambda *a, n=name, **k: calls.append(n))
    monkeypatch.setattr("projectiq.ui.pages.fix.optimise", lambda *a, **k: calls.append("optimise"))
    monkeypatch.setattr(optimizer, "batch_optimise", lambda *a, **k: calls.append("batch"))
    rid, rep = _report(fresh_db)
    from projectiq.ui.pages.ai_analysis import AIAnalysisPage
    from projectiq.ui.pages.assistant import AssistantPage
    from projectiq.ui.pages.enhance import EnhancePage
    from projectiq.ui.pages.fix import FixPage

    p = AIAnalysisPage()
    p.load(rid)
    p.report = rep
    p.run_ai()
    assert len(free_plan) == 1 and free_plan[-1].windowTitle() == "ProjectIQ Pro"

    a = AssistantPage()
    a.on_show()
    a._ask("why is my render slow?")
    assert len(free_plan) == 2

    d = EnhancePage("doctor")
    d.load(rid)
    d.ai_from_card()
    d.compare_with({"stats": {}})
    d.ask_ai({"stats": {}, "visual": []})
    assert len(free_plan) == 5

    o = FixPage("optimizer")
    o.load(rid)
    o.run()
    o._run_batch()
    assert calls == [], calls                       # nothing Pro ran

    # the core refuses too, whatever the UI does
    with pytest.raises(licensing.ProRequired):           # 3+ fixes in one copy = Smart Optimizer
        optimizer.optimise(1, rid, rep, [{"kind": "purge_unused"}, {"kind": "link_duplicates"},
                                         {"kind": "viewport_subdiv"}])
    with pytest.raises(licensing.ProRequired):
        optimizer.optimise(1, rid, rep, [{"kind": "make_proxies"}])
    with pytest.raises(licensing.ProRequired):
        real_batch([])
    for fn, args in ((real["deep_analysis"], (rep, {})), (real["scene_critique"], (rep, {}, None)),
                     (real["assistant_reply"], ([{"role": "user", "content": "hi"}], None))):
        with pytest.raises(licensing.ProRequired):
            fn(*args)


def test_free_fix_single_fix_still_runs(app, fresh_db, free_plan, monkeypatch):
    """The free Fix workspace (one fix at a time) is not blocked."""
    from projectiq.core import optimizer
    rid, rep = _report(fresh_db)
    monkeypatch.setattr(optimizer, "_optimise_blender", lambda *a, **k: {"output": None, "changes": []})
    res = optimizer.optimise(1, rid, rep, [{"kind": "purge_unused"}])
    assert res["changes"] == [] and not free_plan
    res = optimizer.optimise(1, rid, rep, [{"kind": "purge_unused"}, {"kind": "link_duplicates"}])  # two are free
    assert res["changes"] == [] and not free_plan
