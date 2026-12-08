"""Offscreen UI checks: background workers deliver results; report view renders every app's report."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp(prefix="piq_test_"))

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from test_core import HW_SMALL, blend_data  # noqa: E402
from projectiq.core import rules_blender, rules_video  # noqa: E402
from projectiq.core.coverage import coverage  # noqa: E402
from projectiq.core.findings import build_report  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _wait(app, cond, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end and not cond():
        app.processEvents()
        time.sleep(0.02)
    return cond()


def test_background_worker_delivers_result(app):
    import gc
    from projectiq.ui.widgets import run_bg
    got = []
    run_bg(lambda progress, cancel: (time.sleep(0.4), 42)[1], got.append)  # reference deliberately not kept
    for _ in range(3):
        gc.collect()
    assert _wait(app, lambda: got == [42])


def test_dashboard_workstation_card_fills(app):
    from projectiq.ui.pages.dashboard import DashboardPage
    d = DashboardPage()
    # first hardware probe on Windows runs PowerShell for drive types, which can take several seconds on CI
    assert _wait(app, lambda: d.hw_box.count() >= 3, timeout=45), "workstation card stayed empty"


def _show(app, rep):
    from projectiq.ui.pages.analyse import InventoryCard, ReportView
    v = ReportView(show_actions=False)
    v.set_report(1, rep)
    v.resize(1200, 900)
    v.show()
    app.processEvents()
    return v, v.findChildren(InventoryCard)


def test_blender_report_view(app):
    d = blend_data()
    F, b, s = rules_blender.analyse(d, HW_SMALL)
    rep = build_report("blender", "C:/p/scene.blend", d, F, HW_SMALL, b, s, rules_blender.enhance(d))
    v, inv = _show(app, rep)   # no stored coverage: derived on the fly
    assert len(inv) == 1
    card = inv[0]
    for i in range(len(card.sections)):
        card.show_section(i)
        assert card.table.columnCount() == len(card.sections[i]["headers"])
    card.show_section(3)
    card.search.setText("missing")
    assert card.table.rowCount() == 1
    card.search.setText("zzzz-no-match")
    assert card.table.rowCount() == 0 and "No rows" in card.note.text()
    # level filter chips
    v._filter("critical")
    assert v.findings_box.count() == 1


def test_resolve_and_ae_report_views(app):
    d = {"source": "drp", "file": "x.drp", "media_files": ["D:\\a.mp4"], "missing_media": ["D:\\a.mp4"],
         "codecs": {"Long-GOP H.264": 3}, "resolutions": {"3840x2160": 3}, "video_clips": 3, "timelines": 1}
    F, b, s = rules_video.analyse_resolve(d, HW_SMALL)
    rep = build_report("resolve", "D:/x.drp", d, F, HW_SMALL, b, s, rules_video.enhance_resolve(d))
    rep["coverage"] = coverage("resolve", d)
    _, inv = _show(app, rep)
    assert inv and inv[0].sections[0]["key"] == "contents"
    a = {"source": "aep", "compositions": [{"name": "Main", "width": 1920, "height": 1080}], "footage": [],
         "missing_footage": [], "expensive_effects": [], "effects": {"ADBE Glo2": 2}, "bit_depth": 16}
    F, b, s = rules_video.analyse_ae(a, HW_SMALL)
    rep = build_report("aftereffects", "D:/x.aep", a, F, HW_SMALL, b, s, rules_video.enhance_ae(a))
    _, inv = _show(app, rep)
    assert inv and inv[0].sections[0]["key"] == "comps"
