"""Settings: appearance, connected apps, hardware, library locations, storage, notifications, updates, AI,
account & subscription."""
from __future__ import annotations

import json
import os
import shutil
import ssl
import urllib.request
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QLineEdit,
                               QMessageBox, QPushButton, QRadioButton, QVBoxLayout, QWidget, QApplication)

from ... import __version__
from ...core import ai
from ...core.analysis import hardware
from ...core.apps import detect_apps, set_app_path
from ...core.db import get_db
from ...core.hardware import primary_gpu
from ...core.licensing import get_license
from ...core.paths import data_dir, optimised_dir, thumbs_dir
from ...core.findings import fmt_bytes
from ...core import library as lib
from .. import icons, theme
from ..state import state
from ..theme import APP_COLORS, APP_LABELS, C
from ..widgets import (Card, IconBadge, IconLabel, Pill, button, card_header, clear_layout, hbox, label, run_bg,
                       scroll, vbox, ago)

SECTIONS = [("appearance", "Appearance", "palette"), ("apps", "Connected apps", "link"),
            ("hardware", "Hardware profile", "cpu"), ("library", "Library locations", "folder"),
            ("storage", "Storage", "disk"), ("notifications", "Notifications", "bell"),
            ("updates", "Updates", "download"), ("ai", "AI", "sparkle"),
            ("account", "Account & subscription", "user")]


def _dir_size(p: Path) -> int:
    total = 0
    if p.exists():
        for root, _, files in os.walk(p):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
    return total


class SettingsPage(QWidget):
    def __init__(self):
        super().__init__()
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        nav = QFrame()
        nav.setObjectName("SettingsNav")
        nav.setStyleSheet(f"QFrame#SettingsNav{{background:{C['bg']};border-right:1px solid {C['border']};}}")
        nav.setFixedWidth(240)
        nl = QVBoxLayout(nav)
        nl.setContentsMargins(14, 28, 14, 14)
        nl.setSpacing(2)
        nl.addWidget(label("Settings", "H1"))
        nl.addSpacing(14)
        self.group = QButtonGroup(self)
        self.btns = {}
        for key, text, ic in SECTIONS:
            b = QPushButton("  " + text.replace("&", "&&"))
            b.setObjectName("ListItem")
            b.setCheckable(True)
            b.setIcon(icons.icon(ic, C["text3"], C["text"]))
            b.setIconSize(icons.qsize(16))
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.show_section(k))
            self.group.addButton(b)
            self.btns[key] = b
            nl.addWidget(b)
        nl.addStretch(1)
        nl.addWidget(label(f"ProjectIQ {__version__}", "Faint"))
        root.addWidget(nav)
        self.body_w = QWidget()
        self.body = QVBoxLayout(self.body_w)
        self.body.setContentsMargins(36, 30, 36, 36)
        self.body.setSpacing(16)
        root.addWidget(scroll(self.body_w), 1)
        self.section = "appearance"
        state.license_changed.connect(self._on_license)
        self.show_section("appearance")


    def _on_license(self):
        if self.section == "account":
            self.show_section("account")
    def on_show(self):
        self.show_section(self.section)

    def show_section(self, key: str):
        self.section = key
        self.btns[key].setChecked(True)
        clear_layout(self.body)
        getattr(self, f"_s_{key}")()
        self.body.addStretch(1)

    def _title(self, t, sub):
        self.body.addLayout(vbox(label(t, "H1"), label(sub, "Muted"), spacing=4))

    # ------------------------------------------------------------------ appearance
    def _s_appearance(self):
        db = get_db()
        self._title("Appearance", "Make ProjectIQ feel like yours")
        c = Card(padding=20)
        mode_card = Card(padding=20)
        mode_card.lay.addLayout(card_header("Light or dark", "Light liquid glass, a darker look for night work, or "
                                                             "follow Windows"))
        mrow = hbox(spacing=10)
        cur_mode = theme.choice_name(db.get_setting("appearance.mode", theme.DEFAULT_MODE))
        for key, text in theme.CHOICES.items():
            mb = QPushButton(text)
            mb.setObjectName("Chip")
            mb.setCheckable(True)
            mb.setChecked(key == cur_mode)
            mb.setCursor(Qt.PointingHandCursor)
            mb.clicked.connect(lambda _=False, k=key: self._set_mode(k))
            mrow.addWidget(mb)
        mrow.addStretch(1)
        mode_card.lay.addLayout(mrow)
        mode_card.lay.addWidget(label("Switches instantly — no restart. The moon / sun button at the top of the "
                                      "sidebar does the same.", "Faint", wrap=True))
        self.body.addWidget(mode_card)
        rad = Card(padding=20)
        rad.lay.addLayout(card_header("Radial toolbar", "A ring of ProjectIQ tools right where you're working in "
                                                        "Blender, After Effects or DaVinci Resolve"))
        from PySide6.QtWidgets import QCheckBox as _QCB
        b1 = _QCB("Show the ProjectIQ button at the screen edge while one of those apps is in front")
        b1.setChecked(bool(db.get_setting("radial.button", True)))
        b2 = _QCB("Open the ring with Ctrl + Alt + Space")
        b2.setChecked(bool(db.get_setting("radial.hotkey", True)))

        def _apply(key, on):
            get_db().set_setting(key, bool(on))
            rc = getattr(self.window(), "radial", None)
            if rc is not None:
                rc.apply_settings()
        b1.toggled.connect(lambda on: _apply("radial.button", on))
        b2.toggled.connect(lambda on: _apply("radial.hotkey", on))
        rad.lay.addWidget(b1)
        rad.lay.addWidget(b2)
        rad.lay.addLayout(hbox(button("Try it", None, "radial", on_click=self._try_radial),
                               label("Drag the button up or down to move it.", "Faint"), None, spacing=10))
        self.body.addWidget(rad)
        c.lay.addLayout(card_header("Colour palette", "Drives the gradients, the 3D liquid and the glass tints"))
        row = hbox(spacing=10)
        cur = theme.accent_name(db.get_setting("appearance.accent", theme.DEFAULT_ACCENT))
        for name, cols in theme.GRADIENTS.items():
            b = QPushButton(name)
            b.setCheckable(True)
            b.setChecked(name == cur)
            b.setCursor(Qt.PointingHandCursor)
            grad = (f"qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {theme.rgba(cols[0], 0.9)},"
                    f"stop:0.55 {theme.rgba(cols[1], 0.9)},stop:1 {theme.rgba(cols[2], 0.9)})")
            b.setStyleSheet(f"QPushButton{{border:{('2px solid ' + C['text']) if name == cur else '1px solid rgba(255,255,255,0.35)'};"
                            f"border-radius:14px;padding:9px 18px;background:{grad};color:#FFFFFF;font-weight:600;}}")
            b.clicked.connect(lambda _=False, n=name: self._set_accent(n))
            row.addWidget(b)
        row.addStretch(1)
        c.lay.addLayout(row)
        c.lay.addWidget(label("Buttons, glass and the 3D liquid change straight away; a few icons and the logo "
                              "update the next time ProjectIQ starts.", "Faint", wrap=True))
        self.body.addWidget(c)
        c3 = Card(padding=20)
        c3.lay.addLayout(card_header("3D & liquid glass", "Rendered on your CPU; turn off on slower PCs or to save "
                                                         "battery"))
        fx = QCheckBox("3D liquid effects (Dashboard, Pro pages)")
        fx.setChecked(db.get_setting("appearance.effects_3d", True))
        fx.toggled.connect(lambda v: (db.set_setting("appearance.effects_3d", v), state.settings_changed.emit()))
        c3.lay.addWidget(fx)
        self.body.addWidget(c3)
        c2 = Card(padding=20)
        c2.lay.addLayout(card_header("Motion & behaviour"))
        anim = QCheckBox("Smooth transitions and animations")
        anim.setChecked(db.get_setting("appearance.animations", True))
        anim.toggled.connect(lambda v: (db.set_setting("appearance.animations", v), state.settings_changed.emit()))
        c2.lay.addWidget(anim)
        start = QComboBox()
        start.addItems(["Dashboard", "Analyse", "Library", "Insights"])
        start.setCurrentText(db.get_setting("appearance.start_page", "Dashboard"))
        start.currentTextChanged.connect(lambda v: db.set_setting("appearance.start_page", v))
        c2.lay.addLayout(hbox(label("Open on start"), None, start))
        self.body.addWidget(c2)

    def _try_radial(self):
        rc = getattr(self.window(), "radial", None)
        from ..radial import RadialController
        if rc is None:
            rc = RadialController(self)
            rc.action.connect(lambda a, k: getattr(self.window(), "radial_action", lambda *_: None)(a, k))
            self._radial_demo = rc
        rc.open_menu(app="blender")

    def _set_mode(self, key: str):
        win = self.window()
        if hasattr(win, "switch_theme"):
            if win.switch_theme(key):
                return                       # the window was rebuilt in the new look (already on this page)
        else:
            get_db().set_setting("appearance.mode", key)
        self.show_section("appearance")

    def _set_accent(self, name):
        get_db().set_setting("appearance.accent", name)
        theme.set_accent(name)
        from ..app import apply_style
        apply_style(QApplication.instance())
        icons.pixmap.cache_clear()
        win = self.window()
        if hasattr(win, "pages"):            # rebuild in place so every icon and chart picks up the accent now
            from ..app import rebuild_window
            rebuild_window(win, theme.MODE)
            state.toast.emit(f"Accent set to {name}.", "good")
            return
        state.settings_changed.emit()
        self.show_section("appearance")
        state.toast.emit(f"Accent set to {name}.", "good")

    # ------------------------------------------------------------------ apps
    def _s_apps(self):
        self._title("Connected apps", "ProjectIQ detects installed versions automatically. You can also point it to "
                                      "an executable manually.")
        apps = detect_apps()
        db = get_db()
        for key in ("blender", "resolve", "aftereffects", "unreal"):
            a = apps[key]
            c = Card(padding=18)
            status = Pill("Connected" if a["installed"] else "Not found", C["good"] if a["installed"] else C["text3"])
            c.lay.addLayout(hbox(IconBadge(key, APP_COLORS[key], 38, 20),
                                 vbox(label(APP_LABELS[key], "H2"),
                                      label(a["path"] or "Not detected on this PC", "Mono", sel=True), spacing=3),
                                 None, status, spacing=12))
            how = {"blender": "Analyses .blend files in a background Blender process (factory settings, scripts "
                              "disabled). Required for Blender analysis, Fix and Scene Doctor.",
                   "resolve": ".drp exports are analysed without Resolve. For live analysis of the open project, "
                              "Resolve Studio with External scripting set to Local is required.",
                   "aftereffects": ".aep/.aepx files are analysed without After Effects. Fix uses After Effects "
                                   "to create the optimised copy. For exact data run ProjectIQ_Export.jsx.",
                   "unreal": ".uproject projects are analysed from their files (settings, content, caches and the "
                             "latest editor log) without opening the editor. Rendering and colour looks use the "
                             "Unreal Editor that matches the project's engine version."}[key]
            c.lay.addWidget(label(how, "Faint", wrap=True))
            if a["installed"]:
                c.lay.addLayout(self._helper_row(key))
            if len(a["candidates"]) > 1:
                c.lay.addWidget(label("Other versions found: " + ", ".join(x["version"] or x["path"]
                                                                           for x in a["candidates"][1:]), "Faint", wrap=True))
            row = hbox(spacing=8)
            row.addWidget(button("Locate executable…", icon_name="folder",
                                 on_click=lambda _=False, k=key: self._locate(k)))
            if a["manual"]:
                row.addWidget(button("Use auto-detect", "Ghost", "refresh",
                                     on_click=lambda _=False, k=key: (set_app_path(k, None), state.apps_changed.emit(),
                                                                      self.show_section("apps"))))
            en = QCheckBox("Enable integration")
            en.setChecked(a["enabled"])
            en.toggled.connect(lambda v, k=key: (db.set_setting(f"app_enabled.{k}", v), state.apps_changed.emit()))
            row.addStretch(1)
            row.addWidget(en)
            if key == "aftereffects":
                row.insertWidget(1, button("Save export script…", "Ghost", "download", on_click=self._save_jsx))
            c.lay.addLayout(row)
            self.body.addWidget(c)

    def _helper_row(self, key: str):
        """ProjectIQ's small helper inside the app: activity per task (modelling, Color page…), Blender's node
        panel and Ctrl+Shift+V paste."""
        from ...core import helpers
        what = {"blender": "Helper in Blender: time per activity, Node Library panel, Ctrl+Shift+V paste",
                "aftereffects": "Helper in After Effects: time per activity and the open project",
                "unreal": "Helper in the Unreal Editor: time per activity (uses the Python Editor Script Plugin — switched on for "
                          "projects you open from ProjectIQ)",
                "resolve": "Pages (Edit, Color, Fusion…) come from Resolve's scripting — nothing to install"}[key]
        row = hbox(spacing=8)
        if key == "resolve":
            row.addWidget(label("✓ " + what, "Faint", wrap=True), 1)
            return row
        st = {"blender": helpers.blender_status, "aftereffects": helpers.ae_status,
              "unreal": helpers.unreal_status}[key]()
        row.addWidget(label(("✓ " if st["ok"] else "") + what, "Faint", wrap=True), 1)
        if not st["ok"]:
            row.addWidget(button("Install helper", "Ghost", "download",
                                 on_click=lambda _=False, k=key: self._install_helper(k)))
        return row

    def _install_helper(self, key: str):
        from ...core import helpers
        try:
            if key == "blender":
                n = len(helpers.install_blender())
                msg = f"Installed for {n} Blender version{'s' if n != 1 else ''}. Restart Blender to load it."
            elif key == "aftereffects":
                res = helpers.install_ae(elevate=True)
                msg = ("Installed. Restart After Effects to load it." if not res["needs_admin"] else
                       "Windows didn't allow writing to After Effects' Scripts folder. Run ProjectIQ as "
                       "administrator once and try again.")
                if res["prefs_changed"]:
                    msg += " “Allow Scripts to Write Files” is now on."
            else:
                helpers.install_unreal()
                msg = "Installed. Restart the Epic Games Launcher and the Unreal Editor to load it."
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Install helper", str(exc))
            return
        QMessageBox.information(self, "Install helper", msg)
        self.show_section("apps")

    def _locate(self, key):
        filt = "Applications (*.exe)" if os.name == "nt" else "All files (*)"
        f, _ = QFileDialog.getOpenFileName(self, f"Locate {APP_LABELS[key]}", "C:/Program Files" if os.name == "nt" else "/", filt)
        if f:
            set_app_path(key, f)
            state.apps_changed.emit()
            self.show_section("apps")

    def _save_jsx(self):
        from ...core.paths import integration_script
        f, _ = QFileDialog.getSaveFileName(self, "Save After Effects export script",
                                           str(Path.home() / "Documents" / "ProjectIQ_Export.jsx"), "Script (*.jsx)")
        if f:
            shutil.copy(integration_script("aftereffects", "ProjectIQ_Export.jsx"), f)
            state.toast.emit("Script saved. In After Effects: File › Scripts › Run Script File.", "good")

    # ------------------------------------------------------------------ hardware
    def _s_hardware(self):
        self._title("Hardware profile", "Used to decide whether a project is limited by GPU memory, system RAM or "
                                        "compute. Predictions are estimates unless benchmarked.")
        hw, _ = hardware()
        c = Card(padding=20)
        gpu = primary_gpu(hw)
        for ic, k, v in (("cpu", "Processor", f"{hw.get('cpu')} · {hw.get('cpu_cores')} cores / {hw.get('cpu_threads')} threads"),
                         ("gpu", "Graphics", ", ".join(f"{g['name']} · {g['vram_gb']:.0f} GB" if g.get("vram_gb") else g["name"]
                                                       for g in hw.get("gpus", [])) or "No GPU detected"),
                         ("memory", "Memory", f"{hw.get('ram_gb')} GB ({hw.get('ram_available_gb')} GB available)"),
                         ("disk", "Storage", " · ".join(f"{s['mount']} {s['free_gb']:.0f} GB free of {s['total_gb']:.0f}"
                                                        for s in hw.get("storage", [])) or "—"),
                         ("settings", "System", hw.get("os", ""))):
            c.lay.addLayout(hbox(IconLabel(ic, C["text3"], 17), label(k, "Muted"), None,
                                 label(v, wrap=True, sel=True), spacing=10))
        self.body.addWidget(c)
        db = get_db()
        c2 = Card(padding=20)
        c2.lay.addLayout(card_header("Overrides", "Correct values ProjectIQ couldn't detect (for example VRAM on some "
                                                  "AMD/Intel drivers)"))
        vram = QLineEdit(str(db.get_setting("hw.vram_override", "") or ""))
        vram.setPlaceholderText(f"Detected: {gpu['vram_gb'] if gpu else 0} GB")
        vram.setMaximumWidth(180)

        def save_vram():
            try:
                val = float(vram.text()) if vram.text().strip() else None
            except ValueError:
                return
            db.set_setting("hw.vram_override", val)
            hardware(refresh=True)
            state.toast.emit("Hardware override saved", "good")
        vram.editingFinished.connect(save_vram)
        c2.lay.addLayout(hbox(label("GPU memory (GB)"), None, vram))
        c2.lay.addLayout(hbox(None, button("Re-detect hardware", icon_name="refresh",
                                           on_click=lambda: (hardware(refresh=True), self.show_section("hardware")))))
        self.body.addWidget(c2)

    # ------------------------------------------------------------------ library
    def _s_library(self):
        self._title("Library locations", "Folders are indexed in place. ProjectIQ never moves or changes your files.")
        c = Card(padding=18)
        roots = get_db().query("SELECT * FROM library_roots ORDER BY path")
        if not roots:
            c.lay.addWidget(label("No folders yet.", "Muted"))
        for r in roots:
            n = get_db().one("SELECT COUNT(*) n FROM assets WHERE root_id=?", (r["id"],))["n"]
            c.lay.addLayout(hbox(IconLabel("folder", C["text3"], 17),
                                 vbox(label(r["path"], "H3"), label(f"{n:,} assets · last scan {ago(r['last_scan'])}",
                                                                    "Faint"), spacing=1), None,
                                 button("Remove", "Ghost", "x", on_click=lambda _=False, rid=r["id"]: (
                                     lib.remove_root(rid), state.library_changed.emit(), self.show_section("library"))),
                                 spacing=10))
        c.lay.addLayout(hbox(button("Add folder…", "Primary", "folder-plus", on_click=self._add_root), None))
        self.body.addWidget(c)

    def _add_root(self):
        d = QFileDialog.getExistingDirectory(self, "Add a library folder")
        if d:
            rid = lib.add_root(d)
            self.window().go("library")
            self.window().pages["library"].scan(rid)

    # ------------------------------------------------------------------ storage
    def _s_storage(self):
        self._title("Storage", "Where ProjectIQ keeps its data")
        dd = data_dir()
        items = [("Database & reports", dd / "projectiq.db", None),
                 ("Thumbnail cache", thumbs_dir(), "thumbs"),
                 ("Scene Doctor previews", dd / "previews", "previews"),
                 ("Optimised copies", optimised_dir(), None)]
        c = Card(padding=18)
        for name, path, clear in items:
            size = path.stat().st_size if path.is_file() else _dir_size(path)
            row = hbox(IconLabel("disk", C["text3"], 16), vbox(label(name, "H3"), label(str(path), "Faint"), spacing=1),
                       None, label(fmt_bytes(size), "Muted"), spacing=10)
            row.addWidget(button("Open", "Ghost", "external",
                                 on_click=lambda _=False, p=path: QDesktopServices.openUrl(
                                     QUrl.fromLocalFile(str(p if p.is_dir() else p.parent)))))
            if clear:
                row.addWidget(button("Clear", "Ghost", "trash", on_click=lambda _=False, p=path, k=clear: self._clear(p, k)))
            c.lay.addLayout(row)
        self.body.addWidget(c)
        c2 = Card(padding=18)
        c2.lay.addLayout(card_header("Reset", "Deletes ProjectIQ's own data (reports, library index, settings). Your "
                                              "projects, assets and optimised copies are not touched."))
        c2.lay.addLayout(hbox(button("Reset ProjectIQ data…", icon_name="trash", on_click=self._reset), None))
        self.body.addWidget(c2)

    def _clear(self, p: Path, kind: str):
        shutil.rmtree(p, ignore_errors=True)
        p.mkdir(parents=True, exist_ok=True)
        if kind == "thumbs":
            get_db().execute("UPDATE assets SET thumb=NULL, mtime=0")
            state.toast.emit("Thumbnail cache cleared. Rescan folders to rebuild thumbnails.", "good")
        self.show_section("storage")

    def _reset(self):
        if QMessageBox.question(self, "Reset ProjectIQ", "Delete all reports, library index and settings?\n"
                                                         "This can't be undone.") != QMessageBox.Yes:
            return
        db = get_db()
        for t in ("collection_assets", "collections", "assets", "library_roots", "optimisations", "reports",
                  "projects", "hardware_profiles", "conversations", "work_sessions",
                  "notifications"):
            db.execute(f"DELETE FROM {t}")
        mon = getattr(self.window(), "activity", None)
        if mon is not None:
            mon.tracker.live.clear()
        keep = {"trial_started", "license_key"}
        for r in db.query("SELECT key FROM settings"):
            if r["key"] not in keep:
                db.execute("DELETE FROM settings WHERE key=?", (r["key"],))
        state.reports_changed.emit()
        state.library_changed.emit()
        state.activity_changed.emit()
        state.toast.emit("ProjectIQ data reset", "good")
        self.show_section("storage")

    # ------------------------------------------------------------------ notifications
    def _s_notifications(self):
        from ...core import activity, autostart
        db = get_db()
        self._title("Notifications", "Live project timers, statistic pop-ups and background alerts")

        def mon():
            return getattr(self.window(), "activity", None)

        def toggle(key):
            def f(v):
                db.set_setting(key, v)
                if mon():
                    mon().apply_settings()
            return f

        c = Card(padding=18, spacing=10)
        c.lay.addLayout(card_header("Project time & stat pop-ups",
                                    "ProjectIQ spots open Blender, Resolve and After Effects projects from their "
                                    "window titles and times them — it never opens or changes the project."))
        for key, text in (("activity.tracking", "Track how long each project is open"),
                          ("notify.session_start", "Pop up when a project opens — time spent so far and its last "
                                                   "health score"),
                          ("notify.session_end", "Pop up a session summary when a project closes"),
                          ("notify.memory", "Warn when the application is using most of your RAM"),
                          ("notify.growth", "Warn when a project file grows sharply in one session"),
                          ("notify.disk", "Warn when the project's drive is nearly full"),
                          ("notify.dnd", "Do not disturb — keep timing, but hide every pop-up")):
            cb = QCheckBox(text)
            cb.setChecked(bool(activity.setting(db, key)))
            cb.toggled.connect(toggle(key))
            c.lay.addWidget(cb)

        def combo(key, options):
            cb = QComboBox()
            for text, val in options:
                cb.addItem(text, val)
            cur = int(activity.setting(db, key) or 0)
            idx = next((i for i, (_, v) in enumerate(options) if v == cur), 0)
            cb.setCurrentIndex(idx)
            cb.currentIndexChanged.connect(lambda i: db.set_setting(key, cb.itemData(i)))
            return cb
        c.lay.addLayout(hbox(label("Pop up a time milestone every"),
                             combo("notify.milestone_minutes", [("Off", 0), ("30 minutes", 30), ("1 hour", 60),
                                                                ("2 hours", 120)]), None, spacing=10))
        c.lay.addLayout(hbox(label("Remind me to save after"),
                             combo("notify.save_reminder_minutes", [("Off", 0), ("15 minutes", 15),
                                                                    ("30 minutes", 30), ("45 minutes", 45),
                                                                    ("1 hour", 60)]),
                             label("of active work without saving", "Muted"), None, spacing=10))

        def sample():
            win = self.window()
            n = activity.Notice("milestone", "scene.blend — 2h 00m and counting",
                                "Open for 2h 00m · 1h 34m active\nToday overall 3h 12m · all-time on this project "
                                "14h 05m", "blender", "sample", None, "activity", "info")
            if hasattr(win, "popups"):
                win.popups.push(n, win._notice_action)
        c.lay.addLayout(hbox(button("Show a sample pop-up", icon_name="sparkle", on_click=sample), None))
        self.body.addWidget(c)

        c2 = Card(padding=18, spacing=10)
        c2.lay.addLayout(card_header("Background", "Pop-ups reach you as Windows notifications while you work in "
                                                   "another app"))
        for key, text, default in (("app.close_to_tray", "Keep running in the notification area when the window is "
                                                         "closed (needed for pop-ups while it's closed)", True),
                                   ("notifications.enabled", "Show Windows notifications while ProjectIQ is in the "
                                                             "background", True),
                                   ("notifications.toasts", "Show in-app confirmations", True)):
            cb = QCheckBox(text)
            cb.setChecked(bool(db.get_setting(key, default)))
            cb.toggled.connect(lambda v, k=key: db.set_setting(k, v))
            c2.lay.addWidget(cb)
        auto = QCheckBox("Start ProjectIQ in the background when Windows starts")
        auto.setChecked(autostart.enabled())
        auto.setEnabled(autostart.supported())
        if not autostart.supported():
            auto.setToolTip("Available in the installed Windows app")

        def set_auto(v):
            if not autostart.set_enabled(v):
                state.toast.emit("Couldn't change the Windows start-up setting", "critical")
                auto.blockSignals(True)
                auto.setChecked(autostart.enabled())
                auto.blockSignals(False)
        auto.toggled.connect(set_auto)
        c2.lay.addWidget(auto)
        c2.lay.addLayout(hbox(button("Send a test Windows notification", icon_name="bell",
                                     on_click=lambda: self.window().tray and self.window().tray.showMessage(
                                         "ProjectIQ", "Notifications are working.")), None))
        self.body.addWidget(c2)

    def _owner_payments_card(self) -> Card:
        """Only shown with the owner licence: connect this copy to your licence service to test purchases."""
        from ...core import store as store_mod
        db = get_db()
        c = Card(padding=20)
        c.lay.addLayout(card_header("Payments setup (only you can see this)",
                                    "Paste your licence service address (https://…workers.dev) to test real "
                                    "purchases on this PC. Published copies get it built in."))
        url = QLineEdit(db.get_setting("store.service_url") or store_mod.config()["service_url"])
        url.setPlaceholderText("https://projectiq-licence.your-name.workers.dev")
        res = label("", "Faint", wrap=True)

        def save_and_test():
            u = url.text().strip().rstrip("/")
            db.set_setting("store.service_url", u or None)
            if not u:
                res.setText("Cleared.")
                return
            res.setText("Testing…")

            def job(progress=None, cancel=None):
                import json as _j
                import urllib.request
                with urllib.request.urlopen(u + "/", timeout=15, context=store_mod._ctx()) as r:
                    return _j.loads(r.read())
            run_bg(job, lambda j: res.setText("Connected to your licence service ✓" if j.get("ok") else
                                              f"Unexpected answer: {j}"),
                   lambda m: res.setText("Couldn't reach it: " + m.split("\n")[0]))
        c.lay.addLayout(hbox(url, button("Save & test", "Primary", on_click=save_and_test), spacing=8))
        c.lay.addWidget(res)
        return c

    def _recheck(self):
        from ...core import store as store_mod
        if not store_mod.configured():
            state.toast.emit("Payments aren't set up in this copy of ProjectIQ yet", "info")
            return

        def done(paid):
            state.license_changed.emit()
            state.toast.emit("Purchase confirmed — Pro is active" if paid else "No completed purchase found for this "
                             "PC yet", "good" if paid else "info")
        run_bg(lambda progress=None, cancel=None: store_mod.check_purchase(), done,
               lambda m: state.toast.emit(m.split("\n")[0], "critical"))

    # ------------------------------------------------------------------ updates
    def _s_updates(self):
        db = get_db()
        self._title("Updates", f"You're running ProjectIQ {__version__}")
        c = Card(padding=18)
        auto = QCheckBox("Check for updates on start")
        auto.setChecked(db.get_setting("updates.auto", True))
        auto.toggled.connect(lambda v: db.set_setting("updates.auto", v))
        c.lay.addWidget(auto)
        feed = QLineEdit(db.get_setting("updates.feed_url", "") or "")
        feed.setPlaceholderText("Update feed URL (JSON: {\"version\", \"url\", \"notes\"})")
        feed.editingFinished.connect(lambda: db.set_setting("updates.feed_url", feed.text().strip()))
        c.lay.addLayout(hbox(label("Update channel"), feed, spacing=10))
        self.upd_lbl = label("", "Muted", wrap=True)
        c.lay.addLayout(hbox(button("Check now", icon_name="refresh", on_click=self.check_updates), None))
        c.lay.addWidget(self.upd_lbl)
        self.body.addWidget(c)

    def check_updates(self, silent: bool = False):
        url = get_db().get_setting("updates.feed_url", "") or ""
        if not url:
            if not silent:
                self.upd_lbl.setText("No update channel is configured yet. You're on the latest local build.")
            return

        def job(progress, cancel):
            with urllib.request.urlopen(url, timeout=10, context=ssl.create_default_context()) as r:
                return json.loads(r.read())

        def done(j):
            latest = str(j.get("version", ""))
            newer = tuple(int(x) for x in latest.split(".") if x.isdigit()) > \
                tuple(int(x) for x in __version__.split("."))
            if newer:
                msg = f"ProjectIQ {latest} is available. {j.get('notes', '')}"
                if not silent:
                    self.upd_lbl.setText(msg)
                if QMessageBox.question(self, "Update available", msg + "\n\nDownload now?") == QMessageBox.Yes:
                    QDesktopServices.openUrl(QUrl(j.get("url", "")))
            elif not silent:
                self.upd_lbl.setText("You're up to date.")

        def fail(msg):
            if not silent:
                self.upd_lbl.setText(f"Couldn't check for updates: {msg.splitlines()[0]}")
        run_bg(job, done, fail)

    # ------------------------------------------------------------------ AI
    def _s_ai(self):
        db = get_db()
        from ...core.credentials import get_secret, set_secret
        self._title("AI", "Powers AI Analysis, AI Scene Doctor and the AI Assistant (Pro)")
        c = Card(padding=20)
        c.lay.addLayout(card_header("AI provider", "Use your own API key. You pay the provider directly for usage."))
        cur = ai.provider_name()
        self.ai_group = []
        for key, info in ai.PROVIDERS.items():
            rb = QRadioButton(info["label"])
            rb.setChecked(key == cur)
            rb.setEnabled(key != "cloud")
            # rebuild after the click has finished (the button is replaced by the rebuild)
            rb.toggled.connect(lambda on, k=key: on and (db.set_setting("ai.provider", k),
                                                         QTimer.singleShot(0, lambda: self.show_section("ai"))))
            c.lay.addWidget(rb)
            self.ai_group.append(rb)
        c.lay.addWidget(label("ProjectIQ Cloud is planned as an option that needs no API key. It isn't available yet.",
                              "Faint", wrap=True))
        self.body.addWidget(c)

        info = ai.PROVIDERS[cur]
        c2 = Card(padding=20)
        c2.lay.addLayout(card_header(f"{info['label']} key and model"))
        keyed = QLineEdit(get_secret(db, info["key_setting"]))
        keyed.setEchoMode(QLineEdit.Password)
        keyed.setPlaceholderText(f"API key ({info['key_hint']})")
        keyed.editingFinished.connect(lambda: set_secret(db, info["key_setting"], keyed.text()))
        model = QLineEdit(ai.provider(cur).model)
        model.setPlaceholderText(info["default_model"])
        model.editingFinished.connect(
            lambda: db.set_setting(f"ai.model.{cur}", model.text().strip() or info["default_model"]))
        key_urls = {"anthropic": "https://console.anthropic.com/settings/keys",
                    "openai": "https://platform.openai.com/api-keys"}
        if cur in key_urls:
            c2.lay.addLayout(hbox(label("Don't have a key yet? Create one in a minute, add a little credit, then paste "
                                        "it here.", "Faint", wrap=True), None,
                                  button(f"Get a {info['label'].split()[0]} key", icon_name="external",
                                         on_click=lambda: QDesktopServices.openUrl(QUrl(key_urls[cur]))),
                                  spacing=8))
        c2.lay.addLayout(hbox(label("API key"), keyed, spacing=10))
        c2.lay.addLayout(hbox(label("Model"), model, spacing=10))
        self.ai_test_lbl = label("", "Faint", wrap=True)

        def test():
            set_secret(db, info["key_setting"], keyed.text())
            db.set_setting(f"ai.model.{cur}", model.text().strip() or info["default_model"])
            self.ai_test_lbl.setText("Testing…")
            run_bg(lambda progress, cancel: ai.test_connection(cur),
                   lambda r: self.ai_test_lbl.setText(f"Connected. The model replied: {r.strip()[:60]}"),
                   lambda m: self.ai_test_lbl.setText(m.split(chr(10))[0]))
        c2.lay.addLayout(hbox(button("Test connection", icon_name="refresh", on_click=test), self.ai_test_lbl, None,
                              spacing=10))
        c2.lay.addWidget(label("Your key is stored only on this PC, encrypted by Windows for your user account. The "
                               "test sends a one-line message and no project data.", "Faint", wrap=True))
        self.body.addWidget(c2)

        img = Card(padding=20)
        img.lay.addLayout(card_header("Image creation (Assistant)",
                                      "The Assistant creates and edits images with OpenAI's image model — Claude "
                                      "can't create images. One OpenAI key covers it, even if you chat with Claude."))
        okey = QLineEdit(get_secret(db, ai.PROVIDERS["openai"]["key_setting"]))
        okey.setEchoMode(QLineEdit.Password)
        okey.setPlaceholderText("OpenAI API key (sk-…)")
        okey.editingFinished.connect(lambda: set_secret(db, ai.PROVIDERS["openai"]["key_setting"], okey.text()))
        imodel = QLineEdit(db.get_setting("ai.image_model") or ai.IMAGE_MODEL)
        imodel.editingFinished.connect(lambda: db.set_setting("ai.image_model", imodel.text().strip() or None))
        if cur != "openai":
            img.lay.addLayout(hbox(label("OpenAI key"), okey, button("Get an OpenAI key", icon_name="external",
                                   on_click=lambda: QDesktopServices.openUrl(QUrl(
                                       "https://platform.openai.com/api-keys"))), spacing=10))
        img.lay.addLayout(hbox(label("Image model"), imodel, spacing=10))
        self.body.addWidget(img)

        c3 = Card(padding=20)
        c3.lay.addLayout(card_header("Privacy"))
        ask = QCheckBox("Show me exactly what will be sent and ask before every AI request")
        ask.setChecked(db.get_setting("ai.ask_before_sending", True))
        ask.toggled.connect(lambda v: db.set_setting("ai.ask_before_sending", v))
        c3.lay.addWidget(ask)
        c3.lay.addWidget(label("Only the analysis summary (file names, statistics and findings, but not folder paths) "
                               "and any image you choose are sent, and only when you start an AI action. Nothing is "
                               "sent in the background.", "Faint", wrap=True))
        self.body.addWidget(c3)

    # ------------------------------------------------------------------ account
    def _s_account(self):
        db = get_db()
        lic = get_license()
        self._title("Account & subscription", lic.describe())
        c = Card(padding=20)
        c.lay.addLayout(card_header("Profile", "Stored locally"))
        name = QLineEdit(db.get_setting("account.name", "") or "")
        name.setPlaceholderText("Your name")
        name.editingFinished.connect(lambda: db.set_setting("account.name", name.text().strip()))
        email = QLineEdit(db.get_setting("account.email", "") or "")
        email.setPlaceholderText("you@studio.com")
        email.editingFinished.connect(lambda: db.set_setting("account.email", email.text().strip()))
        c.lay.addLayout(hbox(label("Name"), name, spacing=10))
        c.lay.addLayout(hbox(label("Email"), email, spacing=10))
        self.body.addWidget(c)

        plan = lic.plan
        from ...core.licensing import PRICES, TRIAL_DAYS
        from ..paywall import PaywallDialog
        names = {"owner": "Owner licence", "pro": "ProjectIQ Pro", "trial": "Pro trial", "free": "Free plan"}
        c2 = Card(padding=20)
        right = hbox(spacing=8)
        if plan in ("free", "trial"):
            right.addWidget(button("Get Pro", "Primary", "crown", on_click=lambda: PaywallDialog(self).exec()))
        if lic.can_start_trial():
            def trial():
                if lic.start_trial():
                    state.license_changed.emit()
                    state.toast.emit(f"Your {TRIAL_DAYS}-day Pro trial has started", "good")
            right.addWidget(button(f"Start {TRIAL_DAYS}-day trial", icon_name="sparkle", on_click=trial))
        c2.lay.addLayout(hbox(IconBadge("crown", C["accent"], 40, 21),
                              vbox(label(names[plan], "H2"), label(lic.describe(), "Faint"), spacing=2), None,
                              right, spacing=12))
        c2.lay.addWidget(label(SELLING_POINT, "Muted", wrap=True))
        g = QGridLayout()
        g.setHorizontalSpacing(24)
        g.setVerticalSpacing(7)
        for j, h in enumerate(("FEATURE", "FREE", "PRO")):
            g.addWidget(label(h, "StatLabel"), 0, j)
        for i, (feat, free, pro) in enumerate(FREE_VS_PRO, start=1):
            g.addWidget(label(feat), i, 0)
            fl = label(free, "Muted" if free != "—" else "Faint")
            g.addWidget(fl, i, 1)
            pl = label(pro, "H3")
            pl.setStyleSheet(f"color:{C['accent']}")
            g.addWidget(pl, i, 2)
        g.setColumnStretch(0, 1)
        c2.lay.addLayout(g)
        c2.lay.addWidget(label("Free is permanent and genuinely useful: analyse and inspect projects, watch live "
                               "performance, enhance scenes, keep presets and versions, queue renders and pack "
                               "projects without paying. Pro adds AI Analysis, Smart Optimizer and the AI Assistant, "
                               "and makes every tool stronger. Changes always go into a copy; originals are never "
                               "overwritten.", "Faint", wrap=True))
        self.body.addWidget(c2)

        feats = Card(padding=20)
        feats.lay.addLayout(card_header("What's in ProjectIQ Pro",
                                        "Advanced tools for 3D artists, video editors and motion designers"))
        fg = QGridLayout()
        fg.setSpacing(12)
        for i, (title, bullets, page) in enumerate(PRO_GROUPS):
            box = QFrame()
            box.setObjectName("Inset")
            bl = vbox(spacing=5, margins=(14, 12, 14, 12))
            bl.addLayout(hbox(label(f"{i + 1}. {title}", "H3"), None,
                              button("Open", "Ghost", "external", on_click=lambda _=False, k=page:
                                     state.navigate.emit(k)), spacing=6))
            for b_ in bullets:
                bl.addLayout(hbox(IconLabel("check", C["good"], 13), label(b_, "Muted", wrap=True), spacing=6))
            bl.addStretch(1)
            box.setLayout(bl)
            fg.addWidget(box, 0, i)
        feats.lay.addLayout(fg)
        self.body.addWidget(feats)

        price = Card(padding=20)
        price.lay.addLayout(card_header("Pricing", "Pay securely in the app — Pro unlocks the moment the payment "
                                                   "is confirmed"))
        prow = hbox(spacing=12)
        for key_, name_, amount, per, note in PRICES:
            box = QFrame()
            box.setObjectName("Inset")
            bl = vbox(spacing=2, margins=(16, 14, 16, 14))
            bl.addLayout(hbox(label(name_, "H3"), None, label(note, "Faint"), spacing=6))
            big = label(amount)
            big.setStyleSheet("font-size: 24px; font-weight: 700;")
            bl.addWidget(big)
            bl.addWidget(label(per, "Faint"))
            box.setLayout(bl)
            prow.addWidget(box, 1)
        price.lay.addLayout(prow)
        price.lay.addWidget(label(f"Free forever: the core of ProjectIQ. {TRIAL_DAYS}-day Pro trial: start it "
                                  "whenever you like, once per PC. Subscriptions can be cancelled any time; Pro stays "
                                  "active until the end of the period you paid for.", "Faint", wrap=True))
        self.body.addWidget(price)

        if plan == "owner":
            self.body.addWidget(self._owner_payments_card())

        c3 = Card(padding=20)
        c3.lay.addLayout(card_header("Licence", "Owner licence, or the key from your purchase e-mail (for example "
                                                "to move Pro to a new PC)"))
        if plan in ("owner", "pro"):
            def deactivate():
                if QMessageBox.question(self, "Deactivate", "Remove Pro from this PC?") == QMessageBox.Yes:
                    lic.deactivate()
                    state.license_changed.emit()
            c3.lay.addLayout(hbox(label(f"{names[plan]} is active on this PC.", "H3"), None,
                                  button("Check purchase now", icon_name="refresh", on_click=self._recheck)
                                  if plan == "pro" and lic.store_data else None,
                                  button("Deactivate", "Ghost", on_click=deactivate), spacing=8))
        else:
            key = QLineEdit()
            key.setPlaceholderText("Paste your licence key")
            msg = label("", "Faint", wrap=True)

            def activate():
                ok, text = lic.activate(key.text())
                if ok:
                    msg.setText(text)
                    state.license_changed.emit()
                    state.toast.emit(text, "good")
                    return
                from ...core import store as store_mod
                if not store_mod.configured():
                    msg.setText(text)
                    return
                msg.setText("Checking your key…")

                def done(_):
                    state.license_changed.emit()
                    state.toast.emit("ProjectIQ Pro is active on this PC", "good")
                run_bg(lambda progress=None, cancel=None: store_mod.activate_key(key.text()), done,
                       lambda m: msg.setText(m.split("\n")[0]))
            c3.lay.addLayout(hbox(key, button("Activate", "Primary", on_click=activate), spacing=8))
            c3.lay.addWidget(msg)
            c3.lay.addLayout(hbox(button("I paid but Pro isn't unlocked — check now", icon_name="refresh",
                                         on_click=self._recheck), None))
        self.body.addWidget(c3)


SELLING_POINT = ("ProjectIQ Pro turns ProjectIQ from a project-monitoring tool into an AI-powered creative "
                 "workflow optimisation platform.")

FREE_VS_PRO = [
    ("Project analysis & health score (Blender, Resolve, After Effects, Unreal)", "Yes", "Yes"),
    ("Command Centre: live CPU / RAM / GPU / VRAM per app", "Yes", "Yes"),
    ("Time tracking per project and per activity", "Yes", "Yes"),
    ("AI performance advice for recorded sessions", "Unlimited", "Unlimited"),
    ("AI palette mood & lighting colours", "Unlimited", "Unlimited"),
    ("Safe fixes per optimised copy", "Up to 2", "All at once, values picked for you"),
    ("Exact duplicates → instances (same render)", "Yes", "Yes"),
    ("Enhance", "Looks or 2 enhancements", "AI Enhance, any mix, variations"),
    ("Colour looks", "10 looks, previews & LUT export", "AI-designed looks written into project copies"),
    ("Presets & Nodes (Blender paste, Fusion, AE expressions)", "Yes", "Yes"),
    ("Render queue (all four apps)", "Up to 3 waiting", "Unlimited, scheduled, auto shut-down"),
    ("Auto version backups", "Last 10 per project", "Unlimited + labels"),
    ("Pack & share", "Yes", "Yes"),
    ("Scene Doctor", "Measured check", "+ AI critique and before / after"),
    ("AI project analysis", "—", "Yes"),
    ("Smart Optimizer, proxies & batch optimising", "—", "Yes"),
    ("AI Workflow Assistant (with image creation)", "—", "Yes"),
    ("AI expression fixes (After Effects)", "—", "Yes"),
]

PRO_GROUPS = [
    ("AI Colour Assistant", ["Looks designed by the AI for your own frames and your direction",
                             "Written straight into graded copies: a .blend, an .aep, a Resolve timeline or an "
                             "Unreal level", "Every look also as a .cube LUT and an Unreal LUT texture",
                             "Your original project is never changed"], "colour"),
    ("AI Analysis & Scene Doctor", ["Deep AI analysis of Blender, Resolve, After Effects and Unreal projects",
                                    "Explains bottlenecks and why they happen on your hardware",
                                    "Prioritised fixes and predicted render slowdowns",
                                    "AI critique of your render: lighting, composition, exposure, colour",
                                    "Before / after comparison and professional PDF reports"], "ai_analysis"),
    ("Smart Optimizer", ["Every safe fix in one pass — ProjectIQ picks the best values for you",
                         "Resolve and After Effects proxy optimisation",
                         "Batch-optimise many projects at once",
                         "Before-and-after renders to prove nothing changed",
                         "Always works on copies; never overwrites originals"], "optimizer"),
    ("AI Workflow Assistant", ["Ask questions about your projects",
                               "Troubleshooting for Blender, Resolve, After Effects and Unreal",
                               "Create and edit images with /image"], "assistant"),
]


def _restart():
    """Relaunch ProjectIQ (used after switching between light and dark)."""
    import sys
    from PySide6.QtCore import QProcess
    args = sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv
    if QProcess.startDetached(sys.executable, args):
        QApplication.instance().quit()
