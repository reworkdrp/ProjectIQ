"""Two bundled faces: Manrope for text, Cormorant Garamond for titles and headings; clean family names, every
weight, lining numbers."""
from pathlib import Path

import pytest
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

from projectiq.ui import theme

FONTS = Path(theme.__file__).parent / "fonts"


def test_bundled_families_and_weights():
    TTFont = pytest.importorskip("fontTools.ttLib").TTFont     # build machines don't have fontTools
    assert (FONTS / "OFL-Cormorant.txt").exists() and (FONTS / "OFL-Manrope.txt").exists()
    weights = {"Cormorant Garamond": set(), "Manrope": set()}
    for f in sorted(FONTS.glob("*.ttf")):
        t = TTFont(f)
        fam = t["name"].getDebugName(16)
        assert fam in weights, f.name
        weights[fam].add(t["OS/2"].usWeightClass)
        g = t.getBestCmap()[ord("0")]
        assert not g.endswith(".osf"), f.name                                   # lining figures
    assert weights["Cormorant Garamond"] == {300, 400, 500, 600, 700}
    assert weights["Manrope"] == {400, 500, 600, 700}


def test_text_and_headings_use_their_faces():
    app = QApplication.instance() or QApplication([])
    from projectiq.ui.app import apply_font
    apply_font(app)
    fams = QFontDatabase.families()
    assert "Manrope" in fams and "Cormorant Garamond" in fams
    assert app.font().family() == "Manrope"
    css = theme.stylesheet()
    assert 'font-family: "Manrope"' in css                                     # everything by default
    for rule in ("QLabel#H1", "QLabel#H2", "QLabel#PageTitle", "QLabel#StatValue", "QLabel#Brand"):
        line = next(l for l in css.splitlines() if l.startswith(rule + " "))
        assert '"Cormorant Garamond"' in line, rule
    assert "Cascadia" not in css and "Segoe" not in css
    assert "Cormorant Garamond" in theme.title_html("Space Saver")
