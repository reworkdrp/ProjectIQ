"""Words that differ between Windows and macOS. Every label, button, tooltip, message and toast in ProjectIQ is
written once (Windows wording) and passes through for_os(), so a Mac shows Mac words: Cmd/Option, Finder, "this Mac",
macOS notifications, the menu bar, log in instead of Windows start-up. On Windows the text is unchanged."""
from __future__ import annotations

import re
import sys

IS_MAC = sys.platform == "darwin"
OS = "macOS" if IS_MAC else "Windows"
DEVICE = "Mac" if IS_MAC else "PC"
FILES = "Finder" if IS_MAC else "File Explorer"
MOD = "Cmd" if IS_MAC else "Ctrl"

# order matters: longer phrases first
_MAC = [
    (r"\bwhen Windows starts\b", "when you log in"),
    (r"\bstarted with Windows\b", "opened at log in"),
    (r"\bWindows start-up setting\b", "log-in setting"),
    (r"\bWindows notification area\b", "menu bar"),
    (r"\bnotification area\b", "menu bar"),
    (r"\bWindows notifications?\b", lambda m: "macOS notification" + ("s" if m.group(0).endswith("s") else "")),
    (r"\bMatch Windows\b", "Match macOS"),
    (r"\bfollow Windows\b", "follow macOS"),
    (r"\bin the installed Windows app\b", "in the installed Mac app"),
    (r"\bFile Explorer\b", "Finder"),
    (r"\bExplorer\b", "Finder"),
    (r"\bTask Manager\b", "Activity Monitor"),
    (r"\bthis PC\b", "this Mac"), (r"\bThis PC\b", "This Mac"),
    (r"\byour PC's\b", "your Mac's"), (r"\byour PC\b", "your Mac"), (r"\bYour PC\b", "Your Mac"),
    (r"\ba new PC\b", "a new Mac"), (r"\bany PC\b", "any computer"), (r"\banother PC\b", "another computer"),
    (r"\bthe PC\b", "the Mac"), (r"\bonce per PC\b", "once per Mac"), (r"\bper PC\b", "per Mac"),
    (r"\bslower PCs\b", "older Macs"),
    (r"\bWindows didn't allow\b", "macOS didn't allow"),
    (r"\bCtrl\s*\+\s*Alt\s*\+\s*", "Cmd + Option + "),
    (r"\bCtrl\+Alt\+", "Cmd+Option+"),
    (r"\bCtrl(\s*)\+", r"Cmd\1+"),
    (r"\bAlt\+click\b", "Option-click"), (r"\bAlt-click\b", "Option-click"), (r"\bAlt\+", "Option+"),
    (r"\bright-click\b", "Control-click"), (r"\bRight-click\b", "Control-click"),
    (r"\bVRAM\b", "GPU memory"),
]
_COMPILED = [(re.compile(p), r) for p, r in _MAC]


def for_os(text, mac: bool | None = None):
    """The text with this computer's words. Non-text values pass through untouched."""
    if not isinstance(text, str) or not text or not (IS_MAC if mac is None else mac):
        return text
    for rx, rep in _COMPILED:
        text = rx.sub(rep, text)
    return text


_installed = False


def install(force: bool = False) -> None:
    """On a Mac, every piece of text Qt shows goes through for_os(): labels, buttons, check boxes, tooltips, window
    titles, placeholders, menu items and list entries — including text set later. Does nothing on Windows."""
    global _installed
    if _installed or not (IS_MAC or force):
        return
    _installed = True
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import (QAbstractButton, QCheckBox, QComboBox, QGroupBox, QLabel, QLineEdit, QMenu,
                                   QPushButton, QRadioButton, QToolButton, QWidget)
    conv = (lambda t: for_os(t, True)) if force else for_os

    def wrap_init(cls):
        orig = cls.__init__

        def __init__(self, *a, **k):
            orig(self, *(conv(x) for x in a), **k)
        cls.__init__ = __init__

    def wrap_method(cls, name):
        orig = getattr(cls, name)

        def method(self, *a, **k):
            return orig(self, *(conv(x) for x in a), **k)
        setattr(cls, name, method)

    for cls in (QLabel, QPushButton, QCheckBox, QRadioButton, QToolButton, QGroupBox, QAction):
        wrap_init(cls)
    for cls, names in ((QLabel, ("setText",)), (QAbstractButton, ("setText",)), (QGroupBox, ("setTitle",)),
                       (QWidget, ("setToolTip", "setWindowTitle")), (QLineEdit, ("setPlaceholderText",)),
                       (QAction, ("setText", "setToolTip")), (QMenu, ("addAction", "addMenu", "setTitle")),
                       (QComboBox, ("addItem", "insertItem", "setItemText", "setPlaceholderText"))):
        for n in names:
            wrap_method(cls, n)
    orig_items = QComboBox.addItems
    QComboBox.addItems = lambda self, items: orig_items(self, [conv(x) for x in items])
