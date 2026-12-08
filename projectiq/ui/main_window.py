"""Main window: permanent sidebar + animated workspace stack."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow, QScrollArea, QWidget,
                               QPushButton, QStackedWidget, QSystemTrayIcon, QVBoxLayout)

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
# (key, label, icon, licence feature, fully locked on Free?)
PRO_NAV = [
    ("ai_analysis", "AI Analysis", "analyse", "ai_analysis", True),
    ("doctor", "Scene Doctor", "sparkle", "scene_doctor_ai", False),
    ("optimizer", "Smart Optimizer", "bolt", "smart_optimizer", True),
    ("insights_pro", "Pro Insights", "insights", "insights_pro", True),
    ("compare", "Compare", "compare", "compare_advanced", False),
    ("library_pro", "Library Pro", "library", "library_pro", True),
    ("assistant", "Assistant", "sparkle", "assistant", True),
]


class MainWindow(QMainWindow):
    def __init__(self, app_icon: QIcon | None = None):
        super().__init__()
        self.setWindowTitle("ProjectIQ")
        if app_icon:
            self.setWindowIcon(app_icon)
        self.resize(1440, 900)
        self.setMinimumSize(1100, 700)
        from .liquid import AuroraBackdrop
        root = AuroraBackdrop()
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
        from .pages.compare import ComparePage
        from .pages.ai_analysis import AIAnalysisPage
        from .pages.insights_pro import InsightsProPage
        from .pages.library_pro import LibraryProPage
        from .pages.assistant import AssistantPage
        self.pages = {
            "dashboard": DashboardPage(), "analyse": AnalysePage(), "fix": FixPage(),
            "enhance": EnhancePage(), "library": LibraryPage(), "insights": InsightsPage(),
            "ai_analysis": AIAnalysisPage(), "doctor": EnhancePage("doctor"), "optimizer": FixPage("optimizer"),
            "insights_pro": InsightsProPage(), "compare": ComparePage(), "library_pro": LibraryProPage(),
            "assistant": AssistantPage(),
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
        state.settings_changed.connect(self._apply_effects)

        from .liquid import LiquidCursor
        from .motion import RippleFilter
        self.cursor_fx = LiquidCursor(root)
        self._ripples = RippleFilter(self)
        from PySide6.QtWidgets import QApplication
        QApplication.instance().installEventFilter(self._ripples)
        self._apply_effects()

        self.tray = QSystemTrayIcon(app_icon or QIcon(), self) if QSystemTrayIcon.isSystemTrayAvailable() else None
        if self.tray:
            self.tray.setToolTip("ProjectIQ")
            self.tray.show()

        for i, (key, *_r) in enumerate(NAV):
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, activated=lambda k=key: self.go(k))
        for i, (key, *_r) in enumerate(PRO_NAV):
            QShortcut(QKeySequence(f"Ctrl+Shift+{i + 1}"), self, activated=lambda k=key: self.go(k))
        QShortcut(QKeySequence("Ctrl+,"), self, activated=lambda: self.go("settings"))
        QShortcut(QKeySequence("Ctrl+O"), self, activated=lambda: (self.go("analyse"), self.pages["analyse"].browse()))
        self.go("dashboard", animate=False)

    # ------------------------------------------------------------------ sidebar
    def _sidebar(self) -> QFrame:
        sb = QFrame()
        sb.setObjectName("Sidebar")
        sb.setFixedWidth(244)
        v = QVBoxLayout(sb)
        v.setContentsMargins(14, 22, 14, 16)
        v.setSpacing(2)
        brand = QHBoxLayout()
        brand.setSpacing(11)
        brand.setContentsMargins(6, 0, 0, 0)
        logo = QLabel()
        logo.setPixmap(_logo_pixmap(36))
        logo.setFixedSize(36, 36)
        brand.addWidget(logo)
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label("PROJECTIQ", "Brand"))
        col.addWidget(label("CREATIVE COMPANION", "BrandSub"))
        brand.addLayout(col)
        brand.addStretch(1)
        v.addLayout(brand)
        v.addSpacing(20)
        # navigation scrolls if the window is short; plan card and Settings stay pinned at the bottom
        holder = QWidget()
        nv = QVBoxLayout(holder)
        nv.setContentsMargins(0, 0, 0, 0)
        nv.setSpacing(2)
        nav_scroll = QScrollArea()
        nav_scroll.setWidgetResizable(True)
        nav_scroll.setFrameShape(QFrame.NoFrame)
        nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        nav_scroll.setWidget(holder)
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: dict[str, QPushButton] = {}
        self.pro_tags: dict[str, QLabel] = {}

        def add(key, text, ic, tip, lay=nv):
            b = QPushButton("  " + text)
            b.setObjectName("NavButton")
            b.setCheckable(True)
            b.setIcon(icons.icon(ic, C["text3"], C["text"]))
            b.setIconSize(icons.qsize(17))
            b.setCursor(Qt.PointingHandCursor)
            if tip:
                b.setToolTip(tip)
            b.clicked.connect(lambda _=False, k=key: self.go(k))
            self.nav_group.addButton(b)
            self.nav_buttons[key] = b
            lay.addWidget(b)
            return b

        nv.addWidget(label("WORKSPACES", "SectionLabel"))
        nv.addSpacing(4)
        for i, (key, text, ic) in enumerate(NAV):
            add(key, text, ic, f"{text}  (Ctrl+{i + 1})")
        nv.addSpacing(12)
        nv.addWidget(label("PRO", "SectionLabel"))
        nv.addSpacing(4)
        self.pro_locked: dict[str, bool] = {}
        for i, (key, text, ic, feature, locked) in enumerate(PRO_NAV):
            b = add(key, text, ic, f"{text}  (Ctrl+Shift+{i + 1})")
            hl = QHBoxLayout(b)
            hl.setContentsMargins(0, 0, 10, 0)
            hl.addStretch(1)
            tag = QLabel()
            tag.setObjectName("ProTag")
            tag.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            hl.addWidget(tag, 0, Qt.AlignVCenter)
            self.pro_tags[feature] = tag
            self.pro_locked[feature] = locked
        nv.addStretch(1)
        v.addWidget(nav_scroll, 1)
        v.addSpacing(8)
        v.addWidget(self._plan_card())
        v.addSpacing(8)
        add("settings", "Settings", "settings", "Settings  (Ctrl+,)", v)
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
        for feature, tag in getattr(self, "pro_tags", {}).items():
            unlocked = lic.has(feature)
            partly_free = not self.pro_locked.get(feature, True)
            tag.setText("PRO" if unlocked or partly_free else "🔒 PRO")
            tag.setToolTip("Included in your plan" if unlocked else
                           "Basic version free · advanced features with ProjectIQ Pro" if partly_free else
                           "Unlock with ProjectIQ Pro")
        self.plan_title.setText({"pro": "ProjectIQ Pro", "trial": "Pro trial", "free": "Free plan"}[plan])
        self.plan_sub.setText({"pro": "All features unlocked", "trial": f"{lic.trial_days_left()} days left",
                               "free": "Unlock the PRO tabs"}[plan])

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
        if animate:
            from .motion import slide_in
            slide_in(page)

    def _apply_effects(self):
        db = get_db()
        fx = db.get_setting("appearance.effects_3d", True)
        self.cursor_fx.set_enabled(bool(db.get_setting("appearance.liquid_cursor", True)) and bool(fx))
        from .liquid import LiquidHero
        for hero in self.findChildren(LiquidHero):
            hero.set_animated(bool(fx) and bool(db.get_setting("appearance.animations", True)))
        self.centralWidget().glass = bool(fx)
        self.centralWidget().invalidate()

    def _notify(self, title: str, body: str):
        if self.tray and get_db().get_setting("notifications.enabled", True) and not self.isActiveWindow():
            self.tray.showMessage(title, body, QSystemTrayIcon.Information, 5000)

    def closeEvent(self, e):
        if self.tray:
            self.tray.hide()
        super().closeEvent(e)


def _logo_pixmap(size: int):
    from PySide6.QtGui import QPixmap
    from .liquid import logo_image
    img = logo_image(size * 3)
    pm = QPixmap.fromImage(img)
    pm.setDevicePixelRatio(3)
    return pm
