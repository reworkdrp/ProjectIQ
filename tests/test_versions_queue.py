"""Version backups, render queue, pack & share, scene enhance rules."""
import os
import time

import pytest

from projectiq.core import licensing, packshare, renderqueue as RQ, scene_enhance as SE, versions as V


@pytest.fixture
def free(monkeypatch):
    monkeypatch.setattr(licensing.License, "plan", property(lambda self: "free"))


def test_snapshot_restore_and_prune(tmp_path, monkeypatch, free):
    monkeypatch.setattr(V, "root", lambda: (tmp_path / "vers").mkdir(exist_ok=True) or tmp_path / "vers")
    proj = tmp_path / "shot.blend"
    proj.write_bytes(b"BLENDER-v1")
    a = V.snapshot(str(proj))
    assert a and os.path.exists(a)
    assert V.snapshot(str(proj)) is None                   # same save twice → one version
    for i in range(V.FREE_KEEP + 3):
        proj.write_bytes(b"BLENDER-v%d" % (i + 2))
        t = time.time() + (i + 1) * 60
        os.utime(proj, (t, t))
        V.snapshot(str(proj))
    vs = V.list_versions(str(proj))
    assert len(vs) == V.FREE_KEEP                          # Free keeps the last 10
    assert V.tracked_projects()[0]["path"] == str(proj)
    copy = V.restore_copy(vs[-1]["file"], str(proj))
    assert "restored" in copy and os.path.exists(copy)
    oldest = open(vs[-1]["file"], "rb").read()
    current = proj.read_bytes()
    V.restore_replace(vs[-1]["file"], str(proj))          # oldest version: may be pruned by the backup, still works
    assert proj.read_bytes() == oldest
    assert any(open(v["file"], "rb").read() == current for v in V.list_versions(str(proj)))
    with pytest.raises(licensing.ProRequired):
        V.set_label(vs[0]["file"], "final")


def test_render_queue_free_limit_and_commands(tmp_path, free):
    for j in RQ.jobs():
        RQ.remove(j["id"])
    f = tmp_path / "a.blend"
    f.write_bytes(b"BLENDER")
    ids = [RQ.add(str(f)) for _ in range(RQ.FREE_QUEUE)]
    with pytest.raises(licensing.ProRequired):
        RQ.add(str(f))
    RQ.move(ids[2], -2)
    assert [j["id"] for j in RQ.waiting()][0] == ids[2]
    cmd = RQ.build_command("blender", {**RQ.get(ids[0]), "frame_start": 10, "frame_end": 20,
                                       "output_dir": str(tmp_path / "out"), "format": "PNG"})
    assert cmd.index("-o") < cmd.index("-a") and cmd.index("-s") < cmd.index("-a") and cmd[-1] == "-a"
    assert "--disable-autoexec" in cmd and "-F" in cmd
    single = RQ.build_command("blender", {**RQ.get(ids[0]), "mode": "frame", "frame": 7})
    assert single[-2:] == ["-f", "7"]
    p = RQ.Progress({"mode": "animation"})
    p.feed("PIQ_RANGE 1 10 1")
    p.feed("Fra:1 Mem:12M")
    p.feed("Saved: '/tmp/a_0001.png'")
    p.feed("Append frame 2")
    assert (p.done, p.total, p.last_output) == (2, 10, "/tmp/a_0001.png")
    for i in ids:
        RQ.remove(i)


def test_pack_aftereffects(tmp_path):
    aep = tmp_path / "promo.aep"
    aep.write_bytes(b"RIFX")
    clip = tmp_path / "clip.mov"
    clip.write_bytes(b"x" * 100)
    res = packshare.pack_aftereffects(str(aep), [str(clip), str(tmp_path / "gone.mov")], str(tmp_path / "out"), True)
    assert os.path.exists(os.path.join(res["folder"], "promo.aep"))
    assert os.path.exists(os.path.join(res["folder"], "(Footage)", "clip.mov"))
    assert res["missing"][0]["name"] == "gone.mov" and res["zip"].endswith(".zip")
    assert os.path.exists(os.path.join(res["folder"], "PACKED WITH PROJECTIQ.txt"))


def test_scene_enhance_free_rules(free):
    SE.check_plan(SE.preset_actions("cinematic"), "cinematic")                 # a look as-is: free
    SE.check_plan([{"kind": "glow", "strength": SE.FREE_STRENGTH}], None)      # one enhancement: free
    with pytest.raises(licensing.ProRequired):
        SE.check_plan([{"kind": k, "strength": SE.FREE_STRENGTH} for k in ("glow", "vignette", "dof")], None)
    with pytest.raises(licensing.ProRequired):
        SE.check_plan([{"kind": "glow", "strength": 0.9}], None)
    with pytest.raises(licensing.ProRequired):
        SE.check_plan(SE.preset_actions("cinematic", 0.9), "cinematic")
    assert -1.5 <= SE.exposure_delta(0.1, 1.0) <= 1.5 and SE.exposure_delta(0.1, 1.0) > 0
    assert SE.exposure_delta(0.8, 1.0) < 0
    plan = SE.parse_ai_plan('```json\n{"summary": "warm", "actions": [{"kind": "glow", "strength": 3},'
                            '{"kind": "nope"}, {"kind": "color_grade", "style": "purple"}], "why": ["a"]}\n```')
    assert plan["actions"][0]["strength"] == 1.0 and len(plan["actions"]) == 2
    assert plan["actions"][1]["style"] == "neutral"
