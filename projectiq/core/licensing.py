"""Licensing.

Free:  analysis and statistics, hardware-aware reports, single safe fixes (Fix), Scene Doctor's free check,
       the asset library (incl. duplicates and missing files), Insights, Activity and basic reports.
Pro:   AI Analysis (with AI Scene Doctor and professional reports), Smart Optimizer (with batch optimisation)
       and the AI Assistant.

How Pro is unlocked (checked in this order):
  1. an offline key signed with ProjectIQ's private key ("PIQ-…"): the owner licence, or a key issued by hand;
  2. a purchase token from the ProjectIQ licence service, issued for THIS installation once the payment provider
     confirms the payment (see core/store.py) — signed with the same private key and checked offline here;
  3. a 7-day trial that only starts when the user chooses to start it, once per PC.
Nothing is unlocked by default.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time

from .db import get_db

PUBLIC_KEY_B64 = "Cdn9CyGwmmK+N2+N3cgGRIDGOTwb3P3IR4xDy5+3Lko="
TRIAL_DAYS = 7
# Early access: every Pro feature is free for everyone while ProjectIQ is new. Set to False (or run with
# PROJECTIQ_EARLY_ACCESS=0) to bring back the Free/Pro split, trial and checkout, which are all kept intact.
EARLY_ACCESS = os.environ.get("PROJECTIQ_EARLY_ACCESS", "1") != "0"
PRICES = [  # shown in the app; the real charge is whatever the store's products are set to
    ("monthly", "Monthly", "$15", "per month", "AI included"),
    ("yearly", "Yearly", "$130", "per year", "Save 27%"),
]
PRO_FEATURES = {
    # 1. AI Analysis (includes AI Scene Doctor and professional reports)
    "ai_analysis": "AI Analysis",
    "scene_doctor_ai": "AI Scene Doctor (AI critique and before/after comparison)",
    "pro_reports": "Professional reports",
    # 2. Smart Optimizer
    "smart_optimizer": "Smart Optimizer",
    "batch_optimise": "Batch optimisation",
    # Pro upgrades inside the free tools
    "scene_enhance_pro": "Scene Enhance Pro (AI Enhance, any mix, strengths, variations)",
    "colour_assistant": "AI Colour Grading Assistant",
    "expression_ai": "AI expression fixes",
    "monitor_pro": "Live monitor history, recordings and AI advice",
    "versions_pro": "Unlimited version history and labels",
    "palette_ai": "AI palette mood and grading advice",
    "forecast_pro": "Render Forecast Pro (whole animation, setting finder)",
    "check_pro": "Export Check Pro (repair and make upload-ready)",
    "convert_pro": "Convert Pro (batches, subject-following crop, target file size)",
    "space_saver_pro": "Automatic cache cleanup and low-disk warnings",
}


def _b64d(s: str) -> bytes:
    s = s.strip()
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def verify_key(key: str) -> dict | None:
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        payload_b64, sig_b64 = key.strip().replace("PIQ-", "", 1).split(".", 1)
        payload = _b64d(payload_b64)
        Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY_B64)).verify(_b64d(sig_b64), payload)
        data = json.loads(payload)
        if data.get("exp") and time.time() > float(data["exp"]):
            return None
        return data
    except Exception:
        return None


_MAC_MARKER = os.path.expanduser("~/Library/Preferences/com.projectiq.app.plist")


def _trial_marker_get() -> float | None:
    """Trial start, also kept in the Windows registry so deleting ProjectIQ's data doesn't restart the trial."""
    if os.environ.get("PROJECTIQ_TEST"):
        return None
    if sys.platform == "darwin":
        try:
            import plistlib
            with open(_MAC_MARKER, "rb") as f:
                return float(plistlib.load(f)["TrialStarted"])
        except Exception:
            return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\ProjectIQ") as k:
            return float(winreg.QueryValueEx(k, "TrialStarted")[0])
    except Exception:
        return None


def _trial_marker_set(t: float) -> None:
    if os.environ.get("PROJECTIQ_TEST"):
        return
    if sys.platform == "darwin":
        try:
            import plistlib
            os.makedirs(os.path.dirname(_MAC_MARKER), exist_ok=True)
            with open(_MAC_MARKER, "wb") as f:
                plistlib.dump({"TrialStarted": repr(t)}, f)
        except Exception:
            pass
        return
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\ProjectIQ") as k:
            winreg.SetValueEx(k, "TrialStarted", 0, winreg.REG_SZ, repr(t))
    except Exception:
        pass


class License:
    @property
    def db(self):
        return get_db()  # always the current database (it can be swapped, e.g. by tests)

    # ---------------------------------------------------------------- offline keys (owner / manual)
    @property
    def key_data(self) -> dict | None:
        key = self.db.get_setting("license_key")
        return verify_key(key) if key else None

    def activate(self, key: str) -> tuple[bool, str]:
        data = verify_key(key)
        if not data or data.get("type") == "store":
            return False, "This licence key is not valid or has expired."
        self.db.set_setting("license_key", key.strip())
        who = data.get("name") or data.get("email") or "this PC"
        kind = "Owner licence" if data.get("plan") == "owner" else "ProjectIQ Pro"
        return True, f"{kind} activated for {who}."

    def deactivate(self) -> None:
        self.db.set_setting("license_key", None)
        self.db.set_setting("store_token", None)

    # ---------------------------------------------------------------- purchases
    @property
    def store_data(self) -> dict | None:
        tok = self.db.get_setting("store_token")
        if not tok:
            return None
        data = verify_key(tok)
        if not data or data.get("type") != "store":
            return None
        from .store import install_id
        if data.get("install") != install_id():
            return None          # a token copied from another PC doesn't unlock this one
        return data

    def set_store_token(self, token: str) -> bool:
        from .store import install_id
        data = verify_key(token)
        if not data or data.get("type") != "store" or data.get("install") != install_id():
            return False
        self.db.set_setting("store_token", token)
        return True

    # ---------------------------------------------------------------- trial (opt-in, once)
    def trial_started(self) -> float | None:
        local = self.db.get_setting("trial_started")
        marker = _trial_marker_get()
        vals = [float(v) for v in (local, marker) if v is not None]
        return min(vals) if vals else None

    def can_start_trial(self) -> bool:
        return self.trial_started() is None and self.plan == "free"

    def start_trial(self) -> bool:
        if not self.can_start_trial():
            return False
        t = time.time()
        self.db.set_setting("trial_started", t)
        _trial_marker_set(t)
        return True

    def trial_days_left(self) -> int:
        start = self.trial_started()
        if start is None:
            return 0
        left = TRIAL_DAYS * 86400 - (time.time() - start)
        return max(0, int((left + 86399) // 86400))

    # ---------------------------------------------------------------- plan
    @property
    def plan(self) -> str:
        """owner | pro | early | trial | free"""
        kd = self.key_data
        if kd:
            return "owner" if kd.get("plan") == "owner" else "pro"
        if self.store_data:
            return "pro"
        if EARLY_ACCESS:
            return "early"
        if self.trial_days_left() > 0:
            return "trial"
        return "free"

    def is_paid(self) -> bool:
        return self.plan in ("owner", "pro")

    def has(self, feature: str) -> bool:
        if feature not in PRO_FEATURES:
            return True
        return self.plan in ("owner", "pro", "early", "trial")

    def describe(self) -> str:
        p = self.plan
        if p == "owner":
            return "Owner licence · everything unlocked, no expiry"
        if p == "pro":
            d = self.key_data or self.store_data or {}
            kind = {"monthly": "Monthly", "yearly": "Yearly", "lifetime": "Lifetime"}.get(d.get("plan", ""), "")
            if d.get("plan") == "lifetime" or not d.get("renews"):
                return f"ProjectIQ Pro{' · ' + kind if kind else ''}"
            return f"ProjectIQ Pro · {kind} · renews {time.strftime('%d %b %Y', time.localtime(d['renews']))}"
        if p == "early":
            return "Early access · every Pro feature is free for now"
        if p == "trial":
            n = self.trial_days_left()
            return f"Pro trial · {n} day{'s' if n != 1 else ''} left"
        return "Free plan"


class ProRequired(PermissionError):
    """Raised by core functions when a Pro feature is used without a Pro plan."""


def require(feature: str) -> None:
    """Hard gate used inside the core: nothing Pro runs without a valid plan, whatever the UI does."""
    if not get_license().has(feature):
        raise ProRequired(f"{PRO_FEATURES.get(feature, feature)} is part of ProjectIQ Pro.")


_lic: License | None = None


def get_license() -> License:
    global _lic
    if _lic is None:
        _lic = License()
    return _lic
