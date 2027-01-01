"""The "Send to ProjectIQ" script that runs inside DaVinci Resolve (LuaJIT, like Resolve's own Lua), against a
stand-in Resolve with the same API shape, then analysed by ProjectIQ like a live Resolve project."""
import json
import time
from pathlib import Path

import pytest

lupa = pytest.importorskip("lupa")
luajit21 = pytest.importorskip("lupa.luajit21", reason="this computer's lupa has no LuaJIT (Resolve's Lua)")

from projectiq.core import analysis, helpers  # noqa: E402
from projectiq.core.paths import integration_script  # noqa: E402

MOCK = r'''
local function obj(t) return t end
local media = {
  ["C:\\Footage\\A001.mov"] = {["Video Codec"]="Apple ProRes 422 HQ", ["Resolution"]="3840x2160", ["FPS"]=24,
                               ["File Path"]=EXISTING, ["Proxy Media Path"]=""},
  ["C:\\Footage\\gone.mp4"] = {["Video Codec"]="H.265 Main10 L5.1", ["Resolution"]="3840x2160", ["FPS"]=24,
                               ["File Path"]="C:\\Footage\\gone.mp4", ["Proxy Media Path"]=""},
}
local function mpi(k) return {GetClipProperty=function(self) return media[k] end} end
local function tool(id) return {GetAttrs=function(self) return {TOOLS_RegID=id} end} end
local comp = {GetToolList=function(self, sel) return {tool("Text+"), tool("Merge"), tool("Merge")} end}
local function item(name, k, nodes, fus)
  return {GetName=function(s) return name end, GetDuration=function(s) return 48 end,
          GetFusionCompCount=function(s) return fus end, GetNumNodes=function(s) return nodes end,
          GetFusionCompByIndex=function(s, i) return comp end, GetMediaPoolItem=function(s) return mpi(k) end}
end
local tl = {GetName=function(s) return "Edit v3" end,
  GetTrackCount=function(s, kind) return kind == "video" and 2 or 1 end,
  GetSetting=function(s, k) local v = {timelineFrameRate="24", timelineResolutionWidth="3840",
                                        timelineResolutionHeight="2160"} return v[k] end,
  GetStartFrame=function(s) return 86400 end, GetEndFrame=function(s) return 87840 end,
  GetItemListInTrack=function(s, kind, t)
    if kind == "audio" then return {{}, {}} end
    if t == 1 then return {item("A001", "C:\\Footage\\A001.mov", 4, 0), item("gone", "C:\\Footage\\gone.mp4", 1, 0)} end
    return {item("Title", "C:\\Footage\\A001.mov", 1, 1)}
  end}
local proj = {GetName=function(s) return "Music Video \"Night\"" end, GetTimelineCount=function(s) return 1 end,
              GetTimelineByIndex=function(s, i) return tl end}
resolve = {GetProjectManager=function(s) return {GetCurrentProject=function(s) return proj end} end,
           GetVersionString=function(s) return "20.2.1.6" end}
'''


def _run(tmp_path, existing: Path, script_text: str | None = None):
    out = tmp_path / "live" / "resolve-project.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    text = script_text or integration_script("resolve", helpers.RESOLVE_SCRIPT).read_text(encoding="utf-8")
    text = text.replace("__PIQ_OUT__", str(out))
    lua = luajit21.LuaRuntime()
    lua.execute(MOCK.replace("EXISTING", json.dumps(str(existing)).replace("\\\\", "\\\\")))
    lua.execute(text)
    return out


def test_script_runs_in_luajit_and_writes_what_projectiq_reads(tmp_path):
    clip = tmp_path / "A001.mov"
    clip.write_bytes(b"x")
    out = _run(tmp_path, clip)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["file"] == 'Music Video "Night"' and data["via"] == "script" and data["resolve_version"] == "20.2.1.6"
    assert data["video_clips"] == 3 and data["audio_clips"] == 2 and data["video_tracks"] == 2
    assert data["fusion_comps"] == 1 and data["fusion"][0]["tools"] == {"Text+": 1, "Merge": 2}
    assert data["missing_media"] == ["C:\\Footage\\gone.mp4"]
    assert data["codecs"] == {"Apple ProRes 422 HQ": 2, "H.265 Main10 L5.1": 1}
    td = data["timeline_detail"][0]
    assert td["resolution"] == "3840x2160" and td["graded_clips"] == 1 and td["max_nodes"] == 4
    assert td["duration_frames"] == 1440 and data["video_files"] == 2
    assert isinstance(data["clips"], list) and data["clips"][0]["codec"] == "Apple ProRes 422 HQ"
    assert not out.with_name(out.name + ".part").exists()


def test_projectiq_analyses_a_project_sent_from_resolve(tmp_path, monkeypatch):
    clip = tmp_path / "A001.mov"
    clip.write_bytes(b"x")
    monkeypatch.setattr(analysis, "resolve_sent_file", lambda: tmp_path / "live" / "resolve-project.json")
    from projectiq.integrations.resolve import analyze_drp
    monkeypatch.setattr(analyze_drp, "analyse_live", lambda: None)     # no Studio / external scripting
    monkeypatch.setattr(helpers, "install_resolve", lambda: None)
    import threading
    threading.Timer(0.6, lambda: _run(tmp_path, clip)).start()         # the user runs the script in Resolve
    msgs = []
    pid, rid, report = analysis.analyse_resolve_live(lambda v, m="": msgs.append(m), wait=10)
    assert report["app"] == "resolve" and any("Send to ProjectIQ" in m for m in msgs)
    titles = " ".join(f["title"] for f in report["findings"]).lower()
    assert "missing" in titles or "offline" in titles
    assert not (tmp_path / "live" / "resolve-project.json").exists()   # used once


def test_no_answer_explains_the_menu(tmp_path, monkeypatch):
    monkeypatch.setattr(analysis, "resolve_sent_file", lambda: tmp_path / "none.json")
    from projectiq.integrations.resolve import analyze_drp
    monkeypatch.setattr(analyze_drp, "analyse_live", lambda: None)
    monkeypatch.setattr(helpers, "install_resolve", lambda: None)
    from projectiq.core.runner import RunError
    with pytest.raises(RunError, match="Workspace › Scripts › Send to ProjectIQ"):
        analysis.analyse_resolve_live(wait=0.3)


def test_install_writes_the_script_with_projectiqs_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(helpers, "resolve_fusion_dir", lambda: tmp_path / "Fusion")
    dst = Path(helpers.install_resolve())
    assert dst == tmp_path / "Fusion" / "Scripts" / "Utility" / "Send to ProjectIQ.lua"
    text = dst.read_text(encoding="utf-8")
    assert "__PIQ_OUT__" not in text and str(analysis.resolve_sent_file()) in text


def test_script_sends_every_node_and_transition(tmp_path):
    clip = tmp_path / "A001.mov"
    clip.write_bytes(b"x")
    text = integration_script("resolve", helpers.RESOLVE_SCRIPT).read_text(encoding="utf-8")
    extra = r'''
local gr = {GetNumNodes=function(s) return 2 end, GetNodeLabel=function(s, i) return i == 2 and "Look" or "" end,
  GetLUT=function(s, i) return i == 2 and "Film.cube" or "" end, GetNodeCacheMode=function(s, i) return i - 2 end,
  GetToolsInNode=function(s, i) return i == 2 and {"Noise Reduction", "OFX: Glow"} or nil end}
resolve.EXPORT_FCP_7_XML, resolve.EXPORT_NONE = 3, 0
local tl = resolve:GetProjectManager():GetCurrentProject():GetTimelineByIndex(1)
tl.Export = function(s, path) local f = io.open(path, "wb")
  f:write("<transitionitem><start>10</start><end>34</end><effect><name>A &amp; B</name></effect></transitionitem>") f:close() return true end
local get = tl.GetItemListInTrack
tl.GetItemListInTrack = function(s, k, t) local l = get(s, k, t)
  for _, x in ipairs(l) do x.GetNodeGraph = function() return gr end end return l end
'''
    d = json.loads(_run(tmp_path, clip, extra + text).read_text(encoding="utf-8"))
    assert d["color_nodes"] == 6 and d["transitions"] == 1 and d["timeline_detail"][0]["graded_clips"] == 3
    clips = [t for t in d["deep"]["trees"] if t["group"] == "Clips"]
    assert clips[0]["items"][1] == {"name": "2. Look", "type": "Colour node", "props": [
        ["LUT", "Film.cube"], ["Tools", "Noise Reduction, OFX: Glow"], ["Node cache", "Off"]]}
    tr = next(t for t in d["deep"]["trees"] if t["group"] == "Transitions")["items"][0]
    assert tr["name"] == "A & B" and ["Length in frames", 24] in tr["props"]
