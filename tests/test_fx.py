"""Headings, the comparing lens, the home page's pieces and the charts: they draw and respond."""
import time

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from projectiq.ui import fx, stage as S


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


def spin(app, s):
    end = time.time() + s
    while time.time() < end:
        app.processEvents()
        time.sleep(.005)


def pixels(w):
    im = w.grab().toImage().convertToFormat(__import__("PySide6.QtGui", fromlist=["QImage"]).QImage.Format_RGB32)
    return np.frombuffer(im.constBits(), np.uint8).reshape(im.height(), im.bytesPerLine() // 4, 4)[..., :3].astype(int)


ITEMS = [(f"object {i}", 1000 // (i + 1), f"{1000 // (i + 1)}") for i in range(9)]


def test_bars_and_donut_pick_what_is_clicked(app):
    b = S.Bars(ITEMS)
    d = S.Donut([(*i, "#E0A64B") for i in ITEMS], ("1 GB", "in all"))
    for w, at in ((b, QPoint(200, S.Bars.ROW * 3 + 10)), (d, None)):
        w.resize(620, w.height())
        w.show()
        spin(app, .9)
        assert pixels(w).std() > 5
        got = []
        w.picked.connect(got.append)
        if at is None:
            c, r = d._geo()
            at = QPoint(int(c.x() + 6), int(c.y() - r + 14))
        QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, at)
        assert got == [3 if w is b else 0] and w.sel == got[0]
    assert d.at(d._geo()[0]) == -1                                 # the hole isn't a part


def test_empty_and_single_charts_do_not_break(app):
    for w in (S.Bars([]), S.Donut([]), S.Bars(ITEMS[:1]), S.Donut([("a", 5, "5", "#fff")]), S.FlowMap()):
        w.resize(400, 300)
        w.grab()


def test_liquid_lens_follows_and_settles():
    n = fx.LiquidLens()
    n.tx, n.ty = .8, .3
    assert n.step()
    for _ in range(80):
        moving = n.step()
    assert not moving and abs(n.x - .8) < .01
    m, rim = n.images(96, 54)
    a = np.frombuffer(m.constBits(), np.uint8).reshape(54, 96, 4)[..., 3]
    y, x = np.where(a > 200)
    assert abs(x.mean() / 96 - .8) < .04 and abs(y.mean() / 54 - .3) < .05 and a[50, 5] == 0


def test_the_opening_screen_fills_once(app, fresh_db):
    from projectiq.ui.main_window import MainWindow
    seen = []
    MainWindow.on_progress = seen.append
    MainWindow()
    MainWindow.on_progress = None
    assert seen == sorted(seen) and abs(seen[-1] - 1) < 1e-6


def test_compare_view_liquid_mode(app):
    from PySide6.QtGui import QImage
    from projectiq.ui.pages.colour import CompareView
    v = CompareView()
    v.resize(640, 360)
    a, b = QImage(640, 360, QImage.Format_RGB888), QImage(640, 360, QImage.Format_RGB888)
    a.fill(Qt.red)
    b.fill(Qt.blue)
    v.set_images(a, b)
    v.show()
    QTest.mouseClick(v, Qt.LeftButton, Qt.NoModifier, v._pill().center().toPoint() + QPoint(30, 0))
    assert v.mode == "lens"
    v.lens.tx = v.lens.ty = v.lens.x = v.lens.y = .5
    v.lens.trail = [(.5, .5)] * 14
    px = pixels(v)
    h, w = px.shape[:2]
    assert px[h // 2, w // 2, 2] > 200 and px[h // 2, w // 2, 0] < 60        # "before" in the drop
    assert px[h // 2, 20, 0] > 200                                           # "after" everywhere else
    QTest.mouseClick(v, Qt.LeftButton, Qt.NoModifier, v._pill().center().toPoint() - QPoint(30, 0))
    assert v.mode == "line"


def test_headline_takes_turns_and_opens(app):
    lines = [(f"page{i}", "Know the", "render time", "Text", "Open") for i in range(4)]
    w = S.Headline(lines)
    w.resize(560, 320)
    w.show()
    app.processEvents()
    QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, w._dash(2).center().toPoint())
    assert w.k == 2
    got = []
    w.opened.connect(got.append)
    QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, w._button().center().toPoint())
    assert got == ["page2"] and pixels(w).std() > 10


def test_flow_map_shows_where_the_latest_project_stands(app, fresh_db):
    from projectiq.ui.pages.command_centre import CommandCentrePage
    page = CommandCentrePage()
    page._flow()
    assert [n[0] for n in page.flow.nodes] == ["analyse", "fix", "forecast", "colour", "deliver"] and not page.flow.nodes[0][4]


def test_home_stage_lists_projects(app, fresh_db, tmp_path):
    a, b = tmp_path / "film.blend", tmp_path / "cut.drp"
    a.write_text("x")
    b.write_text("x")
    for i, (p, kind) in enumerate(((str(a), "blender"), (str(tmp_path / "gone.blend"), "blender"), (str(b), "resolve"))):
        fresh_db.execute("INSERT INTO projects(name,app,path,added_at,last_health) VALUES(?,?,?,?,?)", (f"p{i}", kind, p, i, 80))
    w = S.HomeStage([(f"page{i}", "Know the", "render time", "Text", "Open") for i in range(4)])
    w.resize(1100, 340)
    w.show()
    assert [r["name"] for r in w.items] == ["p2", "p0"]                  # newest first; files that are gone aren't offered
    QTest.mouseClick(w.tabs["blender"], Qt.LeftButton)
    app.processEvents()
    assert [r["name"] for r in w.items] == ["p0"]
    got = []
    w.chosen.connect(got.append)
    row = next(r for r in w.findChildren(S.ProjectRow) if r.name == "p0" and not r.isHidden())
    QTest.mouseClick(row, Qt.LeftButton)
    assert got == [str(a)]
    w.set_running({"resolve"})
    assert w.tabs["resolve"].text().endswith("•") and not w.tabs["blender"].text().endswith("•")


def test_no_3d_is_left():
    from pathlib import Path
    ui = Path(fx.__file__).parent
    assert not [f for f in ("scene3d.py", "gyro3d.py", "pbr.py", "cinema.py") if (ui / f).exists()] and not (ui / "assets" / "heroes").exists()
