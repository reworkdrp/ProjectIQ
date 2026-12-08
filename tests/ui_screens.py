"""Populate a temporary profile with realistic data and screenshot every workspace (visual QA)."""
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="piq_ui_")
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/piq_shots")
OUT.mkdir(parents=True, exist_ok=True)

from PIL import Image, ImageDraw  # noqa: E402
from PySide6.QtCore import QTimer, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from test_core import HW_SMALL, blend_data  # noqa: E402
from projectiq.core import library as lib, rules_blender, rules_video  # noqa: E402
from projectiq.core.db import get_db  # noqa: E402
from projectiq.core.findings import build_report  # noqa: E402
from projectiq.integrations.resolve.analyze_drp import analyse_drp  # noqa: E402

db = get_db()
hw_id = db.save_hardware(HW_SMALL)
# history for a Blender project
for i, (samples, tris) in enumerate([(4096, 51e6), (2048, 40e6), (1024, 30e6), (512, 9e6)]):
    d = blend_data()
    d["render"]["samples"] = samples
    d["totals"]["tris_evaluated"] = int(tris)
    d["objects"][0]["evaluated"]["tris"] = int(tris) - 2000  # keep the hero object consistent with the total
    F, b, s = rules_blender.analyse(d, HW_SMALL)
    rep = build_report("blender", "D:/Projects/Nebula Station/nebula_station_v12.blend", d, F, HW_SMALL, b, s,
                       rules_blender.enhance(d))
    pid = db.upsert_project(rep["path"], "blender")
    db.save_report(pid, rep, hardware_id=hw_id)
    db.execute("UPDATE reports SET created_at=? WHERE id=(SELECT MAX(id) FROM reports)", (time.time() - (4 - i) * 86400,))
# a second blender project, clean
d = blend_data()
d["objects"] = [o for o in d["objects"] if o["name"] in ("Camera", "Key")]
d["totals"].update(tris_evaluated=800_000, tris_base=400_000)
d["duplicate_meshes"], d["images"], d["dependencies"], d["texts"] = [], [], [], []
d["render"].update(samples=256, adaptive=True, denoise=True, max_bounces=12, volume_bounces=0, device="GPU",
                   caustics_reflective=False, caustics_refractive=False, frame_end=1, view_transform="AgX")
F, b, s = rules_blender.analyse(d, HW_SMALL)
rep = build_report("blender", "D:/Projects/Product Shots/headphones_hero.blend", d, F, HW_SMALL, b, s,
                   rules_blender.enhance(d))
db.save_report(db.upsert_project(rep["path"], "blender"), rep, hardware_id=hw_id)
# resolve project
tmp = Path(tempfile.mkdtemp())
xml = ("<SM_Project><Sm2Timeline>" + "<Sm2TiTrack>" + "<Sm2TiVideoClip><MediaFilePath>D:\\Footage\\A00{0}.mp4"
       "</MediaFilePath><Codec>H.265</Codec><Res>3840x2160</Res></Sm2TiVideoClip>" * 30 +
       "<FusionComp/>" * 8 + "<TemporalNR/>" * 3 + "</Sm2TiTrack></Sm2Timeline></SM_Project>")
with zipfile.ZipFile(tmp / "Travel Film.drp", "w") as z:
    z.writestr("project.xml", xml)
dd = analyse_drp(str(tmp / "Travel Film.drp"))
F, b, s = rules_video.analyse_resolve(dd, HW_SMALL)
rep = build_report("resolve", "D:/Edits/Travel Film.drp", dd, F, HW_SMALL, b, s, rules_video.enhance_resolve(dd))
db.save_report(db.upsert_project(rep["path"], "resolve"), rep, hardware_id=hw_id)

# library
lr = tmp / "Assets"
for sub in ("Textures/Wood", "Textures/Metal", "HDRI", "Models", "Refs"):
    (lr / sub).mkdir(parents=True, exist_ok=True)
colors = {"Wood": (122, 84, 52), "Metal": (140, 145, 150)}
for mat, col in colors.items():
    for kind in ("BaseColor", "Roughness", "Normal"):
        im = Image.new("RGB", (512, 512), col if kind == "BaseColor" else (128, 128, 255) if kind == "Normal" else (90, 90, 90))
        dr = ImageDraw.Draw(im)
        for k in range(0, 512, 32):
            dr.line([(0, k), (512, k + 40)], fill=tuple(max(0, c - 25) for c in im.getpixel((0, 0))), width=6)
        im.save(lr / "Textures" / mat / f"{mat}_{kind}.png")
for i in range(6):
    im = Image.new("RGB", (640, 400))
    dr = ImageDraw.Draw(im)
    for y in range(400):
        dr.line([(0, y), (640, y)], fill=(30 + i * 20, 40 + y // 4, 90 + i * 15))
    im.save(lr / "Refs" / f"reference_{i + 1}.jpg")
(lr / "Models" / "crate.obj").write_text("v -1 -1 -1\nv 1 -1 -1\nv 1 1 -1\nv -1 1 -1\nv -1 -1 1\nv 1 -1 1\nv 1 1 1\n"
                                         "v -1 1 1\nv 0 2.2 0\nf 1 2 3 4\nf 5 6 7 8\nf 1 2 6 5\nf 2 3 7 6\nf 3 4 8 7\n"
                                         "f 4 1 5 8\nf 4 3 9\nf 3 7 9\nf 7 8 9\nf 8 4 9\n")
lib.scan_root(lib.add_root(str(lr)))
for a in lib.search()[:3]:
    lib.set_favourite(a["id"], True)

app = QApplication(sys.argv[:1])
from projectiq.ui import app as uiapp  # noqa: E402
from projectiq.ui import theme  # noqa: E402
app.setStyle("Fusion")
uiapp.apply_style(app)
from projectiq.ui.main_window import MainWindow  # noqa: E402
from projectiq.ui.state import state  # noqa: E402

win = MainWindow(uiapp.app_icon())
win.resize(1480, int(os.environ.get("SHOT_H", "940")))
win.show()
first_blend = db.one("SELECT id FROM reports WHERE kind='analysis' ORDER BY id DESC LIMIT 1 OFFSET 2")["id"]
steps = [
    ("01_dashboard", lambda: win.go("dashboard", False)),
    ("02_analyse_drop", lambda: (win.go("analyse", False), win.pages["analyse"].show_drop())),
    ("03_analyse_report", lambda: (win.go("analyse", False), win.pages["analyse"].load_report(first_blend))),
    ("04_fix", lambda: (win.go("fix", False), win.pages["fix"].load(first_blend))),
    ("05_enhance", lambda: (win.go("enhance", False), win.pages["enhance"].load(first_blend))),
    ("06_library", lambda: (win.go("library", False), win.pages["library"].refresh_all(),
                            win.pages["library"].grid.setCurrentIndex(win.pages["library"].model.index(0)))),
    ("07_insights", lambda: win.go("insights", False)),
    ("08_settings_account", lambda: (win.go("settings", False), win.pages["settings"].show_section("account"))),
    ("09_settings_apps", lambda: win.pages["settings"].show_section("apps")),
    ("10_library_deps", lambda: (win.go("library", False), win.pages["library"].show_deps())),
    ("11_optimizer", lambda: (win.go("optimizer", False), win.pages["optimizer"].load(first_blend))),
    ("12_doctor", lambda: (win.go("doctor", False), win.pages["doctor"].load(first_blend))),
    ("13_compare", lambda: win.go("compare", False)),
    ("14_enhance_teaser", lambda: (win.go("enhance", False), win.pages["enhance"].load(first_blend))),
    ("15_settings_appearance", lambda: (win.go("settings", False), win.pages["settings"].show_section("appearance"))),
    ("16_ai_analysis", lambda: (win.go("ai_analysis", False), win.pages["ai_analysis"].load(first_blend))),
    ("17_insights_pro", lambda: (win.go("insights_pro", False), win.pages["insights_pro"].on_show())),
    ("18_library_pro", lambda: (win.go("library_pro", False), win.pages["library_pro"].on_show())),
    ("19_assistant", lambda: (win.go("assistant", False), win.pages["assistant"].on_show())),
    ("20_settings_account", lambda: (win.go("settings", False), win.pages["settings"].show_section("account"))),
    ("21_settings_ai", lambda: win.pages["settings"].show_section("ai")),
]


def run(i=0):
    if i >= len(steps):
        print("screens written to", OUT)
        app.quit()
        return
    name, fn = steps[i]
    fn()
    if os.environ.get("DEBUG_SIZES"):
        from PySide6.QtWidgets import QScrollArea, QWidget as _W
        pg = win.stack.currentWidget()
        for sa in pg.findChildren(QScrollArea):
            print(name, "viewport", sa.viewport().width(), "widget", sa.widget().width(),
                  "min", sa.widget().minimumSizeHint().width())
        def walk(x, d=0):
            for c in x.findChildren(_W, options=Qt.FindDirectChildrenOnly):
                if c.isVisible() and c.minimumSizeHint().width() > 700:
                    print("  " * d, type(c).__name__, c.objectName(), c.minimumSizeHint().width())
                    walk(c, d + 1)
        walk(pg)
    QTimer.singleShot(900, lambda: (win.grab().save(str(OUT / f"{name}.png")), run(i + 1)))


QTimer.singleShot(500, run)
app.exec()
