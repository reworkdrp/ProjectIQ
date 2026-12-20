"""Productions: shots found in a film folder, what's rendered / stale / missing, and Production Control (Pro)."""
import json
import os
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from projectiq.core import productions as P


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    import projectiq.core.db as dbmod
    old = dbmod._db
    dbmod._db = dbmod.Database(tmp_path / "t.db")
    dbmod._db.set_setting("trial_started", time.time())       # trial = Pro unlocked
    yield dbmod._db
    dbmod._db = old


def _film(tmp_path):
    root = tmp_path / "My Film"
    for rel in ("Scene 1/Scene 1.blend", "Scene 2/Scene 2.blend", "Scene 10/Scene 10.blend", "Edit/Cut.drp",
                "Scene 1/Scene 1.blend1", "Scene 2/Scene 2_optimised.blend", "Scene 2/versions/Scene 2.blend",
                "Scene 1/Scene 1 - Render Boost/0001.png"):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"BLENDER")
    return root


def _info(shot, start=1, end=10, filepath="//render/shot_####", ext=".png", **kw):
    inf = {"start": start, "end": end, "fps": 24, "width": 1920, "height": 1080, "percent": 50, "filepath": filepath,
           "file_extension": ext, "use_file_extension": True, "output": {"format": "PNG", "video": False, "ext": ext}}
    inf.update(kw)
    P._db().execute("UPDATE prod_shots SET info=?, info_mtime=? WHERE id=?",
                    (json.dumps(inf), os.path.getmtime(shot["path"]), shot["id"]))


def _frames(folder: Path, names, mtime):
    folder.mkdir(parents=True, exist_ok=True)
    for n in names:
        f = folder / n
        Image.new("RGB", (64, 36), (40, 120, 200)).save(f)
        os.utime(f, (mtime, mtime))


def test_discover_finds_shots_in_film_order_and_skips_copies(tmp_path):
    root = _film(tmp_path)
    found = P.discover(str(root))
    assert [Path(f).name for f in found["shots"]] == ["Scene 1.blend", "Scene 2.blend", "Scene 10.blend"]
    assert [Path(f).name for f in found["edits"]] == ["Cut.drp"]


def test_output_paths_follow_blenders_rules():
    blend = os.path.join("C:", os.sep, "film", "s.blend") if os.name == "nt" else "/film/s.blend"
    base = os.path.dirname(blend)
    f = lambda fp, **kw: P._blender_frame_path(blend, {"filepath": fp, "file_extension": ".png",
                                                       "use_file_extension": True, **kw}, 7)
    assert f("//render/shot_####") == os.path.normpath(os.path.join(base, "render", "shot_0007.png"))
    assert f("//render/") == os.path.normpath(os.path.join(base, "render", "0007.png"))
    assert f("//out/x_##_v2") == os.path.normpath(os.path.join(base, "out", "x_07_v2.png"))
    assert f("//out/frame") == os.path.normpath(os.path.join(base, "out", "frame0007.png"))
    assert f("//out/f_####", use_file_extension=False) == os.path.normpath(os.path.join(base, "out", "f_0007"))


def test_status_rendered_stale_partial_missing(fresh_db, tmp_path):
    root = _film(tmp_path)
    pid = P.create("My Film", str(root))
    s1, s2, s3 = P.shots(pid)
    for s in (s1, s2, s3):
        _info(s)
    now = time.time()
    saved = now - 3600
    for s in (s1, s2, s3):
        os.utime(s["path"], (saved, saved))
        _info(s)
    _frames(Path(s1["path"]).parent / "render", [f"shot_{f:04d}.png" for f in range(1, 11)], now - 60)   # after save
    _frames(Path(s2["path"]).parent / "render", [f"shot_{f:04d}.png" for f in range(1, 11)], now - 7200)  # before
    _frames(Path(s3["path"]).parent / "render", [f"shot_{f:04d}.png" for f in (1, 2, 3, 4)], now - 60)
    s1, s2, s3 = P.shots(pid)
    st = [P.status(s) for s in (s1, s2, s3)]
    assert [x["status"] for x in st] == ["done", "out_of_date", "partial"]
    assert st[1]["stale"] == 10 and st[2]["missing_frames"] == list(range(5, 11))
    assert P.gap_map(st[2], s3["info"]) == list("RRRRMMMMMM")
    assert P.thumbnail(s1, st[0]) and Path(P.thumbnail(s1, st[0])).exists()
    ov = P.overview(pid)
    assert ov["done"] == 1 and ov["frames_total"] == 30 and ov["frames_ok"] == 14
    assert sorted(ov["needs"]) == sorted([s2["id"], s3["id"]])


def test_render_boost_and_queue_folders_count(fresh_db, tmp_path):
    root = _film(tmp_path)
    pid = P.create("F", str(root))
    s1 = P.shots(pid)[0]
    _info(s1, filepath="//nowhere/x_####")
    boost_dir = Path(s1["path"]).with_name("Scene 1 - Render Boost")
    _frames(boost_dir, [f"{f:04d}.png" for f in range(1, 11)], time.time())
    assert P.status(P.shots(pid)[0])["status"] == "done"


def test_forecast_render_all_quickest_first_and_deadline(fresh_db, tmp_path):
    from projectiq.core import renderqueue
    root = _film(tmp_path)
    pid = P.create("F", str(root))
    s1, s2, s3 = P.shots(pid)
    _info(s1, end=100)
    _info(s2, end=20)
    _info(s3, end=50, percent=100)          # no history: estimated from the others by pixel count
    t = time.time()
    for s, secs in ((s1, 200.0), (s2, 40.0)):   # 2 s per frame at 50 %
        j = renderqueue.add(s["path"])
        renderqueue.update(j, status="done", started_at=t - secs, finished_at=t, frames_done=100 if s is s1 else 20)
    P.update(pid, deadline=time.time() + 3600)
    fc = P.forecast(pid)
    assert fc["per_shot_seconds"][s1["id"]] == pytest.approx(200, rel=0.01)
    assert fc["per_shot_seconds"][s3["id"]] == pytest.approx(50 * 8, rel=0.01)       # 4× the pixels
    assert s3["id"] in fc["estimated"] and fc["deadline_ok"] is True
    order = [s["name"] for s in P.render_order(pid)]
    assert order == ["Scene 2", "Scene 1", "Scene 10"]
    ids = P.render_all(pid)
    assert len(ids) == 3 and [renderqueue.get(i)["file"] for i in ids] == [s2["path"], s1["path"], s3["path"]]


def test_free_plan_limits(fresh_db, tmp_path, monkeypatch):
    from projectiq.core import licensing
    monkeypatch.setattr(P, "pro", lambda: False)
    monkeypatch.setattr(licensing.License, "has", lambda self, f: f != P.PRO)
    root = tmp_path / "Big"
    for i in range(12):
        (root / f"S{i}.blend").parent.mkdir(parents=True, exist_ok=True)
        (root / f"S{i}.blend").write_bytes(b"x")
    pid = P.create("Big", str(root))
    assert len(P.shots(pid)) == P.FREE_SHOTS
    with pytest.raises(licensing.ProRequired):
        P.create("Second", str(root))
    with pytest.raises(licensing.ProRequired):
        P.forecast(pid)
    with pytest.raises(licensing.ProRequired):
        P.render_all(pid)
    assert "remaining_seconds" not in P.overview(pid)


def test_animatic_has_every_shot_and_title_cards(fresh_db, tmp_path):
    pytest.importorskip("imageio_ffmpeg")
    root = _film(tmp_path)
    pid = P.create("F", str(root))
    s1, s2, s3 = P.shots(pid)
    for s in (s1, s2, s3):
        _info(s, end=6)
    _frames(Path(s1["path"]).parent / "render", [f"shot_{f:04d}.png" for f in range(1, 7)], time.time())
    out = tmp_path / "animatic.mp4"
    r = P.animatic(pid, str(out), width=320)
    assert out.exists() and out.stat().st_size > 1000
    assert r["frames"] == 18 and r["shots_with_frames"] == 1 and r["title_cards"] == 2


def test_brief_payload_names_each_shot(fresh_db, tmp_path):
    root = _film(tmp_path)
    pid = P.create("F", str(root))
    for s in P.shots(pid):
        _info(s)
    pl = P.brief_payload(pid)
    assert [s["name"] for s in pl["shots"]] == ["Scene 1", "Scene 2", "Scene 10"]
    assert pl["shots"][0]["status"] == "Partly rendered" and pl["shots"][0]["frames"] == "1/10"   # Boost frame
    assert pl["shots"][1]["status"] == "Not rendered" and pl["shots"][1]["frames"] == "0/10"


def test_page_shows_the_film(fresh_db, tmp_path):
    from PySide6.QtWidgets import QApplication, QLabel
    QApplication.instance() or QApplication([])
    root = _film(tmp_path)
    pid = P.create("My Film", str(root))
    for s in P.shots(pid):
        _info(s)
    from projectiq.ui.pages.productions import ProductionsPage, ShotCard
    page = ProductionsPage()
    page.pid = pid
    page.reload()
    cards = page.findChildren(ShotCard)
    assert len(cards) == 3
    text = " ".join(l.text() for l in page.findChildren(QLabel))
    assert "My Film" in text and "frames ready" in text and "Film tools" in text
    assert "need rendering" in text and "NEEDS RENDERING" in text           # grouped by what each shot needs
    assert "Not rendered yet" in text                                        # plain-language status per shot
    page.close()
