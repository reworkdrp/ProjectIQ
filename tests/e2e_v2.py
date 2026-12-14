"""ProjectIQ 2.0 end-to-end checks with a REAL Blender (Windows CI runner):

* exact duplicates (meshes, materials, node groups, images) become shared data — and the render is IDENTICAL;
  near-duplicates (one vertex moved) are left alone;
* the camera is found even when it's hidden and sits in its own sub-collection;
* Colour Assistant: graded copies of the .blend whose render matches the in-app preview of the look;
* the Blender helper (startup script) registers, reports what you're doing and writes its heartbeat;
* the paste-from-ProjectIQ operator adds a library node group to a node tree.

python tests/e2e_v2.py <blender.exe> <work dir>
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
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp(prefix="piq_e2e2_"))
os.environ["PROJECTIQ_TEST"] = "1"

blender, work = sys.argv[1], Path(sys.argv[2])
work.mkdir(parents=True, exist_ok=True)

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from projectiq.core.apps import set_app_path  # noqa: E402
from projectiq.core.db import get_db  # noqa: E402

set_app_path("blender", blender)
get_db().set_setting("trial_started", time.time())
out = {}


def run(expr: str, blend: str | None = None, timeout=600) -> str:
    cmd = [blender, "-b", "--factory-startup"] + ([blend] if blend else []) + ["--python-expr", expr]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.stdout + r.stderr


# ---------------------------------------------------------------- a scene full of copies
scene = work / "dupes.blend"
MAKE = f"""
import bpy, bmesh
s = bpy.context.scene
s.render.engine = 'CYCLES'
s.cycles.samples = 8
s.cycles.use_denoising = False
s.cycles.seed = 3
s.render.resolution_x, s.render.resolution_y, s.render.resolution_percentage = 240, 135, 100
for o in list(bpy.data.objects):
    if o.type == 'MESH':
        bpy.data.objects.remove(o)
def mat(name, rgb):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    m.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (*rgb, 1)
    return m
red1, red2 = mat('Red', (0.8, 0.1, 0.1)), mat('Red.001', (0.8, 0.1, 0.1))     # identical materials
blue = mat('Blue', (0.1, 0.2, 0.8))
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, location=(0, 0, 0))
base = bpy.context.active_object
base.data.materials.append(red1)
for i, x in enumerate((-2.2, 2.2, 0)):
    o = base.copy()
    o.data = base.data.copy()                      # a separate but IDENTICAL mesh
    o.location = (x, 0, 1.8 if x == 0 else 0)
    o.data.materials[0] = red2 if i == 0 else red1
    bpy.context.collection.objects.link(o)
near = base.copy()
near.data = base.data.copy()
near.data.vertices[0].co.z += 0.3                  # NOT a duplicate: one vertex differs
near.location = (0, 0, -1.8)
near.data.materials[0] = blue
bpy.context.collection.objects.link(near)
cam_data = bpy.data.cameras.new('Cam')
cam = bpy.data.objects.new('Cam', cam_data)
cam.location = (0, -10, 0.5)
cam.rotation_euler = (1.5708, 0, 0)
cams = bpy.data.collections.new('Cameras')
s.collection.children.link(cams)
cams.objects.link(cam)
cam.hide_render = True                                 # hidden camera in its own sub-collection
cam.hide_viewport = True
for o in [o for o in s.objects if o.type == 'CAMERA' and o is not cam]:
    bpy.data.objects.remove(o)
s.camera = cam
light = bpy.data.objects.new('Sun', bpy.data.lights.new('Sun', 'SUN'))
light.rotation_euler = (0.6, 0.2, 0.3)
s.collection.objects.link(light)
bpy.ops.wm.save_as_mainfile(filepath=r'{scene}')
"""
log = run(MAKE)
assert scene.exists(), log[-3000:]
before_hash = scene.read_bytes()

# ---------------------------------------------------------------- analysis: duplicates + camera
from projectiq.core import analysis  # noqa: E402
pid, rid, rep = analysis.analyse_file(str(scene))
st = rep["stats"]
dups = st.get("duplicates") or {}
mesh_copies = sum(len(g) - 1 for g in dups.get("meshes", []))
mat_copies = sum(len(g) - 1 for g in dups.get("materials", []))
assert mesh_copies == 3, dups          # base + 3 copies share one mesh; the moved-vertex one is unique
assert mat_copies == 1, dups
assert st.get("active_camera") == "Cam" and any(c["active"] for c in st["cameras"]), st.get("cameras")
assert not any(f["id"] in ("scene.nocam",) for f in rep["findings"]), [f["id"] for f in rep["findings"]]
assert not any(f["id"] == "cam.none" for f in rep.get("enhance", []))
from projectiq.core import ai  # noqa: E402
assert "Active scene camera: Cam" in ai.summarise_for_ai(rep)["camera_status"]
fix = next(f["fix"] for f in rep["findings"] if (f.get("fix") or {}).get("kind") == "link_duplicates")
out["duplicates"] = {"meshes": mesh_copies, "materials": mat_copies, "label": fix["label"]}

# ---------------------------------------------------------------- optimise: instances, identical render
from projectiq.core import optimizer  # noqa: E402
res = optimizer.optimise(pid, rid, rep, [fix], compare_renders=True)
copy = res["output"]
assert os.path.exists(copy), res
probe = ("import bpy; ms = {o.data.name for o in bpy.data.objects if o.type == 'MESH'}; "
         "mats = {s.material.name for o in bpy.data.objects if o.type == 'MESH' for s in o.material_slots}; "
         "print('PIQ_COUNTS', len(ms), sorted(mats))")
line = next(ln for ln in run(probe, copy).splitlines() if ln.startswith("PIQ_COUNTS"))
n_meshes = int(line.split()[1])
assert n_meshes == 2, line             # one shared mesh for the 4 identical spheres + the different one
assert "Red.001" not in line, line
a = np.asarray(Image.open(optimizer.render_preview(str(scene), str(work / "a.png"))).convert("RGB"), np.int16)
b = np.asarray(Image.open(optimizer.render_preview(copy, str(work / "b.png"))).convert("RGB"), np.int16)
assert a.shape == b.shape
d = np.abs(a - b)
# instanced geometry is intersected through an instance transform instead of pre-transformed vertices, which can
# move a ray hit by a few float ulps: allow last-bit rounding (≤ 2 of 255), nothing visible
assert d.max() <= 2 and d.mean() < 0.05, f"render changed: max {d.max()} mean {d.mean():.4f}"
out["instances"] = {"meshes_after": n_meshes, "max_pixel_diff": int(d.max()), "mean_diff": round(float(d.mean()), 5)}
assert scene.read_bytes() == before_hash, "ORIGINAL SCENE WAS MODIFIED"

# ---------------------------------------------------------------- graded copies match the preview
from projectiq.core import looks as L, looks_apply as LA  # noqa: E402
chosen = [L.preset_looks()[1], L.make_look("Test warm", [1.15, 1.0, 0.85], [0.02, 0.0, -0.01], [0.95, 1.0, 1.05],
                                           1.25)]
std = work / "standard.blend"
run(f"import bpy; s=bpy.context.scene; s.view_settings.view_transform='Standard'; "
    f"bpy.ops.wm.save_as_mainfile(filepath=r'{std}')", str(scene))
for src, label in ((std, "Standard"), (scene, "AgX/Filmic default")):
    got = LA.apply_looks("blender", str(src), chosen)
    assert len(got) == 2 and all(os.path.exists(g["output"]) for g in got), got
    base_png = optimizer.render_preview(str(src), str(work / f"base_{src.stem}.png"))
    orig = np.asarray(Image.open(base_png).convert("RGB"), np.float32) / 255
    errs = []
    for g, lk in zip(got, chosen):
        graded = np.asarray(Image.open(optimizer.render_preview(g["output"], str(work / f"g_{src.stem}_{lk['name']}.png")))
                            .convert("RGB"), np.float32) / 255
        expect = L.apply(orig, lk)
        err = float(np.abs(graded - expect).mean())
        errs.append(round(err * 255, 2))
        assert err * 255 < (4.0 if g["match"] == "exact" else 14.0), (label, lk["name"], g["match"], err * 255)
    out[f"looks_{src.stem}"] = {"match": [g["match"] for g in got], "mean_abs_err_8bit": errs}
assert scene.read_bytes() == before_hash, "ORIGINAL SCENE WAS MODIFIED"

# ---------------------------------------------------------------- the helper inside Blender
from projectiq.core.paths import data_dir, integration_script  # noqa: E402
from projectiq.core import nodelib  # noqa: E402
helper = integration_script("blender", "startup/projectiq_helper.py")
lib = nodelib.blender_dir()
grp_file = lib / "PIQ Ring.blend"
run(f"import bpy; ng=bpy.data.node_groups.new('PIQ Ring','GeometryNodeTree'); ng.asset_mark(); "
    f"bpy.data.libraries.write(r'{grp_file}', {{ng}}, fake_user=True)")
assert grp_file.exists()
iid = nodelib._add("blender", "GeometryNodeTree", "PIQ Ring", str(grp_file), "e2e", 0, "")
nodelib.copy_for_blender(iid)
HELPER_TEST = f"""
import os, sys, json, importlib.util
os.environ['LOCALAPPDATA'] = r'{os.environ["LOCALAPPDATA"]}'
spec = importlib.util.spec_from_file_location('projectiq_helper', r'{helper}')
h = importlib.util.module_from_spec(spec); spec.loader.exec_module(h)
h.register()
import bpy
ob = bpy.data.objects['Icosphere']
bpy.context.view_layer.objects.active = ob
print('PIQ_TASK', h.current_task())
h.write_beat()
f = os.path.join(r'{data_dir()}', 'live', 'blender-%d.json' % os.getpid())
print('PIQ_BEAT', os.path.exists(f), json.load(open(f))['task'])
items = h.library_items()
print('PIQ_LIB', [(i[2], i[3]) for i in items])
mod = ob.modifiers.new('GN', 'NODES')
tree = bpy.data.node_groups.new('Target', 'GeometryNodeTree')
mod.node_group = tree
class Ctx:
    pass
ng = h._append(*[(i[0], i[1], i[2]) for i in items if i[2] == 'PIQ Ring'][0])
node = tree.nodes.new('GeometryNodeGroup'); node.node_tree = ng
again = h._append(*[(i[0], i[1], i[2]) for i in items if i[2] == 'PIQ Ring'][0])
print('PIQ_PASTE', node.node_tree.name, ng is again, len([g for g in bpy.data.node_groups if g.name.startswith('PIQ Ring')]))
h.unregister()
"""
hl = run(HELPER_TEST, str(scene))
task = next((ln for ln in hl.splitlines() if ln.startswith("PIQ_TASK")), "")
beat = next((ln for ln in hl.splitlines() if ln.startswith("PIQ_BEAT")), "")
libl = next((ln for ln in hl.splitlines() if ln.startswith("PIQ_LIB")), "")
paste = next((ln for ln in hl.splitlines() if ln.startswith("PIQ_PASTE")), "")
assert "'Layout'" in task or "Layout" in task, hl[-3000:]
assert beat.startswith("PIQ_BEAT True"), hl[-3000:]
assert "('PIQ Ring', 'GeometryNodeTree')" in libl, hl[-3000:]
assert paste.startswith("PIQ_PASTE PIQ Ring True 1"), hl[-3000:]
out["helper"] = {"task": task, "beat": beat, "paste": paste}

# Copy in ProjectIQ → paste in Blender, through the real registered operator (node group, twice, a material, nothing)
rust = lib / "PIQ Rust.blend"
run(f"import bpy; m=bpy.data.materials.new('PIQ Rust'); m.use_nodes=True; "
    f"m.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value=(0.5,0.2,0.1,1); "
    f"bpy.data.libraries.write(r'{rust}', {{m}}, fake_user=True)")
rid = nodelib._add("blender", "Material", "PIQ Rust", str(rust), "e2e", 0, "")
PASTE_TEST = f"""
import os, sys, json, importlib.util
os.environ['LOCALAPPDATA'] = r'{os.environ["LOCALAPPDATA"]}'
spec = importlib.util.spec_from_file_location('projectiq_helper', r'{helper}')
h = importlib.util.module_from_spec(spec); spec.loader.exec_module(h)
h.register()
import bpy
kc = bpy.context.window_manager.keyconfigs.addon
print('PIQ_KEY', None if kc is None else [(k.idname, k.type, bool(k.ctrl), bool(k.shift)) for km, k in h._keymaps])
win = bpy.context.window_manager.windows[0]
area = max(win.screen.areas, key=lambda a: a.width * a.height)
area.type = 'NODE_EDITOR'; area.ui_type = 'GeometryNodeTree'
region = next(r for r in area.regions if r.type == 'WINDOW')
ob = bpy.data.objects['Icosphere']; bpy.context.view_layer.objects.active = ob
tree = bpy.data.node_groups.new('Target', 'GeometryNodeTree')
area.spaces.active.node_tree = tree
def paste():
    with bpy.context.temp_override(window=win, area=area, region=region, space_data=area.spaces.active):
        return sorted(bpy.ops.projectiq.paste('EXEC_DEFAULT'))
clip = r'{nodelib.library_dir() / "clipboard.json"}'
print('PIQ_P1', paste(), [n.node_tree.name for n in tree.nodes if n.type == 'GROUP'])
print('PIQ_P2', paste(), len([g for g in bpy.data.node_groups if g.name.startswith('PIQ Ring')]))
json.dump(json.load(open(r'{nodelib.library_dir() / "next_clip.json"}')), open(clip, 'w'))
print('PIQ_P3', paste(), ob.active_material.name if ob.active_material else None,
      [round(x, 2) for x in ob.active_material.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value])
os.remove(clip)
print('PIQ_P4', paste())
"""
nodelib.copy_for_blender(iid)                                        # what the Copy button does
mclip = nodelib.copy_for_blender(rid)
(nodelib.library_dir() / "next_clip.json").write_text(json.dumps(mclip), encoding="utf-8")
nodelib.copy_for_blender(iid)
pl = run(PASTE_TEST, str(scene))
got = {ln.split(" ", 1)[0]: ln.split(" ", 1)[1] for ln in pl.splitlines() if ln.startswith("PIQ_") and " " in ln}
assert got.get("PIQ_KEY") in (None, "None") or "('projectiq.paste', 'V', True, True)" in got["PIQ_KEY"], pl[-3000:]
assert got.get("PIQ_P1") == "['FINISHED'] ['PIQ Ring']", pl[-3000:]
assert got.get("PIQ_P2") == "['FINISHED'] 1", pl[-3000:]
assert got.get("PIQ_P3") == "['FINISHED'] PIQ Rust [0.5, 0.2, 0.1, 1.0]", pl[-3000:]
assert got.get("PIQ_P4") == "['CANCELLED']", pl[-3000:]
out["paste"] = got

# "Open in Blender" for every kind of library item, and "Save selected nodes" inside Blender
oi = subprocess.run([sys.executable, str(Path(__file__).parent / "blender_checks" / "open_in_blender.py"), blender],
                    capture_output=True, text=True, timeout=1200)
assert "ALL OK" in oi.stdout, oi.stdout[-3000:] + oi.stderr[-2000:]
sv = subprocess.run([blender, "-b", "--factory-startup", "--python",
                     str(Path(__file__).parent / "blender_checks" / "save_nodes.py")],
                    capture_output=True, text=True, timeout=600, env=dict(os.environ, PIQ_HELPER=str(helper)))
sl = {ln.split(" ", 1)[0]: ln for ln in sv.stdout.splitlines() if ln.startswith(("SAVE ", "MAT ", "RAMP ", "COPY ",
                                                                                  "CLIPTEXT ", "COPYKEY "))}
# Ctrl+C in Blender → Ctrl+V in ProjectIQ: Blender's own paste still works, the tree is untouched, and the copied
# nodes go into the library as a real node group (checked by reading the saved .blend with Blender)
assert "['FINISHED'] ['FINISHED'] pasted 2 GeometryNodeTree 2 in_file True exists True tree_unchanged True " \
       "leftover [] mark True" in sl.get("COPY", ""), sv.stdout[-3000:]
import base64  # noqa: E402
clip_text = base64.b64decode(sl["CLIPTEXT"][len("CLIPTEXT "):]).decode("utf-8")
clip = nodelib.blender_clip(clip_text)
assert clip is not None, clip_text
cid = nodelib.save_blender_clip(clip, "Copied stretch")
citem = nodelib.get(cid)
found = nodelib.list_blend(citem["file"])
assert any(f["name"] == citem["block"] and f["kind"] == "GeometryNodeTree" for f in found), found
out["copy_from_blender"] = {"copy": sl["COPY"], "key": sl.get("COPYKEY"), "saved": citem["name"],
                            "group": citem["block"]}
assert "same_result True" in sl.get("SAVE", "") and "tree_unchanged True" in sl.get("SAVE", ""), sv.stdout[-3000:]
assert "('OUTPUT', 'NodeSocketGeometry'), ('INPUT', 'NodeSocketGeometry')" in sl["SAVE"], sl
assert "(0.6, (0.0, 0.5, 1.0, 1.0))" in sl.get("RAMP", "") and "(0.3, 0.7)" in sl["RAMP"], sl
out["save_nodes"] = list(sl.values())
assert scene.read_bytes() == before_hash, "ORIGINAL SCENE WAS MODIFIED"

# ---------------------------------------------------------------- library previews rendered in Blender
from projectiq.core import nodepreview  # noqa: E402
matf = lib / "PIQ Gold.blend"
run(f"import bpy; m=bpy.data.materials.new('PIQ Gold'); m.use_nodes=True; "
    f"b=m.node_tree.nodes['Principled BSDF']; b.inputs['Base Color'].default_value=(1,0.7,0.2,1); "
    f"b.inputs['Metallic'].default_value=1; m.asset_mark(); "
    f"bpy.data.libraries.write(r'{matf}', {{m}}, fake_user=True)")
gn = lib / "PIQ Twist.blend"
run(f"""
import bpy
ng = bpy.data.node_groups.new('PIQ Twist', 'GeometryNodeTree')
ng.interface.new_socket('Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
ng.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
i, o = ng.nodes.new('NodeGroupInput'), ng.nodes.new('NodeGroupOutput')
t = ng.nodes.new('GeometryNodeTransform')
t.inputs['Scale'].default_value = (1.0, 1.0, 2.5)
ng.links.new(i.outputs[0], t.inputs['Geometry']); ng.links.new(t.outputs['Geometry'], o.inputs[0])
ng.asset_mark()
bpy.data.libraries.write(r'{gn}', {{ng}}, fake_user=True)
""")
pv = {}
for f, kind, name in ((matf, "Material", "PIQ Gold"), (gn, "GeometryNodeTree", "PIQ Twist")):
    i = nodelib._add("blender", kind, name, str(f), "e2e", 0, "")
    p = nodepreview.make_preview(nodelib.get(i))
    assert p and os.path.exists(p), (kind, p)
    arr = np.asarray(Image.open(p).convert("RGB"), np.float32)
    assert arr.std() > 8, (kind, float(arr.std()))          # a real render, not a flat colour
    pv[kind] = {"size": list(arr.shape[:2]), "std": round(float(arr.std()), 1)}
out["library_previews"] = pv

# ---------------------------------------------------------------- Render Boost with real Blender
from projectiq.core import boost  # noqa: E402
bdir = work / "boost"
bdir.mkdir(parents=True, exist_ok=True)
for kind in ("move", "flicker", "blur"):
    r = subprocess.run([blender, "-b", "--factory-startup", "--python",
                        str(Path(__file__).parent / "blender_checks" / "boost_scene.py"), "--", str(bdir), kind],
                       capture_output=True, text=True, timeout=600)
    assert (bdir / f"{kind}.blend").exists(), r.stdout[-2000:] + r.stderr[-2000:]
chk = {k: boost.check(str(bdir / f"{k}.blend"), blender=blender) for k in ("move", "flicker", "blur")}
assert chk["move"]["level"] in ("great", "ok") and chk["move"]["score"] > 0.95, chk["move"]
assert chk["blur"]["level"] in ("great", "ok") and chk["blur"]["extra_pass"], chk["blur"]   # motion blur → data pass
assert chk["flicker"]["level"] == "poor", chk["flicker"]                                    # the check catches it
assert chk["move"]["keyframes"] == 13 and chk["move"]["frames"] == 24 and 0.3 < chk["move"]["saving"] < 0.55
frames_dir = bdir / "frames"
res = boost.run(str(bdir / "move.blend"), str(frames_dir), blender=blender)
files = sorted(os.listdir(frames_dir))
assert files == [f"{f:04d}.png" for f in range(1, 25)], files
# a rendered keyframe is exactly what Blender renders directly; a built one is close to the real frame
direct = bdir / "direct"
for f in (3, 4):
    subprocess.run([blender, "-b", str(bdir / "move.blend"), "-o", str(direct / "d####"), "-f", str(f)],
                   capture_output=True, timeout=600)
dif = {}
for f in (3, 4):
    a_ = np.asarray(Image.open(direct / f"d{f:04d}.png").convert("RGB"), np.float32)
    b_ = np.asarray(Image.open(frames_dir / f"{f:04d}.png").convert("RGB"), np.float32)
    dif[f] = round(float(np.abs(a_ - b_).mean()), 2)
assert dif[3] <= 1.0, dif           # rendered by Blender in the boost run (colour management round-trip)
assert dif[4] <= 4.0, dif           # built in between
out["render_boost"] = {"check": {k: (v["score"], v["level"]) for k, v in chk.items()}, "run": res,
                       "keyframe_diff": dif[3], "built_diff": dif[4]}

# ---------------------------------------------------------------- Productions with real Blender
from projectiq.core import productions as PR  # noqa: E402
film = work / "film"
(film / "Shot A").mkdir(parents=True, exist_ok=True)
import shutil as _sh  # noqa: E402
shot_a = film / "Shot A" / "Shot A.blend"
_sh.copy(bdir / "move.blend", shot_a)
subprocess.run([blender, "-b", str(shot_a), "--python-expr",
                "import bpy; bpy.context.scene.render.filepath='//render/a_####'; bpy.ops.wm.save_mainfile()"],
               capture_output=True, timeout=300)
subprocess.run([blender, "-b", str(shot_a), "-s", "1", "-e", "5", "-a"], capture_output=True, timeout=900)
pid = PR.create("E2E film", str(film))
sh = PR.shots(pid)[0]
inf = PR.refresh_info(sh, force=True)
assert inf["start"] == 1 and inf["end"] == 24 and inf["filepath"].replace("\\", "/") == "//render/a_####", inf
st = PR.status(PR.shots(pid)[0])
assert st["status"] == "partial" and st["rendered"] == 5 and st["missing_frames"][0] == 6, st
time.sleep(1.5)
os.utime(shot_a, None)                       # the scene is saved again after its frames were rendered
st2 = PR.status(PR.shots(pid)[0])
assert st2["status"] == "out_of_date" and st2["stale"] == 5, st2
anim = PR.animatic(pid, str(work / "film.mp4"), width=320)
assert anim["frames"] == 24 and (work / "film.mp4").stat().st_size > 1000
out["productions"] = {"status": st["status"], "after_save": st2["status"], "animatic_frames": anim["frames"]}

print(json.dumps(out, indent=1))
print("E2E v2 OK")
