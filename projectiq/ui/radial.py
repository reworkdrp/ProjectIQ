"""Radial toolbar: while you work in Blender, After Effects or DaVinci Resolve, a small ProjectIQ button floats at
the edge of the screen (and Ctrl+Alt+Space works anywhere). It opens a ring of the tools that make sense for the
app in front — analyse this project, live monitor, back up now, enhance, save nodes, inspectors, AI — right where
your cursor is, without leaving the app.
"""
from __future__ import annotations

import math
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QPoint, QPointF, QRectF, Qt, QTimer, Signal, QObject
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QApplication, QWidget

from . import icons
from .theme import C

APP_NAMES = {"blender": "Blender", "resolve": "DaVinci Resolve", "aftereffects": "After Effects",
             "unreal": "Unreal Engine"}

# (key, label, icon, pro) per app — at most 8 so every slice stays easy to hit
ACTIONS = {
    "blender": [("analyse", "Analyse", "analyse", False), ("boost", "Render Boost", "bolt", False),
                ("nodes", "Save nodes", "nodes", False), ("render", "Render queue", "render", False),
                ("backup", "Back up now", "history", False), ("monitor", "Live monitor", "pulse", False),
                ("doctor", "Scene Doctor", "sphere", False), ("ask", "Ask AI", "sparkle", True)],
    "resolve": [("analyse", "Analyse", "analyse", False), ("media", "Media health", "film", False),
                ("fusion", "Save Fusion nodes", "nodes", False), ("colour", "Colour match", "palette", False),
                ("monitor", "Live monitor", "pulse", False), ("ask", "Ask AI", "sparkle", True)],
    "aftereffects": [("analyse", "Analyse", "analyse", False), ("expressions", "Expressions", "fix", False),
                     ("rq", "Render queue check", "render", False), ("backup", "Back up now", "history", False),
                     ("pack", "Pack project", "box", False), ("monitor", "Live monitor", "pulse", False),
                     ("ask", "Ask AI", "sparkle", True)],
    "unreal": [("analyse", "Analyse", "analyse", False), ("render", "Render queue", "render", False),
               ("colour", "Colour looks", "palette", False), ("backup", "Back up config", "history", False),
               ("pack", "Pack project", "box", False), ("monitor", "Live monitor", "pulse", False),
               ("ask", "Ask AI", "sparkle", True)],
}


def foreground_app() -> tuple[str | None, int | None]:
    """(app id, pid) of the window in front, if it's Blender / Resolve / After Effects (Windows only)."""
    if sys.platform != "win32":
        return None, None
    try:
        import ctypes
        from ctypes import wintypes
        import psutil
        from ..core.activity import PROCESS_APPS
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return None, None
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        name = psutil.Process(pid.value).name().lower()
        return PROCESS_APPS.get(name), pid.value
    except Exception:
        return None, None


class RadialMenu(QWidget):
    """The ring itself. Emits picked(key) or closes on Esc / click outside / mouse release away from a slice."""
    picked = Signal(str)

    R_OUT, R_IN = 150, 62

    def __init__(self, app: str, actions: list[tuple], pro: bool):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.Popup)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.app, self.actions, self.pro = app, actions, pro
        self.hover = -1
        size = 2 * self.R_OUT + 40
        self.resize(size, size)
        self.setMouseTracking(True)
        self._t = 0.0
        self._anim = QTimer(self)
        self._anim.setInterval(12)
        self._anim.timeout.connect(self._grow)

    def popup_at(self, p: QPoint):
        g = self.geometry()
        g.moveCenter(p)
        scr = QGuiApplication.screenAt(p) or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        g.moveLeft(max(a.left(), min(g.left(), a.right() - g.width())))
        g.moveTop(max(a.top(), min(g.top(), a.bottom() - g.height())))
        self.setGeometry(g)
        self.show()
        self.activateWindow()
        self._anim.start()

    def _grow(self):
        self._t = min(1.0, self._t + 0.12)
        self.update()
        if self._t >= 1.0:
            self._anim.stop()

    def _slice_at(self, pos: QPointF) -> int:
        c = QPointF(self.width() / 2, self.height() / 2)
        d = pos - c
        r = math.hypot(d.x(), d.y())
        if r < self.R_IN * 0.6 or r > self.R_OUT + 14:
            return -1
        ang = (math.degrees(math.atan2(-d.y(), d.x())) - 90) % 360   # 0° at top, clockwise below
        ang = (360 - ang) % 360
        n = len(self.actions)
        return int(((ang + 180 / n) % 360) // (360 / n))

    def mouseMoveEvent(self, e):
        h = self._slice_at(e.position())
        if h != self.hover:
            self.hover = h
            self.update()

    def mouseReleaseEvent(self, e):
        i = self._slice_at(e.position())
        if 0 <= i < len(self.actions):
            key = self.actions[i][0]
            self.close()
            self.picked.emit(key)
        elif math.hypot(e.position().x() - self.width() / 2, e.position().y() - self.height() / 2) > self.R_OUT + 14:
            self.close()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        k = 1 - (1 - self._t) ** 3
        c = QPointF(self.width() / 2, self.height() / 2)
        ro, ri = self.R_OUT * (0.7 + 0.3 * k), self.R_IN * (0.7 + 0.3 * k)
        p.setOpacity(k)
        # glass disc
        g = QRadialGradient(c, ro + 10)
        base = QColor(C["surface"])
        base.setAlphaF(0.94)
        g.setColorAt(0, base)
        edge = QColor(C["surface2"])
        edge.setAlphaF(0.97)
        g.setColorAt(1, edge)
        p.setPen(QPen(QColor(C["border2"]), 1))
        p.setBrush(g)
        p.drawEllipse(c, ro + 8, ro + 8)
        n = len(self.actions)
        span = 360 / n
        acc = QColor(C["accent"])
        for i, (key, text, ic, needs_pro) in enumerate(self.actions):
            start = 90 - i * span + span / 2 - 1.2        # Qt angles: counter-clockwise from 3 o'clock
            path = QPainterPath()
            path.arcMoveTo(QRectF(c.x() - ro, c.y() - ro, 2 * ro, 2 * ro), start)
            path.arcTo(QRectF(c.x() - ro, c.y() - ro, 2 * ro, 2 * ro), start, -(span - 2.4))
            path.arcTo(QRectF(c.x() - ri, c.y() - ri, 2 * ri, 2 * ri), start - (span - 2.4), span - 2.4)
            path.closeSubpath()
            fill = QColor(acc) if i == self.hover else QColor(C["surface3"])
            fill.setAlphaF(0.9 if i == self.hover else 0.55)
            p.setPen(Qt.NoPen)
            p.setBrush(fill)
            p.drawPath(path)
            mid = math.radians(90 - i * span)
            rr = (ro + ri) / 2
            ip = QPointF(c.x() + rr * math.cos(mid), c.y() - rr * math.sin(mid))
            col = "#FFFFFF" if i == self.hover else C["text"]
            pm = icons.pixmap(ic, col, 22)
            p.drawPixmap(QRectF(ip.x() - 11, ip.y() - 11, 22, 22), pm, QRectF(pm.rect()))
            if needs_pro and not self.pro:
                p.setPen(QColor(C["text3"]))
                f = QFont(self.font())
                f.setPixelSize(9)
                f.setBold(True)
                p.setFont(f)
                p.drawText(QRectF(ip.x() - 20, ip.y() + 12, 40, 12), Qt.AlignCenter, "PRO")
        # centre
        p.setPen(QPen(QColor(C["border2"]), 1))
        cg = QColor(C["surface"])
        p.setBrush(cg)
        p.drawEllipse(c, ri - 8, ri - 8)
        p.setPen(QColor(C["text"]))
        f = QFont(self.font())
        f.setPixelSize(12)
        f.setBold(True)
        p.setFont(f)
        title = self.actions[self.hover][1] if 0 <= self.hover < n else APP_NAMES.get(self.app, "ProjectIQ")
        p.drawText(QRectF(c.x() - ri + 10, c.y() - 20, 2 * ri - 20, 40), Qt.AlignCenter | Qt.TextWordWrap, title)
        p.end()


class Launcher(QWidget):
    """The small floating button at the screen edge. Drag it up or down; click to open the ring."""
    clicked = Signal()

    SIZE = 44

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("ProjectIQ tools (Ctrl+Alt+Space)")
        self._press = None
        self._moved = False
        self.hover = False

    def place(self, frac: float):
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        self.move(a.right() - self.SIZE - 6, int(a.top() + (a.height() - self.SIZE) * frac))

    def enterEvent(self, e):
        self.hover = True
        self.update()

    def leaveEvent(self, e):
        self.hover = False
        self.update()

    def mousePressEvent(self, e):
        self._press = e.globalPosition().toPoint()
        self._start_y = self.y()
        self._moved = False

    def mouseMoveEvent(self, e):
        if self._press is None:
            return
        dy = e.globalPosition().toPoint().y() - self._press.y()
        if abs(dy) > 4:
            self._moved = True
            self.move(self.x(), self._start_y + dy)

    def mouseReleaseEvent(self, e):
        if self._press is not None and not self._moved:
            self.clicked.emit()
        elif self._moved:
            scr = QGuiApplication.screenAt(self.geometry().center()) or QGuiApplication.primaryScreen()
            a = scr.availableGeometry()
            from ..core.db import get_db
            get_db().set_setting("radial.pos", max(0.0, min(1.0, (self.y() - a.top()) / max(1, a.height() - self.SIZE))))
        self._press = None

    def paintEvent(self, _):
        from .brand import mark_pixmap
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(2, 2, self.SIZE - 4, self.SIZE - 4)
        bg = QColor(C["surface"])
        bg.setAlphaF(0.96)
        p.setPen(QPen(QColor(C["accent"] if self.hover else C["border2"]), 1.4))
        p.setBrush(bg)
        p.drawEllipse(r)
        pm = mark_pixmap(22, C["accent"])
        p.drawPixmap(QRectF((self.SIZE - 22) / 2, (self.SIZE - 22) / 2, 22, 22), pm, QRectF(pm.rect()))
        p.end()


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, cb):
        super().__init__()
        self.cb = cb

    def nativeEventFilter(self, event_type, message):
        try:
            et = bytes(event_type)
        except Exception:
            et = str(event_type).encode()
        if et == b"windows_generic_MSG":
            try:
                import ctypes
                from ctypes import wintypes
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == 0x0312 and msg.wParam == HOTKEY_ID:     # WM_HOTKEY
                    QTimer.singleShot(0, self.cb)
                    return True, 0
            except Exception:
                pass
        return False, 0


HOTKEY_ID = 0x5149   # "QI"


class RadialController(QObject):
    """Shows the launcher while a creative app is in front, handles the hotkey and dispatches picks."""
    action = Signal(str, str)        # app, action key

    def __init__(self, parent=None):
        super().__init__(parent)
        self.launcher = Launcher()
        self.launcher.clicked.connect(self.open_menu)
        self.timer = QTimer(self)
        self.timer.setInterval(700)
        self.timer.timeout.connect(self._poll)
        self.app = None
        self.menu = None
        self._filter = None
        self._hotkey = False

    def start(self):
        from ..core.db import get_db
        db = get_db()
        if sys.platform != "win32":
            return
        if db.get_setting("radial.button", True):
            self.timer.start()
        if db.get_setting("radial.hotkey", True):
            self._register_hotkey()

    def stop(self):
        self.timer.stop()
        self.launcher.hide()
        self._unregister_hotkey()

    def apply_settings(self):
        self.stop()
        self.start()

    def _register_hotkey(self):
        try:
            import ctypes
            # Ctrl (0x2) + Alt (0x1) + NoRepeat (0x4000), VK_SPACE
            if ctypes.windll.user32.RegisterHotKey(None, HOTKEY_ID, 0x0002 | 0x0001 | 0x4000, 0x20):
                self._filter = _HotkeyFilter(self.hotkey)
                QApplication.instance().installNativeEventFilter(self._filter)
                self._hotkey = True
        except Exception:
            self._hotkey = False

    def _unregister_hotkey(self):
        if self._hotkey:
            try:
                import ctypes
                ctypes.windll.user32.UnregisterHotKey(None, HOTKEY_ID)
            except Exception:
                pass
            if self._filter is not None:
                QApplication.instance().removeNativeEventFilter(self._filter)
            self._hotkey = False

    def _poll(self):
        app, _pid = foreground_app()
        if app is not None:
            self.app = app
        own = QApplication.activeWindow() is not None      # our own windows keep the last app
        if app or (own and self.launcher.isVisible()):
            if not self.launcher.isVisible():
                from ..core.db import get_db
                self.launcher.place(float(get_db().get_setting("radial.pos", 0.5) or 0.5))
                self.launcher.show()
        elif not self._menu_open():
            self.launcher.hide()

    def _menu_gone(self, *_):
        self.menu = None

    def _menu_open(self) -> bool:
        """True while the ring is on screen. The ring deletes itself when it closes, so a stale reference must
        never be touched (that was "Internal C++ object (RadialMenu) already deleted")."""
        m = self.menu
        if m is None:
            return False
        try:
            from shiboken6 import isValid
            if not isValid(m):
                self.menu = None
                return False
            return m.isVisible()
        except RuntimeError:
            self.menu = None
            return False

    def hotkey(self):
        app, _ = foreground_app()
        self.app = app or self.app
        self.open_menu()

    def open_menu(self, at: QPoint | None = None, app: str | None = None):
        app = app or self.app or "blender"
        from ..core.licensing import get_license
        acts = ACTIONS[app]
        self.menu = RadialMenu(app, acts, get_license().has("radial_ai"))
        self.menu.destroyed.connect(self._menu_gone)     # it deletes itself when closed
        self.menu.picked.connect(lambda key, a=app: self.action.emit(a, key))
        self.menu.popup_at(at or QCursor.pos())
