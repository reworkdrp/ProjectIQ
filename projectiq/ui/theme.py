"""Design tokens + Qt stylesheet. Charcoal surfaces, restrained accent, subtle borders."""
from __future__ import annotations

import sys

ACCENTS = {
    "Iris": "#7C7CF8",
    "Teal": "#3FB8A9",
    "Amber": "#E0A64B",
    "Rose": "#E2738C",
    "Sky": "#5AA6E8",
}

C = {
    "bg": "#0E0F11",          # window
    "sidebar": "#111215",
    "surface": "#16171A",     # panels
    "surface2": "#1B1C20",    # raised / hover
    "surface3": "#222328",
    "border": "#25262C",
    "border2": "#2E2F36",
    "text": "#E8E8EC",
    "text2": "#A3A4AD",
    "text3": "#6E7079",
    "critical": "#E5484D",
    "warning": "#E0A64B",
    "info": "#5AA6E8",
    "good": "#46A758",
    "accent": ACCENTS["Iris"],
}
APP_COLORS = {"blender": "#E87D0D", "resolve": "#5AA6E8", "aftereffects": "#9999FF"}
APP_LABELS = {"blender": "Blender", "resolve": "DaVinci Resolve", "aftereffects": "After Effects"}
SEV_COLORS = {"critical": C["critical"], "warning": C["warning"], "info": C["info"], "good": C["good"]}
LEVEL_COLORS = {"critical": C["critical"], "high": "#E8804A", "medium": C["warning"], "low": C["info"],
                "info": C["text2"]}

FONT = "Segoe UI Variable Text" if sys.platform == "win32" else "Inter"
FONT_FALLBACK = "Segoe UI"
MONO = "Cascadia Mono" if sys.platform == "win32" else "JetBrains Mono"


def set_accent(name: str) -> None:
    C["accent"] = ACCENTS.get(name, ACCENTS["Iris"])


def health_color(h: int | None) -> str:
    if h is None:
        return C["text3"]
    return C["good"] if h >= 80 else C["warning"] if h >= 55 else C["critical"]


def rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"


def stylesheet() -> str:
    a = C["accent"]
    return f"""
* {{ font-family: "{FONT}", "{FONT_FALLBACK}", "Segoe UI", sans-serif; color: {C['text']}; outline: 0; }}
QMainWindow, QWidget#Root {{ background: {C['bg']}; }}
QWidget {{ background: transparent; font-size: 13px; }}
QToolTip {{ background: {C['surface3']}; color: {C['text']}; border: 1px solid {C['border2']};
            padding: 6px 8px; border-radius: 6px; }}

/* ---------- sidebar ---------- */
QFrame#Sidebar {{ background: {C['sidebar']}; border-right: 1px solid {C['border']}; }}
QLabel#Brand {{ font-size: 15px; font-weight: 600; letter-spacing: 0.2px; }}
QLabel#BrandSub {{ color: {C['text3']}; font-size: 11px; }}
QPushButton#NavButton {{ text-align: left; padding: 9px 12px; border-radius: 8px; border: none; background: transparent;
    color: {C['text2']}; font-size: 13px; font-weight: 500; }}
QPushButton#NavButton:hover {{ background: {C['surface2']}; color: {C['text']}; }}
QPushButton#NavButton:checked {{ background: {C['surface3']}; color: {C['text']}; }}
QLabel#SectionLabel {{ color: {C['text3']}; font-size: 11px; font-weight: 600; letter-spacing: 0.6px;
    text-transform: uppercase; padding: 0 12px; }}

/* ---------- typography ---------- */
QLabel#H1 {{ font-size: 22px; font-weight: 600; letter-spacing: -0.2px; }}
QLabel#H2 {{ font-size: 15px; font-weight: 600; }}
QLabel#H3 {{ font-size: 13px; font-weight: 600; }}
QLabel#Muted {{ color: {C['text2']}; }}
QLabel#Faint {{ color: {C['text3']}; font-size: 12px; }}
QLabel#Mono {{ font-family: "{MONO}", Consolas, monospace; color: {C['text2']}; font-size: 12px; }}
QLabel#StatValue {{ font-size: 20px; font-weight: 600; letter-spacing: -0.3px; }}
QLabel#StatLabel {{ color: {C['text3']}; font-size: 11px; font-weight: 600; letter-spacing: 0.4px; }}

/* ---------- surfaces ---------- */
QFrame#Card {{ background: {C['surface']}; border: 1px solid {C['border']}; border-radius: 10px; }}
QFrame#Card[hover="true"]:hover {{ border-color: {C['border2']}; background: {C['surface2']}; }}
QFrame#Inset {{ background: {C['bg']}; border: 1px solid {C['border']}; border-radius: 8px; }}
QFrame#Divider {{ background: {C['border']}; max-height: 1px; min-height: 1px; }}
QFrame#DropZone {{ background: {C['surface']}; border: 1px dashed {C['border2']}; border-radius: 12px; }}
QFrame#DropZone[active="true"] {{ border-color: {a}; background: {rgba(a, 0.06)}; }}

/* ---------- buttons ---------- */
QPushButton {{ background: {C['surface2']}; border: 1px solid {C['border2']}; border-radius: 7px;
    padding: 7px 14px; font-weight: 500; }}
QPushButton:hover {{ background: {C['surface3']}; border-color: #3A3B43; }}
QPushButton:pressed {{ background: {C['surface']}; }}
QPushButton:disabled {{ color: {C['text3']}; border-color: {C['border']}; background: {C['surface']}; }}
QPushButton#Primary {{ background: {a}; border: 1px solid {a}; color: #0E0F11; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {rgba(a, 0.88)}; }}
QPushButton#Primary:disabled {{ background: {rgba(a, 0.35)}; color: {rgba('#0E0F11', 0.6)}; }}
QPushButton#Ghost {{ background: transparent; border: 1px solid transparent; color: {C['text2']}; }}
QPushButton#Ghost:hover {{ background: {C['surface2']}; color: {C['text']}; }}
QPushButton#Chip {{ background: transparent; border: 1px solid {C['border2']}; border-radius: 13px;
    padding: 4px 11px; color: {C['text2']}; font-size: 12px; }}
QPushButton#Chip:hover {{ color: {C['text']}; border-color: #3A3B43; }}
QPushButton#Chip:checked {{ background: {rgba(a, 0.14)}; border-color: {rgba(a, 0.55)}; color: {C['text']}; }}
QPushButton#ListItem {{ text-align: left; background: transparent; border: none; border-radius: 6px;
    padding: 6px 10px; color: {C['text2']}; }}
QPushButton#ListItem:hover {{ background: {C['surface2']}; color: {C['text']}; }}
QPushButton#ListItem:checked {{ background: {C['surface3']}; color: {C['text']}; }}

/* ---------- inputs ---------- */
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {{ background: {C['bg']}; border: 1px solid {C['border2']};
    border-radius: 7px; padding: 7px 10px; selection-background-color: {rgba(a, 0.4)}; }}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {rgba(a, 0.7)}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {C['surface2']}; border: 1px solid {C['border2']};
    selection-background-color: {C['surface3']}; padding: 4px; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid #44454E; background: {C['bg']}; }}
QCheckBox::indicator:checked {{ background: {a}; border-color: {a}; image: url(:/check.svg); }}
QCheckBox::indicator:disabled {{ border-color: {C['border']}; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border-radius: 7px; border: 1px solid #44454E; background: {C['bg']}; }}
QRadioButton::indicator:checked {{ border: 4px solid {a}; }}

/* ---------- progress ---------- */
QProgressBar {{ background: {C['surface3']}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {a}; border-radius: 3px; }}

/* ---------- scrollbars ---------- */
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #2C2D33; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #3A3B43; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #2C2D33; border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; width: 0; }}

/* ---------- tables / lists ---------- */
QTableWidget, QTreeWidget, QListWidget, QListView {{ background: transparent; border: none; gridline-color: {C['border']};
    selection-background-color: {C['surface3']}; selection-color: {C['text']}; alternate-background-color: {C['surface']}; }}
QTableWidget::item, QTreeWidget::item {{ padding: 6px 4px; border-bottom: 1px solid {C['border']}; }}
QHeaderView::section {{ background: transparent; color: {C['text3']}; border: none; border-bottom: 1px solid {C['border']};
    padding: 7px 4px; font-size: 11px; font-weight: 600; }}
QListView::item:selected {{ background: {C['surface3']}; border-radius: 8px; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {C['text2']}; padding: 8px 14px; border: none;
    border-bottom: 2px solid transparent; font-weight: 500; }}
QTabBar::tab:selected {{ color: {C['text']}; border-bottom-color: {a}; }}
QTabBar::tab:hover {{ color: {C['text']}; }}
QMenu {{ background: {C['surface2']}; border: 1px solid {C['border2']}; border-radius: 8px; padding: 5px; }}
QMenu::item {{ padding: 6px 22px 6px 12px; border-radius: 5px; }}
QMenu::item:selected {{ background: {C['surface3']}; }}
QMenu::separator {{ height: 1px; background: {C['border']}; margin: 4px 6px; }}
QSplitter::handle {{ background: {C['border']}; }}
QMessageBox {{ background: {C['surface']}; }}
QDialog {{ background: {C['surface']}; }}
"""
