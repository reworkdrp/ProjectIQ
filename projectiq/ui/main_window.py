"""Main window: permanent sidebar + animated workspace stack."""
from __future__ import annotations

import os
from collections.abc import Mapping

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QCursor, QIcon, QKeySequence, QShortcut
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox,
                               QScrollArea, QWidget, QPushButton, QStackedWidget, QSystemTrayIcon, QVBoxLayout)

from ..core.db import get_db
from ..core.licensing import get_license
from . import icons
from .state import state
from .theme import C
from .widgets import Toast, label, IconBadge

from .nav import NAV, NAV_PARENT, PRO_NAV  # noqa: E402  (6 free tabs, 4 Pro tabs, sub-pages)


class Pages(Mapping):
    """The pages by name, each made the first time it's asked for."""

    def __init__(self, stack, makers: dict):
        self.stack, self.makers, self.made = stack, makers, {}

    def __getitem__(self, key):
        if key not in self.made:
            page = self.makers[key]()
            self.made[key] = page
            self.stack.addWidget(page)
        return self.made[key]

    def __iter__(self):
        return iter(self.makers)

    def __len__(self):
        return len(self.makers)

    def __contains__(self, key):
        return key in self.makers

    def waiting(self) -> list[str]:
        return [k for k in self.makers if k not in self.made]


def _theme_mode() -> str:
    from . import theme
    return theme.MODE


class MainWindow(QMainWindow):
    on_progress = None                         # set while the opening screen is up

    def __init__(self, app_icon: QIcon | None = None):
        super().__init__()
        self._icon = app_icon
        self.setWindowTitle("ProjectIQ")
        if app_icon:
            self.setWindowIcon(app_icon)
        self.resize(1440, 900)
        self.setMinimumSize(1100, 700)
        from .sky import Backdrop
        root = Backdrop()
        self.setCentralWidget(root)
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._restyling, self._retired = False, []
        self._quiet = QTimer(self)
        self._quiet.timeout.connect(self._make_next)
        self._fill()

        state.navigate.connect(self.go)
        # bound methods only on the global signals: when the window is rebuilt (theme switch) the old one's
        # connections disappear with it
        state.open_report.connect(self._go_analyse)
        state.open_fix.connect(self._go_fix)
        state.open_enhance.connect(self._go_recommend)
        state.analyse_path.connect(self._go_analyse)
        state.toast.connect(self._toast)
        state.license_changed.connect(self._update_plan)
        state.notify.connect(self._notify)
        state.settings_changed.connect(self._apply_effects)

        from .motion import RippleFilter
        self._ripples = RippleFilter(self)
        from .motion import AppEventHub
        self._hub = AppEventHub(self, self._ripples)
        QApplication.instance().installEventFilter(self._hub)
        self._apply_effects()

        self._quitting = False
        self.tray = QSystemTrayIcon(app_icon or QIcon(), self) if QSystemTrayIcon.isSystemTrayAvailable() else None
        if self.tray:
            self.tray.setToolTip("ProjectIQ")
            self._build_tray_menu()
            self.tray.activated.connect(self._tray_activated)
            self.tray.messageClicked.connect(lambda: (self.bring_to_front(), self.go("activity")))
            self.tray.show()
            QApplication.instance().setQuitOnLastWindowClosed(False)

        # live project timers and statistic pop-ups
        from .notify import ActivityMonitor, NotificationStack
        self.popups = NotificationStack(root)
        self.activity = ActivityMonitor(self)
        self.activity.notice.connect(self._on_notice)
        state.activity_changed.connect(self._update_bell)
        # radial toolbar over Blender / Resolve / After Effects (not during automated tests)
        self.radial = None
        if not os.environ.get("PROJECTIQ_TEST"):
            self._setup_radial()
            from .pages.spacesaver import Watcher
            self._space_watch = Watcher(self)      # Pro: low-space warnings and the weekly automatic cleanup
        # purchases: pick up a payment finished while ProjectIQ was closed, renewals and cancellations
        self._store_timer = QTimer(self)
        self._store_timer.setInterval(3 * 3600 * 1000)
        self._store_timer.timeout.connect(self._refresh_purchase)
        self._store_timer.start()
        QTimer.singleShot(5000, self._refresh_purchase)
        # "Send to ProjectIQ" run inside DaVinci Resolve while ProjectIQ wasn't waiting: analyse it straight away
        self._resolve_watch = QTimer(self)
        self._resolve_watch.setInterval(1500)
        self._resolve_watch.timeout.connect(self._check_resolve_sent)
        self._resolve_watch.start()
        if not os.environ.get("PROJECTIQ_TEST"):
            QTimer.singleShot(4000, self._install_helpers)
        state.settings_changed.connect(self.activity.apply_settings)
        QApplication.instance().aboutToQuit.connect(self.activity.stop)
        self._update_bell()

        for i, (key, *_r) in enumerate(NAV):
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, activated=lambda k=key: self.go(k))
        for i, (key, *_r) in enumerate(PRO_NAV):
            QShortcut(QKeySequence(f"Ctrl+Shift+{i + 1}"), self, activated=lambda k=key: self.go(k))
        QShortcut(QKeySequence("Ctrl+,"), self, activated=lambda: self.go("settings"))
        QShortcut(QKeySequence("Ctrl+O"), self, activated=lambda: (self.go("analyse"), self.pages["analyse"].browse()))
        self.go("dashboard", animate=False)

    # ------------------------------------------------------------------ content
    def _fill(self, all_pages: bool = True):
        """The sidebar and the pages, in the current colours. all_pages=False: each page is made when it's first needed (or in
        a quiet moment), so the window is ready at once."""
        lay = self.centralWidget().layout()
        self.side = self._sidebar()
        lay.addWidget(self.side)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        from .pages.analyse import AnalysePage
        from .pages.fix import FixPage
        from .pages.forecast import ForecastPage
        from .pages.deliver import CheckPage, ConvertPage
        from .pages.enhance import EnhancePage
        from .pages.spacesaver import SpaceSaverPage
        from .pages.library import LibraryPage
        from .pages.insights import InsightsPage
        from .pages.settings import SettingsPage
        from .pages.ai_analysis import AIAnalysisPage
        from .pages.activity import ActivityPage
        from .pages.nodes import NodesPage
        from .pages.colour import ColourPage
        from .pages.command_centre import CommandCentrePage
        from .pages.pack import PackPage
        from .pages.palettes import PalettesPage
        from .pages.versions import VersionsPage
        self.pages = Pages(self.stack, {
            # free tabs
            "dashboard": CommandCentrePage, "insights": InsightsPage, "analyse": AnalysePage, "forecast": ForecastPage,
            "deliver": CheckPage, "convert": ConvertPage, "activity": ActivityPage, "fix": FixPage, "pack": PackPage,
            "palettes": PalettesPage, "space": SpaceSaverPage, "library": LibraryPage, "nodes": NodesPage, "versions": VersionsPage,
            # Pro tabs
            "ai_analysis": AIAnalysisPage, "doctor": lambda: EnhancePage("doctor"), "optimizer": lambda: FixPage("optimizer"),
            "colour": ColourPage, "settings": SettingsPage,
        })
        if all_pages:
            for i, k in enumerate(self.pages):
                self.pages[k]
                if type(self).on_progress:                   # tells the opening screen how far along it is
                    type(self).on_progress((i + 1) / len(self.pages))

    def restyle(self, mode: str | None = None):
        """New colours, light/dark or heading face, at once and in the same window: a picture of the old look stays up while the
        current page is made again underneath, then the new look spreads out from where it was chosen. The other pages follow
        in quiet moments. Called a moment later than the click, because the clicked button is one of the things replaced."""
        if self._restyling:
            return
        self._restyling = True
        at = QPointF(self.mapFromGlobal(QCursor.pos()))
        QTimer.singleShot(0, lambda: self._restyle(mode or _theme_mode(), at))

    def _restyle(self, mode: str, at: QPointF):
        from PySide6.QtGui import QPixmapCache
        from . import motion, theme as _theme
        from .app import apply_style
        from .widgets import busy
        key = self.current_key()
        seen = self.isVisible() and not self.isMinimized()
        if motion._SWAP is not None:
            motion._SWAP.finish()
        cover = motion.Reveal(self, at if self.rect().contains(at.toPoint()) else None) if seen else None
        self._quiet.stop()
        old = QWidget()
        for w in (self.side, self.stack):
            w.hide()
            self.centralWidget().layout().removeWidget(w)
            w.setParent(old)
        self.nav_group.deleteLater()
        self.nav_indicator = None
        if busy():                                           # a task still reports to the old page: let it finish first
            self._retired.append(old)
            QTimer.singleShot(2000, self._retire)
        else:
            import shiboken6
            shiboken6.delete(old)
        _theme.set_mode(mode)
        icons.pixmap.cache_clear()
        QPixmapCache.clear()
        apply_style(QApplication.instance())
        motion.SWITCHING = True                              # headings come in with the page, already complete
        self._fill(all_pages=False)
        self.centralWidget().invalidate()
        self.go(key, animate=False, now=True)
        self._update_plan()
        self._update_bell()
        self._restyling = False
        if cover is not None:
            self.side.show()
            self.stack.show()
            self.centralWidget().layout().activate()
            motion._lay_out_now(self.centralWidget())
            cover.hide()
            new = self.grab()
            cover.show()
            cover.play(new)
        motion.SWITCHING = False
        self._quiet.start(900)
        self._fit_soon()

    def _fit(self):
        from . import motion
        page = self.stack.currentWidget()
        if page is not None:
            motion.fit_scroll(page)

    def _fit_soon(self):
        for ms in (0, 60, 200, 480, 1000):
            QTimer.singleShot(ms, self._fit)

    def _retire(self):
        from .widgets import busy
        if busy():
            QTimer.singleShot(2000, self._retire)
            return
        for w in self._retired:
            w.deleteLater()
        self._retired = []

    def _make_next(self):
        """One more page, while nothing is moving and no button is held."""
        from . import motion
        if motion.SWITCHING or QApplication.mouseButtons() != Qt.NoButton or QApplication.activePopupWidget() is not None:
            return
        left = self.pages.waiting()
        if not left:
            self._quiet.stop()
            return
        self.pages[left[0]]
        self._quiet.setInterval(220)

    # ------------------------------------------------------------------ sidebar
    def _sidebar(self) -> QFrame:
        sb = QFrame()
        sb.setObjectName("Sidebar")
        sb.setFixedWidth(262)
        v = QVBoxLayout(sb)
        v.setContentsMargins(14, 22, 14, 16)
        v.setSpacing(2)
        brand = QHBoxLayout()
        brand.setSpacing(11)
        brand.setContentsMargins(6, 0, 0, 0)
        from .brand import mark_pixmap
        logo = QLabel()
        logo.setPixmap(mark_pixmap(30, C["accent"]))
        logo.setFixedSize(30, 30)
        brand.addWidget(logo, 0, Qt.AlignVCenter)
        col = QVBoxLayout()
        col.setSpacing(1)
        col.addWidget(label("PROJECTIQ", "Brand"))
        col.addWidget(label("CREATIVE COMPANION", "BrandSub"))
        brand.addLayout(col)
        brand.addStretch(1)
        self.bell = QPushButton(sb)  # floats top-right so it never squeezes the brand text
        self.bell.setObjectName("BellButton")
        self.bell.setIcon(icons.icon("bell", C["text2"], C["text"]))
        self.bell.setIconSize(icons.qsize(17))
        self.bell.setFixedSize(32, 32)
        self.bell.setCursor(Qt.PointingHandCursor)
        self.bell.setToolTip("Activity and pop-ups")
        self.bell.setStyleSheet("QPushButton#BellButton{background:transparent;border:none;border-radius:16px;}"
                                f"QPushButton#BellButton:hover{{background:{C['surface3']};}}")
        self.bell.clicked.connect(lambda: self.go("activity"))
        self.bell_badge = QLabel(self.bell)
        self.bell_badge.setAlignment(Qt.AlignCenter)
        self.bell_badge.setStyleSheet(f"background:{C['accent']};color:white;border-radius:8px;font-size:10px;"
                                      f"font-weight:700;padding:0 4px;")
        self.bell_badge.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.bell_badge.hide()
        self.bell.move(244 - 14 - 32 + 6, 22)
        self.bell.raise_()
        # light / dark switch, next to the bell
        from . import theme as _theme
        self.theme_btn = QPushButton()
        self.theme_btn.setObjectName("ThemeButton")
        dark = _theme.MODE == "dark"
        self.theme_btn.setIcon(icons.icon("sun" if dark else "moon", C["text2"], C["text"]))
        self.theme_btn.setIconSize(icons.qsize(17))
        self.theme_btn.setFixedSize(34, 34)
        self.theme_btn.setCursor(Qt.PointingHandCursor)
        self.theme_btn.setToolTip("Switch to light mode" if dark else "Switch to dark mode")
        self.theme_btn.setStyleSheet("QPushButton#ThemeButton{background:transparent;border:none;border-radius:17px;}"
                                     f"QPushButton#ThemeButton:hover{{background:{C['surface3']};}}")
        self.theme_btn.clicked.connect(lambda: self.switch_theme("light" if _theme.MODE == "dark" else "dark"))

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
        from .motion import NavIndicator
        self.nav_indicator = NavIndicator(holder)
        holder.installEventFilter(self)
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: dict[str, QPushButton] = {}
        self.pro_tags: dict[str, QLabel] = {}

        def add(key, text, ic, tip, lay=nv):
            b = QPushButton("  " + text.replace("&", "&&"))   # a single & would underline the next letter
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
        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        sb_btn = add("settings", "Settings", "settings", "Settings  (Ctrl+,)", bottom)
        sb_btn.setProperty("static", "true")  # outside the liquid indicator: keeps its own checked style
        bottom.setStretch(0, 1)
        bottom.addWidget(self.theme_btn, 0, Qt.AlignVCenter)
        v.addLayout(bottom)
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
        f.mouseReleaseEvent = lambda e: self._plan_clicked()
        self._update_plan()
        return f

    def _refresh_purchase(self):
        from ..core import store
        if not store.configured():
            return
        before = get_license().plan
        pending = bool(get_db().get_setting("store.pending_since"))

        def job(progress=None, cancel=None):
            store.refresh_if_due(force=pending)

        def done(_):
            after = get_license().plan
            if after != before:
                state.license_changed.emit()
                if after == "pro":
                    get_db().set_setting("store.pending_since", None)
                    state.toast.emit("Your purchase is confirmed — ProjectIQ Pro is unlocked", "good")
        from .widgets import run_bg
        run_bg(job, done, lambda m: None)

    def _plan_clicked(self):
        if get_license().is_paid() or get_license().plan in ("trial", "early"):
            self.go("settings")
            self.pages["settings"].show_section("account")
        else:
            from .paywall import PaywallDialog
            PaywallDialog(self).exec()

    def _update_plan(self):
        lic = get_license()
        plan = lic.plan
        for feature, tag in getattr(self, "pro_tags", {}).items():
            unlocked = lic.has(feature)
            partly_free = not self.pro_locked.get(feature, True)
            tag.setText("PRO" if unlocked or partly_free else "🔒 PRO")
            tag.setToolTip(("Free during early access" if plan == "early" else "Included in your plan") if unlocked else
                           "Basic version free · advanced features with ProjectIQ Pro" if partly_free else
                           "Unlock with ProjectIQ Pro")
        self.plan_title.setText({"owner": "Owner licence", "pro": "ProjectIQ Pro", "trial": "Pro trial",
                                 "early": "Early access", "free": "Free plan"}[plan])
        self.plan_sub.setText({"owner": "Everything unlocked", "pro": "All features unlocked",
                               "early": "Every Pro feature, free for now",
                               "trial": f"{lic.trial_days_left()} days left",
                               "free": "Get Pro · from $10.83/mo"}[plan])

    # ------------------------------------------------------------------ navigation
    def _go_analyse(self, *_):
        self.go("analyse")

    def _go_fix(self, *_):
        self.go("fix")

    def _check_resolve_sent(self):
        from ..core.analysis import resolve_sent_file
        page = self.pages.get("analyse")
        if page is None or page.worker is not None or not resolve_sent_file().exists():
            return
        self.go("analyse")
        self.bring_to_front()
        page.start_live()

    def _go_recommend(self, *_):
        self.go("analyse")

    def _toast(self, text, kind):
        if get_db().get_setting("notifications.toasts", True):
            Toast(self.centralWidget(), text, kind)

    def go(self, key: str, animate: bool = True, now: bool = False):
        page = self.pages.get(key)
        if page is None:
            return
        btn = self.nav_buttons[NAV_PARENT.get(key, key)]
        btn.setChecked(True)
        self.centralWidget().set_scene(key)           # each section has its own background
        self._move_indicator(btn, animate)
        from .perf import hub
        if key == "dashboard":
            hub().start()
        else:
            hub().stop()                  # the live feed only runs while something shows it
        if self.stack.currentWidget() is page:
            if hasattr(page, "on_show"):
                QTimer.singleShot(0, page, page.on_show)     # first open, or a click on the tab you're on: refresh
            return
        from . import motion
        old = self.stack.currentWidget()
        animate = animate and old is not None and motion.motion_enabled() and self.isVisible()
        if not animate:
            self.stack.setCurrentWidget(page)
            if hasattr(page, "on_show"):
                page.on_show() if now else QTimer.singleShot(0, page, page.on_show)
            return
        keys = list(self.pages)
        way = 1 if keys.index(key) >= keys.index(self.current_key()) else -1
        snap = old.grab()
        motion.SWITCHING = True
        self.stack.setCurrentWidget(page)
        if hasattr(page, "on_show"):
            try:
                page.on_show()                     # fill it in first, so the picture that slides in is the real page
            except Exception:
                QTimer.singleShot(0, page, page.on_show)
        motion._lay_out_now(page)
        motion.page_transition(self.stack, snap, page, way)
        self._fit_soon()

    # ------------------------------------------------------------------ radial toolbar
    def _setup_radial(self):
        from .radial import RadialController
        self.radial = RadialController(self)
        self.radial.action.connect(self.radial_action)
        self.radial.start()

    def _open_project_path(self, app: str) -> str | None:
        from ..core import activity
        import os
        its = [i for i in activity.scan_open_projects(tracking=False)["items"] if i["app"] == app]
        for i in its:
            if i.get("path") and os.path.exists(i["path"]):
                return i["path"]
        return None

    def radial_action(self, app: str, key: str):
        """A pick from the radial toolbar while working in Blender / Resolve / After Effects."""
        from ..core import versions
        from .widgets import run_bg
        needs_file = key in ("nodes", "backup") or (key == "pack" and app != "resolve") or (key == "analyse" and app == "blender")
        path = self._open_project_path(app) if needs_file else None
        if needs_file and not path:
            state.notify.emit("ProjectIQ", "Save the project first — ProjectIQ works on the saved file.")
            return
        if key == "backup":
            run_bg(lambda progress=None, cancel=None: versions.snapshot(path, reason="radial", force=True),
                   lambda f: (state.versions_changed.emit(),
                              state.notify.emit("Backed up", f"{os.path.basename(path)} is saved as a version.")),
                   lambda m: state.notify.emit("Backup failed", m))
            return
        self.bring_to_front()
        if key == "analyse":
            if app == "blender":
                self.go("analyse")
                state.analyse_path.emit(path)
            else:
                self.go("analyse")
                state.analyse_live.emit(app)
        elif key in ("media", "expressions"):
            self.go("analyse")
            state.analyse_live.emit(app)
        elif key == "nodes":
            self.go("nodes")
            self.pages["nodes"].save_from_blend(path)
        elif key == "fusion":
            self.go("nodes")
            self.pages["nodes"].paste_fusion()
        elif key == "pack":
            self.go("pack")
            self.pages["pack"].set_path(path or "resolve://")
        elif key == "colour":
            self.go("colour")
            self.pages["colour"]._use_open(app)
        elif key == "monitor":
            self.go("dashboard")
        elif key == "doctor":
            self.go("doctor")

    def current_key(self) -> str:
        cur = self.stack.currentWidget()
        return next((k for k, p in self.pages.made.items() if p is cur), "dashboard")

    def switch_theme(self, choice: str) -> bool:
        """Light / dark / system, applied at once, in the same window and on the same page. Timers keep running; a task
        in progress finishes in the background."""
        from . import theme as _theme
        choice = _theme.choice_name(choice)
        db = get_db()
        db.set_setting("appearance.mode", choice)
        if _theme.resolve(choice) == _theme.MODE:
            return False
        self.restyle(_theme.resolve(choice))
        return True

    def _install_helpers(self):
        """Keep ProjectIQ's in-app helpers (activity per task, Blender node panel…) installed and up to date —
        silently, for everything that doesn't need a Windows permission prompt."""
        from ..core import helpers
        from .widgets import run_bg
        run_bg(lambda progress=None, cancel=None: helpers.auto_install(), lambda _r: None, lambda _m: None)

    def _move_indicator(self, btn, animate=True):
        ind = getattr(self, "nav_indicator", None)
        if ind is None:
            return
        if btn.parentWidget() is ind.parentWidget():
            ind.move_to(btn, animate)
        else:  # Settings sits outside the scrolling list: it uses its own checked style
            ind.move_to(None)

    def eventFilter(self, obj, e):
        from PySide6.QtCore import QEvent
        if obj is getattr(self.nav_indicator, "parentWidget", lambda: None)() and e.type() in (QEvent.Resize,
                                                                                                QEvent.LayoutRequest):
            QTimer.singleShot(0, self.nav_indicator, self.nav_indicator.resync)
        return False

    def _apply_effects(self):
        db = get_db()
        self.centralWidget().set_animated(bool(db.get_setting("appearance.animations", True)))
        self.centralWidget().invalidate()

    def _notify(self, title: str, body: str):
        if self.tray and get_db().get_setting("notifications.enabled", True) and not self.isActiveWindow():
            self.tray.showMessage(title, body, QSystemTrayIcon.Information, 5000)

    # ------------------------------------------------------------------ statistic pop-ups
    def _on_notice(self, n):
        db = get_db()
        if self.isVisible() and not self.isMinimized() and self.isActiveWindow():
            self.popups.push(n, self._notice_action)
        elif self.tray and db.get_setting("notifications.enabled", True):
            ic = {"warning": QSystemTrayIcon.Warning, "critical": QSystemTrayIcon.Critical}.get(
                n.level, QSystemTrayIcon.Information)
            self.tray.showMessage(n.title, n.body, ic, 9000)
        elif self.isVisible():
            self.popups.push(n, self._notice_action)
        self._update_bell()

    def _notice_action(self, action: str, n):
        self.bring_to_front()
        if action == "analyse" and n.path:
            state.analyse_path.emit(n.path)
        else:
            self.go("activity")

    def _update_bell(self):
        from ..core.activity import unread_count
        n = unread_count(get_db())
        self.bell_badge.setVisible(n > 0)
        self.bell_badge.setText(str(n) if n < 100 else "99+")
        self.bell_badge.adjustSize()
        w = max(16, self.bell_badge.width())
        self.bell_badge.setGeometry(32 - w + 2, 0, w, 16)
        self.bell.setToolTip(f"Activity · {n} new pop-up{'s' if n != 1 else ''}" if n else "Activity and pop-ups")
        if self.tray:
            self.tray.setToolTip(self._tray_tip())

    def _tray_tip(self) -> str:
        live = list(self.activity.tracker.live.values()) if hasattr(self, "activity") else []
        if not live:
            return "ProjectIQ"
        import time as _t
        from ..core.activity import fmt_dur
        return "ProjectIQ — " + ", ".join(f"{s['name']} {fmt_dur(_t.time() - s['started'])}" for s in live[:3])

    # ------------------------------------------------------------------ tray
    def _build_tray_menu(self):
        m = QMenu(self)
        m.addAction("Open ProjectIQ", self.bring_to_front)
        m.addAction("Activity", lambda: (self.bring_to_front(), self.go("activity")))
        m.addSeparator()
        self.act_dnd = QAction("Do not disturb", m, checkable=True)
        self.act_dnd.toggled.connect(lambda v: (get_db().set_setting("notify.dnd", v), state.settings_changed.emit()))
        m.addAction(self.act_dnd)
        self.act_track = QAction("Track project time", m, checkable=True)
        self.act_track.toggled.connect(self._set_tracking)
        m.addAction(self.act_track)
        m.addSeparator()
        m.addAction("Quit ProjectIQ", self.quit_app)
        m.aboutToShow.connect(self._sync_tray_menu)
        self.tray.setContextMenu(m)
        self._tray_menu = m

    def _sync_tray_menu(self):
        from ..core.activity import setting
        db = get_db()
        for act, key in ((self.act_dnd, "notify.dnd"), (self.act_track, "activity.tracking")):
            act.blockSignals(True)
            act.setChecked(bool(setting(db, key)))
            act.blockSignals(False)

    def _set_tracking(self, v: bool):
        get_db().set_setting("activity.tracking", v)
        self.activity.apply_settings()
        state.settings_changed.emit()

    def _tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.bring_to_front()

    def bring_to_front(self):
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def quit_app(self):
        self._quitting = True
        if getattr(self, "radial", None) is not None:
            self.radial.stop()
        from .perf import hub
        hub().shutdown()
        if self.tray:
            self.tray.hide()
        QApplication.instance().quit()

    def changeEvent(self, e):
        from PySide6.QtCore import QEvent
        if e.type() == QEvent.WindowStateChange:
            from .perf import hub
            if self.isMinimized():
                hub().stop()
            elif self.current_key() == "dashboard":
                hub().start()
        super().changeEvent(e)

    def hideEvent(self, e):
        from .perf import hub
        hub().stop()
        super().hideEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        if hasattr(self, "stack") and self.current_key() == "dashboard":
            from .perf import hub
            hub().start()

    def closeEvent(self, e):
        db = get_db()
        if self.tray and not self._quitting and db.get_setting("app.close_to_tray", True):
            e.ignore()
            self.hide()
            if not db.get_setting("app.tray_hint_shown", False):
                db.set_setting("app.tray_hint_shown", True)
                self.tray.showMessage("ProjectIQ is still running",
                                      "It keeps timing your projects and popping up stats from the notification "
                                      "area. Right-click the icon to quit.", QSystemTrayIcon.Information, 8000)
            return
        if self.tray:
            self.tray.hide()
        super().closeEvent(e)


def _logo_pixmap(size: int):
    from PySide6.QtGui import QPixmap
    from .liquid import logo_image
    img = logo_image(size * 3, small=size <= 32)
    pm = QPixmap.fromImage(img)
    pm.setDevicePixelRatio(3)
    return pm
