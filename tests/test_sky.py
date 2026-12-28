"""The background: a picture of its own for every section, drawn apart from the page, still when it should be."""
import os
import time

import numpy as np
import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget

from projectiq.ui import sky


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def fresh_db(tmp_path):
    import projectiq.core.db as dbmod
    old = dbmod._db
    dbmod._db = dbmod.Database(tmp_path / "t.db")
    yield dbmod._db
    dbmod._db = old


def px(im):
    im = im.convertToFormat(QImage.Format_RGB32)
    return np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.width(), 4)[..., :3].astype(int)


def test_every_page_has_its_own_picture(app):
    from projectiq.ui.main_window import MainWindow
    w = MainWindow()
    assert set(w.pages) == set(sky.SCENES)
    assert len({s[0] for s in sky.SCENES.values()}) == len(sky.SCENES)          # none is used twice
    for mode in ("dark", "light"):
        got = {p: px(QImage(str(sky.ASSETS / f"{p}-{mode}.webp")).scaled(96, 60)) for p in sky.SCENES}
        names = list(got)
        for i, a in enumerate(names):
            assert got[a].std() > (4 if mode == "dark" else 1), (mode, a)
            for b in names[i + 1:]:
                assert np.abs(got[a] - got[b]).mean() > .8, (mode, a, b)


def test_the_shader_text_is_plain_and_covers_every_picture():
    code = "\n".join(x.split("//")[0] for x in sky.FRAG.split("\n"))
    assert code.isascii() and sky.VERT.isascii()
    assert all(f"id == {i}" in code for i in range(18)) and "smoothstep(" not in code


def test_still_without_a_graphics_card(app, fresh_db, monkeypatch):
    monkeypatch.setattr(sky, "_READY", False)
    b = sky.Backdrop()
    b.resize(480, 300)
    b.show()
    b.set_scene("fix")
    one = px(b.grab().toImage())
    b.set_scene("library")
    assert np.abs(px(b.grab().toImage()) - one).mean() > 3
    assert not b._timer.isActive()                                              # a picture costs nothing


def test_a_driver_that_crashed_is_left_alone(app, fresh_db, monkeypatch):
    from projectiq import __version__
    fresh_db.set_setting("sky.trying", __version__)                             # what a crash leaves behind
    assert sky._check() is False
    fresh_db.set_setting("sky.trying", "0.0.1")                                 # a newer version tries again
    sky._check()
    assert fresh_db.get_setting("sky.trying") == ""
    fresh_db.set_setting("appearance.live_background", False)
    assert sky._check() is False


def _gl():
    return QApplication.platformName() == "xcb" and os.environ.get("PROJECTIQ_GPU") == "1"


def test_live_pictures_move_and_turn_into_each_other(app):
    if not _gl():
        pytest.skip("no OpenGL here")
    a, = sky.render(["dashboard"], QSize(320, 200), 10)
    b, = sky.render(["dashboard"], QSize(320, 200), 13)
    assert np.abs(px(a) - px(b)).mean() > .3
    half, = sky.render(["library"], QSize(320, 200), 10, mixk=.5, start="dashboard")
    full, = sky.render(["library"], QSize(320, 200), 10)
    assert np.abs(px(half) - px(a)).mean() > 1 and np.abs(px(half) - px(full)).mean() > 1


def test_a_new_frame_does_not_draw_the_page_again(app, fresh_db, monkeypatch):
    if not _gl():
        pytest.skip("no OpenGL here")
    from PySide6.QtWidgets import QHBoxLayout, QMainWindow
    drawn = [0]

    class Page(QWidget):
        def paintEvent(self, _):
            drawn[0] += 1
    monkeypatch.setattr(sky, "_READY", True)
    w = QMainWindow()
    b = sky.Backdrop()
    w.setCentralWidget(b)
    lay = QHBoxLayout(b)
    page = Page()
    lay.addWidget(page)
    w.resize(400, 260)
    w.show()

    def spin(s):
        end = time.time() + s
        while time.time() < end:
            app.processEvents()
    spin(.6)
    frames = [0]
    b.sky.frameSwapped.connect(lambda: frames.__setitem__(0, frames[0] + 1))
    before = drawn[0]
    for _ in range(12):
        b.sky.update()
        spin(.05)
    assert frames[0] >= 6 and drawn[0] == before
    w.hide()
