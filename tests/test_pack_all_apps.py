"""Pack & share for every app, DaVinci Resolve included (open project or .drp)."""
import json
import os
import subprocess
import zipfile
from pathlib import Path

import pytest

from projectiq.core import packshare as P
from projectiq.core.runner import RunError
from projectiq.integrations.resolve import live


@pytest.fixture
def media(tmp_path):
    a, b, seq = tmp_path / "CardA", tmp_path / "B" / "CardA", tmp_path / "vfx"
    for d in (a, b, seq):
        d.mkdir(parents=True)
    (a / "clip.mov").write_bytes(b"one")
    (b / "clip.mov").write_bytes(b"other")
    for i in (1, 2, 3):
        (seq / f"shot.{i:04d}.exr").write_bytes(b"e")
    drp = tmp_path / "live.drp"
    drp.write_bytes(b"PK")
    return {"file": "My: Film", "drp": str(drp), "clips": [{"path": str(a / "clip.mov")}],
            "pool_files": [str(a / "clip.mov"), str(b / "clip.mov"), str(seq / "shot.[0001-0003].exr"),
                           str(tmp_path / "gone.wav")]}


def test_open_resolve_project_packs_everything(media, tmp_path):
    res = P.pack_resolve("resolve://", str(tmp_path / "out"), True, data=media)
    d = Path(res["folder"])
    assert (d / "My Film.drp").exists()
    clips = sorted((d / "Media").rglob("clip.mov"))
    assert {c.read_bytes() for c in clips} == {b"one", b"other"}            # same name, two folders: both kept
    assert len(list((d / "Media").rglob("*.exr"))) == 3                      # the whole image sequence
    assert [m["name"] for m in res["missing"]] == ["gone.wav"]
    assert zipfile.is_zipfile(res["zip"]) and "Relink" in res["note"]
    assert sum(c["files"] for c in res["copied"]) == 6


def test_drp_file_packs_its_media(tmp_path):
    clip = tmp_path / "a b.mov"
    clip.write_bytes(b"x")
    drp = tmp_path / "Edit.drp"
    with zipfile.ZipFile(drp, "w") as z:
        z.writestr("project.xml", f"<P><F>{clip}</F></P>")
    res = P.pack(str(drp), str(tmp_path / "out"))
    assert (Path(res["folder"]) / "Edit.drp").exists() and list((Path(res["folder"]) / "Media").rglob("a b.mov"))
    empty = tmp_path / "Empty.drp"
    with zipfile.ZipFile(empty, "w") as z:
        z.writestr("project.xml", "<P/>")
    with pytest.raises(RunError, match="open in Resolve"):
        P.pack(str(empty), str(tmp_path / "out"))


def test_no_room_is_said_before_copying(media, tmp_path, monkeypatch):
    monkeypatch.setattr(P.shutil, "disk_usage", lambda _p: type("U", (), {"free": 5})())
    with pytest.raises(RunError, match="free"):
        P.pack_resolve("resolve://", str(tmp_path / "out"), data=media)


def test_every_app_routes(monkeypatch):
    got = []
    for n in ("blender", "aftereffects", "unreal", "resolve"):
        monkeypatch.setattr(P, f"pack_{n}", lambda *a, n=n, **k: got.append(n))
    from projectiq.integrations.aftereffects import analyze_aep
    monkeypatch.setattr(analyze_aep, "analyse", lambda p: {"footage": []})
    for s in ("a.blend", "a.aep", "a.uproject", "a.drp", "resolve://"):
        P.pack(s, "out")
    assert got == ["blender", "aftereffects", "unreal", "resolve", "resolve"]
    with pytest.raises(RunError):
        P.pack("a.txt", "out")


def test_page_offers_all_four_apps(tmp_path):
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton
    QApplication.instance() or QApplication([])
    from projectiq.ui.pages.pack import OPEN_RESOLVE, PackPage
    page = PackPage()
    text = " ".join(x.text() for x in page.findChildren(QLabel))
    assert all(a in text for a in ("Blender", "After Effects", "Unreal Engine", "DaVinci Resolve"))
    assert {"Blender", "Resolve", "After Effects"} <= {b.text() for b in page.findChildren(QPushButton)}
    page.use_open("resolve")
    assert page.src.text() == OPEN_RESOLVE


# ---------------------------------------------------------------- Resolve actions run in the helper process
def test_ask_reads_the_answer_and_contains_a_crash(monkeypatch):
    monkeypatch.setattr(live, "resolve_running", lambda: True)

    def ok(cmd, **kw):
        assert kw["env"][live.HELPER_ENV] == "1"
        args = json.load(open(cmd[cmd.index("--args") + 1]))
        json.dump({"ok": True, "value": args["page"]}, open(cmd[cmd.index("--out") + 1], "w"))
    monkeypatch.setattr(subprocess, "run", ok)
    assert live.ask("page", {"page": "color"}) == "color"
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: None)               # crashed: no answer file
    with pytest.raises(live.NotConnected):
        live.ask("page", {"page": "color"})
    monkeypatch.setattr(live, "resolve_running", lambda: False)
    with pytest.raises(live.NotConnected, match="isn't open"):
        live.ask("page")


def test_free_resolve_gets_the_looks_as_luts(tmp_path, monkeypatch):
    from projectiq.core import looks as L, looks_apply as LA, nodelib

    def no(*a, **k):
        raise live.NotConnected("free version")
    monkeypatch.setattr(live, "ask", no)
    monkeypatch.setattr(LA, "output_folder", lambda _s: tmp_path)
    monkeypatch.setattr(nodelib, "resolve_lut_dir", lambda: tmp_path / "LUT")
    out = LA.resolve_timelines([L.preset_looks()[1]])
    assert os.path.exists(tmp_path / "LUT" / "ProjectIQ" / "Teal orange.cube") and "LUTs › ProjectIQ" in out[0]["note"]
