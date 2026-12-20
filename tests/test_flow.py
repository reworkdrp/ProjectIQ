"""The moving background: its own scene per part of the app, real motion, and no work when ProjectIQ isn't in use."""
import time

import numpy as np
import pytest
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from projectiq.ui import flow, theme


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def _frame(fb, t):
    img = QImage(fb.width(), fb.height(), QImage.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    fb._paint(p, fb.rect(), t)
    p.end()
    img = img.convertToFormat(QImage.Format_RGB888)
    return np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine())[:, :img.width() * 3]\
        .astype(np.int16)


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_every_scene_draws_and_moves(app, mode):
    theme.set_mode(mode)
    try:
        fb = flow.FlowBackdrop()
        fb.resize(640, 400)
        seen = {}
        for scene in flow.SCENES:
            fb.set_scene(scene)
            fb._prev = None
            a, b = _frame(fb, 1.0), _frame(fb, 3.0)
            assert np.abs(a - b).mean() > 0.05, scene                      # it really moves
            seen[scene] = a
        names = list(seen)
        for i in range(len(names)):                                         # and every scene looks different
            for j in range(i + 1, len(names)):
                assert np.abs(seen[names[i]] - seen[names[j]]).mean() > 0.3, (names[i], names[j])
    finally:
        theme.set_mode("dark")


def test_pages_have_their_own_scenes():
    assert flow.scene_for("dashboard") == "ribbon" and flow.scene_for("productions") == "timeline"
    assert flow.scene_for("analyse") == "scan" and flow.scene_for("boost") == "twist"
    assert flow.scene_for("library") == "vortex" and flow.scene_for("assistant") == "constellation"
    assert flow.scene_for("colour") == "spectrum" and flow.scene_for("settings") == "calm"


def test_stops_when_not_in_use(app):
    fb = flow.FlowBackdrop()
    fb.resize(300, 200)
    fb.show()
    app.processEvents()
    fb._sync_timer()
    assert fb._timer.isActive() == fb._running()
    fb.set_animated(False)
    assert not fb._timer.isActive()                 # Settings › animations off
    fb.set_animated(True)
    fb.hide()
    fb._sync_timer()
    assert not fb._timer.isActive()                 # hidden / minimised / another app in front
    fb.close()


def test_switching_tabs_crossfades(app):
    fb = flow.FlowBackdrop()
    fb.resize(320, 200)
    fb.show()
    app.processEvents()
    fb.set_scene("dashboard")
    fb._ensure_static()
    fb.set_scene("productions")
    assert fb.scene == "timeline" and fb._prev is not None
    fb.close()
