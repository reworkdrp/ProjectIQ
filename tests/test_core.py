"""Core tests (no host applications required). Run: python -m pytest tests -q"""
import json
import os
import struct
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LOCALAPPDATA", tempfile.mkdtemp(prefix="piq_test_"))

from projectiq.core import rules_blender, rules_video, library as lib  # noqa: E402
from projectiq.core.findings import build_report  # noqa: E402
from projectiq.core.preview import image_stats, compare  # noqa: E402
from projectiq.core.licensing import verify_key, get_license  # noqa: E402
from projectiq.integrations.resolve.analyze_drp import analyse_drp  # noqa: E402
from projectiq.integrations.aftereffects.analyze_aep import analyse_aep, analyse_aepx  # noqa: E402

HW_SMALL = {"cpu": "Test CPU", "cpu_cores": 8, "cpu_threads": 16, "ram_gb": 16.0, "ram_available_gb": 10,
            "gpus": [{"name": "NVIDIA GeForce RTX 3060", "vram_gb": 6.0, "vendor": "NVIDIA", "cuda": True}],
            "storage": [], "fingerprint": "x"}


def blend_data(**over):
    d = {
        "file": "C:/p/scene.blend", "blender_version": "4.2.0", "scene": "Scene", "scenes": 1,
        "objects": [
            {"name": "Hero", "type": "MESH", "visible_render": True, "instancer": "NONE",
             "modifiers": [{"name": "Subdivision", "type": "SUBSURF", "levels": 3, "render_levels": 5,
                            "show_viewport": True, "show_render": True}],
             "mesh": "HeroMesh", "base": {"verts": 50000, "faces": 50000, "tris": 100000},
             "evaluated": {"verts": 25_000_000, "faces": 25_000_000, "tris": 51_200_000}, "materials": ["Skin"]},
            {"name": "Rock.001", "type": "MESH", "visible_render": True, "instancer": "NONE", "modifiers": [],
             "mesh": "Rock.001", "base": {"verts": 1000, "faces": 1000, "tris": 2000},
             "evaluated": {"verts": 1000, "faces": 1000, "tris": 2000}, "materials": []},
            {"name": "Key", "type": "LIGHT", "visible_render": True, "instancer": "NONE", "modifiers": [],
             "light": {"type": "AREA", "energy": 1000, "shadow": True, "shadow_soft_size": 0.0}},
            {"name": "Fill", "type": "LIGHT", "visible_render": True, "instancer": "NONE", "modifiers": [],
             "light": {"type": "POINT", "energy": 950, "shadow": True, "shadow_soft_size": 0.0}},
            {"name": "Camera", "type": "CAMERA", "visible_render": True, "instancer": "NONE", "modifiers": []},
        ],
        "object_types": {"MESH": 2, "LIGHT": 2, "CAMERA": 1},
        "totals": {"objects": 5, "meshes": 3, "tris_base": 102000, "tris_evaluated": 51_202_000,
                   "verts_evaluated": 25_001_000, "materials": 3, "images": 3, "node_groups": 0, "collections": 1,
                   "instanced_meshes": 0},
        "duplicate_meshes": [["Rock.001", "Rock.002", "Rock.003"]],
        "materials": [{"name": "Skin", "users": 1, "use_nodes": True, "nodes": 12, "node_types": {}, "volume": False,
                       "transmission": False, "displacement": False},
                      {"name": "Fog", "users": 1, "use_nodes": True, "nodes": 4, "node_types": {}, "volume": True,
                       "transmission": False, "displacement": False}],
        "images": [{"name": "skin_8k.png", "width": 8192, "height": 8192, "channels": 4, "float": False,
                    "memory_bytes": 8192 * 8192 * 4, "filepath": "C:/tex/skin_8k.png", "packed": False,
                    "exists": True, "users": 1, "source": "FILE", "file_size": 1},
                   {"name": "missing.png", "width": 1024, "height": 1024, "channels": 4, "float": False,
                    "memory_bytes": 1024 * 1024 * 4, "filepath": "C:/tex/missing.png", "packed": False,
                    "exists": False, "users": 1, "source": "FILE", "file_size": 0}],
        "world": {"name": "World", "volume": False, "hdri": None},
        "render": {"engine": "CYCLES", "res_x": 1920, "res_y": 1080, "res_pct": 100, "fps": 24, "frame_start": 1,
                   "frame_end": 250, "motion_blur": False, "film_transparent": False, "output_format": "PNG",
                   "device": "CPU", "samples": 4096, "preview_samples": 32, "adaptive": False, "denoise": False,
                   "max_bounces": 32, "diffuse_bounces": 4, "glossy_bounces": 4, "transmission_bounces": 12,
                   "volume_bounces": 4, "transparent_bounces": 8, "caustics_reflective": True,
                   "caustics_refractive": True, "volume_step_rate": 1.0, "light_tree": True,
                   "persistent_data": False, "view_transform": "Standard", "look": "None", "exposure": 0, "gamma": 1},
        "cameras": [{"name": "Camera", "lens": 14, "dof": False, "fstop": 2.8, "sensor": 36, "active": True,
                     "location": [0, 0, 0], "rotation": [1.2, 0.02, 0]}],
        "dependencies": [{"type": "image", "path": "C:/tex/skin_8k.png", "exists": True},
                         {"type": "image", "path": "C:/tex/missing.png", "exists": False}],
        "texts": ["autorun.py"], "file_size": 1000,
    }
    d.update(over)
    return d


def test_blender_rules_detect_everything():
    F, b, summary = rules_blender.analyse(blend_data(), HW_SMALL)
    ids = {f.id for f in F}
    for expected in ("geo.total", "geo.subsurf_vp", "geo.subsurf_rd", "geo.duplicates", "tex.oversized",
                     "dep.missing", "sec.scripts", "mat.volume", "render.samples", "render.denoise",
                     "render.bounces", "render.volbounce", "render.caustics", "render.device", "render.persist"):
        assert expected in ids, expected
    assert b["primary"] == "compute"            # CPU render, ~6.5 GB fits in 16 GB RAM
    assert b["memory_estimate_gb"] > 5
    d_gpu = blend_data()
    d_gpu["render"]["device"] = "GPU"
    Fg, bg, _ = rules_blender.analyse(d_gpu, HW_SMALL)
    assert bg["vram_state"] == "tight" and not any(f.id == "hw.vram" for f in Fg)   # ~6.6 GB est. on 6 GB: tight
    hw4 = {**HW_SMALL, "gpus": [{**HW_SMALL["gpus"][0], "vram_gb": 4.0}]}
    F4, b4, _ = rules_blender.analyse(d_gpu, hw4)
    assert b4["primary"] == "vram" and F4[0].id == "hw.vram" and F4[0].severity == "warning"
    assert any(s["label"] == "Triangles" for s in summary)
    rep = build_report("blender", "x.blend", blend_data(), F, HW_SMALL, b, summary,
                       rules_blender.enhance(blend_data()))
    assert 0 <= rep["health"] < 50
    assert rep["counts"]["critical"] >= 1
    json.dumps(rep)  # serialisable
    fixes = [f.fix for f in F if f.fix]
    kinds = {f["kind"] for f in fixes}
    assert {"downscale_textures", "cap_subdivision", "link_duplicates", "render_settings", "volume_step"} <= kinds


def test_blender_clean_scene_is_healthy():
    d = blend_data()
    d["objects"] = [o for o in d["objects"] if o["name"] in ("Camera", "Key")]
    d["totals"].update(tris_evaluated=200_000, tris_base=200_000)
    d["duplicate_meshes"], d["images"], d["dependencies"], d["texts"] = [], [], [], []
    d["materials"] = [d["materials"][0]]
    d["render"].update(samples=256, adaptive=True, denoise=True, max_bounces=12, volume_bounces=0,
                       caustics_reflective=False, caustics_refractive=False, device="GPU", frame_end=1)
    F, b, _ = rules_blender.analyse(d, HW_SMALL)
    assert not [f for f in F if f.severity in ("critical", "warning")]
    assert b["primary"] == "balanced"


def test_enhance_rules():
    E = rules_blender.enhance(blend_data())
    ids = {e.id for e in E}
    assert {"cm.standard", "light.flat", "light.hard", "cam.wide", "cam.roll"} <= ids
    assert all(e.workspace == "enhance" for e in E)


def test_preview_stats_and_compare(tmp_path):
    from PIL import Image, ImageDraw
    a = Image.new("RGB", (320, 180), (255, 255, 255))
    ImageDraw.Draw(a).rectangle([20, 20, 120, 100], fill=(10, 10, 60))
    pa = tmp_path / "a.png"
    a.save(pa)
    s = image_stats(pa)
    assert 0 <= s["mean"] <= 1 and s["clip_high"] > 0.04
    names = {f.id for f in rules_blender.preview_findings(s)}
    assert "pv.clip_hi" in names
    assert compare(pa, pa)["similarity"] == 1.0


def test_resolve_drp(tmp_path):
    xml = """<?xml version="1.0"?><SM_Project><Sm2Timeline><Sm2TiTrack><Sm2TiVideoClip>
    <MediaFilePath>C:\\Footage\\A001.mp4</MediaFilePath><Codec>H.264</Codec><Res>3840x2160</Res></Sm2TiVideoClip>
    <Sm2TiVideoClip><MediaFilePath>C:\\Footage\\A002.mov</MediaFilePath></Sm2TiVideoClip>
    <Sm2TiAudioClip/><FusionComp/><TemporalNR>1</TemporalNR></Sm2TiTrack></Sm2Timeline></SM_Project>"""
    p = tmp_path / "proj.drp"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("project.xml", xml)
        z.writestr("SeqContainer/abc.xml", xml)
    d = analyse_drp(str(p))
    assert d["video_clips"] >= 2 and d["timelines"] >= 1
    assert "Long-GOP H.264" in d["codecs"]
    assert d["resolutions"]
    F, b, summary = rules_video.analyse_resolve(d, HW_SMALL)
    ids = {f.id for f in F}
    assert "rv.longgop" in ids and "rv.nr" in ids
    assert b["primary"] == "decode"


def _chunk(cid: bytes, body: bytes) -> bytes:
    out = cid + struct.pack(">I", len(body)) + body
    return out + (b"\x00" if len(body) % 2 else b"")


def test_ae_rifx(tmp_path):
    layer = _chunk(b"LIST", b"Layr" + _chunk(b"tdmn", b"ADBE Gaussian Blur 2".ljust(40, b"\x00"))
                   + _chunk(b"Utf8", b"wiggle(2,30)"))
    cdta = bytearray(200)
    struct.pack_into(">II", cdta, 4, 30000, 1000)
    struct.pack_into(">HH", cdta, 140, 3840, 2160)
    item = _chunk(b"LIST", b"Item" + _chunk(b"Utf8", b"Main Comp") + _chunk(b"cdta", bytes(cdta)) + layer
                  + _chunk(b"Utf8", json.dumps({"fullpath": "C:\\nope\\clip.mov"}).encode()))
    body = b"Egg!" + _chunk(b"LIST", b"Fold" + item)
    p = tmp_path / "t.aep"
    p.write_bytes(b"RIFX" + struct.pack(">I", len(body)) + body)
    d = analyse_aep(str(p))
    assert d["comp_count"] == 1 and d["layer_count"] == 1
    assert d["compositions"][0]["width"] == 3840
    assert d["expressions"] == 1
    assert d["expensive_effects"][0]["label"] == "Gaussian Blur"
    assert d["missing_footage"]
    F, b, _ = rules_video.analyse_ae(d, HW_SMALL)
    assert {"ae.fx", "ae.missing"} <= {f.id for f in F}


def test_ae_aepx(tmp_path):
    p = tmp_path / "t.aepx"
    p.write_text('<AfterEffectsProject bpc="32"><Item><string>Comp 1</string><cdta/></Item><Layr></Layr>'
                 '<tdmn><string>ADBE Glo2</string></tdmn><fileReference fullpath="C:\\x\\a.mov"/></AfterEffectsProject>')
    d = analyse_aepx(str(p))
    assert d["bit_depth"] == 32 and d["footage_count"] == 1


def test_library_scan(tmp_path):
    from PIL import Image
    root = tmp_path / "assets"
    (root / "wood").mkdir(parents=True)
    (root / "refs").mkdir()
    Image.new("RGB", (256, 128), (120, 80, 40)).save(root / "wood" / "Wood_BaseColor.png")
    Image.new("RGB", (256, 128), (128, 128, 255)).save(root / "wood" / "Wood_Normal.png")
    Image.new("RGB", (64, 64), (9, 9, 9)).save(root / "refs" / "mood.jpg")
    (root / "dup1").mkdir()
    (root / "dup1" / "copy.png").write_bytes((root / "wood" / "Wood_BaseColor.png").read_bytes())
    (root / "cube.obj").write_text("v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nv 0 0 1\nv 1 0 1\nv 1 1 1\nv 0 1 1\n"
                                   "f 1 2 3 4\nf 5 6 7 8\nf 1 2 6 5\nf 2 3 7 6\nf 3 4 8 7\nf 4 1 5 8\n")
    (root / "song.wav").write_bytes(b"RIFF0000WAVE")
    rid = lib.add_root(str(root))
    res = lib.scan_root(rid)
    assert res["files"] == 6
    counts = lib.category_counts()
    assert counts.get("Textures") == 3 and counts.get("References") == 1 and counts.get("3D Models") == 1
    assert counts.get("Materials") == 1 and counts.get("Audio") == 1
    assert lib.duplicates() and len(lib.duplicates()[0]) == 2
    obj = lib.search("cube")[0]
    assert obj["thumb"] and Path(obj["thumb"]).exists()
    md = lib.metadata(obj)
    assert md["Triangles"] == "12"
    lib.set_tags(obj["id"], ["Hero", "props"])
    assert lib.search(tag="hero")
    cid = lib.create_collection("Kit")
    lib.add_to_collection(cid, [obj["id"]])
    assert lib.search(collection_id=cid)
    # second scan is incremental and stable
    res2 = lib.scan_root(rid)
    assert res2["added"] == 0 and res2["removed"] == 0


def test_glb_loader(tmp_path):
    import base64
    verts = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    idx = struct.pack("<3H", 0, 1, 2) + b"\x00\x00"
    bin_ = verts + idx
    gj = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": len(bin_)}],
          "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 36}, {"buffer": 0, "byteOffset": 36, "byteLength": 6}],
          "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
                        {"bufferView": 1, "componentType": 5123, "count": 3, "type": "SCALAR"}],
          "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}]}
    js = json.dumps(gj).encode()
    js += b" " * (-len(js) % 4)
    glb = b"glTF" + struct.pack("<II", 2, 12 + 8 + len(js) + 8 + len(bin_)) + struct.pack("<I", len(js)) + b"JSON" + js \
        + struct.pack("<I", len(bin_)) + b"BIN\x00" + bin_
    p = tmp_path / "t.glb"
    p.write_bytes(glb)
    v, f = lib.load_mesh(p)
    assert len(v) == 3 and f == [(0, 1, 2)]


def test_licence_keys():
    assert verify_key("PIQ-garbage.garbage") is None
    lic = get_license()
    assert lic.plan in ("trial", "pro", "owner")
    assert lic.has("smart_optimizer")
    assert lic.has("analysis")


def test_vram_and_ram_are_estimated_separately():
    """GPU memory (VRAM) and system memory (RAM) hold different things and are never the same number."""
    from projectiq.core import rules_blender as rb
    d = blend_data()
    d["render"].update(engine="CYCLES", device="GPU", res_x=1920, res_y=1080, res_pct=100)
    d["totals"].update(tris_evaluated=20_000_000, tris_base=5_000_000)
    d["images"] = [{"name": f"t{i}", "width": 8192, "height": 8192, "channels": 4, "float": False, "users": 1,
                    "memory_bytes": 8192 * 8192 * 4} for i in range(80)] + \
                  [{"name": "sky.exr", "width": 8192, "height": 4096, "channels": 4, "float": True, "users": 1,
                    "memory_bytes": 8192 * 4096 * 16}]
    hw = {"ram_gb": 24, "gpus": [{"name": "NVIDIA GeForce RTX 5060 Laptop GPU", "vram_gb": 8, "vendor": "NVIDIA"}]}
    mem = rb.estimate_memory(d)
    b = rb.classify_bottleneck(d, mem, hw)
    assert b["vram_estimate_gb"] != b["ram_estimate_gb"]
    # a float (EXR) texture costs 16 bytes per pixel, not 4
    assert mem["gpu"]["textures"] == 80 * 8192 * 8192 * 4 + 8192 * 4096 * 16
    # RAM = Blender's copy + the render engine's copy + result + Blender itself (no fixed multiplier)
    assert mem["ram_total"] == sum(mem["ram"].values()) and mem["ram"]["render_copy"] >= mem["gpu"]["geometry"]
    vram_line = next(v for v in b["verdicts"] if v.startswith("GPU memory (VRAM)"))
    ram_line = next(v for v in b["verdicts"] if v.startswith("System memory (RAM)"))
    assert f"{b['vram_estimate_gb']:.1f} GB" in vram_line and "8 GB" in vram_line
    assert f"{b['ram_estimate_gb']:.1f} GB" in ram_line and "24 GB" in ram_line
    # rendering on the CPU: no VRAM warning at all
    d["render"]["device"] = "CPU"
    b2 = rb.classify_bottleneck(d, rb.estimate_memory(d), hw)
    assert not any(v.startswith("GPU memory") for v in b2["verdicts"])



def test_vram_estimate_counts_instances_once_and_only_used_textures():
    """The old estimate added every linked duplicate / instance and every loaded image — it called scenes 'over
    VRAM' that render fine. Geometry must count once per distinct mesh and only textures the render uses."""
    d = blend_data()
    d["render"]["device"] = "GPU"
    d["objects"][0]["modifiers"] = []
    d["totals"].update({"tris_evaluated": 60_000_000, "tris_unique": 600_000, "render_instances": 100})
    d["images"] = [
        {"name": "used_8k.png", "width": 8192, "height": 8192, "channels": 4, "float": False, "users": 1,
         "render_used": True, "memory_bytes": 0, "filepath": "", "packed": False, "exists": True, "source": "FILE"},
        {"name": "brush_only_16k.png", "width": 16384, "height": 16384, "channels": 4, "float": False, "users": 1,
         "render_used": False, "memory_bytes": 0, "filepath": "", "packed": False, "exists": True, "source": "FILE"},
        {"name": "sky.exr", "width": 8192, "height": 4096, "channels": 4, "float": True, "depth": 64, "users": 1,
         "render_used": True, "memory_bytes": 0, "filepath": "", "packed": False, "exists": True, "source": "FILE"}]
    mem = rules_blender.estimate_memory(d)
    assert mem["gpu"]["textures"] == 8192 * 8192 * 4 + 8192 * 4096 * 8         # half-float EXR = 8 bytes/pixel
    assert mem["gpu"]["geometry"] < 0.1 * 1024 ** 3
    F, b, _ = rules_blender.analyse(d, HW_SMALL)
    assert b["vram_state"] == "fits" and not any(f.id in ("hw.vram", "tex.vram") for f in F)


def test_copies_of_one_mesh_cost_memory_once():
    """45 trees sharing one 2M mesh were reported as 19 GB of RAM and a critical triangle count (Bg 1.blend)."""
    d = blend_data()
    tri = 2_000_000
    ob = lambda n, mods: {"name": n, "type": "MESH", "visible_render": True, "instancer": "NONE", "materials": [],  # noqa: E731
                          "modifiers": mods, "mesh": "tree", "base": {"verts": tri, "faces": tri, "tris": tri},
                          "evaluated": {"verts": tri, "faces": tri, "tris": tri}}
    wind = [{"name": "Wind", "type": "NODES", "show_viewport": True, "show_render": True, "node_count": 5}]
    d["objects"] = [ob(f"t{i}", []) for i in range(39)] + [ob(f"w{i}", wind) for i in range(6)]
    d["totals"].update(tris_base=45 * tri, tris_evaluated=45 * tri, tris_unique=7 * tri, render_instances=39)
    d["images"] = []
    n = rules_blender.geometry_counts(d)
    assert (n["base"], n["modified"], n["unique"], n["scene"]) == (tri, 6 * tri, 7 * tri, 45 * tri)
    mem = rules_blender.estimate_memory(d)
    assert mem["ram_total"] / 1024 ** 3 < 7
    F, _b, summary = rules_blender.analyse(d, HW_SMALL)
    assert not any(f.id == "geo.total" for f in F)
    assert summary[1]["value"] == "14.00M" and "90.00M with all copies" in summary[1]["sub"]


def test_forecast_maths_and_settings():
    from projectiq.core import forecast as fc
    res = {"frame_start": 1, "frame_end": 101, "frame_step": 1, "first": 12, "device": "GPU", "wants_gpu": True, "tests": [
        {"frame": 1, "prep": 2, "render": 8, "seconds": 10}, {"frame": 51, "prep": 2, "render": 28, "seconds": 30},
        {"frame": 101, "prep": 2, "render": 8, "seconds": 10}]}
    total, n = fc.total_seconds(res)
    assert n == 101 and abs(total - (50 * 40 + 10 + 10)) < 1             # a slow middle counts, loading once
    s = fc.summarise(res)
    assert s["slowest"] == 51 and any("Frame 51" in t for t in s["tips"])
    assert fc.fmt_time(45) == "45 s" and fc.fmt_time(5400) == "1 h 30 min" and fc.fmt_time(200 * 3600) == "8 days 8 h"
    v = fc.variants_for({"samples": 128, "adaptive_threshold": .01, "use_adaptive_sampling": True, "max_bounces": 12,
                         "caustics_reflective": True, "caustics_refractive": True})
    assert v[0]["set"] == {} and v[-1]["set"]["max_bounces"] == 6 and len(v) <= 9
    assert fc.test_frames(1, 72, 6) == [1, 15, 29, 44, 58, 72] and fc.test_frames(5, 5, 6) == [5]


def test_forecast_pro_parts_are_locked_on_free(monkeypatch):
    from projectiq.core import forecast as fc

    def no(f):
        raise PermissionError(f)
    monkeypatch.setattr(fc, "require", no)
    for call in (lambda: fc.forecast("a.blend", ".", 6), lambda: fc.find_settings("a.blend", ".", {}),
                 lambda: fc.save_copy("a.blend", {})):
        with pytest.raises(PermissionError):
            call()
