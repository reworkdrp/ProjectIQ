"""Export Check and Convert on real files with known faults: each planted fault is found, clean files are left alone,
repairs really remove the fault, and every conversion opens with the right size, length and sound."""
import subprocess

import numpy as np
import pytest
from PIL import Image

from projectiq.core import convert as CV, media as M, mediacheck as K
from projectiq.core.runner import RunError


@pytest.fixture(autouse=True)
def pro(monkeypatch):
    monkeypatch.setattr(CV, "require", lambda f: None)
    monkeypatch.setattr(K, "require", lambda f: None)


def ball(i, w=320, h=180, x=None, bg=None):
    """A textured scene with a bright ball moving smoothly."""
    y, xx = np.mgrid[0:h, 0:w]
    img = np.stack([60 + 30 * np.sin(xx / 15), 70 + 30 * np.cos(y / 12), 80 + 20 * np.sin((xx + y) / 20)], -1)
    if bg is not None:
        img[:] = bg
    cx = 40 + i * 2 if x is None else x
    img[(xx - cx) ** 2 + (y - h / 2) ** 2 < (h / 7) ** 2] = (235, 170, 120)
    return img.clip(0, 255).astype(np.uint8)


def video(path, frames, fps=24, audio="sine=frequency=440:sample_rate=48000", vol="-3dB", extra=(), pan=""):
    h, w = frames[0].shape[:2]
    d = len(frames) / fps
    cmd = [M.ffmpeg(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-"]
    if audio:
        cmd += ["-f", "lavfi", "-t", str(d), "-i", audio, "-af", f"volume={vol}{pan or ',aformat=channel_layouts=stereo'}",
                "-c:a", "aac", "-b:a", "192k"]
    cmd += ["-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", *extra, str(path)]
    subprocess.run(cmd, input=b"".join(f.tobytes() for f in frames), check=True)
    return str(path)


def titles(r):
    return " | ".join(i["title"] for i in r["issues"])


def of(r, text):
    return next((i for i in r["issues"] if text in i["title"]), None)


def frames_of(path):
    m = M.probe(path)
    raw = subprocess.run([M.ffmpeg(), "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, m.height, m.width, 3)


def test_clean_video_has_no_false_alarms(tmp_path):
    p = video(tmp_path / "ok.mp4", [ball(i) for i in range(96)], vol="7dB")
    r = K.check(p, "youtube")
    assert not [i for i in r["issues"] if i["severity"] == "critical"], titles(r)
    assert all(not of(r, t) for t in ("freez", "flash", "glitch", "flicker", "repeat", "clips", "Quiet"))
    # cuts, a fade and quick movement aren't faults
    cut = [ball(i) for i in range(30)] + [ball(i, bg=(200, 40, 40)) for i in range(30)] + \
          [(ball(30) * (1 - k / 30)).astype(np.uint8) for k in range(31)] + [ball(i * 3) for i in range(30)]
    r = K.check(video(tmp_path / "cut.mp4", cut, audio=None), "youtube")
    assert not of(r, "glitch") and not of(r, "Black flash") and not of(r, "flicker"), titles(r)


def test_planted_faults_are_found_at_the_right_time_and_repaired(tmp_path):
    f = [ball(i) for i in range(120)]
    f[40] = np.full_like(f[0], 0)                                   # one black frame
    f[70] = ball(70, bg=(240, 240, 240))                            # one stray frame
    f = [np.zeros_like(f[0])] * 24 + f + [np.zeros_like(f[0])] * 48
    p = video(tmp_path / "bad.mp4", f, vol="-20dB")
    r = K.check(p, "youtube")
    b, g = of(r, "Black flash"), of(r, "glitched")
    assert b and b["frames"] == [64] and abs(b["times"][0] - 64 / 24) < .03
    assert g and g["frames"] == [94]
    assert of(r, "Starts with 1.0 s") and of(r, "Ends with 2.0 s") and of(r, "Quiet")
    out = K.repair(r, str(tmp_path / "out"))
    r2 = K.check(out["out"], "youtube")
    assert not any(of(r2, t) for t in ("Black flash", "glitched", "Starts with", "Ends with", "Quiet", "clips")), titles(r2)
    assert abs(r2["facts"]["lufs"] + 14) < 1.5 and r2["facts"]["peak"] <= -.9
    a = frames_of(out["out"])
    want = ball(40)                                                  # the rebuilt frame sits where the ball should be
    assert abs(len(a) - (120 + 12)) <= 1 and np.abs(a[40].astype(int) - want).mean() < 8
    assert np.abs(a[41].astype(int) - ball(41)).mean() < 5           # and its neighbours are untouched


def test_freeze_stutter_flicker_and_one_sided_sound(tmp_path):
    f = [ball(i) for i in range(40)] + [ball(40)] * 40 + [ball(i) for i in range(41, 70)]
    r = K.check(video(tmp_path / "freeze.mp4", f, pan=",pan=stereo|c0=c0|c1=0*c0"), "youtube")
    z = of(r, "freezes")
    assert z and abs(z["times"][0] - 40 / 24) < .1 and of(r, "only on the left")
    fixed = K.check(K.repair(r, str(tmp_path / "o"))["out"], "youtube")
    assert not of(fixed, "only on the")
    st = [ball(i * 2) for i in range(80) for _ in range(2 if i % 4 == 3 else 1)]     # 24 → 30
    assert of(K.check(video(tmp_path / "st.mp4", st, fps=30), "youtube"), "Every 5th frame")
    fl = [np.clip(ball(20) * (1.08 if i % 2 else .94), 0, 255).astype(np.uint8) for i in range(72)]
    assert of(K.check(video(tmp_path / "fl.mp4", fl), "youtube"), "flickers")


def test_platform_shape_length_and_format(tmp_path):
    p = video(tmp_path / "w.mp4", [ball(i) for i in range(48)])
    r = K.check(p, "reels")
    assert of(r, "Wrong shape for Instagram Reels") and of(r, "Low resolution")
    p10 = video(tmp_path / "t.mp4", [ball(i) for i in range(24)], extra=("-pix_fmt", "yuv422p10le"))
    assert of(K.check(p10, "youtube"), "Won't play everywhere")
    m = M.probe(p)
    m.duration = 200
    assert any("Too long" in i["title"] for i in K.file_issues(m, "shorts"))
    assert any("Longer than advised" in i["title"] for i in K.file_issues(m, "reels"))


def test_broken_and_unfinished_files_say_so(tmp_path):
    e = tmp_path / "empty.mp4"
    e.write_bytes(b"")
    with pytest.raises(RunError, match="0 bytes"):
        K.check(str(e))
    good = video(tmp_path / "g.mp4", [ball(i) for i in range(48)], extra=("-movflags", "+faststart"))
    cut = tmp_path / "cut.mp4"
    data = open(good, "rb").read()
    cut.write_bytes(data[:len(data) // 2])
    r = K.check(str(cut))
    assert of(r, "damaged") and of(r, "cut short")
    cut.write_bytes(data.replace(b"moov", b"xxxx"))
    with pytest.raises(RunError, match="unfinished"):
        K.check(str(cut))


def seq(folder, n=30, skip=(), ext="png", first=1):
    folder.mkdir()
    for i in range(first, first + n):
        if i not in skip:
            Image.fromarray(ball(i)).save(folder / f"shot_{i:04d}.{ext}")
    return folder


def test_sequence_missing_broken_and_fireflies(tmp_path):
    d = seq(tmp_path / "it's a shot", skip=(10, 20, 21))
    data = (d / "shot_0015.png").read_bytes()
    (d / "shot_0015.png").write_bytes(data[:len(data) // 2])
    (d / "shot_0017.png").write_bytes(b"")
    r = K.check(str(d), "master")
    assert of(r, "3 missing frames")["frames"] == [10, 20, 21] and "20-21" in of(r, "missing")["text"]
    assert of(r, "broken pictures")["frames"] == [15, 17]
    out = K.repair(r, str(tmp_path / "out"))
    again = K.check(out["out"], "master")
    assert again["media"].frames == 30 and not of(again, "missing") and not of(again, "broken")
    assert np.abs(np.asarray(Image.open(f"{out['out']}/shot_0010.png")).astype(int) - ball(10)).mean() < 5
    n = ball(1).copy()
    for y, x in np.random.RandomState(0).randint(5, 170, (60, 2)):
        n[y, x] = 255
    assert K.fireflies(np.asarray(Image.fromarray(n).convert("L"))) > 30
    assert K.fireflies(np.asarray(Image.fromarray(ball(1)).convert("L"))) == 0


@pytest.mark.parametrize("fmt", list(CV.FORMATS))
def test_every_format_opens(tmp_path, fmt):
    p = video(tmp_path / "a clip.mp4", [ball(i) for i in range(48)])
    out = CV.convert(p, fmt, str(tmp_path / "out"))
    assert out["bytes"] > 0
    if fmt == "wav":
        return
    m = M.probe(out["out"])
    assert abs(m.duration - 2) < .12 and m.width == (320 if fmt != "proxy" else 320)
    if fmt in ("mp4", "prores", "dnxhr", "proxy", "mp4_small", "prores4444"):
        assert m.audio
        assert np.abs(frames_of(out["out"])[20].astype(int) - ball(20)).mean() < 7      # colours survive
    assert CV.convert(p, fmt, str(tmp_path / "out"))["out"] != out["out"]              # never overwrites


def test_sequence_to_video_keeps_colour_and_count(tmp_path):
    d = seq(tmp_path / "s", n=30, first=101)
    out = CV.convert(str(d / "shot_0110.png"), "mp4", str(tmp_path / "o"), fps=30)
    a = frames_of(out["out"])
    assert len(a) == 30 and np.abs(a[9].astype(int) - ball(110)).mean() < 5
    assert abs(M.probe(out["out"]).fps - 30) < .01


def test_target_size_is_met(tmp_path):
    rng = np.random.RandomState(1)
    p = video(tmp_path / "n.mp4", [np.clip(ball(i).astype(int) + rng.randint(-25, 25, (180, 320, 3)), 0, 255).astype(np.uint8)
                                 for i in range(120)])
    for fmt in ("mp4", "mp4_small"):
        r = CV.convert(p, fmt, str(tmp_path / "o"), target_mb=.4)
        assert .15 < r["bytes"] / 1024 ** 2 <= .4, (fmt, r)
    with pytest.raises(RunError, match="don't fit"):
        CV.convert(p, "mp4", str(tmp_path / "o"), target_mb=.02)


def test_crop_follows_the_subject(tmp_path):
    """The ball starts left, travels right, then a cut puts it on the left again."""
    f = [ball(0, 640, 360, x=80 + i * 4) for i in range(120)] + [ball(0, 640, 360, x=110, bg=(30, 60, 30)) for _ in range(60)]
    p = video(tmp_path / "f.mp4", f, audio=None)
    out = CV.convert(p, "mp4", str(tmp_path / "it's o"), shape="9:16", follow=True)
    a = frames_of(out["out"])
    assert a.shape[1:3] == (360, 202)

    def seen(i):
        g = a[i].astype(int)
        return ((g[..., 0] > 200) & (g[..., 2] < 160)).sum() / (np.pi * (360 / 7) ** 2)
    assert min(seen(i) for i in (0, 20, 60, 100, 118, 121, 125, 150, 179)) > .75, [round(seen(i), 2) for i in range(0, 180, 10)]
    centre = frames_of(CV.convert(p, "mp4", str(tmp_path / "c"), shape="9:16")["out"])
    assert ((centre[0].astype(int)[..., 0] > 200)).sum() < 500                # a centred crop would have missed it


def test_batch_goes_on_after_a_bad_file_and_pro_is_enforced(tmp_path, monkeypatch):
    p = video(tmp_path / "a.mp4", [ball(i) for i in range(12)])
    bad = tmp_path / "b.mp4"
    bad.write_bytes(b"nope")
    r = CV.batch([p, str(bad), p], fmt="gif", out_dir=str(tmp_path / "o"))
    assert [("error" in x) for x in r] == [False, True, False]

    def no(f):
        raise PermissionError(f)
    monkeypatch.setattr(CV, "require", no)
    monkeypatch.setattr(K, "require", no)
    CV.convert(p, "mp4", str(tmp_path / "o"), shape="1:1")                     # free
    for kw in ({"follow": True, "shape": "1:1"}, {"target_mb": 5}, {"loud": True}):
        with pytest.raises(PermissionError):
            CV.convert(p, "mp4", str(tmp_path / "o"), **kw)
    with pytest.raises(PermissionError):
        CV.batch([p, p], fmt="gif", out_dir=str(tmp_path / "o"))


def _wait(app, cond, s=60):
    import time
    end = time.time() + s
    while time.time() < end and not cond():
        app.processEvents()
        time.sleep(.01)
    assert cond()


def test_pages_check_fix_and_convert(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication([])
    from projectiq.ui.pages import deliver as D
    monkeypatch.setattr(D, "require_pro", lambda *a, **k: True)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    f = [ball(i) for i in range(60)]
    f[30] = np.zeros_like(f[0])
    p = video(tmp_path / "x.mp4", f)
    page = D.CheckPage()
    page.set_files([p])
    page.run()
    _wait(app, lambda: page.res is not None)
    black = of(page.res, "Black flash")
    assert page.res["counts"]["critical"] == 1
    assert np.asarray(Image.open(black["thumb"])).mean() < 8                # the bad frame itself, not its neighbour
    page.fix()
    _wait(app, lambda: page.worker is None)
    assert (tmp_path / "x fixed.mp4").exists()
    cv = D.ConvertPage()
    d = seq(tmp_path / "pics", n=12)
    cv.set_files([p] + [str(x) for x in sorted(d.iterdir())])
    assert len(cv.files) == 2                                        # the pictures of one folder are one sequence
    cv.fmt.setCurrentIndex(cv.fmt.findData("proxy"))
    assert not cv.limit.isEnabled() and cv.options()["target_mb"] is None
    cv.run()
    _wait(app, lambda: cv.worker is None)
    assert (tmp_path / "x proxy.mov").exists() and (tmp_path / "shot proxy.mov").exists()


def test_forecast_page_shows_results(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QLabel
    app = QApplication.instance() or QApplication([])
    from projectiq.core import forecast as F
    from projectiq.ui.pages.forecast import ForecastPage
    blend = tmp_path / "a.blend"
    blend.write_bytes(b"BLENDER")
    pic = tmp_path / "v.png"
    Image.fromarray(ball(1)).save(pic)
    res = {"path": str(blend), "frame_start": 1, "frame_end": 72, "frame_step": 1, "first": 9, "device": "OPTIX", "width": 2880,
           "height": 2160, "fps": 24, "memory_mb": 3900, "ram_mb": 6900, "wants_gpu": True, "persistent": False,
           "settings": {}, "when": 0,
           "tests": [{"frame": i, "prep": 3, "render": 20 + i / 4, "seconds": 23 + i / 4} for i in (1, 36, 72)]}
    res["summary"] = F.summarise(res)
    page = ForecastPage()
    page.set_path(str(blend))
    page.show_result(res)
    page.show_found({"frame": 72, "best": 1, "variants": [
        {"name": "Your settings now", "set": {}, "image": str(pic), "seconds": 41, "total": 2300, "diff": 0, "faster": 1, "verdict": "Your picture"},
        {"name": "Noise threshold 0.05", "set": {}, "image": str(pic), "seconds": 16, "total": 900, "diff": .7, "faster": 2.5,
         "verdict": "Looks the same"}]})
    app.processEvents()
    text = " ".join(x.text() for x in page.findChildren(QLabel))
    assert "2.5× faster" in text and "72 frames" in text and page.view.after is not None
