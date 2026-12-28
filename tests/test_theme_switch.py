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
