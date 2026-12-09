"""Screenshots of the 2.0 screens with realistic data (visual QA): Colour Assistant, Enhance for Unreal, render queue
with all four apps, Activity with time per task, Presets & Nodes, Connected apps, a themed dialog, light mode.

python tests/ui_screens_v2.py <out dir>
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="piq_ui2_")
os.environ["PROJECTIQ_TEST"] = "1"
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/piq_shots2")
OUT.mkdir(parents=True, exist_ok=True)

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from projectiq.core.db import get_db  # noqa: E402

db = get_db()
db.set_setting("trial_started", time.time())
app = QApplication([])
from projectiq.ui import app as uiapp, theme  # noqa: E402
theme.set_mode("dark")
uiapp.apply_style(app)
from projectiq.ui.main_window import MainWindow  # noqa: E402
from test_v2 import HW, make_ue_project  # noqa: E402

tmp = Path(tempfile.mkdtemp(prefix="piq_ui2data_"))
up = make_ue_project(tmp / "Shooter")
from projectiq.core import analysis  # noqa: E402
analysis.hardware = lambda refresh=False: (HW, db.save_hardware(HW))
analysis.analyse_file(str(up))
# a frame that looks like a real shot: warm sky gradient, dark ground, a figure
h, w = 360, 640
x, y = np.meshgrid(np.linspace(0, 1, w), np.linspace(0, 1, h))
sky = np.stack([0.95 - 0.4 * y, 0.62 - 0.35 * y + 0.05 * x, 0.42 + 0.25 * y], -1)
img = np.where((y > 0.62)[..., None], np.stack([0.12 + 0 * x, 0.11 + 0 * x, 0.13 + 0 * x], -1), sky)
img[200:330, 300:330] = (0.08, 0.07, 0.09)
frame = tmp / "shot_010.png"
Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8)).save(frame)
frame2 = tmp / "shot_020.png"
Image.fromarray((np.clip(img * [0.8, 0.9, 1.15], 0, 1) * 255).astype(np.uint8)).save(frame2)

# activity with time per task
from projectiq.core import activity as act  # noqa: E402
now = time.time()
for app_id, name, tasks in (("blender", "nebula_station.blend", {"Modelling": 5200, "Shading": 3400,
                                                                  "Geometry Nodes": 2600, "Rendering": 1800,
                                                                  "Layout": 900}),
                            ("resolve", "Wedding Edit", {"Edit": 6100, "Color": 4200, "Fairlight": 900,
                                                         "Deliver": 600}),
                            ("unreal", "Shooter.uproject", {"Level design": 4100, "Materials": 2000,
                                                            "Sequencer": 1500, "Play testing": 800})):
    cur = db.execute("INSERT INTO work_sessions(app, name, path, project_key, started_at, last_seen, ended_at, "
                     "active_seconds) VALUES(?,?,?,?,?,?,?,?)", (app_id, name, None, f"{app_id}:{name}",
                                                                  now - 20000, now - 100, now - 100,
                                                                  sum(tasks.values())))
    for t, sec in tasks.items():
        db.execute("INSERT INTO work_tasks(session_id, app, project_key, task, seconds, day) VALUES(?,?,?,?,?,?)",
                   (cur.lastrowid, app_id, f"{app_id}:{name}", t, sec, time.strftime("%Y-%m-%d")))

from projectiq.core import renderqueue as RQ  # noqa: E402
blend = tmp / "nebula_station.blend"
blend.write_bytes(b"BLENDER-v402")
aep = tmp / "promo.aep"
aep.write_bytes(b"RIFX")
RQ.add(str(blend), mode="frame", frame=1)
RQ.add(str(aep), target="Main Comp", preset="Best Settings|Lossless")
RQ.add(str(up), target="/Game/Cine/Intro", level="/Game/Maps/Main", preset="/Game/Cine/HQ")
RQ.add("resolve://Wedding Edit", target="Edit v3", preset="YouTube - 1080p")

from projectiq.core import nodelib, looks as LK, nodepreview  # noqa: E402
for lk in LK.preset_looks()[1:3]:
    nodelib.import_preset_file(LK.write_cube(lk, str(tmp / (lk["name"].replace("&", "and") + ".cube")), 17))
nodelib.save_fusion('{ Tools = ordered() { Glow1 = SoftGlow { }, Blur1 = Blur { Inputs = { Input = Input { '
                    'SourceOp = "Glow1", Source = "Output", }, }, }, Merge1 = Merge { Inputs = { Foreground = '
                    'Input { SourceOp = "Blur1", Source = "Output", }, }, }, } }', "Dreamy glow")
nodelib.save_snippet("Slow spin", "time * 45;", "Rotation", str(tmp / "promo.aep"))
_gb = nodelib.blender_dir() / "Rock scatter.blend"
_gb.write_bytes(b"BLENDER")
nodelib._add("blender", "GeometryNodeTree", "Rock scatter", str(_gb), str(tmp / "nebula_station.blend"), 14,
             "14 nodes")
_ueg = tmp / "UEGame"
(_ueg / "Content" / "FX").mkdir(parents=True, exist_ok=True)
(_ueg / "Showcase.uproject").write_text("{}")
from PySide6.QtGui import QImage, QPainter, QRadialGradient, QColor  # noqa: E402
from PySide6.QtCore import QBuffer, QByteArray  # noqa: E402
_im = QImage(256, 256, QImage.Format_RGB32)
_im.fill(QColor("#0b0f1a"))
_pp = QPainter(_im)
_gr = QRadialGradient(128, 128, 110)
_gr.setColorAt(0, QColor("#ffd27a")); _gr.setColorAt(0.4, QColor("#ff6a2b")); _gr.setColorAt(1, QColor(0, 0, 0, 0))
_pp.fillRect(_im.rect(), _gr); _pp.end()
_ba = QByteArray(); _bf = QBuffer(_ba); _bf.open(QBuffer.WriteOnly); _im.save(_bf, "PNG")
_ua = _ueg / "Content" / "FX" / "NS_Embers.uasset"
_ua.write_bytes(b"\xc1\x83\x2a\x9e" + b"\x00" * 64 + b"NiagaraSystem" + bytes(_ba) + b"\x00" * 32)
nodelib.import_uassets([str(_ua)])
for it in nodelib.items():
    nodepreview.make_preview(it)

win = MainWindow()
win.resize(1440, 960)
win.show()


def colour():
    win.go("colour", False)
    pg = win.pages["colour"]
    pg.set_project(str(up))
    pg.add([str(frame), str(frame2)])
    pg.cards[1].pick.setChecked(True)


def enhance_ue():
    win.go("enhance", False)
    win.pages["enhance"].path.setText(str(up))


def dialog():
    from projectiq.ui import dialogs
    QTimer.singleShot(400, lambda: (dialogs.current.grab().save(str(OUT / "09_dialog.png")),
                                    dialogs.current._done(dialogs.current._escape)))
    dialogs.question(win, "Write 3 graded copies?", "ProjectIQ creates a graded copy of Shooter's level for each look. "
                     "Your original level is never changed.")


def light():
    win.switch_theme("light")


steps = [("01_command_centre", lambda: win.go("dashboard", False)),
         ("02_colour", colour),
         ("03_enhance_unreal", enhance_ue),
         ("04_render_queue", lambda: win.go("renders", False)),
         ("05_activity", lambda: win.go("activity", False)),
         ("06_nodes", lambda: (win.go("nodes", False), win.pages["nodes"]._set_filter("all"))),
         ("07_settings_apps", lambda: (win.go("settings", False), win.pages["settings"].show_section("apps"))),
         ("08_settings_account", lambda: win.pages["settings"].show_section("account")),
         ("09_dialog_shot", dialog),
         ("10_light_colour", lambda: (light(), None))]


def run(i=0):
    global win
    if i >= len(steps):
        print("screens written to", OUT)
        app.quit()
        return
    name, fn = steps[i]
    fn()

    def snap():
        global win
        tops = [w for w in app.topLevelWidgets() if isinstance(w, MainWindow) and w.isVisible()]
        if tops:
            win = tops[-1]
        if name == "10_light_colour":
            colour()
        QTimer.singleShot(3500 if name == "06_nodes" else 600,
                          lambda: (win.grab().save(str(OUT / f"{name}.png")), run(i + 1)))
    QTimer.singleShot(900, snap)


QTimer.singleShot(500, run)
app.exec()
