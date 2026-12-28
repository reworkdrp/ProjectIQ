"""Bundled faces: Geist for text, a choice of upright heading faces; every weight there, nothing in italics."""
from pathlib import Path

import pytest
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

from projectiq.ui import theme

FONTS = Path(theme.__file__).parent / "fonts"


def _app():
    app = QApplication.instance() or QApplication([])
    from projectiq.ui.app import apply_font
    apply_font(app)
    return app


def test_bundled_families_and_licences():
    _app()
    fams = QFontDatabase.families()
    for f in (*theme.DISPLAY_FONTS, "Geist Mono"):
        assert f in fams, f
        assert len(list(FONTS.glob(f.replace(" ", "") + "-*.ttf"))) == {"Italiana": 1, "Geist Mono": 2}.get(f, 4), f
        assert (FONTS / f"OFL-{f.replace(' ', '')}.txt").exists(), f


@pytest.mark.parametrize("face", list(theme.DISPLAY_FONTS))
def test_headings_use_the_chosen_face_and_no_italics(face):
    app = _app()
    try:
        theme.set_display(face)
        css = theme.stylesheet()
        assert app.font().family() == "Geist" and 'font-family: "Geist"' in css
        for rule in ("QLabel#H1", "QLabel#H2", "QLabel#PageTitle", "QLabel#StatValue", "QLabel#Brand"):
            line = next(l for l in css.splitlines() if l.startswith(rule + " "))
            assert f'"{face}"' in line, rule
        assert "italic" not in css and "italic" not in theme.title_html("Space Saver") and face in theme.title_html("Space Saver")
    finally:
        theme.set_display("Geist")


def test_unknown_choice_falls_back():
    _app()
    theme.set_display("Comic Sans MS")
    assert theme.DISPLAY == "Geist"
