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


def test_no_page_has_the_3d_object_behind_its_text(app):
    for stage in cinema.HERO_STAGES:
        frames = sorted((cinema.ASSETS / stage).glob("*.webp"))
        assert len(frames) >= 48, stage
        assert cinema.Hero(stage), stage
    cb = cinema.CinemaBackdrop()
    for page in cinema.STAGE_OF:
        cb.set_scene(page)
        assert not cb.hero(), page              # it has its own stage on the home page (scene3d.HomeStage)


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


class _Rec:
    """Stands in for QPainter and records where the hero is drawn."""
    def __init__(self):
        self.rects = []

    def drawImage(self, rect, img, *a):
        self.rects.append((rect.x(), rect.y(), rect.width(), rect.height(), img.cacheKey()))

    def __getattr__(self, name):
        return lambda *a, **k: None


def test_hero_holds_still_and_steps_one_frame_per_tick(app, monkeypatch):
    monkeypatch.setattr("projectiq.ui.cinema.HERO_STAGES", {"core"})
    from PySide6.QtCore import QPointF
    theme.set_mode("dark")
    cb = cinema.CinemaBackdrop()
    cb.resize(1200, 760)
    cb.set_scene("dashboard")
    hero = cb.hero()
    places, frames = set(), []
    for k in range(len(hero.frames) + 1):
        cb._mouse = QPointF((k % 7) / 6, (k % 5) / 4)       # mouse moving around must not move the object
        cb._look = cb._mouse
        r = _Rec()
        cb._paint_hero(r, 3.0 + k / cinema.HERO_FPS, cinema.STAGES["core"], False, 1200, 760, 0.3, -0.2, 0)
        glow, refl, main = r.rects
        places.add(main[:4])
        assert all(float(v).is_integer() for v in main[:4])   # whole pixels: no shimmer from resampling
        frames.append(main[4])
    assert len(places) == 1                                    # never moves
    n = len(hero.frames)
    assert len(set(frames[:n])) == n                           # every rendered frame shown, none skipped
    assert frames[n] == frames[0]                              # and the loop closes
