"""v1.6 end-to-end checks with a REAL Blender (runs on the Windows CI runner):
Presets & Nodes (list / save / asset-marked / Asset Browser registration), Scene Enhance (cinematic look on a copy
with before/after renders), Pack & share (textures collected, relative paths), Render queue (a real frame), and
version backups.

python tests/e2e_v16.py <blender.exe> <work dir>
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp(prefix="piq_e2e16_"))
os.environ["PROJECTIQ_TEST"] = "1"

blender, work = sys.argv[1], Path(sys.argv[2])
work.mkdir(parents=True, exist_ok=True)

from PIL import Image  # noqa: E402

from projectiq.core.apps import set_app_path  # noqa: E402
from projectiq.core.db import get_db  # noqa: E402

set_app_path("blender", blender)
get_db().set_setting("trial_started", time.time())       # Pro features available for the variants check

tex = work / "tex" / "checker.png"
tex.parent.mkdir(exist_ok=True)
im = Image.new("RGB", (64, 64), (200, 60, 40))
for x in range(0, 64, 16):
    for y in range(0, 64, 16):
        if (x + y) // 16 % 2:
            im.paste((30, 30, 30), (x, y, x + 16, y + 16))
im.save(tex)
scene = work / "small scene.blend"
MAKE = f"""
import bpy
s = bpy.context.scene
s.render.engine = 'CYCLES'
s.cycles.samples = 16
s.render.resolution_x, s.render.resolution_y, s.render.resolution_percentage = 320, 180, 100
s.view_settings.view_transform = 'Standard'
cube = bpy.data.objects['Cube']
mat = bpy.data.materials.new('PIQ Checker')
mat.use_nodes = True
nt = mat.node_tree
img = nt.nodes.new('ShaderNodeTexImage')
img.image = bpy.data.images.load(r'{tex}')
nt.links.new(img.outputs['Color'], nt.nodes['Principled BSDF'].inputs['Base Color'])
cube.data.materials.append(mat)
ng = bpy.data.node_groups.new('PIQ Wobble', 'GeometryNodeTree')
ng.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
ng.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
gi, go = ng.nodes.new('NodeGroupInput'), ng.nodes.new('NodeGroupOutput')
sp = ng.nodes.new('GeometryNodeSetPosition')
ng.links.new(gi.outputs[0], sp.inputs['Geometry'])
ng.links.new(sp.outputs['Geometry'], go.inputs[0])
mod = cube.modifiers.new('Wobble', 'NODES')
mod.node_group = ng
bpy.ops.wm.save_as_mainfile(filepath=r'{scene}')
"""
r = subprocess.run([blender, "-b", "--factory-startup", "--python-expr", MAKE], capture_output=True, text=True,
                   timeout=300)
assert scene.exists(), r.stdout[-2000:] + r.stderr[-2000:]
before_hash = scene.read_bytes()
out = {}

# ---------------------------------------------------------------- Presets & Nodes
from projectiq.core import nodelib  # noqa: E402
found = nodelib.list_blend(str(scene))
names = {(i["kind"], i["name"]) for i in found}
assert ("GeometryNodeTree", "PIQ Wobble") in names, found
assert ("Material", "PIQ Checker") in names, found
chosen = [i for i in found if i["name"] in ("PIQ Wobble", "PIQ Checker")]
ids = nodelib.save_blender(str(scene), chosen)
assert len(ids) == 2, ids
for i in ids:
    it = nodelib.get(i)
    assert os.path.exists(it["file"]), it
    again = nodelib.list_blend(it["file"])
    hit = [x for x in again if x["name"] == it["name"]]
    assert hit and hit[0]["is_asset"], (it, again)
reg = nodelib.register_blender_library()
assert reg["registered"], reg
chk = nodelib.register_blender_library(check_only=True)
assert chk["already"] and chk["registered"], chk
out["nodes"] = {"saved": [nodelib.get(i)["name"] for i in ids], "library": reg.get("libraries")}

# ---------------------------------------------------------------- Scene Enhance
from projectiq.core import scene_enhance as SE  # noqa: E402
t0 = time.time()
res = SE.enhance(str(scene), [{"name": "Cinematic", "preset": "cinematic", "actions": SE.preset_actions("cinematic")}])
var = res["variants"][0]
assert os.path.exists(var["output"]) and var["after_png"], var
kinds = {c["action"] for c in var["changes"]}
assert {"view_transform", "color_grade", "glow", "vignette"} <= kinds, var
assert Image.open(res["before_png"]).size == Image.open(var["after_png"]).size == (320, 180)
diff = abs(res["before_stats"]["mean"] - var["stats"]["mean"]) + abs(res["before_stats"].get("contrast", 0) -
                                                                     var["stats"].get("contrast", 0))
assert diff > 0.005, (res["before_stats"], var["stats"])
out["enhance"] = {"seconds": round(time.time() - t0, 1), "changes": sorted(kinds), "skipped": var["skipped"]}
assert scene.read_bytes() == before_hash, "ORIGINAL SCENE WAS MODIFIED"

# ---------------------------------------------------------------- Pack & share
from projectiq.core import packshare  # noqa: E402
pk = packshare.pack_blender(str(scene), str(work / "packs"), make_zip=True)
assert pk["ok"] and os.path.exists(pk["blend"]) and os.path.exists(pk["zip"]), pk
assert os.path.exists(os.path.join(pk["folder"], "textures", "checker.png")), os.listdir(pk["folder"])
probe = ("import bpy, os; i = bpy.data.images['checker.png']; "
         "print('PIQ_IMG', i.filepath, os.path.exists(bpy.path.abspath(i.filepath)))")
pr = subprocess.run([blender, "-b", "--factory-startup", pk["blend"], "--python-expr", probe], capture_output=True,
                    text=True, timeout=300)
line = next((ln for ln in pr.stdout.splitlines() if ln.startswith("PIQ_IMG")), "")
assert line.replace("\\", "/").startswith("PIQ_IMG //textures/checker.png True"), pr.stdout[-1500:]
out["pack"] = {"files": sum(c.get("files", 1) for c in pk["copied"]), "missing": pk["missing"]}
assert scene.read_bytes() == before_hash, "ORIGINAL SCENE WAS MODIFIED"

# ---------------------------------------------------------------- Render queue
from projectiq.core import renderqueue as RQ  # noqa: E402
for j in RQ.jobs():
    RQ.remove(j["id"])
jid = RQ.add(str(scene), mode="frame", frame=1, output_dir=str(work / "renders"), fmt="PNG")
rr = RQ.render(jid)
assert rr["ok"] and rr["frames"] == 1, rr
pngs = list((work / "renders").glob("*.png"))
assert pngs and Image.open(pngs[0]).size == (320, 180), pngs
out["render"] = {"output": str(pngs[0]), "status": RQ.get(jid)["status"]}

# ---------------------------------------------------------------- Versions
from projectiq.core import versions  # noqa: E402
v = versions.snapshot(str(scene), force=True)
assert v and os.path.exists(v)
out["versions"] = len(versions.list_versions(str(scene)))

print(json.dumps(out, indent=1))
print("E2E v1.6 OK")
