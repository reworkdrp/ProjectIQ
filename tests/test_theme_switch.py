"""Light/dark switches instantly, in the same process, on the same page — and the project timers survive."""
import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_theme_switch_is_instant_and_keeps_state(app):
    from projectiq.ui import theme
    from projectiq.ui.main_window import MainWindow
    from projectiq.ui.state import state
    theme.set_mode("dark")
    for w in app.topLevelWidgets():            # windows left open by earlier tests don't count
        if isinstance(w, MainWindow):
            w.hide()
    win = MainWindow()
    win.show()
    win.go("library", animate=False)
    monitor = win.activity
    before = app.styleSheet()
    got = []
    state.toast.emit("x", "good")                 # works before
    assert win.switch_theme("light") is True
    for _ in range(5):
        app.processEvents()
    assert theme.MODE == "light" and app.styleSheet() != before
    new = [w for w in app.topLevelWidgets() if isinstance(w, MainWindow) and w.isVisible()]
    assert new == [win]                           # the same window, restyled in place
    nw = new[0]
    assert nw.current_key() == "library"
    assert nw.activity is monitor                 # timers kept running, no session split
    state.navigate.emit("fix")
    app.processEvents()
    assert nw.current_key() == "fix"
    state.settings_changed.emit()                 # nothing still talks to the pages that were replaced
    state.reports_changed.emit()
    state.license_changed.emit()
    # switching back works the same way; switching to the current look does nothing
    assert nw.switch_theme("light") is False
    assert nw.pages.waiting()                     # the other pages are made when needed, or in a quiet moment
    from projectiq.ui import motion
    if motion._SWAP is not None:
        motion._SWAP.finish()
    for _ in range(40):
        nw._make_next()
    assert not nw.pages.waiting()
    assert nw.switch_theme("dark") is True
    app.processEvents()
    for _ in range(5):
        app.processEvents()
    wins = [w for w in app.topLevelWidgets() if isinstance(w, MainWindow) and w.isVisible()]
    assert len(wins) == 1 and theme.MODE == "dark"
    wins[0].hide()


def test_late_callbacks_after_a_switch_are_harmless(app, monkeypatch):
    """Something queued for the old sidebar or page must not blow up once they've been replaced."""
    import sys
    from PySide6.QtCore import QEvent
    from projectiq.ui import theme
    from projectiq.ui.main_window import MainWindow
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda *a: errors.append(a[1]))
    monkeypatch.setattr(sys, "unraisablehook", lambda a: errors.append(a.exc_value))
    theme.set_mode("dark")
    w = MainWindow()
    w.show()
    app.processEvents()
    for mode in ("light", "dark", "light", "dark"):
        w.go("dashboard", animate=False)
        app.sendEvent(w.nav_indicator.parentWidget(), QEvent(QEvent.LayoutRequest))
        w.switch_theme(mode)
        for _ in range(6):
            app.processEvents()
    assert theme.MODE == "dark" and not errors
    w.hide()
