"""Colour consistency, palettes."""
from PIL import Image

from projectiq.core import colour_match as CM
from projectiq.core import palette as P


def _img(tmp_path, name, rgb):
    p = tmp_path / name
    Image.new("RGB", (64, 64), rgb).save(p)
    return str(p)


def test_consistency_flags_the_odd_shot(tmp_path):
    frames = [CM.frame_stats(_img(tmp_path, f"s{i}.png", (120, 110, 100))) for i in range(4)]
    frames.append(CM.frame_stats(_img(tmp_path, "warm.png", (170, 110, 60))))
    res = CM.consistency(frames)
    assert res["outliers"] == ["warm.png"]
    warm = next(f for f in res["frames"] if f["name"] == "warm.png")
    assert any("warmer" in n["text"] and "cooler" in n["text"] for n in warm["notes"])
    assert 0 <= res["score"] < 100


def test_consistency_all_matching(tmp_path):
    frames = [CM.frame_stats(_img(tmp_path, f"s{i}.png", (90, 100, 110))) for i in range(3)]
    res = CM.consistency(frames)
    assert res["score"] == 100 and res["outliers"] == []


def test_palette_exports(tmp_path):
    im = Image.new("RGB", (100, 100), (20, 40, 60))
    for x in range(50):
        for y in range(100):
            im.putpixel((x, y), (240, 170, 60))
    src = tmp_path / "p.png"
    im.save(src)
    cols = P.extract(str(src), 4)
    hexes = {c["hex"] for c in cols}
    assert "#F0AA3C" in hexes and "#14283C" in hexes
    assert P.mood(cols)["feel"]
    assert P.write_ase(cols, str(tmp_path / "a.ase")) and (tmp_path / "a.ase").read_bytes()[:4] == b"ASEF"
    assert "GIMP Palette" in open(P.write_gpl(cols, str(tmp_path / "a.gpl"))).read()
    assert P.write_png(cols, str(tmp_path / "a.png"))
