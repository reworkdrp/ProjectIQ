"""Pointer light, ribbon, headings, liquid lens and the interactive 3D: they draw, respond and go to sleep."""
import time

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from projectiq.ui import fx, scene3d as S3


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


@pytest.mark.parametrize("make", [lambda: S3.Towers(ITEMS), lambda: S3.Ring([(*i, "#E0A64B") for i in ITEMS], ("1 GB", "in all"))])
def test_3d_turns_selects_and_sleeps(app, make):
    w = make()
    w.resize(620, 330)
    w.show()
    spin(app, 1.8)
    assert not w._t.isActive()                                   # nothing moves: no work at all
    first = pixels(w)
    assert first.std() > 5 and len(w._shapes) == 9
    got = []
    w.picked.connect(got.append)
    i, path = w._shapes[-1]                                      # the front-most is fully visible
    at = next(QPoint(x, y) for y in range(0, 330, 3) for x in range(0, 620, 3) if w.at(QPointF(x, y)) == i)
    QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, at)
    assert got == [i] and w.sel == i
    yaw = w.yaw
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, QPoint(300, 200))
    for x in range(300, 420, 10):
        QTest.mouseMove(w, QPoint(x, 205))
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, QPoint(420, 205))
    assert abs(w.yaw - yaw) > .5 and got == [i]                   # a drag turns, it doesn't select
    spin(app, 2.5)
    assert not w._t.isActive() and np.abs(pixels(w) - first).mean() > 1


def test_nearer_towers_hide_farther_ones(app):
    w = S3.Towers(ITEMS)
    w.resize(620, 330)
    w.grab()
    d = {i: float(w.project(np.array([[p.boundingRect().center().x() * 0, 0, 0]]))[1][0]) for i, p in w._shapes}
    assert len(d) == 9
    pts, dist = w.project(np.array([[0, 0, 2.0], [0, 0, -2.0]]))
    w.yaw = 0
    pts, dist = w.project(np.array([[0, 0, 2.0], [0, 0, -2.0]]))
    assert dist[0] < dist[1] and pts[0][1] > pts[1][1]           # towards you = nearer and lower on the screen


def test_empty_and_single_scenes_do_not_break(app):
    for w in (S3.Towers([]), S3.Ring([]), S3.Towers(ITEMS[:1]), S3.Ring([("a", 5, "5", "#fff")]), S3.FlowMap()):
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


def test_window_light_ribbon_and_settings(app, fresh_db):
    from projectiq.ui.main_window import MainWindow
    from projectiq.ui.widgets import Card
    seen = []
    MainWindow.on_progress = seen.append
    w = MainWindow()
    MainWindow.on_progress = None
    assert seen == sorted(seen) and abs(seen[-1] - 1) < 1e-6      # the opening screen fills exactly once
    w.resize(1200, 800)
    w.show()
    w.go("deliver", animate=False)
    card = w.pages["deliver"].findChildren(Card)[0]
    w.pointer.timer.stop()
    w.centralWidget().set_animated(False)                         # so only the light changes between the pictures
    spin(app, .6)
    before = pixels(card)
    w.pointer._light(card, (QPointF(200, 50), 1.0))
    assert (pixels(card) - before)[40:60, 190:210].mean() > 8
    w.pointer.card = card
    w.pointer._leave()
    assert card._glow is None
    for k in range(12):
        w.pointer.ribbon.feed(QPointF(300 + k * 30, 600), 10 + k * .016, .016)
    assert w.pointer.ribbon.busy
    fresh_db.set_setting("appearance.cursor_trail", False)
    w._apply_effects()
    assert not w.pointer.ribbon.isVisible() and not w.pointer.ribbon.pts
    fresh_db.set_setting("appearance.animations", False)
    w._apply_effects()
    assert not w.pointer.timer.isActive()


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


def test_home_stage_spins_changes_line_and_opens(app):
    lines = [(f"page{i}", "Know the", "render time", "Text", "Open") for i in range(4)]
    w = S3.HomeStage(lines)
    w.resize(1100, 456)
    w.show()
    app.processEvents()
    f, turn = w.frame(), w.turn
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, QPoint(640, 40))
    for x in range(640, 840, 20):
        QTest.mouseMove(w, QPoint(x, 40))
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, QPoint(840, 40))
    assert w.turn > turn and w._tv > 0 and w._v > 0                              # spins on after the drag
    QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, w._dash(2).center().toPoint())
    assert w.k == 2
    got = []
    w.opened.connect(got.append)
    QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, w._button().center().toPoint())
    assert got == ["page2"]
    assert pixels(w).std() > 10


def test_flow_map_shows_where_the_latest_project_stands(app, fresh_db):
    from projectiq.ui.pages.command_centre import CommandCentrePage
    page = CommandCentrePage()
    page._flow()
    assert [n[0] for n in page.flow.nodes] == ["analyse", "fix", "forecast", "colour", "deliver"] and not page.flow.nodes[0][4]


def test_live_3d_draws_or_steps_aside(app, fresh_db):
    """With a graphics driver: rings, glowing heart and four sculptures. Without one: None, never an error."""
    from PySide6.QtCore import QSize
    from projectiq.ui.gyro3d import Gyro
    g = Gyro.make()
    assert fresh_db.get_setting("gyro3d.trying", False) is False
    if g is None:
        pytest.skip("no OpenGL here")
    im, spots = g.render(QSize(700, 456), 4, 0, 0, 0)
    assert im.pixelColor(350, 228).red() > 200 and im.pixelColor(2, 2).alpha() == 0
    assert len(spots) == 4 and all(0 < p.x() < 700 and 0 < p.y() < 456 for p, _r, _z in spots)
    im2, _ = g.render(QSize(700, 456), 4, 1.0, 0, 0)
    assert im2 != im
    g.close()


def test_live_3d_is_not_tried_again_after_a_driver_crash(app, fresh_db):
    from projectiq.ui.gyro3d import Gyro
    fresh_db.set_setting("gyro3d.trying", True)                       # what a crash leaves behind
    assert Gyro.make() is None


def test_every_section_has_its_own_object(app, fresh_db):
    """Each page's scene uses known shapes at any moment, and shapes are well formed (no holes from bad normals)."""
    from projectiq.ui import relics as L
    from projectiq.ui.nav import GROUPS, NAV
    from projectiq.ui.main_window import MainWindow
    for name, make in L.PARTS.items():
        m = np.asarray(make(), np.float32)
        assert m.shape[1] == 6 and len(m) % 3 == 0 and np.isfinite(m).all(), name
        n = np.linalg.norm(m[:, 3:], axis=1)
        assert n.min() > .3 and np.abs(m[:, :3]).max() < 3, name
    for title, scene in L.SCENES.items():
        for t in np.linspace(0, 20, 60):
            assert all(p[0] in L.PARTS for p in scene(float(t), .5)), title
    w = MainWindow()
    pages = {k for k, *_ in NAV} | {k for g in GROUPS.values() for k, _ in g}
    for k in sorted(pages - {"dashboard"}) + ["settings"]:
        found = w.pages[k].findChildren(L.Relic)
        assert found and found[0].scene is not None, k


def test_relic_spins_bursts_and_hides_without_3d(app, fresh_db):
    from projectiq.ui import gyro3d, relics as L
    from projectiq.ui.main_window import MainWindow
    w = MainWindow()
    w.resize(1300, 800)
    w.show()
    w.go("fix", animate=False)
    spin(app, .3)
    r, a = w.pages["fix"].findChildren(L.Relic)[0], w.centralWidget().actor
    if gyro3d.shared() is None:
        assert not r.isVisible() and a.im is None                      # no driver: the page is just as it was
        return
    assert a.title == "fix"
    QTest.mouseClick(r, Qt.LeftButton, Qt.NoModifier, QPoint(140, 70))
    assert a.burst > .8
    QTest.mousePress(r, Qt.LeftButton, Qt.NoModifier, QPoint(100, 70))
    QTest.mouseMove(r, QPoint(160, 70))
    QTest.mouseRelease(r, Qt.LeftButton, Qt.NoModifier, QPoint(160, 70))
    assert abs(a.turn) > .3 and not a.held
    a.play("convert")                                                   # turns into the next one through particles
    assert a.k == 0 and a.cloud.shape == (L.N_POINTS, 13)
    for _ in range(40):
        assert a.advance(.05) and not a.im.isNull()
    assert a.k == 1 and a.cloud is None
    a.play(None)
    assert a.im is None and not a.advance(.05)


def test_particles_cover_every_object():
    from projectiq.ui import relics as L
    rnd = np.random.default_rng(1)
    for title, scene in L.SCENES.items():
        p, c = L.points(scene(1.0, 0), L.ZOOM.get(title, 1.0), rnd)
        assert p.shape == c.shape == (L.N_POINTS, 3) and np.isfinite(p).all() and np.abs(p).max() < 4, title


def test_only_quiet_cards_lean(app):
    from PySide6.QtWidgets import QLineEdit
    from projectiq.ui.fx import PointerFX
    from projectiq.ui.motion import Tilt
    from projectiq.ui.widgets import Card
    tile, form = Card(), Card()
    form.lay.addWidget(QLineEdit())
    for c in (tile, form):
        c.resize(300, 120)
    assert PointerFX._leans(tile) and not PointerFX._leans(form)
    t = Tilt(tile)
    tile.setGraphicsEffect(t)
    t.aim(QPointF(0, 0))
    for _ in range(40):
        t.step()
    assert t.ry < -5 and t.rx > 5 and not tile.grab().isNull()
    t.aim(None)
    assert not [1 for _ in range(60) if t.step()][50:]


def test_cleared_parts_leave_the_ring(app):
    r = S3.Ring([("a", 5.0, "5 GB", "#ff8800"), ("b", 3.0, "3 GB", "#8888ff")], ("8 GB", "in caches"))
    r.resize(400, 260)
    r.show()
    assert not r.burst([7])
    if r.burst([0]):
        for back in (.1, .5, 1.2):
            r._boom -= back
            r.grab()
        assert r._boom is None


def test_home_stage_lists_an_apps_projects(app, fresh_db, tmp_path):
    f = tmp_path / "film.blend"
    f.write_text("x")
    for i, p in enumerate((str(f), str(tmp_path / "gone.blend"))):
        fresh_db.execute("INSERT INTO projects(name,app,path,added_at,last_health) VALUES(?,?,?,?,?)", (f"p{i}", "blender", p, i, 80))
    w = S3.HomeStage([(f"page{i}", "Know the", "render time", "Text", "Open") for i in range(4)])
    w.resize(1100, 456)
    w.show_projects(0)
    assert [r[0] for r in w._rows] == ["p0"] and w.focus == 0           # files that are gone aren't offered
    got = []
    w.chosen.connect(got.append)
    QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, w._row_rect(0).center().toPoint())
    assert got == [str(f)]
    w.show_line(1)
    assert w.focus == -1 and w._row_at(w._row_rect(0).center()) == -1
