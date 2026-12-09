"""v1.6 pages: Command Centre, Live, render queue, pack, scene enhance, palettes, presets, versions, colour, and the
Resolve / After Effects inspectors inside a report."""
import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication

from test_inspectors import _ae, _live


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _report(app_id, stats):
    return {"app": app_id, "path": "C:/p/promo.aep" if app_id == "aftereffects" else "resolve://Edit",
            "health": 70, "counts": {}, "levels": {}, "findings": [], "enhance": [], "summary": [],
            "bottleneck": {}, "stats": stats, "hardware": {"ram_gb": 32, "cpu_threads": 16, "gpus": []}}


def test_inspector_panels_show_every_tool(app):
    from projectiq.ui.inspector_view import InspectorPanel, PrecompMap
    ae = InspectorPanel(_report("aftereffects", _ae()))
    assert list(ae.btns) == ["comps", "expressions", "memory", "precomps", "render_queue"]
    for k in ae.btns:
        ae.show_section(k)
        assert ae.btns[k].isChecked()
    ae.show_section("precomps")
    assert ae.findChildren(PrecompMap)
    rs = InspectorPanel(_report("resolve", _live()))
    assert list(rs.btns) == ["timeline", "media", "fusion", "proxies"]
    rs.show_section("fusion")


def test_report_view_includes_inspectors(app):
    from projectiq.ui.inspector_view import InspectorPanel
    from projectiq.ui.pages.analyse import ReportView
    v = ReportView(show_actions=False)
    v.set_report(1, _report("aftereffects", _ae()))
    assert v.findChildren(InspectorPanel)


def test_presets_page_fusion_paste_and_lut_import(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    from projectiq.core import nodelib
    from projectiq.ui.pages.nodes import NodesPage, drag_mime
    p = NodesPage()
    QApplication.clipboard().setText('{\n Tools = ordered() {\n  Blur1 = Blur { Inputs = { } },\n },\n}')
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("My blur", True)))
    p.paste_fusion()
    lut = tmp_path / "Teal.cube"
    lut.write_text('TITLE "Teal look"\nLUT_3D_SIZE 2\n0 0 0\n1 0 0\n0 1 0\n1 1 0\n0 0 1\n1 0 1\n0 1 1\n1 1 1\n')
    ffx = tmp_path / "Bounce.ffx"
    ffx.write_bytes(b"RIFX\x00\x00\x00\x10FaFXhead")
    p.import_files([str(lut), str(ffx)])
    items = nodelib.items()
    kinds = {i["kind"] for i in items}
    assert {"fusion", "lut", "ffx"} <= kinds
    assert next(i for i in items if i["kind"] == "lut")["summary"] == "2-point 3D LUT"
    assert {i["kind"] for i in nodelib.items("resolve")} >= {"fusion", "lut"}
    assert {i["kind"] for i in nodelib.items("aftereffects")} == {"ffx"}
    md = drag_mime(items[0])
    assert md.urls() and md.urls()[0].isLocalFile()
    with pytest.raises(ValueError):
        nodelib.import_preset_file(str(tmp_path / "Teal.cube").replace(".cube", ".txt"))


def test_palettes_and_colour_pages(app, tmp_path):
    from projectiq.ui.pages.colour import ColourPage
    from projectiq.ui.pages.palettes import PalettesPage
    img = tmp_path / "ref.png"
    im = Image.new("RGB", (80, 40), (20, 40, 60))
    im.paste((240, 170, 60), (0, 0, 40, 40))
    im.save(img)
    pal = PalettesPage()
    pal.load(str(img))
    assert pal.colours and pal.sw_row.count() == len(pal.colours)
    files = []
    for i, rgb in enumerate([(120, 110, 100)] * 3 + [(190, 110, 50)]):
        f = tmp_path / f"shot{i}.png"
        Image.new("RGB", (64, 36), rgb).save(f)
        files.append(str(f))
    col = ColourPage()
    col.add(files)
    assert col.res["outliers"] == ["shot3.png"] and col.grid.count() == 4


def test_command_centre_and_live_fill(app):
    """Live is merged into the Command Centre: per-app CPU/RAM/GPU/VRAM bars live in its apps card."""
    from projectiq.core.monitor import Sample
    from projectiq.ui.pages.command_centre import CommandCentrePage
    from projectiq.ui.perf import hub
    cc = CommandCentrePage()
    cc.show()
    cc._refresh()
    cc.apps.set_static({"blender": {"path": "x"}}, {})
    s = Sample(t=0, cpu=42.0, ram_used=8 * 1024 ** 3, ram_total=16 * 1024 ** 3, gpu=55.0,
               vram_used=6 * 1024 ** 3, vram_total=8 * 1024 ** 3, gpu_name="Test GPU",
               apps=[{"app": "blender", "label": "Blender", "pid": 99, "cpu": 30.0, "ram": 2 * 1024 ** 3,
                      "gpu": 50.0, "vram": 3 * 1024 ** 3}])
    hub().monitor.history.append(s)
    hub().last = s
    cc._on_sample(s)
    assert cc.cpu.value.text() == "42%" and cc.vram.value.text() == "6.0 GB"
    assert "blender" in cc.apps._rows
    labels, bars = cc.apps._rows["blender"]
    assert labels[0].text().startswith("CPU") and bars[3].value() == 37      # 3 of 8 GB VRAM
    cc.hide()


def test_render_queue_page_rows(app, tmp_path):
    from projectiq.core import renderqueue as RQ
    from projectiq.ui.pages.renders import RenderQueuePage
    for j in RQ.jobs():
        RQ.remove(j["id"])
    f = tmp_path / "a.blend"
    f.write_bytes(b"BLENDER")
    RQ.add(str(f))
    page = RenderQueuePage()
    page.reload()
    assert "1 render ready" in page.status.text()
    for j in RQ.jobs():
        RQ.remove(j["id"])
