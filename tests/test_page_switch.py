"""Page switches: played on still pictures (smooth), short, and always end on the right page, visible and
clickable — even when the user clicks quickly through several tabs."""
import time

import pytest
from PySide6.QtWidgets import QApplication

from projectiq.ui import motion


@pytest.fixture(scope="module")
def win():
    app = QApplication.instance() or QApplication([])
    from projectiq.ui import theme
    from projectiq.ui.main_window import MainWindow
    theme.set_mode("dark")
    for w in app.topLevelWidgets():
        if isinstance(w, MainWindow):
            w.hide()
    w = MainWindow()
    w.resize(1280, 800)
    w.show()
    w.go("dashboard", animate=False)
    app.processEvents()
    return w


def _wait(ms):
    app = QApplication.instance()
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        app.processEvents()


def _swaps(w):
    return [c for c in w.stack.findChildren(motion._Swap) if c.isVisible()]


def test_switch_plays_then_shows_the_real_page(win, monkeypatch):
    monkeypatch.setattr(motion, "motion_enabled", lambda: True)
    win.go("analyse")
    page = win.pages["analyse"]
    assert motion.SWITCHING and _swaps(win)            # the animation is a picture over the stack...
    eff = page.graphicsEffect()                        # ...the live page is skipped while it plays (opacity 0)
    assert eff is not None and eff.opacity() == 0.0 and page.isVisible()
    _wait(motion._Swap.DURATION + 250)
    assert not motion.SWITCHING and not _swaps(win)
    assert win.stack.currentWidget() is page and page.isVisible() and page.graphicsEffect() is None
    assert win.centralWidget()._frozen is None or time.monotonic() >= win.centralWidget()._frozen_until


def test_quick_clicks_end_on_the_last_page(win, monkeypatch):
    monkeypatch.setattr(motion, "motion_enabled", lambda: True)
    for key in ("fix", "productions", "nodes", "colour"):
        win.go(key)
        _wait(40)
    _wait(motion._Swap.DURATION + 250)
    page = win.pages["colour"]
    assert win.stack.currentWidget() is page and page.isVisible()
    assert not motion.SWITCHING and not _swaps(win)
    for key in ("fix", "productions", "nodes"):
        assert not win.pages[key].isVisible()


def test_no_animation_when_motion_is_off(win, monkeypatch):
    monkeypatch.setattr(motion, "motion_enabled", lambda: False)
    win.go("library")
    assert not motion.SWITCHING and not _swaps(win)
    assert win.pages["library"].isVisible()
