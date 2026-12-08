"""Assertions for the Windows end-to-end test (runs on the CI runner)."""
import json
import os
import sys

mode, path = sys.argv[1], sys.argv[2]
r = json.load(open(path, encoding="utf-8"))
assert r.get("ok"), r.get("error")

if mode == "analyse":
    ids = set(r["finding_ids"])
    expected = {"geo.subsurf_vp", "geo.subsurf_rd", "geo.duplicates", "tex.oversized", "mat.volume",
                "render.samples", "render.bounces", "render.caustics", "dep.missing", "sec.scripts"}
    missing = expected - ids
    assert not missing, f"analysis missed: {missing}"
    assert r["health"] < 60, r["health"]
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
    assert r.get("visual"), "no visual comparison produced"
    print("visual similarity", r["visual"])
    assert r["visual"]["similarity"] >= 0.97, f"optimised copy looks different: {r['visual']}"
    assert r["visual"]["changed_pixels"] <= 0.05, f"too many pixels changed: {r['visual']}"
    print(f"E2E optimise OK — health {r['before_health']} -> {r['after_health']}, {len(r['changes'])} changes")
