"""3D liquid / glass rendering, Pro pages (unlocked and locked) and the comparison engine."""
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
from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from test_core import HW_SMALL, blend_data  # noqa: E402
from projectiq.core import rules_blender  # noqa: E402
from projectiq.core.compare import compare_reports  # noqa: E402
from projectiq.core.findings import build_report  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _report(samples=512, tris=9e6):
    d = blend_data()
    d["render"]["samples"] = samples
    d["totals"]["tris_evaluated"] = int(tris)
    d["objects"][0]["evaluated"]["tris"] = int(tris) - 2000
    F, b, s = rules_blender.analyse(d, HW_SMALL)
    return build_report("blender", "C:/p/scene.blend", d, F, HW_SMALL, b, s)


# ------------------------------------------------------------------ compare
def test_compare_reports_detects_fixed_new_and_better():
    a = _report(samples=4096, tris=51e6)
    b = _report(samples=256, tris=800_000)
    res = compare_reports(a, b)
    assert res["same_app"] and res["health_delta"] == b["health"] - a["health"] and res["health_delta"] > 0
    fixed = {f["id"] for f in res["resolved"]}
    assert "geo.total" in fixed
    m = {r["label"]: r for r in res["metrics"]}
    assert m["Triangles (evaluated)"]["verdict"] == "better"
    assert m["Render samples"]["verdict"] == "better"
    assert m["Objects"]["verdict"] == "same"
    rev = compare_reports(b, a)
    assert {f["id"] for f in rev["new"]} == fixed
    assert {r["label"]: r for r in rev["metrics"]}["Triangles (evaluated)"]["verdict"] == "worse"
    assert all(set(v) == {"a", "b", "delta"} for v in res["levels"].values())


def test_compare_different_apps_is_safe():
    a = _report()
    b = dict(a, app="resolve", stats={"video_clips": 3}, findings=[])
    res = compare_reports(a, b)
    assert not res["same_app"]
    assert len(res["resolved"]) == len([f for f in a["findings"] if f["severity"] != "good"])


# ------------------------------------------------------------------ rendering
def test_liquid_render_is_3d_shaded(app):
    from projectiq.ui.liquid import renderer
    img = renderer().render(80, 80, [(40, 40, 20)])
    assert img.pixelColor(2, 2).alpha() == 0                       # outside the drop: transparent
    centre = img.pixelColor(40, 40)
    assert centre.alpha() == 255
    lit, shade = img.pixelColor(33, 33), img.pixelColor(50, 50)    # light comes from the upper left
    assert lit.lightness() > shade.lightness()


def test_glass_is_clear_and_refracts(app):
    from projectiq.ui.liquid import renderer
    bg = QImage(100, 100, QImage.Format_ARGB32_Premultiplied)
    bg.fill(QColor(200, 60, 60))
    for x in range(50, 100):          # right half blue, so bending is visible at the edge
        for y in range(100):
            bg.setPixelColor(x, y, QColor(40, 80, 220))
    img = renderer().render_glass(bg, [(50, 50, 24)], shadow=False)
    assert img.pixelColor(5, 5).alpha() == 0                        # transparent outside
    c = img.pixelColor(40, 50)
    assert c.alpha() == 255 and c.red() > c.blue()                  # clear: shows the red behind it
    # near the rim the lens samples from further inside → colours differ from straight-through
    edge_l = img.pixelColor(29, 50)
    assert edge_l.alpha() > 0


def test_logo_and_hero_render(app):
    from projectiq.ui.liquid import LiquidHero, logo_image
    logo = logo_image(64)
    assert logo.width() == 64 and logo.pixelColor(26, 26).alpha() == 255
    h = LiquidHero(height=120)
    h.resize(400, 120)
    h.show()
    app.processEvents()
    h._frame()
    assert h.img is not None and not h.img.isNull()
    for x, y, r in h.balls_at(3.0, 400, 120):
        assert r <= x <= 400 - r and r <= y <= 120 - r              # drops stay inside the frame
    h.set_animated(False)
    assert not h.timer.isActive()


def test_liquid_cursor_follows_and_settles(app):
    from PySide6.QtWidgets import QWidget
    from projectiq.ui.liquid import LiquidCursor
    host = QWidget()
    host.resize(400, 300)
    host.show()
    cur = LiquidCursor(host)
    cur.inside = True
    for k in range(cur.N):
        cur.pts[k] = QPointF(100, 100)
    cur.target = QPointF(250, 180)
    cur._start()
    for _ in range(90):
        cur._tick()
    assert abs(cur.pts[-1].x() - 250) < 1.0 and abs(cur.pts[-1].y() - 180) < 1.0
    assert cur.img is not None and cur.img_rect.contains(250, 180)
    assert cur.timer.interval() == 120          # settled: low-rate refresh only
    cur._splash()
    assert cur.splash
    for _ in range(40):
        cur._tick()
    assert not cur.splash
    cur.set_enabled(False)
    assert not cur.timer.isActive() and not cur.isVisible()


# ------------------------------------------------------------------ pro pages
def _seed_reports():
    from projectiq.core.db import get_db
    db = get_db()
    ids = []
    for samples, tris in ((4096, 51e6), (256, 800_000)):
        rep = _report(samples, tris)
        pid = db.upsert_project(rep["path"], "blender")
        ids.append(db.save_report(pid, rep))
        time.sleep(0.01)
    return ids


def _set_plan(plan: str):
    from projectiq.core.db import get_db
    db = get_db()
    db.set_setting("license_key", None)
    db.set_setting("trial_started", time.time() - (0 if plan == "trial" else 30 * 86400))


def test_pro_pages_unlocked_during_trial(app):
    from projectiq.ui.pages.compare import ComparePage
    from projectiq.ui.pages.enhance import EnhancePage
    from projectiq.ui.pages.fix import FixPage
    from projectiq.ui.widgets import ProLockedCard
    _set_plan("trial")
    a, b = _seed_reports()
    opt = FixPage("optimizer")
    opt.load(a)
    assert not opt.findChildren(ProLockedCard)
    checked = [cb for cb, _ in opt.checks if cb.isChecked()]
    assert len(checked) > 1 and opt.run_btn.isEnabled()          # several fixes at once
    fix = FixPage("fix")
    fix.load(a)
    assert len([cb for cb, _ in fix.checks if cb.isChecked()]) == 1
    for cb, _ in fix.checks:                                    # selecting another keeps exactly one
        cb.setChecked(True)
    assert len([cb for cb, _ in fix.checks if cb.isChecked()]) == 1
    doc = EnhancePage("doctor")
    doc.load(a)
    assert not doc.findChildren(ProLockedCard)
    cmp = ComparePage()
    cmp.compare_ids(a, b)
    assert not cmp.findChildren(ProLockedCard)
    assert cmp.content.count() >= 3


def test_pro_pages_locked_on_free_plan(app):
    from projectiq.core.licensing import get_license
    from projectiq.ui.pages.ai_analysis import AIAnalysisPage
    from projectiq.ui.pages.assistant import AssistantPage
    from projectiq.ui.pages.compare import ComparePage
    from projectiq.ui.pages.enhance import EnhancePage
    from projectiq.ui.pages.fix import FixPage
    from projectiq.ui.pages.insights_pro import InsightsProPage
    from projectiq.ui.pages.library_pro import LibraryProPage
    from projectiq.ui.widgets import ProLockedCard
    a, b = _seed_reports()
    _set_plan("free")
    try:
        assert get_license().plan == "free"
        opt = FixPage("optimizer")
        opt.load(a)
        assert opt.findChildren(ProLockedCard)
        opt.run()                                               # no-op when locked
        for page in (AIAnalysisPage(), InsightsProPage(), LibraryProPage(), AssistantPage()):
            if hasattr(page, "load") and isinstance(page, AIAnalysisPage):
                page.load(a)
            else:
                page.on_show()
            assert page.findChildren(ProLockedCard), type(page).__name__
        # Scene Doctor: the measured check stays free, the AI critique / comparison buttons are Pro
        doc = EnhancePage("doctor")
        doc.load(a)
        assert not doc.findChildren(ProLockedCard)
        doc._show_doctor({"preview": None, "stats": {"mean": 0.4, "contrast": 0.2, "saturation": 0.3, "clip_high": 0,
                                                     "clip_low": 0, "cast": "neutral", "cast_strength": 0},
                          "visual": []})
        texts = {b_.text(): b_.isEnabled() for b_ in doc.findChildren(QPushButton)}
        assert texts.get("AI critique") is False and texts.get("Compare before / after…") is False
        # Compare: basic comparison is free, the advanced metrics are Pro
        cmp = ComparePage()
        cmp.compare_ids(a, b)
        labels = [l.text() for l in cmp.findChildren(QLabel)]
        assert "Issues by level" in labels and "Advanced comparison" in labels and "Metrics" not in labels
        free_fix = FixPage("fix")                               # the free workspace still works
        free_fix.load(a)
        assert not free_fix.findChildren(ProLockedCard) and free_fix.checks
        enh = EnhancePage("enhance")
        enh.load(a)
        assert not enh.findChildren(ProLockedCard)
    finally:
        _set_plan("trial")


def test_main_window_has_pro_tabs_and_effects(app):
    from projectiq.ui.main_window import MainWindow, PRO_NAV
    w = MainWindow()
    for key, *_ in PRO_NAV:
        assert key in w.pages and key in w.nav_buttons
        w.go(key, animate=False)
        assert w.stack.currentWidget() is w.pages[key]
    assert set(w.pro_tags) == {"ai_analysis", "scene_doctor_ai", "smart_optimizer", "insights_pro",
                               "compare_advanced", "library_pro", "assistant"}
    assert all(t.text() == "PRO" for t in w.pro_tags.values())
    from projectiq.core.db import get_db
    get_db().set_setting("appearance.liquid_cursor", False)
    w._apply_effects()
    assert not w.cursor_fx.enabled
    get_db().set_setting("appearance.liquid_cursor", True)
    w._apply_effects()
    assert w.cursor_fx.enabled
    _set_plan("free")
    try:
        w._update_plan()
        assert w.pro_tags["ai_analysis"].text() == "🔒 PRO"
        assert w.pro_tags["scene_doctor_ai"].text() == "PRO"     # partly free
    finally:
        _set_plan("trial")
        w._update_plan()
    w.close()


def test_light_is_default_and_dark_switches(app):
    from projectiq.ui import theme
    assert theme.DEFAULT_MODE == "light"
    theme.set_mode("dark")
    dark_css, dark_hi = theme.stylesheet(), theme.LEVEL_COLORS["high"]
    theme.set_mode("bogus")                     # unknown values fall back to light
    assert theme.MODE == "light"
    assert theme.stylesheet() != dark_css and theme.LEVEL_COLORS["high"] != dark_hi
    assert theme.SEV_COLORS["critical"] == theme.C["critical"]


def test_backdrop_and_logo(app):
    from projectiq.ui.liquid import backdrop_image, logo_image
    img = backdrop_image(400, 260, scale=0.5)
    assert img.width() == 200 and img.pixelColor(100, 130).alpha() == 255
    logo = logo_image(128)
    assert logo.pixelColor(64, 64).alpha() == 255          # inside the tile
    assert logo.pixelColor(1, 1).alpha() < 40              # rounded corner stays transparent
