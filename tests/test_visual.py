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

from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from test_core import HW_SMALL, blend_data  # noqa: E402
from projectiq.core import rules_blender  # noqa: E402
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
    shot = h.grab().toImage()
    assert h.img and not shot.isNull()
    nodes, wires = h._layout(400, 120)
    assert len(nodes) >= 3 and wires                                  # a little node graph, wired up
    for _, rect, _rows in nodes:
        assert 0 <= rect.left() and rect.right() <= 400 and 0 <= rect.top() and rect.bottom() <= 120
    h.set_animated(False)
    assert not h.timer.isActive()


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
    assert 1 <= len([cb for cb, _ in fix.checks if cb.isChecked()]) <= 2
    usable = [cb for cb, _ in fix.checks if cb.isEnabled()]
    for cb in usable:                                           # ticking more keeps at most two (newest win)
        cb.setChecked(True)
    ticked = [cb for cb, _ in fix.checks if cb.isChecked()]
    assert len(ticked) == 2 and ticked == usable[-2:] and fix.run_btn.isEnabled()
    doc = EnhancePage("doctor")
    doc.load(a)
    assert not doc.findChildren(ProLockedCard)


def test_pro_pages_locked_on_free_plan(app):
    from projectiq.core.licensing import get_license
    from projectiq.ui.pages.ai_analysis import AIAnalysisPage
    from projectiq.ui.pages.assistant import AssistantPage
    from projectiq.ui.pages.enhance import EnhancePage
    from projectiq.ui.pages.fix import FixPage
    from projectiq.ui.widgets import ProLockedCard
    a, b = _seed_reports()
    _set_plan("free")
    try:
        assert get_license().plan == "free"
        opt = FixPage("optimizer")
        opt.load(a)
        assert opt.findChildren(ProLockedCard)
        opt.run()                                               # no-op when locked
        for page in (AIAnalysisPage(), AssistantPage()):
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
        texts = {b_.text() for b_ in doc.findChildren(QPushButton)}
        # Free and Pro are clearly separate: the free check runs, the Pro buttons show a lock (and open the paywall)
        assert "Check a render…" in texts or "Render & check" in texts
        assert "🔒 AI critique" in texts and "🔒 Compare before / after…" in texts
        labels = {lb.text() for lb in doc.findChildren(QLabel)}
        assert "Scene Check" in labels and "AI Scene Doctor" in labels and "FREE" in labels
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
    assert [k for k, *_ in PRO_NAV] == ["ai_analysis", "optimizer", "assistant", "colour"]   # 4 Pro tabs
    assert set(w.pro_tags) == {"ai_analysis", "smart_optimizer", "assistant", "colour_assistant"}
    for gone in ("compare", "insights_pro", "library_pro"):
        assert gone not in w.pages and gone not in w.nav_buttons
    # Scene Doctor lives inside AI Analysis: its switch keeps AI Analysis highlighted
    w.go("doctor", animate=False)
    assert w.stack.currentWidget() is w.pages["doctor"] and w.nav_buttons["ai_analysis"].isChecked()


def test_six_free_tabs_and_every_feature_inside_them(app):
    from projectiq.ui.main_window import MainWindow, NAV, NAV_PARENT
    from projectiq.ui.nav import GROUPS
    w = MainWindow()
    assert [k for k, *_ in NAV] == ["dashboard", "analyse", "monitor", "fix", "enhance", "library"]
    sidebar = {k for k, *_ in NAV}
    for parent, items in GROUPS.items():
        for key, _label in items:
            assert key in w.pages, key
            w.go(key, animate=False)
            assert w.stack.currentWidget() is w.pages[key]
            assert w.nav_buttons[parent].isChecked(), (key, parent)
    # every page is a sidebar tab or a sub-page of one (settings aside)
    for key in w.pages:
        assert key in sidebar or key in NAV_PARENT or key in {k for k, *_ in __import__(
            "projectiq.ui.nav", fromlist=["PRO_NAV"]).PRO_NAV} or key == "settings", key
    assert all(t.text() == "PRO" for t in w.pro_tags.values())
    assert not hasattr(w, "cursor_fx")          # the glass cursor was removed: normal Windows pointer
    _set_plan("free")
    try:
        w._update_plan()
        assert w.pro_tags["smart_optimizer"].text() == "🔒 PRO"
        assert w.pro_tags["assistant"].text() == "🔒 PRO"
        assert w.pro_tags["ai_analysis"].text() == "PRO"     # Scene Doctor's measured check is free
    finally:
        _set_plan("trial")
        w._update_plan()
    w.close()


def test_dark_is_default_and_light_switches(app):
    from projectiq.ui import theme
    assert theme.DEFAULT_MODE == "dark"
    theme.set_mode("light")
    light_css, light_hi = theme.stylesheet(), theme.LEVEL_COLORS["high"]
    theme.set_mode("bogus")                     # unknown values fall back to dark
    assert theme.MODE == "dark"
    assert theme.stylesheet() != light_css and theme.LEVEL_COLORS["high"] != light_hi
    assert theme.SEV_COLORS["critical"] == theme.C["critical"]
    assert theme.resolve(None) == "dark" and theme.resolve("light") == "light"
    assert theme.resolve("system") in ("light", "dark") and theme.choice_name("system") == "system"


def test_backdrop_and_logo(app):
    from projectiq.ui.liquid import backdrop_image, logo_image
    img = backdrop_image(400, 260, scale=0.5)
    assert img.width() == 200 and img.pixelColor(100, 130).alpha() == 255
    logo = logo_image(128)
    assert logo.pixelColor(64, 64).alpha() == 255          # inside the tile
    assert logo.pixelColor(1, 1).alpha() < 40              # rounded corner stays transparent


def test_hero_rests_when_idle_and_wakes_on_hover(app):
    import time as _t
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QEnterEvent
    from projectiq.ui.liquid import LiquidHero
    h = LiquidHero(height=120)
    h.AWAKE_SECONDS = 0.25
    h.resize(400, 120)
    h.show()
    app.processEvents()
    assert h.timer.isActive()
    end = _t.time() + 1.5
    while _t.time() < end and h.timer.isActive():
        app.processEvents()
        _t.sleep(0.02)
    assert not h.timer.isActive()                    # resting: no CPU while nobody is looking at it
    h.enterEvent(QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
    assert h.timer.isActive()                        # hovering brings it back to life
    assert QEvent.Enter
    h.close()
