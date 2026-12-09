"""Real end-to-end check of ProjectIQ AI on this computer: ProjectIQ's own one-time setup downloads the real engine
and model, then every AI feature in the app is called with realistic input and must give a usable answer.
Run by the build machines (Windows and macOS). Prints each answer and timings; exits non-zero on any failure."""
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp(prefix="piq_ai_"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image, ImageDraw  # noqa: E402

from projectiq.core import ai, localai  # noqa: E402
from projectiq.core.db import get_db  # noqa: E402
from projectiq.core.licensing import get_license  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="piq_ai_work_"))
failures = []


def render(name, colour, warm=False):
    im = Image.new("RGB", (640, 360), colour)
    d = ImageDraw.Draw(im)
    d.ellipse((220, 90, 420, 290), fill=(230, 170, 90) if warm else (200, 200, 210))
    d.rectangle((0, 300, 640, 360), fill=(40, 40, 45))
    p = work / name
    im.save(p)
    return str(p)


def check(name, fn, ok=lambda out: bool(out and len(str(out)) > 20)):
    t0 = time.time()
    try:
        out = fn()
        good = ok(out)
        print(f"\n=== {name}: {'OK' if good else 'BAD ANSWER'} ({time.time() - t0:.0f}s)\n{str(out)[:900]}", flush=True)
        if not good:
            failures.append(name)
    except Exception:
        print(f"\n=== {name}: FAILED ({time.time() - t0:.0f}s)\n{traceback.format_exc()}", flush=True)
        failures.append(name)


t0 = time.time()
last = [0]


def progress(done, total):
    if time.time() - last[0] > 15:
        last[0] = time.time()
        print(f"setup {done / 1e9:.2f}/{total / 1e9:.2f} GB", flush=True)


print("supported:", localai.supported(), flush=True)
localai.install(progress)
print(f"SETUP done in {time.time() - t0:.0f}s, installed={localai.installed()}", flush=True)
for n in localai.downloads():
    f = localai.ai_dir() / n
    print(f"PIN {n} size={f.stat().st_size} sha256={localai._sha256(f)}", flush=True)
get_license().start_trial()                       # Pro features (the 7-day trial)

blend = work / "shot_010.blend"
blend.write_bytes(b"BLENDER-v405" + b"\0" * 64)
report = {"app": "blender", "path": str(blend), "health": 62, "summary": "Heavy Cycles scene",
          "stats": {"render": {"engine": "CYCLES", "samples": 4096, "denoiser": False, "resolution": [3840, 2160],
                               "frames": 240},
                    "totals": {"objects": 1840, "tris": 14_200_000, "materials": 96, "images": 210},
                    "cameras": [{"name": "Camera", "lens": 50, "dof": False, "active": True}],
                    "world": {"strength": 1.0},
                    "objects": [{"name": "Key", "type": "LIGHT", "light": {"type": "AREA", "energy": 800}},
                                {"name": "Rock", "type": "MESH", "evaluated": {"tris": 4_100_000}}],
                    "materials": [{"name": "Moss", "nodes": 34, "volume": False}],
                    "images": [{"name": "rock_diffuse_8k", "width": 8192, "height": 8192, "memory_bytes": 268_435_456}]},
          "findings": [{"severity": "critical", "title": "Texture memory 9.4 GB exceeds the GPU's 8 GB VRAM"},
                       {"severity": "warning", "title": "4096 samples without denoising"},
                       {"severity": "warning", "title": "38 duplicate meshes could be instances"}],
          "bottleneck": {"kind": "vram", "detail": "textures"}}
before = render("before.png", (25, 30, 60))
after = render("after.png", (60, 50, 40), warm=True)

check("AI Analysis", lambda: ai.deep_analysis(report, {"hardware": {"gpus": [{"name": "RTX 4060", "vram_gb": 8}],
                                                                   "ram_gb": 32}})[0])
check("Scene Doctor (reads the render)", lambda: ai.scene_critique(report, {"stats": {"mean": 0.2, "contrast": 0.1}},
                                                                     before))
check("Scene Doctor compare", lambda: ai.scene_compare({"mean": 0.2}, {"mean": 0.35}, before, after))
check("Assistant", lambda: ai.assistant_reply(
    [{"role": "user", "content": "My Cycles render runs out of GPU memory. What should I do first?"}],
    {"selected_project": ai.summarise_for_ai(report)}))
check("Assistant (looks at an image)", lambda: ai.assistant_reply(
    [{"role": "user", "content": "Describe the lighting and colours in this render in two sentences."}], None,
    [after]))
check("Performance advice (free)", lambda: ai.perf_advice(
    {"app": "blender", "minutes": 42, "cpu_avg": 91, "ram_peak_gb": 28.5, "ram_total_gb": 32,
     "vram_peak_gb": 7.8, "vram_total_gb": 8, "gpu_avg": 97}))
check("Palette mood (free)", lambda: ai.palette_mood(
    [{"hex": "#1e2a4a", "share": 0.5, "name": "deep navy"}, {"hex": "#e6aa5a", "share": 0.3, "name": "amber"},
     {"hex": "#28282d", "share": 0.2, "name": "charcoal"}],
    {"temperature": "mixed", "saturation": 0.4}, after))
check("Colour Assistant advice", lambda: ai.colour_advice(
    [{"file": "before.png", "stats": {"mean": 0.2}}, {"file": "after.png", "stats": {"mean": 0.35}}],
    [before, after], "make it warmer and filmic"))
check("Expression fixes", lambda: ai.expression_fixes(
    [{"layer": "Logo", "property": "Rotation", "expression": "wiggle(2, 30", "error": "SyntaxError: missing )"}]))

from projectiq.core import looks  # noqa: E402
check("Colour Assistant AI looks (JSON)", lambda: looks.ai_looks([before], [{"mean": 0.2, "contrast": 0.1}],
                                                                  "blender", "moody teal and orange", n=3),
      ok=lambda out: isinstance(out, list) and len(out) >= 1)

from projectiq.core import scene_enhance  # noqa: E402
check("AI Enhance plan (JSON)", lambda: scene_enhance.ai_plan(before, report, "brighter, more cinematic"),
      ok=lambda out: isinstance(out, dict) and bool(out.get("actions")))

from projectiq.core import nodelib, nodepreview  # noqa: E402
iid = nodelib.save_snippet("Slow spin", "time * 45;", "Rotation")
check("Library: what does it do", lambda: nodepreview.describe(nodelib.get(iid)))

print(f"\nengine on {'processor' if localai.status()['cpu_only'] else 'graphics card (or processor via --fit)'}")
print("server log tail:\n" + localai._server_tail()[-1200:])
localai.stop()
print("\nFAILED:" if failures else "\nALL AI FEATURES OK", failures or "")
sys.exit(1 if failures else 0)
