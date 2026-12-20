"""All text is set in the bundled Cormorant Garamond, every weight loads as one family, numbers are lining."""
from pathlib import Path

import pytest

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

from projectiq.ui import theme

FONTS = Path(theme.__file__).parent / "fonts"


def test_bundled_family_and_weights():
    TTFont = pytest.importorskip("fontTools.ttLib").TTFont     # build machines don't have fontTools
    files = sorted(FONTS.glob("*.ttf"))
    assert len(files) == 9 and (FONTS / "OFL-Cormorant.txt").exists()
    weights = set()
    for f in files:
        t = TTFont(f)
        assert t["name"].getDebugName(16) == "Cormorant Garamond", f.name
        weights.add(t["OS/2"].usWeightClass)
        cmap = t.getBestCmap()
        assert not cmap[ord("0")].endswith(".osf") and cmap[ord("0")] != "zero", f.name   # lining figures
    assert weights == {300, 400, 500, 600, 700}


def test_all_text_uses_it():
    app = QApplication.instance() or QApplication([])
    from projectiq.ui.app import apply_font
    apply_font(app)
    assert "Cormorant Garamond" in QFontDatabase.families()
    assert app.font().family() == "Cormorant Garamond"
    css = theme.stylesheet()
    assert 'font-family: "Cormorant Garamond"' in css
    assert "Cascadia" not in css and "Segoe" not in css
