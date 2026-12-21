"""Early access: with the switch on, every Pro feature is unlocked for everyone, no trial or purchase needed."""
from projectiq.core import licensing as L


def test_early_access_unlocks_every_pro_feature(monkeypatch):
    monkeypatch.setattr(L, "EARLY_ACCESS", True)
    lic = L.get_license()
    assert lic.plan == "early"
    assert all(lic.has(f) for f in L.PRO_FEATURES)
    assert not lic.can_start_trial() and not lic.is_paid()
    assert "free for now" in lic.describe()


def test_switch_off_restores_the_free_plan(monkeypatch):
    monkeypatch.setattr(L, "EARLY_ACCESS", False)
    lic = L.get_license()
    assert lic.plan in ("free", "trial")
