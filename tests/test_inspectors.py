"""Resolve and After Effects inspectors."""
from projectiq.core import inspectors as I


def _live():
    return {"source": "live", "timelines": 1, "video_tracks": 14, "video_clips": 3, "audio_clips": 2,
            "fusion_comps": 2, "missing_media": ["D:/shoot/a001.mov"],
            "codecs": {"H.264": 2, "Apple ProRes 422": 1}, "resolutions": {"3840x2160": 3}, "video_files": 3,
            "proxies_linked": 0,
            "timeline_detail": [{"name": "Edit", "video_tracks": 14, "audio_tracks": 2, "video_clips": 3,
                                 "audio_clips": 2, "fusion_comps": 2, "graded_clips": 2, "max_nodes": 14,
                                 "fps": "25", "resolution": "3840x2160", "duration_frames": 900}],
            "clips": [{"timeline": "Edit", "name": "a001", "codec": "H.264", "resolution": "3840x2160", "fps": "29.97",
                       "path": "D:/shoot/a001.mov", "proxy_path": ""},
                      {"timeline": "Edit", "name": "a002", "codec": "H.264", "resolution": "3840x2160", "fps": "25",
                       "path": "D:/shoot/a002.mov", "proxy_path": "P:/a002.mov"},
                      {"timeline": "Edit", "name": "b001", "codec": "Apple ProRes 422", "resolution": "1920x1080",
                       "fps": "25", "path": "D:/b001.mov"}],
            "fusion": [{"timeline": "Edit", "clip": "a001", "index": 1, "tools": {"pRender": 4, "pEmitter": 3,
                                                                                    "Renderer3D": 2}, "tool_count": 9},
                       {"timeline": "Edit", "clip": "b001", "index": 1, "tools": {"Merge": 1}, "tool_count": 1}]}


def test_resolve_sections_live():
    secs = {s["key"]: s for s in I.resolve_sections(_live())}
    assert set(secs) == {"timeline", "media", "fusion", "proxies"}
    tl = secs["timeline"]
    assert tl["rows"][0][0] == "Edit" and tl["needs"] is None
    txt = " ".join(t for _, t in tl["issues"])
    assert "14 video tracks" in txt and "29.97 fps on a 25 fps" in txt and "14 colour nodes" in txt
    assert any(l == "critical" for l, _ in secs["media"]["issues"])          # offline media
    assert secs["fusion"]["rows"][0][0] == "a001" and secs["fusion"]["rows"][0][3] == "Very heavy"
    names = [r[0] for r in secs["proxies"]["rows"]]
    assert names == ["a001"]                                                    # a002 has a proxy, b001 is ProRes HD


def test_resolve_sections_from_file_say_what_needs_live():
    d = {"source": "drp", "timelines": 2, "video_tracks": 4, "video_clips": 50, "codecs": {"H.264 / AVC": 40},
         "missing_media": [], "fusion_comps": 3, "speed_changes": 30}
    secs = I.resolve_sections(d)
    assert all(s["summary"] for s in secs)
    assert secs[0]["needs"] and "live" in secs[0]["needs"].lower()


def _ae():
    return {"source": "jsx", "bit_depth": 32, "layer_count": 4, "effect_instances": 3, "expressions": 3,
            "comp_detail": [
                {"id": 1, "name": "Main", "width": 3840, "height": 2160, "fps": 25, "duration": 10, "layers": 3,
                 "effects": 2, "expressions": 3, "precomps": 1, "motionBlur": True,
                 "layer_detail": [{"name": "Logo"}, {"name": "BG"}, {"name": "Shapes"}]},
                {"id": 2, "name": "Shapes", "width": 1920, "height": 1080, "fps": 25, "duration": 10, "layers": 1,
                 "effects": 1, "expressions": 0, "precomps": 0, "layer_detail": [{"name": "Circle"}]}],
            "edges": [{"from": 1, "to": 2}],
            "expression_list": [
                {"comp": "Main", "layer": "Logo", "property": "Transform > Position", "enabled": True,
                 "code": 'thisComp.layer("Logoo").position', "error": ""},
                {"comp": "Main", "layer": "BG", "property": "Opacity", "enabled": True,
                 "code": "for (i=1;i<=thisComp.numLayers;i++){ x+=thisComp.layer(i).opacity }", "error": ""},
                {"comp": "Main", "layer": "BG", "property": "Scale", "enabled": True, "code": "value", "error": ""}],
            "render_queue": [{"comp": "Main", "render": True, "duration": 10, "settings": {"Quality": "Draft",
                                                                                           "Resolution": "Full"},
                              "outputs": [{"file": "", "settings": {"Format": "H.264"}}]}]}


def test_ae_sections():
    secs = {s["key"]: s for s in I.ae_sections(_ae(), {"ram_gb": 32, "cpu_threads": 16})}
    assert set(secs) == {"comps", "expressions", "memory", "precomps", "render_queue"}
    ex = secs["expressions"]
    assert len(ex["flagged"]) == 2
    assert any("doesn't exist" in " ".join(f["issues"]) for f in ex["flagged"])
    assert any(l == "critical" for l, _ in ex["issues"]) and any(l == "warning" for l, _ in ex["issues"])
    assert any("32-bit" in t for _, t in secs["memory"]["issues"])
    g = secs["precomps"]["graph"]
    assert g["edges"] == [(1, 2)] and g["depth"][2] == 1
    rq = secs["render_queue"]
    assert rq["rows"][0][2] == "250" and "about" in rq["summary"]
    assert any("Draft" in t for _, t in rq["issues"]) and any("H.264" in t for _, t in rq["issues"])


def test_ae_from_binary_file_asks_for_export():
    secs = I.ae_sections({"source": "aep", "compositions": [{"name": "A", "width": 1920, "height": 1080, "layers": 5}],
                          "expressions": 2})
    assert secs[1]["needs"] and secs[4]["needs"]
