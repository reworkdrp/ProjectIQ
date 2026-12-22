"""The Colour Assistant's engine: looks that can't break a picture, exact in every output, instant previews, a fit to
the user's footage, reference matching, suggestions, and AI picks that stay inside the library."""
import json
import time

import numpy as np
import pytest
from PIL import Image

from projectiq.core import colour_match as CM, looks as L

GREY = np.repeat(np.linspace(0, 1, 256, dtype=np.float32)[:, None], 3, 1)


def _photo(seed=0, dark=1.0, h=90, w=160):
    r = np.random.RandomState(seed)
    y, x = np.mgrid[0:h, 0:w]
    base = np.stack([.45 + .35 * np.sin(x / 23), .42 + .3 * np.cos(y / 17), .40 + .3 * np.sin((x + y) / 31)], -1)
    return (np.clip(base * dark + r.normal(0, .02, base.shape), 0, 1) * 255).astype(np.uint8)


def test_every_look_keeps_blacks_whites_and_tones_in_order():
    looks = L.preset_looks()
    assert len(looks) >= 35 and len({k["name"] for k in looks}) == len(looks)
    assert {k["category"] for k in looks} == set(L.CATEGORIES)
    for base in looks:
        for lk in (base, L.adjust(base, 1.5, .5, 1, 1, 1, 1, 1), L.adjust(base, 1, -1, -1, -1, -1, -1, 0)):
            y = L.apply(GREY, {**lk, "sat": 1.0, "toning": None})
            assert (np.diff(y, axis=0) >= -1e-5).all(), base["name"]            # never inverts or loops a tone
        y = L.apply(GREY, base)
        assert y[0].max() <= .075 and np.ptp(y[0]) < .02, base["name"]          # blacks stay black and neutral
        assert y[-1].min() > .88 and y[-1].max() <= 1, base["name"]             # whites stay (nearly) white
        mid = float(y[107] @ L.LUMA)
        assert .30 < mid < .56, (base["name"], mid)                             # no look turns the picture to mud


def test_fast_preview_is_the_exact_grade():
    img = _photo()
    for name in ("Teal & orange", "Sepia", "70s summer"):
        lk = L.adjust(next(k for k in L.preset_looks() if k["name"] == name), .8, .2, .1, .3,
                      fit={"slope": [1, 1, 1.02], "offset": [0, 0, 0], "power": [.9] * 3})
        exact = L.apply(img.astype(np.float32) / 255, lk) * 255
        assert np.abs(L.apply8(img, lk).astype(float) - exact).max() <= 1.01
    big = _photo(h=540, w=960)
    t = time.perf_counter()
    for _ in range(5):
        L.apply8(big, lk)
    assert (time.perf_counter() - t) / 5 < .25                    # follows a slider (about 20 ms on a normal PC)


def test_strength_zero_is_no_look_and_sliders_do_what_they_say():
    lk = next(k for k in L.preset_looks() if k["name"] == "Thriller")
    img = _photo().astype(np.float32) / 255
    assert np.allclose(L.apply(img, L.adjust(lk, 0)), img, atol=1e-3)
    m = L.apply(img, L.adjust(lk, 1)).mean((0, 1))
    assert L.apply(img, L.adjust(lk, 1, brightness=.5)).mean() > m.mean()
    w = L.apply(img, L.adjust(lk, 1, warmth=.8)).mean((0, 1))
    assert w[0] - w[2] > m[0] - m[2] + .03


def test_fit_lifts_a_dark_picture_but_keeps_night_night():
    assert L.fit_to([]) is None
    dark = _photo(1, .3)
    f = L.fit_to([dark])
    assert f["power"][0] < .9 and all(.94 <= s <= 1.06 for s in f["slope"])
    out = L.apply(dark.astype(np.float32) / 255, L.make_look("n", 1, 0, 1, 1) | {"fit": f})
    assert dark.mean() / 255 < out.mean() < .3


def test_match_reference_moves_towards_it():
    src = _photo(2)
    ref = np.clip(_photo(3).astype(float) * [1.15, .95, .7] * .8, 0, 255).astype(np.uint8)
    lk = L.match_look(src, ref)
    out = L.apply8(src, lk)
    before = np.abs(src.mean((0, 1)) - ref.mean((0, 1))).sum()
    assert np.abs(out.mean((0, 1)) - ref.mean((0, 1))).sum() < before * .5
    y = L.apply(GREY, {**lk, "sat": 1.0})
    assert (np.diff(y, axis=0) >= -1e-5).all()


def test_cube_and_curves_carry_the_whole_look(tmp_path):
    lk = L.adjust(next(k for k in L.preset_looks() if k["name"] == "Neon city"), 1.0, contrast=.2)
    size, rows = L.read_cube(L.write_cube(lk, str(tmp_path / "n.cube"), 17))
    g = np.linspace(0, 1, 17, dtype=np.float32)
    assert np.allclose(rows[1 + 17 * 3 + 289 * 5], L.apply(np.array([[g[1], g[3], g[5]]]), lk)[0], atol=1e-5)
    pts = L.curve_points(lk)
    assert pts["toning"] is None and len(pts["tone"]) == 3 and pts["tone"][0][0] == [0.0, 0.0]
    assert L.curve_points(L.make_look("x", 1, 0, 1, 1))["tone"] is None


def test_suggestions_follow_the_words_and_vary():
    stats = [{"brightness": .4, "contrast": .2, "saturation": .3, "warmth": 0}]
    assert "Noir" in L.suggest(stats, "dramatic black and white noir", 6)[:3]
    assert L.suggest(stats, "warm golden sunset", 6)[0] in ("Golden hour", "Honey", "Candlelight")
    assert "Thriller" in L.suggest(stats, "horror thriller", 4)
    plain = L.suggest(stats, "", 9)
    cats = {k["name"]: k["category"] for k in L.preset_looks()}
    assert len(plain) == 9 and len({cats[n] for n in plain}) >= 5


def test_ai_picks_from_the_library_and_survives_cut_off_answers():
    txt = json.dumps({"looks": [{"base": "teal and orange", "name": "Bad base"},
                                {"base": "Golden Hour", "name": "Last light", "why": "suits the sky", "strength": 9,
                                 "warmth": 5}, {"base": "noir"}]})
    got = L.parse_ai_looks(txt)
    assert [g["name"] for g in got] == ["Last light", "Noir"] and got[0]["source"] == "ai"
    y = L.apply(GREY, {**got[0], "sat": 1.0})
    assert (np.diff(y, axis=0) >= -1e-5).all() and y[-1].min() > .8        # wild numbers are reined in
    assert L.parse_ai_looks(txt[:txt.index('{"base": "noir"') + 8])[0]["name"] == "Last light"
    with pytest.raises(ValueError):
        L.parse_ai_looks('{"looks":[{"base":"nope"}]}')


def test_frames_load_once_small(tmp_path):
    p = tmp_path / "big.png"
    Image.fromarray(_photo(h=1000, w=1800)).save(p)
    f = CM.load_frames([str(p), str(tmp_path / "missing.png")], str(tmp_path))
    assert len(f) == 1 and f[0]["view"].shape[1] == 960 and f[0]["small"].shape[1] == 300
    assert f[0]["stats"]["name"] == "big.png" and Image.open(f[0]["proxy"]).size[0] == 1280


def test_page_previews_tweaks_and_picks(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from projectiq.core import looks_apply
    from projectiq.ui.pages.colour import ColourPage
    files = []
    for i in range(3):
        p = tmp_path / f"s{i}.png"
        Image.fromarray(_photo(i, .4 if i == 2 else 1)).save(p)
        files.append(str(p))
    page = ColourPage()

    def wait(cond):
        end = time.time() + 10
        while time.time() < end and not cond():
            app.processEvents()
            time.sleep(.005)
        assert cond()
    page.add(files)
    wait(lambda: page.view.after is not None and not any(c.dirty for c in page.cards))
    assert page.fit and len(page.frames) == 3 and page.grid.count() == 3
    before = page.view.after.copy()
    page.sliders["warmth"].setValue(80)
    wait(lambda: page.view.after != before)
    page._set_category("Black & white")
    wait(lambda: {c.look["category"] for c in page.cards} == {"Black & white"})
    page.cards[0].pick.setChecked(True)
    page.use_reference(files[2])
    assert page.look["source"] == "reference" and page.extra
    # what is written is exactly what is shown: the tuned looks that were ticked
    got = {}
    monkeypatch.setattr(looks_apply, "apply_looks", lambda a, p, chosen, c, **k: got.update(chosen=chosen) or [])
    page.project, page.app = files[0], "blender"
    page._apply()
    wait(lambda: "chosen" in got)
    assert [c["name"] for c in got["chosen"]] == ["Noir"] and got["chosen"][0]["fit"] == page.fit
    page._clear()
    assert not page.frames and not page.picked
