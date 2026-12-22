"""Radial toolbar geometry and actions."""
import math

import pytest
from PySide6.QtCore import QPoint, QPointF
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_every_slice_hits_its_own_action(app):
    from projectiq.ui.radial import ACTIONS, RadialMenu
    for name, acts in ACTIONS.items():
        assert 4 <= len(acts) <= 8
        m = RadialMenu(name, acts, False)
        m.resize(m.width(), m.height())
        c = QPointF(m.width() / 2, m.height() / 2)
        span = 360 / len(acts)
        for i in range(len(acts)):
            a = math.radians(90 - i * span)
            r = (m.R_IN + m.R_OUT) / 2
            assert m._slice_at(QPointF(c.x() + r * math.cos(a), c.y() - r * math.sin(a))) == i
        assert m._slice_at(c) == -1
        m.deleteLater()


def test_radial_actions_route_to_pages(app, tmp_path, monkeypatch):
    from projectiq.ui.main_window import MainWindow
    from projectiq.ui.state import state
    w = MainWindow()
    blend = tmp_path / "shot.blend"
    blend.write_bytes(b"BLENDER")
    monkeypatch.setattr(w, "_open_project_path", lambda app: str(blend))
    from projectiq.ui.pages.analyse import AnalysePage
    # no real Resolve / AE here — and other tests' windows also listen to the shared signal
    monkeypatch.setattr(AnalysePage, "start_live", lambda self: None)
    monkeypatch.setattr(AnalysePage, "start_ae_live", lambda self: None)
    got = []
    state.analyse_live.connect(got.append)
    used = []
    monkeypatch.setattr(w.pages["colour"], "_use_open", used.append)
    for app_ in ("blender", "resolve", "aftereffects", "unreal"):
        w.radial_action(app_, "colour")
    assert w.current_key() == "colour" and used == ["blender", "resolve", "aftereffects", "unreal"]
    w.radial_action("blender", "monitor")
    assert w.current_key() == "dashboard"     # Live is part of the Command Centre
    w.radial_action("aftereffects", "expressions")
    assert w.current_key() == "analyse" and got[-1] == "aftereffects"
    w.radial_action("resolve", "media")
    assert got[-1] == "resolve"
    w.pages["pack"].set_path("")
    w.radial_action("aftereffects", "pack")
    assert w.current_key() == "pack" and w.pages["pack"].src.text() == str(blend)
    state.analyse_live.disconnect(got.append)
