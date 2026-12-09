"""Application-wide signal hub so pages stay in sync."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class AppState(QObject):
    reports_changed = Signal()
    library_changed = Signal()
    settings_changed = Signal()
    license_changed = Signal()
    apps_changed = Signal()
    navigate = Signal(str)                 # page key
    open_report = Signal(int)              # report id → Analyse
    open_fix = Signal(int)                 # report id → Fix
    open_enhance = Signal(int)             # report id → Enhance
    analyse_path = Signal(str)             # start analysing a file
    analyse_live = Signal(str)             # "resolve" / "aftereffects": read the open project from the app
    toast = Signal(str, str)               # text, kind
    notify = Signal(str, str)              # title, body (system notification)
    activity_changed = Signal()            # work sessions / notification history changed
    versions_changed = Signal()            # an auto version backup was made
    renders_changed = Signal()             # render queue changed
    nodes_changed = Signal()               # presets & nodes library changed
    open_project = Signal(str)             # show a tracked project on the Activity page


state = AppState()
# when this app session started: pages only pre-select a project analysed since then, never one from last time
import time as _time
state.started = _time.time()
