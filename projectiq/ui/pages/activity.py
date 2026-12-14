"""Activity: live timers for every open Blender / Resolve / After Effects / Unreal project, time per activity inside
each app (modelling, shading, the Color page, Sequencer…), time statistics and the history of pop-ups."""
from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter
from PySide6.QtWidgets import (QGridLayout, QHeaderView, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from ...core import activity
from ...core.db import get_db
from ..nav import switch
from ..state import state
from ..theme import APP_COLORS, APP_LABELS, C, SEV_COLORS
from ..widgets import (Card, IconBadge, IconLabel, StatTile, ago, button, card_header, clear_layout, hbox, label,
                       page_scaffold, vbox)


def _clock(sec: float) -> str:
    s = int(max(0, sec))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


class TaskBars(QWidget):
    """Horizontal stacked bar per app: how the time splits into activities, with a legend under it."""

    def __init__(self):
        super().__init__()
        self.rows: list[tuple[str, list[tuple[str, float]]]] = []
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def setData(self, rows):
        self.rows = rows
        self.setFixedHeight(max(40, 74 * len(rows)))
        self.update()

    def paintEvent(self, _):
        from ...core.livetask import color_for
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        y = 4
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        for app, tasks in self.rows:
            total = sum(s for _, s in tasks) or 1
            p.setPen(QColor(C["text"]))
            fb = QFont(self.font())
            fb.setBold(True)
            p.setFont(fb)
            p.drawText(QRectF(0, y, 200, 18), Qt.AlignLeft | Qt.AlignVCenter, APP_LABELS.get(app, app))
            p.setFont(f)
            p.setPen(QColor(C["text3"]))
            p.drawText(QRectF(self.width() - 160, y, 160, 18), Qt.AlignRight | Qt.AlignVCenter,
                       activity.fmt_dur(total))
            x, w = 0.0, float(self.width())
            bar = QRectF(0, y + 22, w, 12)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["surface3"]))
            p.drawRoundedRect(bar, 6, 6)
            for task, sec in tasks:
                seg = w * sec / total
                p.setBrush(QColor(color_for(app, task)))
                p.drawRoundedRect(QRectF(x, y + 22, max(2.0, seg - 2), 12), 5, 5)
                x += seg
            lx = 0.0
            for task, sec in tasks[:6]:
                txt = f"{task} {sec / total:.0%}"
                p.setBrush(QColor(color_for(app, task)))
                p.drawEllipse(QRectF(lx, y + 44, 8, 8))
                p.setPen(QColor(C["text2"]))
                tw = p.fontMetrics().horizontalAdvance(txt)
                p.drawText(QRectF(lx + 12, y + 40, tw + 4, 16), Qt.AlignLeft | Qt.AlignVCenter, txt)
                p.setPen(Qt.NoPen)
                lx += tw + 28
            y += 74


class DayBars(QWidget):
    """Seven glossy vertical bars, one per day, with hours on top."""

    def __init__(self):
        super().__init__()
        self.data: list[tuple[str, float]] = []
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def setData(self, data):
        self.data = data
        self.update()

    def paintEvent(self, _):
        if not self.data:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = QFont(self.font())
        f.setPixelSize(11)
        p.setFont(f)
        n = len(self.data)
        mx = max(max(v for _, v in self.data), 3600.0)
        w = self.width() / n
        bw = min(46.0, w * 0.56)
        top, bottom = 22.0, self.height() - 24.0
        acc = QColor(C["accent"])
        for i, (day, v) in enumerate(self.data):
            x = i * w + (w - bw) / 2
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["surface3"]))
            p.drawRoundedRect(QRectF(x, top, bw, bottom - top), bw / 2.6, bw / 2.6)
            h = (bottom - top) * v / mx
            if v > 0:
                h = max(h, bw * 0.5)
                r = QRectF(x, bottom - h, bw, h)
                g = QLinearGradient(r.topLeft(), r.topRight())
                c1 = QColor(acc).lighter(135)
                c2 = QColor(acc)
                c3 = QColor(acc).darker(125)
                g.setColorAt(0, c2)
                g.setColorAt(0.35, c1)
                g.setColorAt(1, c3)
                p.setBrush(g)
                p.drawRoundedRect(r, bw / 2.6, bw / 2.6)
                sh = QLinearGradient(r.topLeft(), r.bottomLeft())
                sh.setColorAt(0, QColor(255, 255, 255, 120))
                sh.setColorAt(0.5, QColor(255, 255, 255, 0))
                p.setBrush(sh)
                p.drawRoundedRect(r.adjusted(bw * 0.18, 2, -bw * 0.45, 0), bw / 4, bw / 4)
            p.setPen(QColor(C["text2"] if i == n - 1 else C["text3"]))
            p.drawText(QRectF(i * w, bottom + 4, w, 18), Qt.AlignCenter, "Today" if i == n - 1 else day)
            if v >= 60:
                p.drawText(QRectF(i * w, bottom - h - 19, w, 16), Qt.AlignCenter,
                           f"{v / 3600:.1f}h" if v >= 3600 else f"{int(v // 60)}m")


class ActivityPage(QWidget):
    def __init__(self):
        super().__init__()
        self.pause_btn = button("Pause tracking", "Ghost", "clock", on_click=self._toggle_tracking)
        self.settings_btn = button("Pop-up settings", "Ghost", "bell",
                                   on_click=lambda: (state.navigate.emit("settings"),
                                                     self.window().pages["settings"].show_section("notifications")))
        right = QWidget()
        right.setLayout(hbox(self.pause_btn, self.settings_btn, spacing=8))
        outer, body, _r = page_scaffold("Activity", "Live time on every open project, and the stats ProjectIQ "
                                                    "pops up while you work", right, switch=switch("activity"))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.body = body

        self.live_card = Card(padding=18, spacing=10)
        self.live_card.lay.addLayout(card_header("Open right now", "Timers tick live while a project is open"))
        self.live_rows = vbox(spacing=8)
        self.live_card.lay.addLayout(self.live_rows)
        body.addWidget(self.live_card)

        grid = QGridLayout()
        grid.setSpacing(14)
        self.t_today = StatTile("Today", "0 min", "", "clock", C["accent"])
        self.t_week = StatTile("Last 7 days", "0 min", "", "insights")
        self.t_sessions = StatTile("Sessions", "0", "last 7 days", "layers")
        self.t_top = StatTile("Most worked", "—", "", "star")
        for i, t in enumerate((self.t_today, self.t_week, self.t_sessions, self.t_top)):
            grid.addWidget(t, 0, i)
        body.addLayout(grid)

        row = hbox(spacing=14)
        days = Card(padding=18)
        days.lay.addLayout(card_header("Last 7 days", "Time a project was open, per day"))
        self.bars = DayBars()
        days.lay.addWidget(self.bars)
        row.addWidget(days, 3)
        notes = Card(padding=18, spacing=8)
        notes.lay.addLayout(card_header("Recent pop-ups", None, button("Clear", "Ghost", "trash",
                                                                       on_click=self._clear_notices)))
        self.note_rows = vbox(spacing=6)
        notes.lay.addLayout(self.note_rows)
        notes.lay.addStretch(1)
        row.addWidget(notes, 2)
        body.addLayout(row)

        tasks = Card(padding=18, spacing=8)
        tasks.lay.addLayout(card_header("Where your time goes", "Active time per activity inside each app — last 7 "
                                                                "days"))
        self.task_bars = TaskBars()
        self.task_empty = label("Open a project and work as usual — ProjectIQ's helper inside each app records what "
                                "you're doing (modelling, shading, Sequencer…). Resolve pages (Edit, Fusion, Color, "
                                "Fairlight, Deliver) need DaVinci Resolve Studio with External scripting set to Local; "
                                "with the free Resolve, time is still counted, without the page split.",
                                "Faint", wrap=True)
        tasks.lay.addWidget(self.task_bars)
        tasks.lay.addWidget(self.task_empty)
        body.addWidget(tasks)

        proj = Card(padding=18)
        proj.lay.addLayout(card_header("Time by project", "All tracked sessions"))
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Project", "Application", "Worked", "Open", "Sessions", "Saves",
                                              "Last worked"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, 7):
            hh.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.table.setMinimumHeight(260)
        self.table.cellDoubleClicked.connect(self._open_row)
        proj.lay.addWidget(self.table)
        proj.lay.addWidget(label("Double-click a project to analyse it. Times are measured from window titles — "
                                 "ProjectIQ never opens or changes the project while timing it.", "Faint", wrap=True))
        body.addWidget(proj)
        body.addStretch(1)

        self.tick = QTimer(self)
        self.tick.setInterval(1000)
        self.tick.timeout.connect(self._tick)
        self._timer_labels: list = []
        state.activity_changed.connect(self._refresh_if_visible)

    # ------------------------------------------------------------------ data
    def monitor(self):
        return getattr(self.window(), "activity", None)

    def on_show(self):
        self.refresh()
        activity.mark_all_read(get_db())
        state.activity_changed.emit()
        self.tick.start()

    def hideEvent(self, e):
        self.tick.stop()
        super().hideEvent(e)

    def _refresh_if_visible(self):
        if self.isVisible():
            self._fill_stats()
            self._fill_notes()

    def refresh(self):
        self._fill_live()
        self._fill_stats()
        self._fill_notes()
        db = get_db()
        on = bool(activity.setting(db, "activity.tracking"))
        self.pause_btn.setText("Pause tracking" if on else "Resume tracking")

    def _fill_live(self):
        clear_layout(self.live_rows)
        self._timer_labels = []
        mon = self.monitor()
        db = get_db()
        if not activity.setting(db, "activity.tracking"):
            self.live_rows.addWidget(label("Tracking is paused. Resume it to time your projects and get pop-ups.",
                                           "Muted", wrap=True))
            return
        live = list(mon.tracker.live.values()) if mon else []
        if not live:
            self.live_rows.addWidget(label("Nothing open right now. Open a project in Blender, DaVinci Resolve, "
                                           "After Effects or Unreal and ProjectIQ starts timing it within seconds.",
                                           "Muted", wrap=True))
            return
        for s in sorted(live, key=lambda s: s["started"]):
            rw = QWidget()
            h = hbox(spacing=12)
            rw.setLayout(h)
            h.addWidget(IconBadge(s["app"], APP_COLORS.get(s["app"], C["accent"]), 38, 20))
            col = vbox(spacing=1)
            col.addWidget(label(s["name"], "H3"))
            sub = label("", "Faint")
            col.addWidget(sub)
            h.addLayout(col, 1)
            clock = label(_clock(time.time() - s["started"]), "StatValue")
            clock.setStyleSheet(f"color:{APP_COLORS.get(s['app'], C['accent'])}")
            h.addWidget(clock)
            if s.get("path"):
                h.addWidget(button("Analyse", icon_name="analyse",
                                   on_click=lambda _=False, p=s["path"]: state.analyse_path.emit(p)))
            self.live_rows.addWidget(rw)
            self._timer_labels.append((s, clock, sub))
        self._tick()

    def _tick(self):
        mon = self.monitor()
        if mon and {id(s) for s, *_ in self._timer_labels} != {id(s) for s in mon.tracker.live.values()}:
            self._fill_live()
            return
        now = time.time()
        for s, clock, sub in self._timer_labels:
            clock.setText(_clock(now - s["started"]))
            bits = [APP_LABELS.get(s["app"], s["app"])]
            if s.get("basis") == "estimate":
                bits.append("project from AE's recent list (estimate)")
            elif s.get("basis") == "app":
                bits.append("project name hidden — timing the app")
            if s.get("task"):
                bits.append(f"now: {s['task']}" + (f" ({s['task_detail']})" if s.get("task_detail") else ""))
            if s["active"] >= 60:
                bits.append(f"{activity.fmt_dur(s['active'])} active")
            if s["saves"]:
                bits.append(f"{s['saves']} save{'s' if s['saves'] != 1 else ''}")
            if s.get("mtime") and s["app"] != "resolve":
                bits.append(f"saved {ago(s['mtime'])}" + (" · unsaved changes" if s.get("unsaved") else ""))
            if s.get("rss"):
                bits.append(f"RAM {activity.fmt_size(s['rss'])}")
            sub.setText(" · ".join(bits))

    def _fill_stats(self):
        db = get_db()
        now = time.time()
        today = activity.today_seconds(db, now)
        wk = activity.week_stats(db, now)
        opened = activity.open_between(db, activity._day_start(now), now + 1)
        self.t_today.set(activity.fmt_dur(today) if today >= 60 else "0 min",
                         f"worked · open {activity.fmt_dur(opened)}" if opened >= 60 else "worked today")
        self.t_week.set(activity.fmt_dur(wk["seconds"]) if wk["seconds"] >= 60 else "0 min",
                        f"worked · open {activity.fmt_dur(wk['open'])}" if wk["open"] >= 60 else "worked")
        self.t_sessions.set(str(wk["sessions"]), "last 7 days")
        top = wk["top"]
        nm = top["name"] if top else "—"
        self.t_top.set(nm if len(nm) <= 22 else nm[:20] + "…", activity.fmt_dur(top["seconds"]) if top else "")
        self.t_top.value.setToolTip(top["name"] if top else "")
        self.bars.setData(activity.daily_totals(db, 7, now))
        per_app: dict = {}
        for r in activity.task_breakdown(db, since=now - 7 * 86400):
            per_app.setdefault(r["app"], []).append((r["task"], float(r["seconds"])))
        rows = sorted(per_app.items(), key=lambda kv: -sum(s for _, s in kv[1]))
        self.task_bars.setData(rows)
        self.task_bars.setVisible(bool(rows))
        self.task_empty.setVisible(not rows)
        rows = activity.project_summary(db)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [r["name"], APP_LABELS.get(r["app"], r["app"]), activity.fmt_dur(r["seconds"] or 0),
                    activity.fmt_dur(r["open"] or 0), str(r["sessions"]), str(r["saves"] or 0), ago(r["last"])]
            for j, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if j == 0:
                    it.setData(Qt.UserRole, r.get("path"))
                    it.setToolTip(r.get("path") or "Path not known (Resolve projects live in its database)")
                if j == 1:
                    it.setForeground(QColor(APP_COLORS.get(r["app"], C["text2"])))
                self.table.setItem(i, j, it)

    def _fill_notes(self):
        clear_layout(self.note_rows)
        items = activity.notices(get_db(), 6)
        if not items:
            self.note_rows.addWidget(label("No pop-ups yet. They appear while a project is open.", "Muted", wrap=True))
            return
        for n in items:
            color = SEV_COLORS.get(n["level"]) if n["level"] in ("warning", "critical") else \
                APP_COLORS.get(n["app"], C["accent"])
            col = vbox(spacing=0)
            col.addWidget(label(n["title"], "H3"))
            first = (n["body"] or "").split("\n")[0]
            col.addWidget(label(first, "Faint", wrap=True))
            w = QWidget()
            w.setLayout(hbox(IconLabel({"warning": "alert", "critical": "critical", "good": "good"}.get(
                n["level"], "clock"), color, 16), col, None, label(ago(n["created_at"]), "Faint"), spacing=10))
            self.note_rows.addWidget(w)

    # ------------------------------------------------------------------ actions
    def _open_row(self, row, _col):
        it = self.table.item(row, 0)
        p = it.data(Qt.UserRole) if it else None
        if p and Path(p).exists():
            state.analyse_path.emit(p)
        else:
            state.toast.emit("That project's file isn't available to analyse", "info")

    def _toggle_tracking(self):
        db = get_db()
        on = not bool(activity.setting(db, "activity.tracking"))
        db.set_setting("activity.tracking", on)
        mon = self.monitor()
        if mon:
            mon.apply_settings()
        state.toast.emit("Tracking resumed" if on else "Tracking paused", "good")
        self.refresh()

    def _clear_notices(self):
        activity.clear_notices(get_db())
        state.activity_changed.emit()
        self._fill_notes()
