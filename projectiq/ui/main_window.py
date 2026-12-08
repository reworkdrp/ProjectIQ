"""Main window: permanent sidebar + animated workspace stack."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QMainWindow,
                               QPushButton, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

from .. import __version__
from ..core.db import get_db
from ..core.licensing import get_license
from . import icons
from .state import state
from .theme import C
from .widgets import Toast, label, IconBadge

NAV = [
    ("dashboard", "Dashboard", "dashboard"),
    ("analyse", "Analyse", "analyse"),
    ("fix", "Fix", "fix"),
    ("enhance", "Enhance", "enhance"),
    ("library", "Library", "library"),
    ("insights", "Insights", "insights"),
]


class MainWindow(QMainWindow):
    def __init__(self, app_icon: QIcon | None = None):
        super().__init__()
        self.setWindowTitle("ProjectIQ")
        if app_icon:
            self.setWindowIcon(app_icon)
        self.resize(1440, 900)
        self.setMinimumSize(1100, 700)
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        lay.addWidget(self._sidebar())
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)

        from .pages.dashboard import DashboardPage
        from .pages.analyse import AnalysePage
        from .pages.fix import FixPage
        from .pages.enhance import EnhancePage
        from .pages.library import LibraryPage
        from .pages.insights import InsightsPage
        from .pages.settings import SettingsPage
        self.pages = {
            "dashboard": DashboardPage(), "analyse": AnalysePage(), "fix": FixPage(),
            "enhance": EnhancePage(), "library": LibraryPage(), "insights": InsightsPage(),
            "settings": SettingsPage(),
        }
        for p in self.pages.values():
            self.stack.addWidget(p)

        state.navigate.connect(self.go)
        state.open_report.connect(lambda _: self.go("analyse"))
        state.open_fix.connect(lambda _: self.go("fix"))
        state.open_enhance.connect(lambda _: self.go("enhance"))
        state.analyse_path.connect(lambda _: self.go("analyse"))
        state.toast.connect(lambda t, k: get_db().get_setting("notifications.toasts", True) and Toast(self.centralWidget(), t, k))
        state.license_changed.connect(self._update_plan)
        state.notify.connect(self._notify)

        self.tray = QSystemTrayIcon(app_icon or QIcon(), self) if QSystemTrayIcon.isSystemTrayAvailable() else None
        if self.tray:
            self.tray.setToolTip("ProjectIQ")
            self.tray.show()

        for i, (key, *_r) in enumerate(NAV):
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, activated=lambda k=key: self.go(k))
        QShortcut(QKeySequence("Ctrl+,"), self, activated=lambda: self.go("settings"))
        QShortcut(QKeySequence("Ctrl+O"), self, activated=lambda: (self.go("analyse"), self.pages["analyse"].browse()))
        self.go("dashboard", animate=False)

    # ------------------------------------------------------------------ sidebar
    def _sidebar(self) -> QFrame:
        sb = QFrame()
        sb.setObjectName("Sidebar")
        sb.setFixedWidth(232)
        v = QVBoxLayout(sb)
        v.setContentsMargins(14, 20, 14, 16)
        v.setSpacing(2)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(_logo_pixmap(30))
        logo.setFixedSize(30, 30)
        brand.addWidget(logo)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(label("ProjectIQ", "Brand"))
        col.addWidget(label(f"v{__version__}", "BrandSub"))
        brand.addLayout(col)
        brand.addStretch(1)
        v.addLayout(brand)
        v.addSpacing(24)
        v.addWidget(label("WORKSPACES", "SectionLabel"))
        v.addSpacing(6)
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: dict[str, QPushButton] = {}
        for i, (key, text, ic) in enumerate(NAV + [("settings", "Settings", "settings")]):
            if key == "settings":
                v.addStretch(1)
                v.addWidget(self._plan_card())
                v.addSpacing(10)
            b = QPushButton("  " + text)
            b.setObjectName("NavButton")
            b.setCheckable(True)
            b.setIcon(icons.icon(ic, C["text3"], C["text"]))
            b.setIconSize(icons.qsize(17))
            b.setCursor(Qt.PointingHandCursor)
            if key != "settings":
                b.setToolTip(f"{text}  (Ctrl+{i + 1})")
            b.clicked.connect(lambda _=False, k=key: self.go(k))
            self.nav_group.addButton(b)
            self.nav_buttons[key] = b
            v.addWidget(b)
        return sb

    def _plan_card(self) -> QFrame:
        f = QFrame()
        f.setObjectName("Card")
        l = QHBoxLayout(f)
        l.setContentsMargins(12, 10, 12, 10)
        l.setSpacing(10)
        l.addWidget(IconBadge("crown", C["accent"], 28, 15))
        col = QVBoxLayout()
        col.setSpacing(1)
        self.plan_title = label("", "H3")
        self.plan_sub = label("", "Faint")
        col.addWidget(self.plan_title)
        col.addWidget(self.plan_sub)
        l.addLayout(col, 1)
        f.setCursor(Qt.PointingHandCursor)
        f.mouseReleaseEvent = lambda e: self.go("settings") or self.pages["settings"].show_section("account")
        self._update_plan()
        return f

    def _update_plan(self):
        lic = get_license()
        plan = lic.plan
        self.plan_title.setText({"pro": "ProjectIQ Pro", "trial": "Pro trial", "free": "Free plan"}[plan])
        self.plan_sub.setText({"pro": "All features unlocked", "trial": f"{lic.trial_days_left()} days left",
                               "free": "Upgrade for Smart Optimizer"}[plan])

    # ------------------------------------------------------------------ navigation
    def go(self, key: str, animate: bool = True):
        page = self.pages.get(key)
        if page is None:
            return
        self.nav_buttons[key].setChecked(True)
        if self.stack.currentWidget() is page:
            return
        self.stack.setCurrentWidget(page)
        if hasattr(page, "on_show"):
            QTimer.singleShot(0, page.on_show)
        if animate and get_db().get_setting("appearance.animations", True):
            eff = QGraphicsOpacityEffect(page)
            page.setGraphicsEffect(eff)
            a = QPropertyAnimation(eff, b"opacity", page)
            a.setDuration(180)
            a.setStartValue(0.0)
            a.setEndValue(1.0)
            a.setEasingCurve(QEasingCurve.OutCubic)
            a.finished.connect(lambda: page.setGraphicsEffect(None))
            a.start()
            page._fade = a

    def _notify(self, title: str, body: str):
        if self.tray and get_db().get_setting("notifications.enabled", True) and not self.isActiveWindow():
            self.tray.showMessage(title, body, QSystemTrayIcon.Information, 5000)

    def closeEvent(self, e):
        if self.tray:
            self.tray.hide()
        super().closeEvent(e)


def _logo_pixmap(size: int):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QPainter, QPixmap, QPen, QLinearGradient
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    s = size * 2
    g = QLinearGradient(0, 0, s, s)
    g.setColorAt(0, QColor("#2A2B33"))
    g.setColorAt(1, QColor("#1A1B20"))
    p.setBrush(g)
    p.setPen(QPen(QColor("#34353D"), 2))
    p.drawRoundedRect(QRectF(1, 1, s - 2, s - 2), s * 0.26, s * 0.26)
    pen = QPen(QColor(C["accent"]), s * 0.085, Qt.SolidLine, Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    r = QRectF(s * 0.24, s * 0.24, s * 0.46, s * 0.46)
    p.drawArc(r, 30 * 16, 300 * 16)
    p.drawLine(int(s * 0.62), int(s * 0.62), int(s * 0.77), int(s * 0.77))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(C["text"]))
    p.drawEllipse(QRectF(s * 0.43, s * 0.43, s * 0.08, s * 0.08))
    p.end()
    pm.setDevicePixelRatio(2)
    return pm
