"""Five-level severities, inventory tables, coverage statements, storage diagnosis and HTML export."""
import os
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp(prefix="piq_test_"))

from test_core import HW_SMALL, blend_data  # noqa: E402
from projectiq.core import rules_blender, rules_video  # noqa: E402
from projectiq.core.coverage import coverage  # noqa: E402
from projectiq.core.findings import LEVELS, Finding, build_report, finding_level, health_score, level_counts  # noqa: E402
from projectiq.core.hardware import drive_for, is_slow_drive  # noqa: E402
from projectiq.core.inventory import inventory, shader_complexity  # noqa: E402
from projectiq.core.reporting import report_html  # noqa: E402
from projectiq.integrations.resolve.analyze_drp import analyse_drp  # noqa: E402


def _blend_report(**over):
    d = blend_data()
    d.update(over)
    F, b, s = rules_blender.analyse(d, HW_SMALL)
    rep = build_report("blender", "C:/p/scene.blend", d, F, HW_SMALL, b, s, rules_blender.enhance(d))
    rep["coverage"] = coverage("blender", d)
    return d, F, rep


def test_levels_assigned_and_counted():
    _, F, rep = _blend_report()
    assert all(f.level in LEVELS for f in F)
    by_id = {f.id: f.level for f in F}
    assert by_id["dep.missing"] == "critical"
    assert by_id["sec.scripts"] == "info"
    assert by_id["render.device"] == "high"
    assert by_id["render.bounces"] == "medium"
    assert by_id["render.denoise"] == "low"
    assert rep["levels"] == level_counts(rep["findings"])
    assert sum(rep["levels"].values()) == len([f for f in F if f.severity != "good"])
    # findings are ordered most severe first
    order = [LEVELS.index(f["level"]) for f in rep["findings"]]
    assert order == sorted(order)


def test_old_reports_without_levels_still_work():
    old = {"id": "geo.total", "severity": "warning"}
    assert finding_level(old) == "high"
    assert finding_level({"id": "x", "severity": "info"}) == "low"
    assert finding_level({"id": "x", "severity": "critical", "level": "bogus"}) == "critical"


def test_health_weights_follow_levels():
    mk = lambda fid, sev: Finding(fid, "C", sev, "t", "d", "w", "r")  # noqa: E731
    assert health_score([mk("x", "critical")]) == 86
    assert health_score([mk("geo.total", "warning")]) == 92
    assert health_score([mk("x", "warning")]) == 95
    assert health_score([mk("x", "info")]) == 99
    assert health_score([mk("sec.scripts", "info")]) == 100
    assert health_score([mk("ok", "good")]) == 100


def test_blender_inventory_sections():
    d = blend_data()
    d["materials"][0]["images"] = ["skin_8k.png"]
    d["totals"]["instances"] = 1234
    d["world"] = {"name": "World", "hdri": "studio.exr", "hdri_res": [4096, 2048], "strength": 1.5,
                  "volume": False}
    secs = {s["key"]: s for s in inventory("blender", d)}
    assert list(secs) == ["objects", "modifiers", "materials", "textures", "lights", "render", "dependencies"]
    assert secs["objects"]["rows"][0][0] == "Hero"          # heaviest first
    assert secs["modifiers"]["rows"][0][3] == "Viewport 3 · Render 5"
    tex = {r[0]: r for r in secs["textures"]["rows"]}
    assert tex["missing.png"][-1] == "Missing" and tex["skin_8k.png"][-1] == "OK"
    assert tex["skin_8k.png"][1] == "8192×8192" and tex["skin_8k.png"][3] == "256.0 MB"
    render = dict((r[0], r[1]) for r in secs["render"]["rows"])
    assert render["Engine"] == "Cycles"
    assert render["HDRI"] == "studio.exr (4096×2048)"
    assert render["World strength"] == "1.5"
    assert render["Render-time instances"] == "1,234"
    assert render["Denoising"] in ("Yes", "No")
    assert all(len(r) == len(s["headers"]) for s in secs.values() for r in s["rows"])


def test_shader_complexity_scale():
    assert shader_complexity({"nodes": 5}) == "Low"
    assert shader_complexity({"nodes": 20}) == "Medium"
    assert shader_complexity({"nodes": 30, "volume": True}) == "High"
    assert shader_complexity({"nodes": 80, "displacement": True}) == "Very high"


def test_inventory_caps_rows_but_reports_total():
    d = blend_data()
    d["objects"] = [{"name": f"o{i}", "type": "EMPTY", "modifiers": []} for i in range(1000)]
    sec = inventory("blender", d)[0]
    assert sec["total"] == 1000 and len(sec["rows"]) == 400


def test_inventory_never_raises_on_odd_data():
    assert inventory("blender", {"objects": "nonsense"}) == []
    assert inventory("unknown", {}) == []


def test_coverage_is_honest():
    d = blend_data()
    cov = coverage("blender", d)
    assert any("predates" in x for x in cov["unavailable"])   # fixture has no instance count
    d["totals"]["instances"] = 0
    cov = coverage("blender", d)
    assert not any("predates" in x for x in cov["unavailable"])
    assert any("instances" in x for x in cov["inspected"])
    assert any("Render memory" in x for x in cov["estimated"])
    live = coverage("resolve", {"source": "live"})
    assert any("colour node" in x for x in live["unavailable"]) and any("colour node" in x for x in live["inspected"])
    aep = coverage("aftereffects", {"source": "aep", "compositions": [{"name": "A", "width": 1920}]})
    assert "ProjectIQ_Export.jsx" in aep["method"]
    assert any("offsets" in x for x in aep["estimated"])
    assert any("bit depth" in x for x in aep["unavailable"])
    jsx = coverage("aftereffects", {"source": "jsx"})
    assert any("motion blur" in x for x in jsx["inspected"])


def test_drive_mapping():
    hw = {"storage": [{"mount": "C:\\", "media_type": "SSD", "bus": "NVMe"},
                      {"mount": "D:\\", "media_type": "HDD", "bus": "SATA"},
                      {"mount": "E:\\", "media_type": "SSD", "bus": "USB"},
                      {"mount": "F:\\"}]}
    assert drive_for(hw, "d:\\clips\\a.mov")["mount"] == "D:\\"
    assert drive_for(hw, "D:/clips/a.mov")["mount"] == "D:\\"
    assert is_slow_drive(drive_for(hw, "D:\\a.mov"))
    assert is_slow_drive(drive_for(hw, "E:\\a.mov"))
    assert not is_slow_drive(drive_for(hw, "C:\\a.mov"))
    assert not is_slow_drive(drive_for(hw, "F:\\a.mov"))   # unknown type is never called slow
    assert drive_for(hw, "Z:\\a.mov") is None


def test_media_on_hard_disk_is_flagged_only_when_known():
    files = [f"D:\\Footage\\A{i:03d}.mov" for i in range(10)]
    d = {"media_files": files, "missing_media": [], "codecs": {}, "resolutions": {}, "video_files": 10}
    hdd = dict(HW_SMALL, storage=[{"mount": "D:\\", "media_type": "HDD", "bus": "SATA"}])
    F, b, _ = rules_video.analyse_resolve(d, hdd)
    f = [x for x in F if x.id == "rv.storage"]
    assert f and "hard disk D:\\" in f[0].detail and b["primary"] == "storage"
    F, b, _ = rules_video.analyse_resolve(d, dict(HW_SMALL, storage=[{"mount": "D:\\"}]))
    assert not [x for x in F if x.id == "rv.storage"] and b["primary"] != "storage"
    # missing files don't count as being on the slow drive
    d["missing_media"] = files
    F, _, _ = rules_video.analyse_resolve(d, hdd)
    assert not [x for x in F if x.id == "rv.storage"]


def test_ae_footage_storage_check():
    d = {"compositions": [], "footage": ["D:\\a.mov", "D:\\b.mov"], "missing_footage": [],
         "expensive_effects": [], "bit_depth": 8}
    hdd = dict(HW_SMALL, storage=[{"mount": "D:\\", "media_type": "HDD", "bus": "SATA"}])
    F, b, _ = rules_video.analyse_ae(d, hdd)
    assert [x for x in F if x.id == "ae.storage"] and b["primary"] == "storage"


def test_resolve_inventory(tmp_path):
    xml = ("<SM_Project><Sm2Timeline><Sm2TiTrack>" + "<Sm2TiVideoClip><MediaFilePath>D:\\Footage\\A001.mp4"
           "</MediaFilePath><Codec>H.265</Codec><Res>3840x2160</Res></Sm2TiVideoClip>" * 3 +
           "</Sm2TiTrack></Sm2Timeline></SM_Project>")
    p = tmp_path / "Film.drp"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("project.xml", xml)
    d = analyse_drp(str(p))
    secs = {s["key"]: s for s in inventory("resolve", d)}
    assert "contents" in secs and "media" in secs
    contents = dict(secs["contents"]["rows"])
    assert contents["Video clips"] == "3"
    assert secs["media"]["rows"][0][2] in ("Missing", "Linked")


def test_html_export_basic_and_professional():
    d, F, rep = _blend_report()
    rep["findings"][0]["title"] = "<script>alert(1)</script>"
    basic = report_html(rep)
    assert "<script>alert(1)</script>" not in basic and "&lt;script&gt;" in basic
    for text in ("What this report is based on", "Not accessible", "What to do"):
        assert text in basic, text
    for text in ("Project inventory", "Prioritised plan", "Likely impact"):
        assert text not in basic, text                       # professional-only sections
    from projectiq.core.predict import predict_slowdowns, prioritise, render_recommendations
    extras = {"priorities": prioritise(rep), "predictions": predict_slowdowns(rep),
              "render_recs": render_recommendations(rep), "ai_html": "<p>AI says hi</p>"}
    pro = report_html(rep, pro=True, extras=extras)
    for text in ("Professional report", "Project inventory", "Prioritised plan for this hardware",
                 "Predicted slowdowns", "Render settings for this PC", "AI deep analysis", "AI says hi",
                 "Likely impact", "skin_8k.png", "informational", "Creative recommendations"):
        assert text in pro, text
    # an old report (no coverage/levels stored) still exports
    rep.pop("coverage")
    rep.pop("levels")
    for f in rep["findings"]:
        f.pop("level")
    assert "Inspected" in report_html(rep) and "Inspected" in report_html(rep, pro=True)


def test_virtual_display_adapters_are_not_gpus():
    from projectiq.core.hardware import _is_virtual_adapter
    for n in ("Microsoft Hyper-V Video", "Microsoft Basic Display Adapter", "Parsec Virtual Display Adapter",
              "Microsoft Remote Display Adapter", "VMware SVGA 3D"):
        assert _is_virtual_adapter(n), n
    for n in ("NVIDIA GeForce RTX 4070", "AMD Radeon RX 7800 XT", "Intel(R) Arc(TM) A770 Graphics",
              "Intel(R) UHD Graphics 770"):
        assert not _is_virtual_adapter(n), n


def test_api_key_is_not_stored_in_plain_text():
    from projectiq.core.credentials import get_secret, protect, set_secret, unprotect
    from projectiq.core.db import get_db
    db = get_db()
    set_secret(db, "test.key", "  sk-ant-example-123  ")
    raw = db.get_setting("test.key")
    if sys.platform == "win32":
        assert raw.startswith("dpapi:") and "sk-ant" not in raw
    else:
        assert raw.startswith("plain:")
    assert get_secret(db, "test.key") == "sk-ant-example-123"
    assert unprotect(protect("äöü ✓")) == "äöü ✓"
    # a v1.0 plain-text value is still readable and is migrated on first read
    db.set_setting("test.key", "sk-legacy")
    assert get_secret(db, "test.key") == "sk-legacy"
    assert db.get_setting("test.key") != "sk-legacy"
    assert get_secret(db, "test.key") == "sk-legacy"
    set_secret(db, "test.key", "")
    assert get_secret(db, "test.key") == ""
    assert unprotect("dpapi:not-base64!!") == ""
