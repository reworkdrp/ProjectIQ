"""Every node, layer and effect: the store, the findings, and each app's reader against realistic stand-ins."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from projectiq.core import deep
from projectiq.core.coverage import coverage
from projectiq.core.paths import integration_script
from projectiq.integrations.resolve import nodes as rn
from projectiq.integrations.unreal import graphs

MAT = r'''Begin Object Class=/Script/Engine.Material Name="M_Rock" ExportPath="/Script/Engine.Material'/Game/M_Rock.M_Rock'"
   Begin Object Class=/Script/Engine.MaterialEditorOnlyData Name="M_RockEditorOnlyData"
   End Object
   Begin Object Class=/Script/Engine.MaterialExpressionTextureSampleParameter2D Name="MaterialExpressionTextureSampleParameter2D_0"
   End Object
   Begin Object Class=/Script/Engine.MaterialExpressionMultiply Name="MaterialExpressionMultiply_0"
   End Object
   Begin Object Class=/Script/Engine.MaterialExpressionConstant Name="MaterialExpressionConstant_3"
   End Object
   Begin Object Class=/Script/UnrealEd.MaterialGraph Name="MaterialGraph_0"
      Begin Object Class=/Script/UnrealEd.MaterialGraphNode Name="MaterialGraphNode_0"
      End Object
   End Object
   Begin Object Name="M_RockEditorOnlyData"
      BaseColor=(Expression="/Script/Engine.MaterialExpressionMultiply'MaterialExpressionMultiply_0'")
      ExpressionCollection=(Expressions=("/Script/Engine.MaterialExpressionConstant'MaterialExpressionConstant_3'","/Script/Engine.MaterialExpressionMultiply'MaterialExpressionMultiply_0'"))
   End Object
   Begin Object Name="MaterialExpressionTextureSampleParameter2D_0"
      ParameterName="Albedo"
      Texture="/Script/Engine.Texture2D'/Game/T_Rock.T_Rock'"
      MaterialExpressionEditorX=-600
   End Object
   Begin Object Name="MaterialExpressionMultiply_0"
      A=(Expression="/Script/Engine.MaterialExpressionTextureSampleParameter2D'MaterialExpressionTextureSampleParameter2D_0'")
      ConstB=0.500000
      Material="/Script/Engine.Material'M_Rock'"
   End Object
   Begin Object Name="MaterialExpressionConstant_3"
      R=0.250000
   End Object
   TwoSided=True
   EditorOnlyData="/Script/Engine.MaterialEditorOnlyData'M_RockEditorOnlyData'"
End Object
'''
BP = r'''Begin Object Class=/Script/Engine.Blueprint Name="BP_Door"
   Begin Object Class=/Script/Engine.EdGraph Name="EventGraph"
      Begin Object Class=/Script/BlueprintGraph.K2Node_Event Name="K2Node_Event_1"
      End Object
      Begin Object Class=/Script/BlueprintGraph.K2Node_CallFunction Name="K2Node_CallFunction_0"
      End Object
      Begin Object Class=/Script/BlueprintGraph.K2Node_VariableGet Name="K2Node_VariableGet_0"
      End Object
   End Object
   Begin Object Name="EventGraph"
      Begin Object Name="K2Node_Event_1"
         EventReference=(MemberParent="/Script/CoreUObject.Class'/Script/Engine.Actor'",MemberName="ReceiveTick")
         CustomProperties Pin (PinId=AA,PinName="then",Direction="EGPD_Output",PinType.PinCategory="exec",LinkedTo=(K2Node_CallFunction_0 BB,),bHidden=False,)
      End Object
      Begin Object Name="K2Node_CallFunction_0"
         FunctionReference=(MemberName="K2_SetActorRotation",bSelfContext=True)
         CustomProperties Pin (PinId=BB,PinName="execute",PinType.PinCategory="exec",LinkedTo=(K2Node_Event_1 AA,),bHidden=False,)
         CustomProperties Pin (PinId=CC,PinName="NewRotation",PinType.PinCategory="struct",DefaultValue="0, 90, 0",bHidden=False,)
      End Object
      Begin Object Name="K2Node_VariableGet_0"
         VariableReference=(MemberName="OpenAngle",bSelfContext=True)
         CustomProperties Pin (PinId=DD,PinName="OpenAngle",Direction="EGPD_Output",PinType.PinCategory="real",bHidden=False,)
      End Object
   End Object
End Object
'''


def test_unreal_material_nodes():
    t = graphs.tree_of({"group": "Materials", "name": "M_Rock", "path": "/Game/M_Rock"}, MAT)
    by = {i["name"]: i for i in t["items"]}
    assert list(by) == ["Material output", "Albedo", "Multiply", "Constant 3"]
    assert by["Material output"]["links"] == ["Base Color ← Multiply"]
    assert by["Multiply"]["links"] == ["A ← Albedo"] and ["Const B", 0.5] in by["Multiply"]["props"]
    assert by["Constant 3"]["unused"] and not by["Albedo"].get("unused")
    assert ["Texture", "T_Rock"] in by["Albedo"]["props"] and ["Two Sided", True] in t["props"]


def test_unreal_blueprint_nodes_and_findings():
    t = graphs.tree_of({"group": "Blueprints", "name": "BP_Door", "path": "/Game/BP_Door"}, BP)
    g = t["items"][0]
    by = {i["name"]: i for i in g["items"]}
    assert g["name"] == "Event Graph" and list(by) == ["Event Tick", "Set Actor Rotation", "Get Open Angle"]
    assert by["Event Tick"]["flags"] == ["runs every frame"]
    assert by["Set Actor Rotation"]["links"] == ["execute ← Event Tick"]
    assert ["New Rotation", "0, 90, 0"] in by["Set Actor Rotation"]["props"] and by["Get Open Angle"]["unused"]
    ids = {f.id for f in deep.insights("unreal", {"trees": [t]})}
    assert ids == {"ue.deep_tick", "ue.deep_unused"}


def test_unreal_runs_the_engine_and_reads_its_export(tmp_path, monkeypatch):
    fake = tmp_path / "ue.py"
    fake.write_text(f"""#!/usr/bin/env python3
import json, os
p = json.loads(os.environ["PIQ_GRAPHS"])
open(os.path.join(p["out"], "000000.t3d"), "w", encoding="utf-16").write({MAT!r})
json.dump({{"ok": True, "left": 2, "failed": ["/Game/Bad"], "assets": [
    {{"file": "000000.t3d", "path": "/Game/M_Rock", "name": "M_Rock", "group": "Materials"}}]}},
    open(os.path.join(p["out"], "result.json"), "w"))
""")
    fake.chmod(0o755)
    if sys.platform == "win32":                  # Windows can't start a .py directly
        cmd = tmp_path / "ue.cmd"
        cmd.write_text(f'@"{sys.executable}" "{fake}" %*\n')
        fake = cmd
    monkeypatch.setattr("projectiq.core.apps.unreal_cmd", lambda _p=None: str(fake))
    d = graphs.read(str(tmp_path / "My.uproject"))
    assert len(d["trees"][0]["items"]) == 4 and "1 assets" in d["notes"][0] and "2 assets" in d["notes"][1]


def test_store_is_per_project_and_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr(deep, "data_dir", lambda: tmp_path)
    d = {"trees": [{"group": "Clips", "name": "A", "items": [{"name": "n", "items": [{"name": "m"}]}]}], "notes": ["x"]}
    s = deep.save("resolve://P", d)
    assert s["items"] == 2 and s["groups"]["Clips"] == {"trees": 1, "items": 2} and s["notes"] == ["x"]
    deep.save("resolve://P", dict(d, trees=[]))
    assert deep.load("resolve://P")["trees"] == [] and len(list((tmp_path / "deep").iterdir())) == 1
    deep.remove("resolve://P")
    assert deep.load("resolve://P") is None


class _O:
    def __init__(self, **k):
        self.__dict__.update(k)


def _graph():
    return _O(GetNumNodes=lambda: 2, GetNodeLabel=lambda i: ["", "Look"][i - 1], GetLUT=lambda i: ["", "Film.cube"][i - 1],
              GetToolsInNode=lambda i: [None, ["Primary Wheels", "Noise Reduction", "OFX: Glow"]][i - 1],
              GetNodeCacheMode=lambda i: [-1, 1][i - 1])


def test_resolve_nodes_from_19_and_before():
    new = _O(GetNodeGraph=lambda layer=1: _graph())
    old = _graph()
    assert rn.node_count(new) == rn.node_count(old) == 2 and rn.node_count(_O()) == 0
    n = rn.colour_nodes(rn.graph_of(new))
    assert n[1]["name"] == "2. Look" and n[1]["props"] == [
        ["LUT", "Film.cube"], ["Tools", "Primary Wheels, Noise Reduction, OFX: Glow"], ["Node cache", "On"]]


XML = """<xmeml version="5"><sequence><media><video><track><clipitem id="1"/><transitionitem><start>90</start><end>114</end>
<alignment>center</alignment><effect><name>Cross Dissolve</name></effect></transitionitem></track></video><audio><track>
<transitionitem><start>-1</start><end>20</end><effect><name>Cross Fade 0 dB</name></effect></transitionitem></track></audio>
</media></sequence></xmeml>"""


def test_resolve_reader(tmp_path):
    def export(f, kind, sub):
        Path(f).write_text(XML)
        return True
    tool = _O(GetAttrs=lambda: {"TOOLS_Name": "Blur1", "TOOLS_RegID": "Blur", "TOOLB_PassThrough": True},
              GetInput=lambda i: 5.0, GetInputList=lambda: {
                  1: _O(GetAttrs=lambda: {"INPS_Name": "Blur Size", "INPS_ID": "XBlurSize", "INPS_DataType": "Number"}),
                  2: _O(GetAttrs=lambda: {"INPS_Name": "Input", "INPB_Connected": True},
                        GetConnectedOutput=lambda: _O(GetTool=lambda: _O(GetAttrs=lambda: {"TOOLS_Name": "MediaIn1"})))})
    item = _O(GetNodeGraph=lambda layer=1: _graph(), GetFusionCompCount=lambda: 1, GetProperty=lambda: {"Pan": 0.0, "ZoomX": 1.2},
              GetFusionCompByIndex=lambda i: _O(GetToolList=lambda sel: {1: tool}), GetClipEnabled=lambda: True)
    tl = _O(GetNodeGraph=lambda: None, Export=export)
    proj = _O(GetSetting=lambda k=None: 1 if k else {"perfRenderCacheMode": "smart", "timelineFrameRate": 24},
              GetColorGroupsList=lambda: [_O(GetName=lambda: "Night", GetPreClipNodeGraph=_graph, GetPostClipNodeGraph=lambda: None)])
    r = rn.Reader(_O(EXPORT_FCP_7_XML=3, EXPORT_NONE=0), proj)
    assert r.clip("Edit", 1, item, "A001", {"Proxy": "None", "Video Codec": "H.265"}) == 2 and r.graded
    assert r.timeline(tl, "Edit") == 2
    d = r.finish()
    assert [t["group"] for t in d["trees"]] == ["Clips", "Transitions", "Colour groups", "Proxies and cache"]
    fus = d["trees"][0]["items"][2]["items"][0]
    assert fus == {"name": "Blur1", "type": "Blur", "off": True, "props": [["Blur Size", 5.0]], "links": ["Input ← MediaIn1"]}
    assert d["trees"][1]["items"][0]["name"] == "Cross Dissolve" and ["Length in frames", 24] in d["trees"][1]["items"][0]["props"]
    assert d["trees"][3]["props"] == [["perfRenderCacheMode", "smart"]]
    assert {f.id for f in deep.insights("resolve", d)} == {"rv.deep_nr"}


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js to run the script")
def test_ae_script_reads_every_layer_and_effect(tmp_path):
    out = tmp_path / "x.json"
    subprocess.run(["node", str(Path(__file__).parent / "ae_fake.js"),
                    str(integration_script("aftereffects", "ProjectIQ_Export.jsx")), str(out)], check=True)
    from projectiq.integrations.aftereffects.analyze_aep import analyse
    d = analyse(str(out))["deep"]
    a, b = d["trees"][0]["items"]
    assert ["Blend mode", "Multiply"] in a["props"] and ["Track matte", "Alpha from 2. A001.mov"] in a["props"]
    assert ["Transform > Position", "960, 540.556"] in a["props"]
    assert b["off"] and not any(k == "Blend mode" for k, _v in b["props"])
    assert b["items"][0]["props"][0] == ["Blurriness", "42.123  ·  3 keyframes"]
    assert b["items"][1]["off"] and b["items"][1]["flags"] == ["expression error"]
    assert {f.id for f in deep.insights("aftereffects", d)} == {"ae.deep_experr", "ae.deep_offfx"}


def _chunk(cid: bytes, data: bytes) -> bytes:
    return cid + len(data).to_bytes(4, "big") + data + b"\0" * (len(data) & 1)


def test_aep_file_layers_without_after_effects(tmp_path):
    def lst(kind, *kids):
        return _chunk(b"LIST", kind + b"".join(kids))
    name = lambda s: _chunk(b"tdmn", s.encode().ljust(40, b"\0"))
    wrap = lambda cid, s: _chunk(cid, _chunk(b"Utf8", s.encode()))
    dbl = __import__("struct").pack
    prop = lst(b"tdbs", _chunk(b"tdb4", b"\xdb\x99\0\x01" + b"\0" * 120), _chunk(b"cdat", dbl(">d", 2.0)))
    keyed = lst(b"tdbs", _chunk(b"tdb4", b"\xdb\x99\0\x01" + b"\0" * 120),
                lst(b"list", _chunk(b"lhd3", b"\0" * 10 + b"\0\x05" + b"\0" * 40)), _chunk(b"Utf8", b"wiggle(1,2)"))
    pard = lambda title, kind: _chunk(b"pard", b"\0" * 14 + bytes([0, kind]) + title.encode().ljust(32, b"\0") + b"\0" * 100)
    fx = lst(b"sspc", wrap(b"fnam", "Blur"), lst(b"parT", name("X Blur-0001"), pard("Amount", 10), name("X Blur-0002"),
             pard("Mode", 7), wrap(b"pdnm", "Fast|Best"), name("X Blur-0003"), pard("Edges", 4)),
             lst(b"tdgp", _chunk(b"tdsb", b"\0\0\0\0"), name("X Blur-0001"), keyed, name("X Blur-0002"), prop))

    def ldta(lid, parent, kind, sw):
        b = bytearray(160)
        b[0:4] = lid.to_bytes(4, "big")
        b[5] = 2
        b[12:36] = dbl(">iIiIiI", 0, 100, 0, 100, 400, 100)
        b[37:40] = bytes(sw)
        b[131], b[132:136] = kind, parent.to_bytes(4, "big")
        return _chunk(b"ldta", bytes(b))
    layers = lst(b"Layr", ldta(7, 9, 3, (0, 4, 7)), _chunk(b"Utf8", b"Title"), lst(b"tdgp", name("ADBE Effect Parade"),
                 lst(b"tdgp", name("X Blur"), fx))) + lst(b"Layr", ldta(9, 0, 0, (0, 128, 6)), _chunk(b"Utf8", b"Ctrl"))
    idta = _chunk(b"idta", b"\0\x04" + b"\0" * 14 + (1).to_bytes(4, "big") + b"\0" * 64)
    body = b"Egg!" + lst(b"Fold", lst(b"Item", idta, _chunk(b"Utf8", b"Main"), layers))
    f = tmp_path / "p.aep"
    f.write_bytes(b"RIFX" + len(body).to_bytes(4, "big") + body)
    from projectiq.integrations.aftereffects.analyze_aep import analyse
    d = analyse(str(f))["deep"]
    a, b = d["trees"][0]["items"]
    assert a["name"] == "1. Title" and a["type"] == "Text layer" and a["props"][0] == ["Parent", "2. Ctrl"]
    assert ["Out", "4 s"] in a["props"] and ["3D layer", True] in a["props"]
    assert a["items"][0] == {"name": "Blur", "type": "X Blur", "kind": "effect", "off": True, "props": [
        ["Amount", "5 keyframes  ·  expression: wiggle(1,2)"], ["Mode", "Best"], ["Edges", "Default"]]}
    assert b["type"] == "Null layer" and b["off"]


def test_nothing_says_nodes_cannot_be_read_any_more():
    c = json.dumps(coverage("resolve", {"source": "live", "deep_read": True}))
    assert "does not expose" not in c and "on/off" in c


def test_browser(qtbot_or_app=None):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from projectiq.ui.deep_view import DeepBrowser
    items = [{"name": f"Node {i}", "type": "Mix", "props": [["Factor", i]], "links": ["A ← B"]} for i in range(3000)]
    w = DeepBrowser("blender")
    w.set_data({"trees": [{"group": "Materials", "name": "Skin", "items": items + [{"name": "Lost", "unused": True}]}],
                "notes": ["A note"]})
    app.processEvents()
    assert w.tree.topLevelItemCount() == 1
    w.search.setText("factor 2999")
    w.apply_filter()
    assert w.hits == 1
    w.search.setText("")
    w.only.setCurrentIndex(1)
    w.apply_filter()
    assert w.hits == 1
    w.deleteLater()
