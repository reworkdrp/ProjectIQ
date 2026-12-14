"""Render Boost: building the frame in between from Blender's motion vectors and depth."""
import numpy as np
import pytest

from projectiq.core import boost


def _frame(x0, w=64, h=32, size=10, step=4, depth_sq=2.0):
    """A bright square at x0 on a dim checker, moving `step` px/frame to the right; vectors as Blender writes them."""
    rgba = np.zeros((h, w, 4), np.float32)
    yy, xx = np.mgrid[0:h, 0:w]
    rgba[..., :3] = (0.1 + 0.1 * (((xx // 4) + (yy // 4)) % 2))[..., None]
    rgba[..., 3] = 1
    sq = (xx >= x0) & (xx < x0 + size) & (yy >= 10) & (yy < 10 + size)
    rgba[sq, :3] = [0.9, 0.5, 0.2]
    vec = np.zeros((h, w, 4), np.float32)
    vec[sq, 0] = -step          # X: previous − current
    vec[sq, 2] = -step          # Z: current − next
    depth = np.full((h, w), 50.0, np.float32)
    depth[sq] = depth_sq
    return {"rgba": rgba, "vec": vec, "depth": depth}, sq


def test_moving_square_lands_exactly_half_way():
    a, _ = _frame(10)
    c, _ = _frame(18)
    truth, sq = _frame(14)
    mid = boost.between(a, c)
    assert np.allclose(mid[sq], truth["rgba"][sq], atol=1e-4)              # the square, where it should be
    assert np.abs(mid - truth["rgba"]).mean() < 0.01                       # and the background around it


def test_nearer_surface_wins_where_things_cross():
    a, _ = _frame(10, depth_sq=2.0)
    c, _ = _frame(18, depth_sq=2.0)
    a["depth"][:] = np.where(a["depth"] < 10, 2.0, 50.0)
    mid = boost.between(a, c)
    assert np.allclose(mid[15, 18, :3], [0.9, 0.5, 0.2], atol=1e-4)        # square in front of the background


def test_keyframes_always_include_the_last_frame():
    assert boost.keyframes(1, 24) == [1, 3, 5, 7, 9, 11, 13, 15, 17, 19, 21, 23, 24]
    assert boost.keyframes(1, 25) == list(range(1, 26, 2))


def test_similarity_and_verdicts():
    a, _ = _frame(10)
    b, _ = _frame(14)
    assert boost.ssim(a["rgba"], a["rgba"]) == pytest.approx(1.0)
    assert boost.ssim(a["rgba"], b["rgba"]) < 0.95
    assert boost.verdict(0.99)[0] == "great" and boost.verdict(0.97)[0] == "ok" and boost.verdict(0.8)[0] == "poor"
    assert boost.psnr(a["rgba"], a["rgba"]) == 99.0


def test_exr_round_trip_and_comparison_image(tmp_path):
    pytest.importorskip("OpenEXR")
    a, _ = _frame(10)
    p = tmp_path / "x.exr"
    boost.write_exr(str(p), a["rgba"])
    ch = boost.read_exr(str(p))
    back = np.stack([ch[c] for c in "RGBA"], -1)
    assert np.allclose(back, a["rgba"])
    out = boost.comparison_png(a["rgba"], a["rgba"], str(tmp_path / "c.png"))
    from PIL import Image
    assert Image.open(out).size == (64 * 3, 32)


def test_page_shows_check_result(qtbot_free_app, tmp_path):
    from projectiq.ui.pages.boost import BoostPage
    a, _ = _frame(10)
    prev = boost.comparison_png(a["rgba"], a["rgba"], str(tmp_path / "c.png"))
    page = BoostPage()
    page.set_path(str(tmp_path / "shot.blend"))
    page._checked({"score": 0.991, "level": "great", "verdict": boost.verdict(0.991)[1], "preview": prev,
                   "worst_frame": 12, "points": [{"frame": 2, "ssim": 0.995, "psnr": 37}], "saving": 0.44,
                   "keyframes": 13, "frames": 24, "extra_pass": False, "info": {}})
    from PySide6.QtWidgets import QLabel
    texts = " ".join(l.text() for l in page.findChildren(QLabel))
    assert "99.1% match" in texts and "about 44% less render time" in texts and "13 of 24" in texts
    page.close()


@pytest.fixture
def qtbot_free_app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])
