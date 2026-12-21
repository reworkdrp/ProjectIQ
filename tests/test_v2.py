"""ProjectIQ 2.0: Unreal Engine, in-app activity, colour looks, multi-app render queue, helpers, project-file
checks, Presets & Nodes for Blender paste / After Effects expressions, themed dialogs."""
import json
import os
import time
from pathlib import Path

import numpy as np
import pytest

from PySide6.QtWidgets import QApplication

import projectiq.core.db as dbmod


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _settle():
    """Let background work from the previous test finish before the database is swapped."""
    from PySide6.QtCore import QThreadPool
    from PySide6.QtWidgets import QApplication
    QThreadPool.globalInstance().waitForDone(30000)
    if QApplication.instance():
        QApplication.processEvents()


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    _settle()
    old = dbmod._db
    dbmod._db = dbmod.Database(tmp_path / "t.db")
    dbmod._db.set_setting("trial_started", time.time())
    monkeypatch.setattr("projectiq.core.licensing._trial_marker_get", lambda: None)
    yield dbmod._db
    _settle()
    dbmod._db = old


# ================================================================ Unreal project fixture
def make_ue_project(root: Path, engine="5.4") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    up = root / "Shooter.uproject"
    up.write_text(json.dumps({"FileVersion": 3, "EngineAssociation": engine, "Modules": [],
                              "Plugins": [{"Name": "Water", "Enabled": True}, {"Name": "HairStrands", "Enabled": True},
                                          {"Name": "Niagara", "Enabled": True}, {"Name": "PCG", "Enabled": True},
                                          {"Name": "Paper2D", "Enabled": False}]}), encoding="utf-8")
    cfg = root / "Config"
    cfg.mkdir(exist_ok=True)
    (cfg / "DefaultEngine.ini").write_text(
        "; my comment\n[/Script/Engine.RendererSettings]\nr.DynamicGlobalIlluminationMethod=1\n"
        "r.ReflectionMethod=1\nr.GenerateMeshDistanceFields=False\nr.AntiAliasingMethod=1\n"
        "r.Streaming.PoolSize=9000\n\n[/Script/WindowsTargetPlatform.WindowsTargetSettings]\n"
        "DefaultGraphicsRHI=DefaultGraphicsRHI_DX12\n", encoding="utf-8")
    content = root / "Content"
    (content / "Maps").mkdir(parents=True, exist_ok=True)
    (content / "Maps" / "Main.umap").write_bytes(b"\x00" * 1000)
    (content / "Cine").mkdir(exist_ok=True)
    (content / "Cine" / "Intro.uasset").write_bytes(b"....LevelSequence...." + b"\x00" * 200)
    (content / "Cine" / "HQ.uasset").write_bytes(b"..MoviePipelinePrimaryConfig.." + b"\x00" * 200)
    raw = content / "Raw"
    raw.mkdir(exist_ok=True)
    for i in range(6):
        (raw / f"tex{i}.png").write_bytes(b"\x89PNG" + b"\x00" * 500)
    (root / "DerivedDataCache").mkdir(exist_ok=True)
    (root / "DerivedDataCache" / "big.ddp").write_bytes(b"\x00" * 4096)
    (root / "Intermediate").mkdir(exist_ok=True)
    (root / "Intermediate" / "x.bin").write_bytes(b"\x00" * 2048)
    logs = root / "Saved" / "Logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "Shooter.log").write_text("LogContentStreaming: Warning: Texture streaming pool over budget\n"
                                      "LogShaderCompilers: Display: Compiling 1234 shaders\n", encoding="utf-8")
    return up


HW = {"cpu": "AMD Ryzen 7 5800X", "cpu_cores": 8, "cpu_threads": 16, "ram_gb": 16, "ram_available_gb": 9,
      "gpus": [{"name": "RTX 3060", "vram_gb": 6, "vendor": "NVIDIA", "cuda": True}], "storage": []}


def test_unreal_analysis_rules_and_report(tmp_path, fresh_db):
    from projectiq.core import rules_unreal
    from projectiq.integrations.unreal.analyze_uproject import analyse
    up = make_ue_project(tmp_path / "Shooter")
    d = analyse(str(up))
    assert d["engine"] == "5.4" and d["content"]["maps"] == 1 and d["content"]["raw_count"] == 6
    assert "/Game/Cine/Intro" in d["sequences"] and "/Game/Cine/HQ" in d["mrq_presets"]
    assert d["maps"] == ["/Game/Maps/Main"] and d["rhi"] == "DX12"
    assert d["log"]["hits"]["streaming_pool"] == 1 and d["log"]["max_shader_batch"] == 1234
    F, b, s = rules_unreal.analyse(d, HW)
    ids = {f.id for f in F}
    assert {"ue.pool", "ue.df", "ue.raw", "ue.plugins"} <= ids
    pool = next(f for f in F if f.id == "ue.pool")
    assert pool.fix["params"]["cvars"]["r.Streaming.PoolSize"] == "2700"     # ~45% of 6 GB
    E = rules_unreal.enhance(d)
    assert any(e.id == "ue.e.aa" for e in E)
    with pytest.raises(ValueError):
        bad = tmp_path / "bad.uproject"
        bad.write_text("[]")
        analyse(str(bad))


def test_unreal_full_pipeline_optimise_undo_and_pack(tmp_path, fresh_db, monkeypatch):
    from projectiq.core import analysis, optimizer, packshare
    monkeypatch.setattr(analysis, "hardware", lambda refresh=False: (HW, fresh_db.save_hardware(HW)))
    up = make_ue_project(tmp_path / "Shooter")
    pid, rid, rep = analysis.analyse_file(str(up))
    assert rep["app"] == "unreal" and rep["health"] < 100
    fixes = [f["fix"] for f in rep["findings"] if f.get("fix") and f["fix"]["kind"] in ("ue_cvars", "ue_move_raw")]
    res = optimizer.optimise(pid, rid, rep, fixes[:2])
    ini = (up.parent / "Config" / "DefaultEngine.ini").read_text()
    assert "; my comment" in ini and "DefaultGraphicsRHI=DefaultGraphicsRHI_DX12" in ini   # nothing else touched
    assert any(c["action"] == "setting" for c in res["changes"])
    assert Path(res["undo"]).exists()
    optimizer.undo_unreal(res["undo"])
    assert (up.parent / "Config" / "DefaultEngine.ini").read_text().count("r.Streaming.PoolSize=9000") == 1
    # caches can be cleared; raw files move out and back
    clean = {"kind": "ue_clean", "params": {"dirs": ["DerivedDataCache", "Intermediate", "../outside"]}}
    raw = {"kind": "ue_move_raw", "params": {"files": ["Raw/tex0.png"]}}
    res = optimizer.optimise(pid, rid, rep, [clean, raw])
    assert not (up.parent / "DerivedDataCache").exists() and (up.parent / "SourceArt" / "Raw" / "tex0.png").exists()
    optimizer.undo_unreal(res["undo"])
    assert (up.parent / "Content" / "Raw" / "tex0.png").exists()
    # pack without the regenerable folders
    (up.parent / "Saved" / "junk.bin").write_bytes(b"x" * 100)
    out = packshare.pack_unreal(str(up), str(tmp_path / "packs"))
    pk = Path(out["folder"])
    assert (pk / "Shooter.uproject").exists() and (pk / "Content" / "Maps" / "Main.umap").exists()
    assert not (pk / "Saved").exists() and not (pk / "Intermediate").exists()


def test_set_ini_values_adds_section_and_keys(tmp_path):
    from projectiq.core.optimizer import set_ini_values
    ini = tmp_path / "DefaultEngine.ini"
    ini.write_text("[Core.System]\nPaths=../../Content\n", encoding="utf-8")
    ch = set_ini_values(ini, "/Script/Engine.RendererSettings", {"r.AntiAliasingMethod": "4"})
    t = ini.read_text()
    assert "[Core.System]\nPaths=../../Content" in t and "[/Script/Engine.RendererSettings]\nr.AntiAliasingMethod=4" in t
    assert ch[0]["before"] == "default"
    ch = set_ini_values(ini, "/Script/Engine.RendererSettings", {"r.AntiAliasingMethod": "4"})
    assert ch == []                                                   # already set: no change


def test_unreal_activity_detection():
    from projectiq.core import activity as act
    assert act.PROCESS_APPS["unrealeditor.exe"] == "unreal"
    assert act.parse_title("unreal", "Shooter - Unreal Editor")["name"] == "Shooter"
    assert act.parse_title("unreal", "Epic Games Launcher") is None
    # names with brackets / parentheses in the path
    r = act.parse_title("blender", r"* My Shot (v2) [D:\Work (2024)\My Shot (v2).blend] - Blender 4.2")
    assert r["path"] == r"D:\Work (2024)\My Shot (v2).blend" and r["unsaved"] is True


# ================================================================ live activity per task
def test_heartbeats_and_time_per_task(fresh_db, tmp_path, monkeypatch):
    from projectiq.core import activity as act, livetask
    monkeypatch.setattr(act, "CONFIRM_POLLS", 1)
    hb = livetask.live_dir() / "blender-4242.json"
    hb.write_text(json.dumps({"app": "blender", "pid": 4242, "file": None, "task": "Shading", "detail": "Mat"}))
    assert livetask.heartbeat("blender", 4242)["task"] == "Shading"
    hb.write_text(json.dumps({"app": "blender", "task": "Hacking"}))
    assert livetask.heartbeat("blender", 4242)["task"] is None          # unknown tasks are ignored
    os.utime(hb, (time.time() - 100, time.time() - 100))
    assert livetask.heartbeat("blender", 4242) is None                  # stale
    assert livetask.from_title("unreal", "M_Rock - Material Editor") == "Materials"
    tr = act.ActivityTracker(fresh_db)
    t = time.time()
    it = {"app": "blender", "name": "a.blend", "path": None, "foreground": True, "rss": 0, "task": "Modelling"}
    tr.poll({"items": [it], "idle": 0}, t)
    tr.poll({"items": [it], "idle": 0}, t + 15)
    tr.poll({"items": [{**it, "task": "Shading"}], "idle": 0}, t + 30)
    tr.poll({"items": [{**it, "task": "Shading", "foreground": False}], "idle": 0}, t + 45)   # not active
    tr.poll({"items": [{**it, "task": "Rendering", "foreground": False}], "idle": 0}, t + 60)  # renders count
    rows = {r["task"]: r["seconds"] for r in act.task_breakdown(fresh_db)}
    assert rows == {"Modelling": 15, "Shading": 15, "Rendering": 15}
    assert livetask.color_for("blender", "Shading") == livetask.color_for("blender", "Shading")


# ================================================================ colour looks
def test_looks_math_luts_and_ai_parsing(tmp_path):
    from projectiq.core import looks as L
    ident = L.make_look("Id", [1, 1, 1], [0, 0, 0], [1, 1, 1], 1.0)
    x = np.random.RandomState(1).rand(50, 3).astype(np.float32)
    assert np.allclose(L.apply(x, ident), x, atol=1e-6)
    bw = L.make_look("BW", 1, 0, 1, 0.0)
    y = L.apply(x, bw)
    assert np.allclose(y[:, 0], y[:, 1]) and np.allclose(y[:, 1], y[:, 2])
    warm = L.preset_looks()[2]
    cube = L.write_cube(warm, str(tmp_path / "w.cube"), 17)
    size, rows = L.read_cube(cube)
    assert size == 17 and rows.shape == (17 ** 3, 3)
    # red changes fastest: row 1 = (r=1/16, g=0, b=0)
    assert np.allclose(rows[1], L.apply(np.array([[1 / 16, 0, 0]], np.float32), warm)[0], atol=1e-5)
    png = L.write_ue_lut(warm, str(tmp_path / "ue.png"))
    from PIL import Image
    assert Image.open(png).size == (256, 16)
    lum = L.lumetri_params(warm)
    assert lum["Temperature"] > 0 and lum["Saturation"] == pytest.approx(warm["sat"] * 100)
    looks = L.parse_ai_looks('```json\n{"looks":[{"name":"Dusk","description":"x","slope":[1.1,1,0.9],'
                             '"offset":[0.01,0,-0.01],"power":[1,1,1.1],"sat":1.2},{"name":"Bad","slope":"x"}]}\n```')
    assert looks[0]["name"] == "Dusk" and looks[1]["slope"] == [1.0, 1.0, 1.0]
    with pytest.raises(ValueError):
        L.parse_ai_looks("no json here")
    img = tmp_path / "f.png"
    Image.fromarray((np.random.RandomState(2).rand(90, 160, 3) * 255).astype(np.uint8)).save(img)
    out = L.preview(str(img), warm, str(tmp_path / "p.png"))
    assert Image.open(out).size == (160, 90)
    sheet = L.contact_sheet([str(img)], L.preset_looks()[:3], str(tmp_path / "s.png"))
    assert Image.open(sheet).size[0] == 160 * 4


def test_ai_looks_are_pro_and_ask_for_json(fresh_db, tmp_path, monkeypatch):
    from projectiq.core import ai, looks as L
    from projectiq.core.licensing import ProRequired
    seen = {}

    class P:
        key_name, label, model = "x", "X", "m"

        def available(self):
            return True

        def chat(self, system, messages, images=None, max_tokens=0, json_mode=False):
            seen["feature"] = ai._feature.name
            return '{"looks":[{"name":"A","slope":[1,1,1],"offset":[0,0,0],"power":[1,1,1],"sat":1}]}'
    monkeypatch.setattr(ai, "provider", lambda *a: P())
    assert L.ai_looks([], [], "unreal", "moody", 1)[0]["name"] == "A" and seen["feature"] == "colour_assistant"
    fresh_db.set_setting("trial_started", time.time() - 30 * 86400)
    with pytest.raises(ProRequired):
        L.ai_looks([], [], "unreal")


def test_apply_looks_dispatch_and_pro_gate(fresh_db, tmp_path, monkeypatch):
    from projectiq.core import looks_apply as LA
    from projectiq.core.licensing import ProRequired
    look = __import__("projectiq.core.looks", fromlist=["x"]).preset_looks()[0]
    luts = LA.export_luts(look, str(tmp_path / "luts"))
    assert Path(luts["cube"]).exists() and Path(luts["unreal_png"]).exists()
    with pytest.raises(Exception):
        LA.apply_looks("unreal", "x.uproject", [look])              # no level
    fresh_db.set_setting("trial_started", time.time() - 30 * 86400)
    with pytest.raises(ProRequired):
        LA.apply_looks("blender", "x.blend", [look])


# ================================================================ render queue for every app
def test_render_queue_commands_for_all_apps(fresh_db, tmp_path):
    from projectiq.core import renderqueue as RQ
    up = make_ue_project(tmp_path / "Shooter")
    aep = tmp_path / "promo.aep"
    aep.write_bytes(b"RIFX" + b"\x00" * 64)
    j1 = RQ.add(str(aep), target="Main Comp", preset="Best Settings|Lossless", output_dir=str(tmp_path / "out"))
    j2 = RQ.add(str(aep))
    j3 = RQ.add(str(up), target="/Game/Cine/Intro", level="/Game/Maps/Main", preset="/Game/Cine/HQ")
    with pytest.raises(ValueError):
        RQ.add(str(up), target="/Game/Cine/Intro")                  # no map
    j4 = RQ.add("resolve://Wedding", target="Edit v3", preset="YouTube 1080p")
    jobs = {j["id"]: j for j in RQ.jobs()}
    assert jobs[j1]["app"] == "aftereffects" and jobs[j3]["app"] == "unreal" and jobs[j4]["app"] == "resolve"
    c = RQ.ae_command("aerender.exe", jobs[j1])
    assert c[:5] == ["aerender.exe", "-project", str(aep), "-comp", "Main Comp"]
    assert "-RStemplate" in c and "Lossless" in c and "-output" in c
    assert "-comp" not in RQ.ae_command("aerender.exe", jobs[j2])          # whole Render Queue
    u = RQ.ue_command("UnrealEditor-Cmd.exe", jobs[j3])
    assert u[1] == str(up) and u[2] == "/Game/Maps/Main" and "-MoviePipelineConfig=/Game/Cine/HQ" in u
    assert len(u) == len(set(u))
    legacy = RQ.ue_command("UnrealEditor-Cmd.exe", {**jobs[j3], "preset": None})
    assert any(a.startswith("-MovieSceneCaptureType=") for a in legacy)


def test_render_progress_parsers():
    from projectiq.core import renderqueue as RQ
    p = RQ.AEProgress({"mode": "animation"})
    for line in ("PROGRESS:  Frame Rate: 25.00 (comp)", "PROGRESS:  Duration: 0;00;02;00",
                 "PROGRESS:  0;00;00;00 (1): 0 Seconds", "PROGRESS:  0;00;00;01 (2): 0 Seconds"):
        p.feed(line)
    assert p.total == 50 and p.done == 2
    u = RQ.UEProgress({"mode": "animation"})
    u.feed("LogMovieRenderPipeline: Display: Rendering Frame 12/240")
    assert (u.done, u.total) == (12, 240)


# ================================================================ project-file checks for AI
@pytest.mark.real_validation
def test_ai_only_runs_on_real_matching_project_files(tmp_path):
    from projectiq.core import ai
    b = tmp_path / "a.blend"
    b.write_bytes(b"BLENDER-v402" + b"\x00" * 50)
    assert ai.validate_project_file(str(b), "blender") is None
    assert "After Effects" in ai.validate_project_file(str(b), "aftereffects")
    fake = tmp_path / "fake.blend"
    fake.write_bytes(b"not a blend")
    assert "doesn't look like" in ai.validate_project_file(str(fake), "blender")
    assert "can't be found" in ai.validate_project_file(str(tmp_path / "gone.blend"), "blender")
    assert "isn't a project" in ai.validate_project_file(str(tmp_path / "x.txt"))
    up = make_ue_project(tmp_path / "U")
    assert ai.validate_project_file(str(up), "unreal") is None
    aep = tmp_path / "p.aep"
    aep.write_bytes(b"RIFX\x00\x00")
    assert ai.validate_project_file(str(aep), "aftereffects") is None
    assert ai.validate_project_file("resolve://Wedding", "resolve") is None
    with pytest.raises(ai.AIError):
        ai.require_valid({"app": "blender", "path": str(fake)})


# ================================================================ helpers inside the apps
def test_helpers_install_into_blender_and_unreal(tmp_path, monkeypatch, fresh_db):
    from projectiq.core import helpers
    root = tmp_path / "BlenderCfg"
    (root / "4.2").mkdir(parents=True)
    (root / "4.4").mkdir()
    monkeypatch.setattr(helpers, "blender_config_root", lambda: root)
    done = helpers.install_blender()
    assert len(done) == 2 and all(Path(p).name == "projectiq_helper.py" for p in done)
    assert helpers.blender_status()["ok"]
    assert helpers.install_blender() == done                              # idempotent
    dst = helpers.install_unreal()
    assert Path(dst).read_text(encoding="utf-8").startswith('"""ProjectIQ helper for the Unreal Editor')
    # After Effects preference: scripts may write files
    prefs = tmp_path / "Adobe After Effects 24.0 Prefs.txt"
    prefs.write_text('["Main Pref Section v2"]\n\t"Pref_SCRIPTING_FILE_NETWORK_SECURITY" = 00\n', encoding="utf-8")
    monkeypatch.setattr(helpers, "ae_prefs_files", lambda: [prefs])
    monkeypatch.setattr("projectiq.core.ae_live.ae_running", lambda: False)
    assert helpers.allow_ae_scripts_to_write() == 1
    assert '"Pref_SCRIPTING_FILE_NETWORK_SECURITY" = 01' in prefs.read_text(encoding="utf-8")


def test_helper_scripts_are_valid_python_and_jsx():
    import ast
    from projectiq.core.paths import integration_script
    for app, f in (("blender", "startup/projectiq_helper.py"), ("blender", "apply_look.py"),
                   ("blender", "piq_dedupe.py"), ("blender", "preview_node_item.py"), ("unreal", "python/init_unreal.py"),
                   ("unreal", "python/apply_look_ue.py")):
        ast.parse(integration_script(app, f).read_text(encoding="utf-8"))
    for f in ("ProjectIQ_Helper.jsx", "apply_look.jsx"):
        js = integration_script("aftereffects", f).read_text(encoding="utf-8")
        assert js.count("{") == js.count("}") and js.count("(") == js.count(")")


# ================================================================ Presets & Nodes
def test_blender_paste_clipboard_inbox_and_ae_expressions(fresh_db, tmp_path):
    from projectiq.core import nodelib
    f = nodelib.blender_dir() / "Scatter.blend"
    f.write_bytes(b"BLENDER")
    iid = nodelib._add("blender", "GeometryNodeTree", "Scatter", str(f), "x.blend", 12, "12 nodes")
    idx = json.loads((nodelib.library_dir() / "blender_index.json").read_text(encoding="utf-8"))
    assert idx[0]["kind"] == "GeometryNodeTree" and idx[0]["name"] == "Scatter"
    nodelib.rename(iid, "Rock scatter")
    idx = json.loads((nodelib.library_dir() / "blender_index.json").read_text(encoding="utf-8"))
    assert idx[0]["name"] == "Scatter" and idx[0]["label"] == "Rock scatter"   # real datablock name kept
    clip = nodelib.copy_for_blender(iid)
    assert clip["name"] == "Scatter" and (nodelib.library_dir() / "clipboard.json").exists()
    inbox = nodelib.library_dir() / "inbox"
    inbox.mkdir(exist_ok=True)
    g = nodelib.blender_dir() / "Glow.blend"
    g.write_bytes(b"BLENDER")
    (inbox / "1.json").write_text(json.dumps({"kind": "ShaderNodeTree", "name": "Glow", "file": str(g), "nodes": 4}))
    assert nodelib.import_inbox() == 1 and not list(inbox.glob("*.json"))
    assert any(i["name"] == "Glow" for i in nodelib.items("blender"))
    sid = nodelib.save_snippet("Loop", 'loopOut("cycle");', "Position")
    assert nodelib.get(sid)["kind"] == "expression" and "loopOut" in nodelib.snippet_text(sid)
    # ready-made expressions from earlier builds are removed; the user's own stay
    old = nodelib.save_snippet("Old built-in", "wiggle(2,5)", "", "ProjectIQ", "built-in")
    assert nodelib.remove_builtin_snippets() == 1 and nodelib.get(old) is None and nodelib.get(sid)


def test_nodes_page_copy_buttons(app, fresh_db):
    from PySide6.QtWidgets import QApplication
    from projectiq.core import nodelib
    from projectiq.ui.pages.nodes import NodesPage
    nodelib.save_snippet("Spin", "time * 90;", "Rotation")
    page = NodesPage()
    page.on_show()
    ex = next(i for i in nodelib.items("aftereffects") if i["kind"] == "expression")
    page.copy_expression(ex)
    assert QApplication.clipboard().text() == Path(ex["file"]).read_text(encoding="utf-8")


# ================================================================ themed dialogs
DIALOG_SCRIPT = """
import os, sys
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, sys.argv[1])
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
app = QApplication([])
from projectiq.ui import dialogs
dialogs.install()
def press(btn):
    d = dialogs.current
    if d is None:
        QTimer.singleShot(50, lambda: press(btn))
    else:
        d._done(d._escape if btn is None else btn)
QTimer.singleShot(100, lambda: press(QMessageBox.Yes))
a = QMessageBox.question(None, 'Delete?', 'Really')
QTimer.singleShot(100, lambda: press(QMessageBox.No))
b = QMessageBox.question(None, 'Delete?', 'Really')
QTimer.singleShot(100, lambda: press(None))
c = QMessageBox.warning(None, 'Oops', 'Something')
print('RESULT', a == QMessageBox.Yes, b == QMessageBox.No, c == QMessageBox.Ok)
"""


def test_themed_dialogs_return_qmessagebox_values():
    """Run in its own process: the dialogs replace QMessageBox for the whole app."""
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-c", DIALOG_SCRIPT, str(Path(__file__).resolve().parents[1])],
                       capture_output=True, text=True, timeout=60)
    assert "RESULT True True True" in r.stdout, r.stdout + r.stderr


# ================================================================ pages build for every app
def test_v2_pages_build(app, fresh_db, tmp_path, monkeypatch):
    from projectiq.ui.pages.colour import ColourPage
    from projectiq.ui.pages.renders import RenderQueuePage, UEDialog, AEDialog
    from projectiq.ui.pages.scene import SceneEnhancePage
    page = ColourPage()
    assert len(page.cards) == 10
    from PIL import Image
    img = tmp_path / "f.png"
    Image.new("RGB", (64, 36), (120, 90, 60)).save(img)
    page.add([str(img)])
    assert page.cards[0].img.pixmap() is not None and not page.cards[0].img.pixmap().isNull()
    up = make_ue_project(tmp_path / "Shooter")
    page.set_project(str(up))
    assert page.app == "unreal" and page.level.count() == 1
    sc = SceneEnhancePage()
    sc.path.setText(str(up))
    assert sc.other.isVisibleTo(sc) and not sc._blender_parts[0].isVisibleTo(sc)
    sc.path.setText(str(tmp_path / "x.blend"))
    assert not sc.other.isVisibleTo(sc)
    d = UEDialog(None, str(up))
    j = d.jobs()[0]
    assert j["level"] == "/Game/Maps/Main" and j["target"] == "/Game/Cine/Intro"
    aep = tmp_path / "a.aep"
    aep.write_bytes(b"RIFX")
    assert AEDialog(None, [str(aep)]).jobs()[0]["target"] is None
    RenderQueuePage()


# ================================================================ library previews (what each item does)
def test_library_previews_for_luts_fusion_expressions_and_presets(fresh_db, tmp_path):
    from PIL import Image
    from projectiq.core import looks as L, nodelib, nodepreview as NP
    # LUT: before / after on the sample picture
    cube = L.write_cube(L.preset_looks()[3], str(tmp_path / "night.cube"), 17)
    lid = nodelib.import_preset_file(cube)
    lut = nodelib.get(lid)
    p = NP.make_preview(lut)
    assert p and Image.open(p).size[0] == NP.SIZE
    a = np.asarray(Image.open(p).convert("RGB"), float)
    assert np.abs(a[:, :100] - a[:, -100:]).mean() > 1          # the right half is graded
    assert nodelib.items("resolve")[0]["preview"] == p
    # Fusion: the node graph with its connection
    fus = ('{\n Tools = ordered() {\n  Blur1 = Blur { Inputs = { Input = Input { SourceOp = "Glow1", Source = '
           '"Output", }, }, },\n  Glow1 = SoftGlow { Inputs = { }, },\n }\n}')
    fid = nodelib.save_fusion(fus, "Soft glow + blur")
    assert NP.fusion_links(fus) == [("Glow1", "Blur1")]
    assert NP.make_preview(nodelib.get(fid))
    # expressions: value over time for simple ones, nothing for ones that need a real comp
    assert NP.eval_expression("time * 90;", 2.0) == 180
    assert NP.eval_expression("x = Math.sin(time); x * 10", 0.0) == 0
    assert abs(NP.eval_expression("Math.round(time * 2) % 2 ? 0 : 100;", 0.0) - 100) < 1e-9
    assert NP.eval_expression('thisComp.layer("A").transform.position', 1.0) is None
    assert NP.eval_expression("__import__('os').system('x')", 1.0) is None
    spin = nodelib.get(nodelib.save_snippet("Spin", "time * 90;", "Rotation"))
    assert NP.make_preview(spin)
    own = nodelib.get(nodelib.save_snippet("Mine", 'thisComp.layer("A").transform.position'))
    assert NP.make_preview(own) is None                         # needs a real comp: no made-up preview
    # .ffx: what it contains
    ffx = tmp_path / "glow.ffx"
    ffx.write_bytes(b"RIFX\x00\x00ADBE Glo2\x00\x00ADBE Gaussian Blur 2\x00keyf\x00")
    item = nodelib.get(nodelib.import_preset_file(str(ffx)))
    assert NP.ffx_contents(item["file"])[:2] == ["Glow", "Gaussian Blur"]
    assert NP.make_preview(item)
    nodelib.delete(item["id"])
    assert not Path(item["file"] + ".preview.png").exists()


def test_ai_describes_items_from_their_output(fresh_db, tmp_path, monkeypatch):
    from projectiq.core import ai, nodelib, nodepreview as NP
    seen = {}

    class P:
        key_name, label, model = "x", "X", "m"

        def available(self):
            return True

        def chat(self, system, messages, images=None, max_tokens=0):
            seen["images"] = images
            return "Adds a soft bloom around bright areas."
    monkeypatch.setattr(ai, "provider", lambda *a: P())
    fid = nodelib.save_fusion('{ Tools = ordered() { Glow1 = SoftGlow { }, } }', "Glow")
    it = nodelib.get(fid)
    NP.make_preview(it)
    assert NP.describe(it).startswith("Adds a soft bloom")
    assert seen["images"] and seen["images"][0].endswith(".preview.png")       # the AI saw the output
    assert nodelib.get(fid)["ai_note"].startswith("Adds a soft bloom")


def test_open_in_app_and_open_source_project(fresh_db, tmp_path, monkeypatch):
    from projectiq.core import nodelib, openin
    from projectiq.core.runner import RunError
    launched = []
    monkeypatch.setattr(openin, "_launch", lambda cmd: launched.append(cmd))
    fake = tmp_path / "blender.exe"
    fake.write_text("x")
    from projectiq.core.apps import set_app_path
    set_app_path("blender", str(fake))
    scene = tmp_path / "forest.blend"
    scene.write_bytes(b"BLENDER")
    f = nodelib.blender_dir() / "Moss.blend"
    f.write_bytes(b"BLENDER")
    iid = nodelib._add("blender", "Material", "Moss", str(f), str(scene), 0, "")
    item = nodelib.get(iid)
    assert openin.source_project(item) == str(scene)
    assert "Blender" in openin.open_project(str(scene)) and launched[-1] == [str(fake), str(scene)]
    msg = openin.send_to_app(item)
    assert "Moss" in msg and launched[-1][:2] == [str(fake), "--python-expr"]
    job = json.loads(launched[-1][-1])
    assert job == {"file": str(f), "kind": "Material", "name": "Moss"}
    compile(openin.BLENDER_OPEN, "<blender>", "exec")                     # the script Blender runs is valid
    with pytest.raises(RunError):
        openin.open_project(str(tmp_path / "gone.blend"))
    assert openin.app_of("x.uproject") == "unreal" and openin.app_of("resolve://P") == "resolve"
    aep = tmp_path / "p.aep"
    aep.write_bytes(b"RIFX")
    set_app_path("aftereffects", None)
    monkeypatch.setattr("projectiq.core.apps._find_ae", lambda: [])
    with pytest.raises(RunError, match="After Effects wasn't found"):
        openin.open_project(str(aep))
    js = openin.AE_APPLY % {"out": '"o"', "kind": '"ffx"', "file": '"f"', "code": '""'}
    assert js.count("{") == js.count("}")


def test_unreal_assets_in_library(fresh_db, tmp_path, monkeypatch):
    from projectiq.core import nodelib, nodepreview, openin, activity
    from projectiq.core.runner import RunError
    proj = tmp_path / "Game"
    (proj / "Content" / "Mats").mkdir(parents=True)
    (proj / "Game.uproject").write_text("{}")
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20 + b"IEND\xaeB`\x82"
    a = proj / "Content" / "Mats" / "M_Rust.uasset"
    a.write_bytes(b"\xc1\x83\x2a\x9e" + b"\x00" * 50 + b"MaterialFunction" + png + b"\x00" * 10)
    ids = nodelib.import_uassets([str(a), str(a)])                 # same name twice: never renamed
    items = [nodelib.get(i) for i in ids]
    assert all(Path(i["file"]).name == "M_Rust.uasset" for i in items)
    assert items[0]["file"] != items[1]["file"]
    assert items[0]["source"] == str((proj / "Game.uproject").resolve())
    assert {i["id"] for i in nodelib.items("unreal")} == set(ids)
    assert nodelib.uasset_thumbnail(items[0]["file"]).startswith(b"\x89PNG") and \
        nodelib.uasset_thumbnail(items[0]["file"]).endswith(b"IEND\xaeB`\x82")
    bad = tmp_path / "fake.uasset"
    bad.write_bytes(b"nope")
    with pytest.raises(ValueError):
        nodelib.import_uassets([str(bad)])
    monkeypatch.setattr(activity, "scan_open_projects", lambda **k: {"items": []})
    with pytest.raises(RunError, match="Unreal Editor"):
        openin.send_to_app(items[0])
    other = tmp_path / "Other"
    other.mkdir()
    (other / "Other.uproject").write_text("{}")
    monkeypatch.setattr(activity, "scan_open_projects",
                        lambda **k: {"items": [{"app": "unreal", "path": str(other / "Other.uproject")}]})
    msg = openin.send_to_app(items[0])
    assert (other / "Content" / "ProjectIQ" / "M_Rust.uasset").exists() and "Other" in msg


def test_nodes_page_has_unreal_and_plus_buttons(app, fresh_db):
    from PySide6.QtWidgets import QPushButton
    from projectiq.ui.pages.nodes import NodesPage
    page = NodesPage()
    texts = [b.text() for b in page.findChildren(QPushButton)]
    tips = [b.toolTip() for b in page.findChildren(QPushButton)]
    assert "Unreal Engine" in texts                                   # filter chip
    for app in ("Blender", "DaVinci Resolve", "After Effects", "Unreal Engine"):
        assert f"Add from {app}" in tips
    assert "Choose .uasset" in texts


def _fake_uasset(path, names, version="5.3"):
    """A .uasset-shaped file: the tag, the saved-by engine branch and a name table of package paths."""
    body = b"\xc1\x83\x2a\x9e" + b"\x00" * 40 + f"++UE5+Release-{version}\x00".encode()
    for n in names:
        s = n.encode() + b"\x00"
        body += len(s).to_bytes(4, "little") + s
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(body + b"MaterialFunction\x00" + b"\x00" * 64)
    return str(path)


def test_unreal_dependencies_version_and_same_folder(fresh_db, tmp_path, monkeypatch):
    from projectiq.core import nodelib, openin, activity
    from projectiq.core.runner import RunError
    src = tmp_path / "Src"
    (src / "Src.uproject").parent.mkdir(parents=True)
    (src / "Src.uproject").write_text('{"EngineAssociation": "5.3"}')
    solo = _fake_uasset(src / "Content" / "Mats" / "MF_Noise.uasset",
                        ["/Game/Mats/MF_Noise", "/Script/Engine", "/Engine/Functions/Engine_MaterialFunctions02"])
    needy = _fake_uasset(src / "Content" / "Mats" / "M_Brick.uasset",
                         ["/Game/Mats/M_Brick", "/Game/Textures/T_Brick_D", "/Game/Textures/T_Brick_N",
                          "/Script/Engine"])
    newer = _fake_uasset(src / "Content" / "FX" / "NS_Sparks.uasset", ["/Game/FX/NS_Sparks"], version="5.5")
    i_solo, i_needy, i_newer = (nodelib.get(i) for i in nodelib.import_uassets([solo, needy, newer]))
    assert nodelib.uasset_info(i_solo["file"]) == {"deps": [], "version": "5.3", "package": "/Game/Mats/MF_Noise"}
    assert nodelib.uasset_info(i_needy["file"])["deps"] == ["/Game/Textures/T_Brick_D", "/Game/Textures/T_Brick_N"]
    dst = tmp_path / "Dst"
    dst.mkdir()
    (dst / "Dst.uproject").write_text('{"EngineAssociation": "5.4"}')
    monkeypatch.setattr(activity, "scan_open_projects",
                        lambda **k: {"items": [{"app": "unreal", "path": str(dst / "Dst.uproject")}]})
    msg = openin.send_to_app(i_solo)                                  # self-contained: lands in the same folder
    assert (dst / "Content" / "Mats" / "MF_Noise.uasset").exists() and "Mats › MF_Noise" in msg
    with pytest.raises(RunError, match="wasn't replaced"):           # never overwrites
        openin.send_to_app(i_solo)
    with pytest.raises(RunError, match="Migrate"):                   # would arrive without its textures
        openin.send_to_app(i_needy)
    assert not (dst / "Content" / "Mats" / "M_Brick.uasset").exists()
    with pytest.raises(RunError, match="newer version"):             # 5.5 asset into a 5.4 project
        openin.send_to_app(i_newer)
    assert nodelib.ue_project_version(str(dst / "Dst.uproject")) == "5.4"
    (dst / "Dst.uproject").write_text('{"EngineAssociation": "{1A2B-GUID}"}')   # source build: no version check
    assert nodelib.ue_project_version(str(dst / "Dst.uproject")) is None


def test_unreal_card_offers_migrate_for_assets_with_dependencies(app, fresh_db, tmp_path):
    from PySide6.QtWidgets import QPushButton, QLabel
    from projectiq.core import nodelib
    from projectiq.ui.pages.nodes import NodeCard, NodesPage
    (tmp_path / "P.uproject").write_text("{}")
    a = _fake_uasset(tmp_path / "Content" / "M_Brick.uasset", ["/Game/M_Brick", "/Game/Tex/T_Brick_D"])
    b = _fake_uasset(tmp_path / "Content" / "MF_Noise.uasset", ["/Game/MF_Noise"])
    page = NodesPage()
    ids = nodelib.import_uassets([a, b])
    rows = {r["id"]: r for r in nodelib.items("unreal")}             # the rows the page itself shows
    needy, solo = (NodeCard(rows[i], page) for i in ids)
    t = lambda c: [w.text() for w in c.findChildren(QPushButton)] + [w.text() for w in c.findChildren(QLabel)]
    assert "Open source project" in t(needy) and "Open in Unreal" not in t(needy)
    assert any("Migrate" in x for x in t(needy)) and any("Needs 1 other asset" in x for x in t(needy))
    assert "Open in Unreal" in t(solo) and "Show file" in t(solo) and any("Self-contained" in x for x in t(solo))


def test_unreal_plugins_switched_on_with_backup(tmp_path):
    from projectiq.core.looks_apply import ensure_ue_plugins
    up = tmp_path / "G.uproject"
    up.write_text(json.dumps({"FileVersion": 3, "EngineAssociation": "5.7",
                              "Plugins": [{"Name": "PythonScriptPlugin", "Enabled": False}, {"Name": "Water",
                                                                                              "Enabled": True}]}))
    original = up.read_text()
    assert ensure_ue_plugins(str(up)) == ["PythonScriptPlugin", "EditorScriptingUtilities"]
    d = json.loads(up.read_text())
    on = {p["Name"]: p["Enabled"] for p in d["Plugins"]}
    assert on == {"PythonScriptPlugin": True, "Water": True, "EditorScriptingUtilities": True}
    assert d["EngineAssociation"] == "5.7"
    assert (tmp_path / "G.uproject.projectiq-backup").read_text() == original
    assert ensure_ue_plugins(str(up)) == []                           # already on: file left alone


def test_resolve_connection_explains_itself(monkeypatch):
    from projectiq.integrations.resolve import live
    monkeypatch.setattr(live, "resolve_running", lambda: False)
    assert "isn't open" in live.why_not_connected()
    monkeypatch.setattr(live, "resolve_running", lambda: True)
    monkeypatch.setattr(live, "_lib_candidates", lambda: [__file__])            # library present (never loaded here)
    assert "Studio" in live.why_not_connected() and "Local" in live.why_not_connected()
    monkeypatch.setattr(live, "_lib_candidates", lambda: ["/nope/fusionscript.so"])
    assert "scripting library" in live.why_not_connected()
    monkeypatch.setattr(live, "_lib_candidates", lambda: ["/nope/fusionscript.so"])
    live._cache.update(resolve=None, failed_at=0.0)
    monkeypatch.undo()
    monkeypatch.setattr(live, "_lib_candidates", lambda: ["/nope/fusionscript.so"])
    live._cache.update(resolve=None, failed_at=0.0)
    assert live.connect(retry_after=0) is None                        # no library: fails soft, no `imp` needed
