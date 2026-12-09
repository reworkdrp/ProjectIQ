"""Assertions for the Windows end-to-end test (runs on the CI runner)."""
import json
import os
import sys

mode, path = sys.argv[1], sys.argv[2]
r = json.load(open(path, encoding="utf-8"))
if mode != "blocked":
    assert r.get("ok"), r.get("error")

if mode == "analyse":
    ids = set(r["finding_ids"])
    expected = {"geo.subsurf_vp", "geo.subsurf_rd", "geo.duplicates", "tex.oversized", "mat.volume",
                "render.samples", "render.bounces", "render.caustics", "dep.missing", "sec.scripts"}
    missing = expected - ids
    assert not missing, f"analysis missed: {missing}"
    assert r["health"] < 60, r["health"]
    # five-level scale
    assert set(r["levels"]) == {"critical", "high", "medium", "low", "info"}, r["levels"]
    assert r["finding_levels"]["dep.missing"] == "critical", r["finding_levels"]
    assert r["finding_levels"]["sec.scripts"] == "info", r["finding_levels"]
    # inventory tables built from real Blender data
    inv = r["inventory"]
    for key in ("objects", "modifiers", "materials", "textures", "lights", "render", "dependencies"):
        assert inv.get(key, 0) > 0, f"empty inventory section {key}: {inv}"
    assert isinstance(r["totals"].get("instances"), int), r["totals"]
    assert any(m["images"] for m in r["materials"]), f"no image textures linked to materials: {r['materials']}"
    assert r["world"] is not None and "strength" in r["world"], r["world"]
    cov = r["coverage"]
    assert cov["inspected"] and cov["estimated"] and cov["unavailable"] and "Blender" in cov["method"], cov
    assert not any("predates" in x for x in cov["unavailable"]), cov
    if len(sys.argv) > 3:
        html = open(sys.argv[3], encoding="utf-8").read()
        assert "Project inventory" in html and "What this report is based on" in html, "HTML report incomplete"
    print(f"E2E analysis OK — health {r['health']}, {len(ids)} findings, bottleneck {r['bottleneck']}")

elif mode == "optimise":
    out = r["output"]
    assert out and os.path.exists(out), "optimised copy missing"
    assert r["after_health"] > r["before_health"], (r["before_health"], r["after_health"])
    kinds = {c["action"] for c in r["changes"]}
    assert {"downscale_texture", "cap_subdivision", "render_setting"} <= kinds, kinds
    assert not [c for c in r["changes"] if c.get("error")], r["changes"]
    linked = {c["target"] for c in r["changes"] if c["action"] == "instance_duplicate"}
    assert linked and all(t.startswith("Icosphere") for t in linked), f"wrong meshes linked: {linked}"
    assert r.get("visual"), "no visual comparison produced: " + str(r.get("preview_error", ""))[-1500:]
    print("visual similarity", r["visual"])
    assert r["visual"]["similarity"] >= 0.97, f"optimised copy looks different: {r['visual']}"
    assert r["visual"]["changed_pixels"] <= 0.05, f"too many pixels changed: {r['visual']}"
    from PIL import Image
    sizes = [Image.open(r[k]).size for k in ("before_png", "after_png")]
    print("preview sizes", sizes, "· optimise took", r.get("seconds"), "s")
    assert sizes[0] == sizes[1] == (640, 360), f"previews aren't at the scene's render resolution: {sizes}"
    lc = r.get("look_check") or {}
    assert lc.get("status") == "passed", f"look guard did not pass: {lc}"
    print("look guard:", lc)
    print(f"E2E optimise OK — health {r['before_health']} -> {r['after_health']}, {len(r['changes'])} changes")

elif mode == "blocked":
    # the installed app on the Free plan must refuse Smart Optimizer (several fixes at once)
    assert not r.get("ok"), "Pro optimisation ran without a Pro plan!"
    assert "part of ProjectIQ Pro" in (r.get("error") or ""), r.get("error")
    print("E2E gating OK — refused on the Free plan:", r["error"])

elif mode == "activity":
    scene = os.path.normcase(os.path.normpath(sys.argv[3]))
    blender_windows = [w for w in r["windows"] if w["app"] == "blender"]
    print("Blender windows:", json.dumps(blender_windows, indent=1))
    titled = [t for w in blender_windows for t in w["titles"] if t.strip()]
    assert titled, "Blender showed no window on this runner (UI could not start) — title parsing not exercised"
    parsed = [p for w in blender_windows for p in w["parsed"] if p]
    assert parsed, f"no Blender title was recognised: {titled}"
    assert any(p["name"].lower() == "heavy_scene.blend" for p in parsed), parsed
    items = [i for i in r["snapshot"]["items"] if i["app"] == "blender"]
    assert items and items[0]["path"] and os.path.normcase(os.path.normpath(items[0]["path"])) == scene, items
    assert not any("background_job" in (i.get("name") or "") for i in r["snapshot"]["items"]), \
        "a headless Blender process was reported as an open project"
    print("E2E activity OK — real Blender title:", titled[0], "· headless Blender ignored")
