"""Buying ProjectIQ Pro from inside the app.

Flow (no licence key to copy or type):
  1. the app asks the ProjectIQ licence service for a checkout link for this installation and plan;
  2. the customer pays on the payment provider's secure page (Dodo Payments) in their browser;
  3. the provider tells the licence service the payment succeeded (signed webhook);
  4. the app, which has been waiting, collects a signed purchase token for this installation and Pro unlocks.
The token is signed with ProjectIQ's private key, which only the licence service holds; the app checks it with
the public key, offline. Subscriptions are refreshed in the background so renewals and cancellations apply.
"""
from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from .db import get_db
from .paths import resource_root

REFRESH_EVERY = 12 * 3600


class StoreError(RuntimeError):
    pass


def _ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except Exception:
        pass
    return ctx


def config() -> dict:
    """assets/store.json: {"service_url": "https://…workers.dev"} — empty until payments are set up.
    A setting "store.service_url" overrides it (used for testing a store before publishing)."""
    cfg = {"service_url": ""}
    try:
        cfg.update(json.loads((resource_root() / "assets" / "store.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    override = get_db().get_setting("store.service_url")
    if override:
        cfg["service_url"] = override
    cfg["service_url"] = (cfg.get("service_url") or "").rstrip("/")
    return cfg


def configured() -> bool:
    return bool(config()["service_url"])


def install_id() -> str:
    db = get_db()
    iid = db.get_setting("install_id")
    if not iid:
        iid = "piq_" + uuid.uuid4().hex
        db.set_setting("install_id", iid)
    return iid


def _call(path: str, params: dict | None = None, body: dict | None = None, timeout: int = 20) -> dict:
    base = config()["service_url"]
    if not base:
        raise StoreError("Payments aren't set up in this copy of ProjectIQ yet.")
    url = base + path + ("?" + urllib.parse.urlencode(params) if params else "")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET",
                                 headers={"content-type": "application/json", "user-agent": "ProjectIQ"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error")
        except Exception:
            msg = None
        raise StoreError(msg or f"The ProjectIQ licence service returned an error ({e.code}).") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise StoreError("Couldn't reach the ProjectIQ licence service. Check your internet connection.") from e


def start_checkout(plan: str, email: str | None = None) -> str:
    """Returns the secure checkout URL for this installation."""
    params = {"install": install_id(), "plan": plan}
    if email:
        params["email"] = email
    res = _call("/checkout", params)
    url = res.get("checkout_url")
    if not url:
        raise StoreError(res.get("error") or "The checkout couldn't be created. Please try again.")
    return url


def check_purchase() -> bool:
    """Ask the licence service whether this installation has paid; store the signed token if so."""
    from .licensing import get_license
    res = _call("/status", {"install": install_id()})
    tok = res.get("token")
    db = get_db()
    db.set_setting("store.last_check", time.time())
    if tok and get_license().set_store_token(tok):
        return True
    if res.get("status") in ("cancelled", "expired", "refunded", "none") and not tok:
        # the service is the source of truth for purchases: drop a token it no longer backs
        db.set_setting("store_token", None)
    return False


def activate_key(key: str) -> bool:
    """A licence key from the purchase e-mail (e.g. to move Pro to a new PC)."""
    from .licensing import get_license
    res = _call("/activate", body={"install": install_id(), "key": key.strip()})
    tok = res.get("token")
    if tok and get_license().set_store_token(tok):
        return True
    raise StoreError(res.get("error") or "That key couldn't be activated.")


def refresh_if_due(force: bool = False) -> None:
    """Background refresh (subscriptions renew/cancel). Never raises; offline keeps the current token until it
    expires."""
    db = get_db()
    if not configured():
        return
    last = float(db.get_setting("store.last_check") or 0)
    if not force and time.time() - last < REFRESH_EVERY:
        return
    if not db.get_setting("store_token") and not db.get_setting("store.pending_since"):
        return
    try:
        check_purchase()
    except StoreError:
        pass


def store_file() -> Path:
    return resource_root() / "assets" / "store.json"
