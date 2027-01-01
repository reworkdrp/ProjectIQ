"""Design tokens + Qt stylesheet: liquid glass, dark by default (light mode optional)."""
from __future__ import annotations

import sys

# Vibrant palettes: (primary, secondary, tertiary, rim). Used for accents, gradients and the glass tints.
GRADIENTS = {
    "Gold": ("#E9A84F", "#F6C97F", "#C77A2E", "#FFD999"),
    "Volt": ("#C8F23A", "#4FE3C1", "#3A8DFF", "#E8FF8A"),
    "Aurora": ("#7C5CFF", "#FF4FD8", "#FF9A3D", "#3FC8FF"),
    "Lagoon": ("#2F7BFF", "#16C2E0", "#2FE0A8", "#9A7BFF"),
    "Ember": ("#FF4D6D", "#FF8A3D", "#FFC93D", "#FF6BD6"),
    "Orchid": ("#A24BFF", "#FF5CAA", "#6B7CFF", "#43D9F2"),
    "Citrus": ("#1FC97B", "#A6D81F", "#FFA23D", "#2DB7F2"),
}
DEFAULT_ACCENT = "Gold"
DEFAULT_MODE = "dark"
ACCENTS = {k: v[0] for k, v in GRADIENTS.items()}

# Colour tokens per appearance mode. "M" tokens describe the glass material.
MODES = {
    "light": {
        "C": {"bg": "#EEF0F5", "bg2": "#E3E6EE", "sidebar": "#F6F7FA", "surface": "#FFFFFF", "surface2": "#F4F5F8",
              "surface3": "#E9EBF0", "border": "#E2E4EA", "border2": "#D3D6DE", "text": "#16171D",
              "text2": "#525563", "text3": "#8A8D9A", "critical": "#E5484D", "warning": "#D98614",
              "info": "#2F80ED", "good": "#18A566", "high": "#E8693A"},
        "M": {"glass": "rgba(255,255,255,0.66)", "glass_hover": "rgba(255,255,255,0.78)",
              "inset": "rgba(255,255,255,0.50)", "inset_edge": "rgba(22,24,40,0.07)",
              "edge": "rgba(22,24,40,0.085)", "edge_top": "rgba(255,255,255,0.98)",
              "sidebar": "rgba(255,255,255,0.42)", "hover": "rgba(255,255,255,0.65)",
              "btn": "rgba(255,255,255,0.70)", "btn_hover": "rgba(255,255,255,0.95)", "btn_press": "rgba(255,255,255,0.5)",
              "btn_edge": "rgba(22,24,40,0.11)", "input": "rgba(255,255,255,0.90)", "track": "rgba(22,24,40,0.07)",
              "scroll": "rgba(22,24,40,0.18)", "scroll_hover": "rgba(22,24,40,0.30)", "line": "rgba(22,24,40,0.06)",
              "popup": "#FFFFFF", "shadow": 0.13, "ring_track": (22, 24, 40, 22), "ring_shadow": (22, 24, 40, 30),
              "glow": 0.30},
    },
    "dark": {
        # near-black, with panels of smoked glass over light streaks; text slightly warm
        "C": {"bg": "#060708", "bg2": "#020303", "sidebar": "#08090A", "surface": "#0F1112", "surface2": "#15181A",
              "surface3": "#1E2225", "border": "#1C2022", "border2": "#2A3033", "text": "#FBF6EE",
              "text2": "#DAD3C8", "text3": "#ABA396", "critical": "#FF5A68", "warning": "#FFB547",
              "info": "#5AB8FF", "good": "#9BE15D", "high": "#FF8A5B"},
        "M": {"glass": "rgba(11,11,12,0.76)", "glass_hover": "rgba(20,19,19,0.86)",
              "inset": "rgba(255,255,255,0.025)", "inset_edge": "rgba(255,255,255,0.07)",
              "edge": "rgba(255,255,255,0.085)", "edge_top": "rgba(255,255,255,0.14)",
              "sidebar": "rgba(6,6,6,0.84)", "hover": "rgba(255,255,255,0.05)",
              "btn": "rgba(18,21,22,0.85)", "btn_hover": "rgba(32,36,38,0.92)", "btn_press": "rgba(12,14,15,0.9)",
              "btn_edge": "rgba(255,255,255,0.13)", "input": "rgba(4,5,6,0.86)", "track": "rgba(255,255,255,0.07)",
              "scroll": "rgba(255,255,255,0.12)", "scroll_hover": "rgba(255,255,255,0.22)", "line": "rgba(255,255,255,0.05)",
              "popup": "#111315", "shadow": 0.45, "ring_track": (255, 255, 255, 16), "ring_shadow": (0, 0, 0, 90),
              "glow": 0.30},
    },
}

C: dict = {}
M: dict = {}
SEV_COLORS: dict = {}
LEVEL_COLORS: dict = {}
MODE = DEFAULT_MODE
APP_COLORS = {"blender": "#E87D0D", "resolve": "#3D8FE0", "aftereffects": "#7E7EF2", "unreal": "#9AA3B5"}
APP_LABELS = {"blender": "Blender", "resolve": "DaVinci Resolve", "aftereffects": "After Effects",
              "unreal": "Unreal Engine"}


CHOICES = {"light": "Light", "dark": "Dark", "system": "Match Windows"}


def mode_name(name: str | None) -> str:
    return name if name in MODES else DEFAULT_MODE


def choice_name(name: str | None) -> str:
    """The saved appearance choice: light, dark or system (follow Windows)."""
    return name if name in CHOICES else DEFAULT_MODE


def resolve(choice: str | None) -> str:
    """light / dark to actually use for a saved choice; 'system' follows Windows' app mode."""
    choice = choice_name(choice)
    if choice != "system":
        return choice
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication
        if QGuiApplication.instance() is not None:
            scheme = QGuiApplication.styleHints().colorScheme()
            if scheme == Qt.ColorScheme.Dark:
                return "dark"
            if scheme == Qt.ColorScheme.Light:
                return "light"
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                return "light" if winreg.QueryValueEx(k, "AppsUseLightTheme")[0] else "dark"
        except OSError:
            pass
    return DEFAULT_MODE


def set_mode(name: str | None) -> None:
    """Switch light/dark. Updates the shared colour dicts in place so existing references stay valid."""
    global MODE
    MODE = mode_name(name)
    C.update(MODES[MODE]["C"])
    M.clear()
    M.update(MODES[MODE]["M"])
    SEV_COLORS.update({"critical": C["critical"], "warning": C["warning"], "info": C["info"], "good": C["good"]})
    LEVEL_COLORS.update({"critical": C["critical"], "high": C["high"], "medium": C["warning"], "low": C["info"],
                         "info": C["text3"]})
    if "set_accent" in globals():                      # the accent's depth depends on light / dark
        set_accent(_ACCENT[0])


C.update({"accent": GRADIENTS[DEFAULT_ACCENT][0], "accent2": GRADIENTS[DEFAULT_ACCENT][1],
          "accent3": GRADIENTS[DEFAULT_ACCENT][2], "rim": GRADIENTS[DEFAULT_ACCENT][3]})
set_mode(DEFAULT_MODE)

FONT = "Segoe UI Variable Text" if sys.platform == "win32" else ".AppleSystemUIFont" if sys.platform == "darwin" \
    else "Inter"
FONT_FALLBACK = "Segoe UI"
MONO = "Cascadia Mono" if sys.platform == "win32" else "SF Mono" if sys.platform == "darwin" else "JetBrains Mono"
MONO_STACK = f'"{MONO}", "Cascadia Code", Consolas, Menlo, "JetBrains Mono", monospace'
# heading faces, all bundled (OFL) and upright: family → (scale against Geist, what it's like)
DISPLAY_FONTS = {"Geist": (1.0, "Clean and precise"), "Italiana": (1.14, "Elegant, thin and tall"), "Space Grotesk": (1.0, "Technical"),
                 "Outfit": (1.05, "Simple and round")}
DISPLAY = "Geist"


FONT_SCALE = 1.0      # every text size is multiplied by this


def load_fonts() -> None:
    """Register the bundled faces: Geist for all text, Geist Mono for small labels, and the heading faces. Call once, after QApplication exists, before
    the stylesheet."""
    global FONT, FONT_FALLBACK, MONO, MONO_STACK
    from pathlib import Path
    from PySide6.QtGui import QFontDatabase
    for f in sorted((Path(__file__).parent / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))
    if "Geist" in QFontDatabase.families():
        FONT = FONT_FALLBACK = "Geist"
    if "Geist Mono" in QFontDatabase.families():
        MONO, MONO_STACK = "Geist Mono", '"Geist Mono", monospace'
    try:
        from ..core.db import get_db
        set_display(get_db().get_setting("appearance.heading_face", "Geist"))
    except Exception:                                      # noqa: BLE001
        set_display("Geist")


def set_display(name: str) -> None:
    """The heading face (Settings › Appearance)."""
    global DISPLAY
    from PySide6.QtGui import QFontDatabase
    DISPLAY = name if name in DISPLAY_FONTS else "Geist"
    if DISPLAY not in QFontDatabase.families():
        DISPLAY = FONT


def display_px(px: float) -> int:
    """A heading size, evened out between the faces (some draw smaller)."""
    return round(px * DISPLAY_FONTS.get(DISPLAY, (1.0, ""))[0])


def display_weight(w: int, face: str | None = None):
    """A heading weight the face really has: Italiana comes in one, and a made-up bold looks smeared."""
    from PySide6.QtGui import QFont
    return QFont.Weight(400 if (face or DISPLAY) == "Italiana" else w)


def _scale_css(css: str) -> str:
    import re
    if FONT_SCALE == 1.0:
        return css
    return re.sub(r"font-size:\s*(\d+(?:\.\d+)?)px",
                  lambda m: f"font-size: {round(float(m.group(1)) * FONT_SCALE)}px", css)


def title_html(text: str) -> str:
    """A page title in the house style: light, with the last word bold."""
    import html
    words = text.split(" ")
    head, last = " ".join(words[:-1]), words[-1]
    face = f"font-family:'{DISPLAY}'; font-weight:{int(display_weight(500))};"
    return (f'<span style="{face}">' + html.escape(head) + (" " if head else "") +
            f'<span style="font-weight:{int(display_weight(600))};">{html.escape(last)}</span></span>')


def on(color: str) -> str:
    """Readable text on a solid colour: near-black on bright accents (lime), white on deep ones."""
    h = color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return "#07080A" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.55 else "#FFFFFF"


def accent_name(name: str | None) -> str:
    """Older versions stored solid accents (Iris, Teal…); map anything unknown to the default palette."""
    return name if name in GRADIENTS else DEFAULT_ACCENT


def _deepen(hex_color: str, f: float) -> str:
    h = hex_color.lstrip("#")
    return "#" + "".join(f"{int(int(h[i:i + 2], 16) * f):02X}" for i in (0, 2, 4))


_ACCENT = [DEFAULT_ACCENT]


def set_accent(name: str) -> None:
    _ACCENT[0] = accent_name(name)
    g = GRADIENTS[accent_name(name)]
    C["accent"], C["accent2"], C["accent3"], C["rim"] = g[0], g[1], g[2], g[3]
    if MODE == "light" and on(g[0]) != "#FFFFFF":        # a bright accent (lime) needs more depth on white
        C["accent"], C["rim"] = _deepen(g[0], 0.62), _deepen(g[0], 0.72)
    try:
        from . import liquid
        liquid.set_palette(accent_name(name))
    except Exception:  # liquid rendering is optional (e.g. numpy missing in a dev setup)
        pass


def grad(alpha: float = 1.0, horizontal: bool = True) -> str:
    """Qt stylesheet gradient across the current palette."""
    x2, y2 = ("1", "0") if horizontal else ("0", "1")
    return (f"qlineargradient(x1:0, y1:0, x2:{x2}, y2:{y2}, stop:0 {rgba(C['accent'], alpha)}, "
            f"stop:0.55 {rgba(C['accent2'], alpha)}, stop:1 {rgba(C['accent3'], alpha)})")


def health_color(h: int | None) -> str:
    if h is None:
        return C["text3"]
    return C["good"] if h >= 80 else C["warning"] if h >= 55 else C["critical"]


def rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"


# Clear glass: panels are mostly transparent, defined by light edges rather than fills.
def stylesheet() -> str:
    return _scale_css(_stylesheet())


def _stylesheet() -> str:
    a = C["accent"]
    b = C["accent2"]
    m = M
    on_accent = on(a)
    from .fx import warm
    lt, _mid, _dp = warm(a)
    deep = _deepen(a, 0.90)
    w6 = int(display_weight(600))
    tight = -1.4 if w6 > 400 else 0
    return f"""
* {{ font-family: "{FONT}", "{FONT_FALLBACK}", sans-serif; color: {C['text']}; outline: 0; }}
QMainWindow, QWidget#Root {{ background: {C['bg']}; }}
QWidget {{ background: transparent; font-size: 13px; }}
QToolTip {{ background: {m['popup']}; color: {C['text']}; border: 1px solid {C['border2']};
            padding: 6px 9px; border-radius: 8px; }}

/* ---------- sidebar: floating glass ---------- */
QFrame#Sidebar {{ background: {m['sidebar']}; border-right: 1px solid {m['edge']}; }}
QLabel#Brand {{ font-family: "{DISPLAY}"; font-size: {display_px(18)}px; font-weight: {w6}; letter-spacing: 0.2px; }}
QLabel#BrandSub {{ color: {C['text3']}; font-size: 10px; font-family: {MONO_STACK}; letter-spacing: 0.3px; }}
QPushButton#NavButton {{ text-align: left; padding: 7px 12px; border-radius: 8px; border: 1px solid transparent;
    background: transparent; color: {C['text2']}; font-size: 13px; font-weight: 500; }}
QPushButton#NavButton:hover {{ background: {m['hover']}; color: {C['text']}; }}
QPushButton#NavButton:checked {{ color: {C['text']}; font-weight: 600; background: transparent; }}
QPushButton#NavButton:checked:hover {{ background: transparent; }}
QPushButton#NavButton[static="true"]:checked {{ color: {C['text']}; font-weight: 600; border: 1px solid {rgba(a, 0.35)};
    background: {rgba(a, 0.08)}; }}
QLabel#SectionLabel {{ color: {C['text3']}; font-size: 10px; font-family: {MONO_STACK}; letter-spacing: 0.6px;
    padding: 0 12px; }}
QLabel#ProTag {{ color: {on_accent}; font-size: 9px; font-weight: 800; letter-spacing: 1px; padding: 2px 7px;
    border-radius: 9px; background: {a}; }}
QLabel#Eyebrow {{ font-size: 10px; font-weight: 700; color: {C['accent']}; letter-spacing: 3.2px; padding: 0; }}

/* ---------- typography ---------- */
QLabel#H1 {{ font-family: "{DISPLAY}"; font-size: {display_px(28)}px; font-weight: {w6}; letter-spacing: 0px; }}
QLabel#PageTitle {{ font-family: "{DISPLAY}"; font-size: {display_px(46)}px; font-weight: {w6}; letter-spacing: {tight}px; }}
QLabel#Display {{ font-size: 38px; font-weight: 600; letter-spacing: -1.2px; }}
QLabel#H2 {{ font-family: "{DISPLAY}"; font-size: {display_px(18)}px; font-weight: {w6}; }}
QLabel#H3 {{ font-size: 13px; font-weight: 600; }}
QLabel#Muted {{ color: {C['text2']}; }}
QLabel#Faint {{ color: {C['text3']}; font-size: 12px; }}
QLabel#Mono {{ font-family: {MONO_STACK}; color: {C['text2']}; font-size: 12px; }}
QLabel#StatValue {{ font-family: "{DISPLAY}"; font-size: {display_px(29)}px; font-weight: {w6}; letter-spacing: 0px; }}
QLabel#StatLabel {{ color: {C['text3']}; font-size: 10px; font-family: {MONO_STACK}; letter-spacing: 0.8px; }}

/* ---------- surfaces: liquid glass ---------- */
QFrame#Card {{ background: {m['glass']}; border: 1px solid {m['edge']}; border-top-color: {m['edge_top']};
    border-radius: 16px; }}
QFrame#Card[hover="true"]:hover {{ background: {m['glass_hover']}; border-color: {rgba(a, 0.45)}; }}
QFrame#Inset {{ background: {m['inset']}; border: 1px solid {m['inset_edge']}; border-top-color: {m['edge_top']};
    border-radius: 9px; }}
QFrame#Divider {{ background: {m['edge']}; max-height: 1px; min-height: 1px; }}
QFrame#DropZone {{ background: {m['glass']}; border: 1px dashed {C['border2']}; border-radius: 12px; }}
QFrame#DropZone[active="true"] {{ border-color: {a}; background: {rgba(a, 0.10)}; }}

/* ---------- buttons: glass capsules ---------- */
QPushButton {{ background: {m['btn']}; border: 1px solid {m['btn_edge']}; border-top-color: {m['edge_top']};
    border-radius: 16px; padding: 7px 16px; font-weight: 500; }}
QPushButton:hover {{ background: {m['btn_hover']}; }}
QPushButton:pressed {{ background: {m['btn_press']}; }}
QPushButton:disabled {{ color: {C['text3']}; background: {m['inset']}; border-color: {m['inset_edge']}; }}
QPushButton#Primary {{ background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 {lt.name()}, stop:1 {deep});
    border: 1px solid {deep}; border-top-color: {lt.name()}; color: {on_accent}; font-weight: 600;
    border-radius: 16px; padding: 7px 18px; }}
QPushButton#Primary:hover {{ background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 {lt.lighter(108).name()}, stop:1 {a});
    border-color: {lt.name()}; }}
QPushButton#Primary:pressed {{ background: {rgba(a, 0.78)}; }}
QPushButton#Primary:disabled {{ background: {rgba(a, 0.30)}; border-color: transparent; color: {rgba(on_accent, 0.6)}; }}
QPushButton#PlusAdd {{ background: transparent; border: 1px solid {C['accent']}; border-radius: 8px; padding: 0; }}
QPushButton#PlusAdd:hover {{ background: {m['hover']}; }}
QPushButton#Ghost {{ background: transparent; border: 1px solid transparent; color: {C['text2']}; }}
QPushButton#Ghost:hover {{ background: {m['hover']}; color: {C['text']}; }}
QPushButton#Chip {{ background: {m['inset']}; border: 1px solid {m['btn_edge']}; border-radius: 13px;
    padding: 4px 12px; color: {C['text2']}; font-size: 12px; }}
QPushButton#Chip:hover {{ color: {C['text']}; background: {m['btn_hover']}; }}
QPushButton#Chip:checked {{ background: {rgba(a, 0.18)}; border-color: {rgba(a, 0.7)}; color: {C['text']}; }}
QPushButton#ListItem {{ text-align: left; background: transparent; border: none; border-radius: 7px;
    padding: 6px 10px; color: {C['text2']}; }}
QPushButton#ListItem:hover {{ background: {m['hover']}; color: {C['text']}; }}
QPushButton#ListItem:checked {{ background: {rgba(a, 0.16)}; color: {C['text']}; }}

/* ---------- inputs ---------- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {{ background: {m['input']};
    border: 1px solid {m['btn_edge']}; border-radius: 10px; padding: 7px 11px;
    selection-background-color: {rgba(a, 0.35)}; }}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {rgba(a, 0.85)}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{ background: {m['popup']}; border: 1px solid {C['border2']};
    selection-background-color: {rgba(a, 0.18)}; selection-color: {C['text']}; padding: 4px; border-radius: 10px; }}
QSlider {{ background: transparent; min-height: 20px; }}
QSlider::groove:horizontal {{ height: 4px; border-radius: 2px; background: {C['border2']}; }}
QSlider::handle:horizontal {{ width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: {a};
    border: none; }}
QSlider::handle:horizontal:hover {{ background: {C['text']}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {C['border2']};
    background: {m['input']}; }}
QCheckBox::indicator:checked {{ background: {a}; border-color: {a}; image: url(:/check.svg); }}
QCheckBox::indicator:disabled {{ border-color: {C['border']}; }}
QRadioButton::indicator {{ width: 15px; height: 15px; border-radius: 8px; border: 1px solid {C['border2']};
    background: {m['input']}; }}
QRadioButton::indicator:checked {{ border: 4px solid {a}; }}

/* ---------- progress ---------- */
QProgressBar {{ background: {m['track']}; border: none; border-radius: 4px; max-height: 8px; min-height: 8px;
    text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {a}; border-radius: 4px; }}

/* ---------- scrollbars ---------- */
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 3px; }}
QScrollBar::handle:vertical {{ background: {m['scroll']}; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {m['scroll_hover']}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 3px; }}
QScrollBar::handle:horizontal {{ background: {m['scroll']}; border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; width: 0; }}

/* ---------- tables / lists ---------- */
QTableWidget, QTreeWidget, QListWidget, QListView {{ background: transparent; border: none;
    gridline-color: {m['line']}; selection-background-color: {rgba(a, 0.16)}; selection-color: {C['text']};
    alternate-background-color: {m['inset']}; }}
QTableWidget::item, QTreeWidget::item {{ padding: 6px 4px; border-bottom: 1px solid {m['line']}; }}
QHeaderView::section {{ background: transparent; color: {C['text3']}; border: none;
    border-bottom: 1px solid {m['edge']}; padding: 7px 4px; font-size: 10px; font-family: {MONO_STACK};
    letter-spacing: 0.6px; }}
QListView::item:selected {{ background: {rgba(a, 0.16)}; border-radius: 10px; }}
QTreeWidget::item:selected {{ background: {rgba(a, 0.16)}; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {C['text2']}; padding: 8px 14px; border: none;
    border-bottom: 2px solid transparent; font-weight: 500; }}
QTabBar::tab:selected {{ color: {C['text']}; border-bottom-color: {a}; }}
QTabBar::tab:hover {{ color: {C['text']}; }}
QMenu {{ background: {m['popup']}; border: 1px solid {C['border2']}; border-radius: 12px; padding: 6px; }}
QMenu::item {{ padding: 6px 22px 6px 12px; border-radius: 7px; }}
QMenu::item:selected {{ background: {rgba(a, 0.16)}; }}
QMenu::separator {{ height: 1px; background: {C['border']}; margin: 4px 6px; }}
QSplitter::handle {{ background: {m['edge']}; }}
QMessageBox {{ background: {m['popup']}; }}
QDialog {{ background: {m['popup']}; }}
"""
