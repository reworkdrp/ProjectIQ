"""Fix / Smart Optimizer look guard: a change that alters how the scene renders is taken out automatically."""
import time
from pathlib import Path

import pytest

from test_pro import fresh_db  # noqa: F401
from projectiq.core import optimizer


@pytest.fixture
def sim(monkeypatch, tmp_path):
    """Simulated Blender: 'renders' are dicts of which look-changing fixes are present."""
    state = {"applied": [], "renders": 0, "visible": set(), "camera": True}
    monkeypatch.setattr(optimizer, "detect_apps", lambda: {"blender": {"path": __file__, "installed": True}})

    def apply(exe, src, out, tex_dir, fixes, cancel):
        state["applied"].append([f["kind"] for f in fixes])
        Path(out).write_text("|".join(f["kind"] for f in fixes))
        return {"output": str(out), "changes": [{"action": f["kind"], "target": "x", "before": "a", "after": "b"}
                                               for f in fixes]}
    monkeypatch.setattr(optimizer, "_apply_blender", apply)

    def render(blend, out_png, cancel=None):
        if not state["camera"]:
            return None
        state["renders"] += 1
        kinds = set(Path(blend).read_text().split("|")) if Path(blend).name.endswith("_optimised.blend") else set()
        Path(out_png).write_text("img:" + ",".join(sorted(kinds & state["visible"])))
        return out_png
    monkeypatch.setattr(optimizer, "render_preview", render)

    def compare(a, b):
        same = Path(a).read_text() == Path(b).read_text()
        return {"similarity": 0.995 if same else 0.90, "changed_pixels": 0.002 if same else 0.2}
    monkeypatch.setattr(optimizer, "compare", compare)
    src = tmp_path / "scene.blend"
    src.write_text("")
    return state, str(src), tmp_path


FIXES = [{"kind": "purge_unused", "label": "Remove unused data"},
         {"kind": "link_duplicates", "label": "Instance duplicate meshes"},
         {"kind": "downscale_textures", "label": "Downscale 8K textures"},
         {"kind": "decimate", "label": "Decimate dense meshes"},
         {"kind": "render_settings", "label": "Optimise render settings"}]


def test_look_preserved_keeps_everything(sim):
    state, src, tmp = sim
    res = optimizer._optimise_blender(src, tmp, FIXES, False, lambda *a: None, None)
    assert res["look_check"]["status"] == "passed" and res["look_check"]["removed"] == []
    assert state["applied"] == [[f["kind"] for f in FIXES]]
    assert res["visual"]["similarity"] >= optimizer.LOOK_MIN_SIMILARITY
    assert res["before_png"] and res["after_png"]


def test_visible_change_is_removed_and_copy_rebuilt(sim):
    state, src, tmp = sim
    state["visible"] = {"decimate"}                     # decimation changes the silhouette
    res = optimizer._optimise_blender(src, tmp, FIXES, False, lambda *a: None, None)
    assert res["look_check"]["status"] == "passed"
    assert res["look_check"]["removed"] == ["Decimate dense meshes"]
    assert "decimate" not in state["applied"][-1] and "purge_unused" in state["applied"][-1]
    assert any(c["action"] == "kept_original" for c in res["changes"])


def test_several_visible_changes_removed_riskiest_first(sim):
    state, src, tmp = sim
    state["visible"] = {"decimate", "downscale_textures"}
    res = optimizer._optimise_blender(src, tmp, FIXES, False, lambda *a: None, None)
    assert res["look_check"]["status"] == "passed"
    assert res["look_check"]["removed"] == ["Decimate dense meshes", "Downscale 8K textures"]
    assert state["applied"][-1] == ["purge_unused", "link_duplicates", "render_settings"]


def test_only_risky_fix_chosen_gives_untouched_copy(sim):
    state, src, tmp = sim
    state["visible"] = {"decimate"}
    res = optimizer._optimise_blender(src, tmp, [FIXES[3]], False, lambda *a: None, None)
    assert res["look_check"]["removed"] == ["Decimate dense meshes"]
    assert state["applied"][-1] == []                   # nothing that changes the look is ever handed back
    assert res["look_check"]["status"] == "passed"


def test_no_camera_is_reported_not_hidden(sim):
    state, src, tmp = sim
    state["camera"] = False
    res = optimizer._optimise_blender(src, tmp, FIXES, False, lambda *a: None, None)
    assert res["look_check"]["status"] == "unverified" and "camera" in res["look_check"]["note"]
    assert len(state["applied"]) == 1


def test_blender_missing_gives_clear_message(monkeypatch, tmp_path):
    monkeypatch.setattr(optimizer, "detect_apps", lambda: {"blender": {"path": None, "installed": False}})
    with pytest.raises(optimizer.RunError, match="Blender was not found"):
        optimizer._optimise_blender(str(tmp_path / "a.blend"), tmp_path, FIXES, False, lambda *a: None, None)


def test_fix_page_preselects_and_offers_save(fresh_db, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication, QPushButton
    QApplication.instance() or QApplication([])
    from test_pro import _report
    from projectiq.ui.pages.fix import FixPage
    rep = _report()
    for f in rep["findings"]:                           # nothing marked "recommended"
        if f.get("fix"):
            f["fix"]["default"] = False
    rid = fresh_db.save_report(fresh_db.upsert_project(rep["path"], "blender"), rep)
    page = FixPage("fix")
    page.load(rid)
    assert sum(cb.isChecked() for cb, _ in page.checks) == 1 and page.run_btn.isEnabled()
    folder = tmp_path / "out"
    folder.mkdir()
    (folder / "scene_optimised.blend").write_text("x")
    (folder / "textures").mkdir()
    (folder / "textures" / "wood_2048.png").write_text("y")
    page._show_result({"output": str(folder / "scene_optimised.blend"), "folder": str(folder), "changes": [],
                       "before_health": 40, "after_health": 80,
                       "look_check": {"status": "passed", "removed": ["Decimate dense meshes"], "note": ""}})
    btns = {b.text() for b in page.findChildren(QPushButton)}
    assert "Save copy to…" in btns and "Show in folder" in btns
    dest = tmp_path / "Desktop"
    dest.mkdir()
    from PySide6.QtWidgets import QFileDialog
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(dest))
    monkeypatch.setattr("projectiq.ui.pages.fix._open", lambda p: None)
    page._save_copy(str(folder))
    saved = list(dest.iterdir())
    assert len(saved) == 1 and (saved[0] / "scene_optimised.blend").exists() and \
        (saved[0] / "textures" / "wood_2048.png").exists()
    page._save_copy(str(folder))                        # never overwrites an earlier save
    assert len(list(dest.iterdir())) == 2


def test_copy_is_analysed_while_it_renders_and_original_render_is_cached(sim, monkeypatch):
    """Speed: the original renders while the fixes are applied, the copy is analysed while it renders, and an
    unchanged original isn't rendered a second time."""
    import projectiq.core.analysis as analysis
    state, src, tmp = sim
    monkeypatch.setattr(optimizer, "_parallel_ok", lambda: True)
    analysed = []
    monkeypatch.setattr(analysis, "analyse_file", lambda path, cancel=None: (analysed.append(path) or (1, 2, {"x": 1})))
    res = optimizer._optimise_blender(src, tmp, FIXES, False, lambda *a: None, None)
    assert res["_after_analysis"] == (1, 2, {"x": 1}) and analysed == [res["output"]]
    first = state["renders"]
    assert first == 2                                   # original + copy
    out2 = tmp / "again"
    out2.mkdir()
    res2 = optimizer._optimise_blender(src, out2, FIXES, False, lambda *a: None, None)
    assert state["renders"] == first + 1                # only the copy: the original came from the cache
    assert Path(res2["before_png"]).exists()


def test_discarded_analysis_when_look_changes(sim, monkeypatch):
    import projectiq.core.analysis as analysis
    state, src, tmp = sim
    state["visible"] = {"decimate"}
    monkeypatch.setattr(optimizer, "_parallel_ok", lambda: True)
    monkeypatch.setattr(analysis, "analyse_file", lambda path, cancel=None: (1, 2, {"kinds": Path(path).read_text()}))
    res = optimizer._optimise_blender(src, tmp, FIXES, False, lambda *a: None, None)
    assert "decimate" not in res["_after_analysis"][2]["kinds"]   # the analysis is of the copy that was kept


def test_failing_background_analysis_falls_back(sim, monkeypatch):
    import projectiq.core.analysis as analysis
    state, src, tmp = sim
    monkeypatch.setattr(optimizer, "_parallel_ok", lambda: True)

    def boom(path, cancel=None):
        raise OSError("disk hiccup")
    monkeypatch.setattr(analysis, "analyse_file", boom)
    res = optimizer._optimise_blender(src, tmp, FIXES, False, lambda *a: None, None)
    assert "_after_analysis" not in res and res["look_check"]["status"] == "passed"


def test_error_stops_the_render_running_alongside(sim, monkeypatch):
    state, src, tmp = sim
    monkeypatch.setattr(optimizer, "_parallel_ok", lambda: True)
    seen = {}

    def slow_render(blend, out_png, cancel=None):
        t = time.time()
        while not cancel.is_set() and time.time() - t < 10:
            time.sleep(0.02)
        seen["stopped"] = cancel.is_set()
        raise optimizer.RunError("Cancelled.")
    monkeypatch.setattr(optimizer, "render_preview", slow_render)

    def bad_apply(*a):
        raise optimizer.RunError("Blender closed without producing results.")
    monkeypatch.setattr(optimizer, "_apply_blender", bad_apply)
    t = time.time()
    with pytest.raises(optimizer.RunError):
        optimizer._optimise_blender(str(tmp / "other.blend"), tmp, FIXES, False, lambda *a: None, None)
    for _ in range(100):
        if "stopped" in seen:
            break
        time.sleep(0.02)
    assert seen.get("stopped") is True and time.time() - t < 5
