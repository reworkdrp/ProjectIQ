"""Licensing: Free tier, 14-day Pro trial, and offline-verifiable Pro licence keys (Ed25519-signed).

Free: project analysis and statistics, hardware-aware reports, single safe fixes (Fix), Scene Doctor's measured
      check, the asset library (incl. duplicates and missing files), Insights, Activity and basic reports.
Pro:  three features — AI Analysis (with AI Scene Doctor and professional reports), Smart Optimizer (with batch
      optimisation) and the AI Assistant. A 14-day Pro trial starts on first launch.
"""
from __future__ import annotations

import base64
import json
import time

from .db import get_db

PUBLIC_KEY_B64 = "bbKr+0qGdc0esHTDzwTAcOnPV2QAMDwWMOgtoZOJxuA="
TRIAL_DAYS = 14
PRO_FEATURES = {
    # 1. AI Analysis (includes AI Scene Doctor and professional reports)
    "ai_analysis": "AI Analysis",
    "scene_doctor_ai": "AI Scene Doctor (AI critique and before/after comparison)",
    "pro_reports": "Professional reports",
    # 2. Smart Optimizer
    "smart_optimizer": "Smart Optimizer",
    "batch_optimise": "Batch optimisation",
    # 3. AI Assistant
    "assistant": "AI Workflow Assistant",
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


class License:
    def __init__(self):
        if self.db.get_setting("trial_started") is None:
            self.db.set_setting("trial_started", time.time())

    @property
    def db(self):
        db = get_db()  # always the current database (it can be swapped, e.g. by tests)
        if db.get_setting("trial_started") is None:
            db.set_setting("trial_started", time.time())
        return db

    @property
    def key_data(self) -> dict | None:
        key = self.db.get_setting("license_key")
        return verify_key(key) if key else None

    def activate(self, key: str) -> tuple[bool, str]:
        data = verify_key(key)
        if not data:
            return False, "This licence key is not valid or has expired."
        self.db.set_setting("license_key", key.strip())
        return True, f"ProjectIQ Pro activated for {data.get('email', 'this device')}."

    def deactivate(self) -> None:
        self.db.set_setting("license_key", None)

    def trial_days_left(self) -> int:
        start = float(self.db.get_setting("trial_started", time.time()))
        return max(0, TRIAL_DAYS - int((time.time() - start) // 86400))

    @property
    def plan(self) -> str:
        if self.key_data:
            return "pro"
        if self.trial_days_left() > 0:
            return "trial"
        return "free"

    def has(self, feature: str) -> bool:
        if feature not in PRO_FEATURES:
            return True
        return self.plan in ("pro", "trial")

    def describe(self) -> str:
        p = self.plan
        if p == "pro":
            d = self.key_data or {}
            exp = d.get("exp")
            return "ProjectIQ Pro" + (f" · renews {time.strftime('%d %b %Y', time.localtime(exp))}" if exp else " · lifetime")
        if p == "trial":
            return f"Pro trial · {self.trial_days_left()} days left"
        return "Free plan"


_lic: License | None = None


def get_license() -> License:
    global _lic
    if _lic is None:
        _lic = License()
    return _lic
