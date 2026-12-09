"""Ctrl+C in Unreal / Blender, Ctrl+V in ProjectIQ's library."""
import json
import os
from pathlib import Path

import pytest

from projectiq.core import nodelib, nodepreview, openin

DATA = Path(__file__).parent / "data"


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    import time
    import projectiq.core.db as dbmod
    old = dbmod._db
    dbmod._db = dbmod.Database(tmp_path / "t.db")
    dbmod._db.set_setting("trial_started", time.time())
    yield dbmod._db
    dbmod._db = old


def test_unreal_material_nodes_are_recognised_and_summarised():
    text = (DATA / "ue_material_nodes.t3d").read_text(encoding="utf-8")
    assert nodelib.looks_like_unreal(text) and not nodelib.looks_like_fusion(text)
    assert nodelib.unreal_graph(text) == "Material"
    nodes = nodelib.unreal_nodes(text)
    by = {n["name"]: n for n in nodes}
    assert by["MaterialGraphNode_3"]["title"] == "TextureSample"
    assert by["MaterialGraphNode_4"]["title"] == "Multiply" and by["MaterialGraphNode_4"]["x"] == -320
    assert by["MaterialGraphNode_3"]["links"] == ["MaterialGraphNode_4"]
    assert by["MaterialGraphNode_Comment_0"]["comment"]
    n, summary = nodelib.unreal_summary(text)
    assert n == 2 and summary.startswith("Material: ") and "Multiply" in summary


def test_unreal_blueprint_nodes():
    text = (DATA / "ue_blueprint_nodes.t3d").read_text(encoding="utf-8")
    assert nodelib.unreal_graph(text) == "Blueprint"
    titles = [n["title"] for n in nodelib.unreal_nodes(text)]
    assert titles == ["Event BeginPlay", "PrintString"]


@pytest.mark.parametrize("text", ["", "hello", "{ Tools = ordered() { } }", "Begin Object without class"])
def test_not_unreal(text):
    assert not nodelib.looks_like_unreal(text)


def test_save_copy_back_and_preview_unreal(fresh_db):
    text = (DATA / "ue_material_nodes.t3d").read_text(encoding="utf-8")
    iid = nodelib.save_unreal(text.replace("\n", "\r\n"), "Rock tint")
    it = nodelib.get(iid)
    assert it["app"] == "unreal" and it["kind"] == "ue_nodes" and it["nodes"] == 2
    assert nodelib.items("unreal")[0]["id"] == iid and nodelib.items("unreal")[0]["label"] == "Unreal nodes"
    back = nodelib.unreal_text(iid)
    assert back.replace("\r\n", "\n").strip() == text.strip()          # pastes back exactly what was copied
    assert nodepreview.make_preview(it) and nodepreview.has_preview(it)
    nodelib.delete(iid)
    assert not os.path.exists(it["file"]) and not nodepreview.has_preview(it)


def test_open_in_copies_unreal_nodes(fresh_db, qapp):
    from PySide6.QtWidgets import QApplication
    text = (DATA / "ue_blueprint_nodes.t3d").read_text(encoding="utf-8")
    it = nodelib.get(nodelib.save_unreal(text, "Print on start"))
    msg = openin.send_to_app(it)
    assert "Blueprint graph" in msg
    assert QApplication.clipboard().text().replace("\r\n", "\n").strip() == text.strip()


def _blender_clip(tmp_path, **over):
    f = tmp_path / "copied-1.blend"
    f.write_bytes(b"BLENDER-v405 fake")
    info = {"piq": "blender-nodes", "v": 1, "file": str(f), "kind": "ShaderNodeTree", "block": "PIQ copied 1",
            "name": "Noise colour", "nodes": 3, "summary": "Noise Texture, Color Ramp, RGB Curves",
            "source": "C:/work/scene.blend", "blender": "5.3.1"}
    info.update(over)
    return nodelib.BLENDER_CLIP_MARK + " — press Ctrl+V in ProjectIQ (Presets & Nodes) to keep them\n" + \
        json.dumps(info), f


def test_blender_clipboard_is_kept_with_its_block_name(fresh_db, tmp_path):
    text, f = _blender_clip(tmp_path)
    info = nodelib.blender_clip(text)
    assert info and info["block"] == "PIQ copied 1"
    iid = nodelib.save_blender_clip(info, "My noise")
    it = nodelib.get(iid)
    assert it["app"] == "blender" and it["kind"] == "ShaderNodeTree" and it["name"] == "My noise"
    assert it["block"] == "PIQ copied 1" and it["nodes"] == 3 and "Color Ramp" in it["summary"]
    assert Path(it["file"]).parent == nodelib.blender_dir() and Path(it["file"]).exists() and not f.exists()
    idx = json.loads((nodelib.library_dir() / "blender_index.json").read_text(encoding="utf-8"))
    assert {"file": it["file"], "kind": "ShaderNodeTree", "name": "PIQ copied 1", "label": "My noise"} in idx
    nodelib.rename(iid, "Renamed")
    assert nodelib.get(iid)["block"] == "PIQ copied 1"                  # Blender still finds the group


def test_blender_clipboard_rejects_stale_or_foreign_text(tmp_path):
    text, f = _blender_clip(tmp_path)
    f.unlink()
    assert nodelib.blender_clip(text) is None
    assert nodelib.blender_clip("hello") is None
    assert nodelib.blender_clip(nodelib.BLENDER_CLIP_MARK + "\n{not json") is None


def test_ctrl_v_on_the_library_page_routes_each_kind(fresh_db, qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QInputDialog
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    from projectiq.ui.pages.nodes import NodesPage
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: (k.get("text") or "x", True)))
    page = NodesPage()
    page.show()
    page.activateWindow()
    page.setFocus()
    seq = []
    for text in ((DATA / "ue_material_nodes.t3d").read_text(encoding="utf-8"), _blender_clip(tmp_path)[0]):
        QApplication.clipboard().setText(text)
        QApplication.processEvents()
        page._paste_sc.activated.emit()                  # what Ctrl+V / Cmd+V on the page does
        QApplication.processEvents()
        seq.append(sorted((i["app"], i["kind"]) for i in nodelib.items()))
    assert ("unreal", "ue_nodes") in seq[0]
    assert ("blender", "ShaderNodeTree") in seq[1]
    assert page._paste_sc.key().matches(__import__("PySide6.QtGui", fromlist=["QKeySequence"]).QKeySequence(
        __import__("PySide6.QtGui", fromlist=["QKeySequence"]).QKeySequence.Paste)) != 0
    page.close()


def _cube(size=2, title="Warm look", drop=0):
    rows = [f"{r / (size - 1):.4f} {g / (size - 1):.4f} {min(1, b / (size - 1) + 0.1):.4f}"
            for b in range(size) for g in range(size) for r in range(size)]
    return f'TITLE "{title}"\n# made by a test\nLUT_3D_SIZE {size}\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 1 1 1\n' + \
        "\n".join(rows[:len(rows) - drop]) + "\n"


def test_lut_text_is_validated_saved_previewed_and_installable(fresh_db, tmp_path, monkeypatch):
    assert nodelib.looks_like_cube(_cube()) and nodelib.cube_check(_cube(17))[:2] == (True, "17-point 3D LUT")
    assert not nodelib.cube_check(_cube(drop=1))[0]                   # a row missing: Resolve would reject it
    assert not nodelib.cube_check("LUT_3D_SIZE 2\n0 0 zero\n")[0]
    with pytest.raises(ValueError):
        nodelib.save_lut_text(_cube(drop=2))
    iid = nodelib.save_lut_text(_cube(17).replace("\n", "\r\n"))
    it = nodelib.get(iid)
    assert it["app"] == "resolve" and it["kind"] == "lut" and it["name"] == "Warm look"
    assert it["summary"] == "17-point 3D LUT" and it["file"].endswith(".cube")
    assert nodepreview.make_preview(it)                               # before / after with the LUT's own numbers
    monkeypatch.setattr(nodelib, "resolve_lut_dir", lambda: tmp_path / "ResolveLUT")
    dst = nodelib.install(iid)
    assert Path(dst).exists() and nodelib.cube_check(Path(dst).read_text())[0]


def test_damaged_lut_file_is_refused(fresh_db, tmp_path):
    bad = tmp_path / "broken.cube"
    bad.write_text(_cube(drop=3))
    with pytest.raises(ValueError):
        nodelib.import_preset_file(str(bad))
    good = tmp_path / "good.cube"
    good.write_text(_cube(5))
    assert nodelib.get(nodelib.import_preset_file(str(good)))["summary"] == "5-point 3D LUT"


def test_ctrl_v_with_copied_files_and_lut_text(fresh_db, qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QMimeData, QUrl
    from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
    from projectiq.ui.pages.nodes import NodesPage
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: (k.get("text") or "x", True)))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: None))
    page = NodesPage()
    f1, f2 = tmp_path / "Teal.cube", tmp_path / "Glow.setting"
    f1.write_text(_cube(3, "Teal"))
    f2.write_text('{ Tools = ordered() { Glow1 = SoftGlow { Inputs = { Gain = Input { Value = 2 } } } } }')
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(f1)), QUrl.fromLocalFile(str(f2))])  # Ctrl+C on files in Explorer/Finder
    QApplication.clipboard().setMimeData(md)
    page._paste_sc.activated.emit()
    kinds = sorted(i["kind"] for i in nodelib.items())
    assert kinds == ["fusion", "lut"], kinds
    QApplication.clipboard().setText(_cube(2, "Text LUT"))
    page._paste_sc.activated.emit()
    assert any(i["name"] == "Text LUT" and i["kind"] == "lut" for i in nodelib.items())
    page.close()
