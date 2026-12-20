"""The cinematic stage: a different look per part of the app, real motion, frosted panels, and no work when
ProjectIQ isn't the active window."""
import numpy as np
import pytest
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication

from projectiq.ui import cinema, theme


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def _frame(cb, t):
    img = QImage(cb.width(), cb.height(), QImage.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    cb._paint(p, t)
    p.end()
    img = img.convertToFormat(QImage.Format_RGB888)
    return np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine())[:, :img.width() * 3]\
        .astype(np.int16)


def test_every_page_has_a_stage():
    from projectiq.ui.main_window import MainWindow  # noqa: F401  (import check only)
    for page, stage in cinema.STAGE_OF.items():
        assert stage in cinema.STAGES, page
    assert cinema.stage_for("settings") in cinema.STAGES
    assert cinema.stage_for(None) in cinema.STAGES


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_stages_draw_differ_and_move(app, mode):
    theme.set_mode(mode)
    try:
        cb = cinema.CinemaBackdrop()
        cb.resize(640, 400)
        seen = {}
        for stage in cinema.STAGES:
            cb.set_scene(stage)
            cb._prev = None
            a, b = _frame(cb, 1.0), _frame(cb, 3.0)
            assert np.abs(a - b).mean() > 0.05, stage               # light, stars and hero really move
            assert a.mean() > 3, stage                                # not a black screen
            seen[stage] = a
        names = list(seen)
        for i, x in enumerate(names):
            for y in names[i + 1:]:
                assert np.abs(seen[x] - seen[y]).mean() > 1.0, (x, y)  # each part of the app has its own look
    finally:
        theme.set_mode("dark")


def test_heroes_are_bundled_and_load():
    for stage in cinema.STAGES:
        frames = sorted((cinema.ASSETS / stage).glob("*.webp"))
        assert len(frames) >= 24, stage
        h = cinema.Hero(stage)
        assert h, stage


def test_frost_tracks_the_stage(app):
    theme.set_mode("dark")
    cb = cinema.CinemaBackdrop()
    cb.resize(800, 500)
    cb._refresh_frost(1.0)
    f = cb.frost
    assert f is not None and f.width() == 800 // cb.frost_scale


def test_stops_when_not_active(app):
    cb = cinema.CinemaBackdrop()
    cb.resize(300, 200)
    cb.set_animated(True)
    cb._sync_timer()
    assert not cb._timer.isActive()            # never shown, so never the active window: no timer, no CPU
    cb.set_animated(False)
    assert not cb._timer.isActive()
