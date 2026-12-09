"""Render queue (Fix & Render tab): line up Blender renders and let them run one after another."""
from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import Qt, QDateTime, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QLineEdit, QMessageBox, QProgressBar, QSpinBox, QVBoxLayout, QWidget)

from ...core import renderqueue as RQ
from ...core.db import get_db
from ...core.licensing import ProRequired, get_license
from ..nav import switch
from ..paywall import require_pro
from ..state import state
from ..theme import C
from ..widgets import (Card, IconBadge, Pill, button, card_header, clear_layout, hbox, label, page_scaffold, pro_tag,
                       run_bg, vbox)


class AddDialog(QDialog):
    def __init__(self, parent, files: list[str]):
        super().__init__(parent)
        self.files = files
        self.setWindowTitle("Add to render queue")
        self.setMinimumWidth(520)
        v = QVBoxLayout(self)
        v.addWidget(label(f"{len(files)} file{'s' if len(files) != 1 else ''}: " +
                          ", ".join(Path(f).name for f in files[:4]) + (" …" if len(files) > 4 else ""), "H3"))
        form = QFormLayout()
        self.mode = QComboBox()
        self.mode.addItems(["Animation (frame range in the file)", "Animation (custom range)", "Single frame"])
        self.start, self.end, self.frame = QSpinBox(), QSpinBox(), QSpinBox()
        for sb in (self.start, self.end, self.frame):
            sb.setRange(-100000, 1000000)
        self.start.setValue(1)
        self.end.setValue(250)
        self.frame.setValue(1)
        rng = hbox(self.start, label("to"), self.end, None, spacing=6)
        self.range_w = QWidget()
        self.range_w.setLayout(rng)
        self.fmt = QComboBox()
        for k, text in RQ.FORMATS.items():
            self.fmt.addItem(text, k)
        self.out = QLineEdit()
        self.out.setPlaceholderText("Where the file says (leave empty)")
        pick = button("Choose…", "Ghost", "folder", on_click=self._pick)
        self.scripts = QCheckBox("Allow scripts in the file (rigs with drivers need this)")
        form.addRow("Render", self.mode)
        form.addRow("Frames", self.range_w)
        form.addRow("Frame", self.frame)
        form.addRow("Output format", self.fmt)
        form.addRow("Output folder", hbox(self.out, pick, spacing=6))
        form.addRow("", self.scripts)
        v.addLayout(form)
        v.addWidget(label("Renders use your own Blender preferences, so your GPU settings apply.", "Faint", wrap=True))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Add to queue")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.mode.currentIndexChanged.connect(self._mode)
        self._mode(0)

    def _mode(self, i):
        self.range_w.setEnabled(i == 1)
        self.frame.setEnabled(i == 2)

    def _pick(self):
        d = QFileDialog.getExistingDirectory(self, "Output folder", str(Path.home()))
        if d:
            self.out.setText(d)

    def jobs(self) -> list[dict]:
        i = self.mode.currentIndex()
        base = {"mode": "frame" if i == 2 else "animation", "fmt": self.fmt.currentData(),
                "output_dir": self.out.text().strip() or None, "allow_scripts": self.scripts.isChecked()}
        if i == 1:
            base.update(frame_start=self.start.value(), frame_end=self.end.value())
        if i == 2:
            base["frame"] = self.frame.value()
        return [{**base, "file": f} for f in self.files]


class RenderQueuePage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, right = page_scaffold("Render queue", "Line up Blender renders and walk away — they run one after another",
                                           switch=switch("renders"))
        right.layout().addWidget(button("Add .blend files", "Primary", "plus", on_click=self.add_files))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.worker = None
        self.current = None
        self.running = False

        ctl = Card(padding=18, spacing=10)
        self.status = label("Queue is idle", "H2")
        self.status_sub = label("", "Faint")
        self.start_btn = button("Start rendering", "Primary", "play", on_click=self.start)
        self.stop_btn = button("Stop", None, "stop", on_click=self.stop)
        ctl.lay.addLayout(hbox(vbox(self.status, self.status_sub, spacing=2), None, self.stop_btn, self.start_btn,
                               spacing=8))
        self.total_bar = QProgressBar()
        self.total_bar.setRange(0, 100)
        self.total_bar.setTextVisible(False)
        self.total_bar.setFixedHeight(8)
        ctl.lay.addWidget(self.total_bar)
        body.addWidget(ctl)

        pro = Card(padding=18, spacing=10)
        head = card_header("Overnight options", "Start later and choose what happens when everything's rendered")
        head.addWidget(pro_tag())
        pro.lay.addLayout(head)
        self.when = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600))
        self.when.setDisplayFormat("dd MMM yyyy  HH:mm")
        self.when.setCalendarPopup(True)
        self.sched_btn = button("Start at this time", None, "clock", on_click=self.schedule)
        self.after = QComboBox()
        self.after.addItems(["Do nothing", "Put the PC to sleep", "Shut the PC down"])
        self.after.currentIndexChanged.connect(self._after_changed)
        pro.lay.addLayout(hbox(self.when, self.sched_btn, None, label("When done:", "Muted"), self.after, spacing=8))
        self.free_note = label(f"Free plan: up to {RQ.FREE_QUEUE} renders waiting at once. Pro: unlimited, "
                               "scheduled starts and auto sleep / shut-down.", "Faint", wrap=True)
        pro.lay.addWidget(self.free_note)
        body.addWidget(pro)

        self.list_card = Card(padding=18, spacing=8)
        body.addWidget(self.list_card)
        body.addStretch(1)
        self.sched_timer = QTimer(self)
        self.sched_timer.setInterval(15000)
        self.sched_timer.timeout.connect(self._check_schedule)
        self.setAcceptDrops(True)
        state.renders_changed.connect(self.reload)
        state.license_changed.connect(self.reload)
        self.reload()

    # ------------------------------------------------------------------ view
    def on_show(self):
        self.reload()

    def reload(self):
        pro = get_license().has("render_queue_pro")
        self.free_note.setVisible(not pro)
        self.sched_btn.setText("Start at this time" if pro else "🔒 Start at this time")
        jobs = RQ.jobs()
        clear_layout(self.list_card.lay)
        fin = [j for j in jobs if j["status"] in ("done", "failed", "cancelled")]
        self.list_card.lay.addLayout(card_header("Queue", f"{len(jobs) - len(fin)} waiting or rendering · "
                                                          f"{len(fin)} finished",
                                                 button("Clear finished", "Ghost", "trash",
                                                        on_click=self._clear) if fin else None))
        if not jobs:
            self.list_card.lay.addWidget(label("Add .blend files (or drop them here). They render one after another "
                                               "with your own Blender settings.", "Faint", wrap=True))
        for j in jobs:
            self.list_card.lay.addWidget(self._row(j))
        self._update_status()

    def _row(self, j: dict) -> Card:
        c = Card(padding=12, spacing=6)
        st = j["status"]
        col = {"rendering": C["accent"], "queued": C["text3"], "done": C["good"], "failed": C["critical"],
               "cancelled": C["warning"]}[st]
        what = ("Frame " + str(j["frame"])) if j["mode"] == "frame" else (
            f"Frames {j['frame_start']}–{j['frame_end']}" if j["frame_start"] is not None else "Animation")
        info = f"{what} · {RQ.FORMATS.get(j['format'], j['format'])}" + (f" · → {j['output_dir']}" if j["output_dir"] else "")
        acts = hbox(spacing=4)
        if st == "queued":
            acts.addWidget(button("", "Ghost", "chevron-down", tip="Later", on_click=lambda: self._move(j, 1)))
            acts.addWidget(button("", "Ghost", "x", tip="Remove", on_click=lambda: self._remove(j)))
        elif st in ("failed", "cancelled"):
            acts.addWidget(button("Retry", "Ghost", "refresh", on_click=lambda: self._retry(j)))
            acts.addWidget(button("", "Ghost", "x", tip="Remove", on_click=lambda: self._remove(j)))
        elif st == "done":
            acts.addWidget(button("Show output", "Ghost", "folder", on_click=lambda: self._show(j)))
        c.lay.addLayout(hbox(IconBadge("blender", C["accent"], 30, 15),
                             vbox(label(Path(j["file"]).name, "H3"), label(info, "Faint"), spacing=1), None,
                             Pill(st.title(), col, st in ("rendering", "done", "failed")), acts, spacing=10))
        if st in ("rendering", "done") or j["frames_done"]:
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(100 if st == "done" else int(100 * (j["frames_done"] or 0) / max(1, j["frames_total"] or 1)))
            bar.setTextVisible(False)
            bar.setFixedHeight(6)
            c.lay.addWidget(bar)
            if st == "rendering":
                self._live_bar = bar
                self._live_label = label(f"Frame {j['frames_done']}/{j['frames_total'] or '?'}", "Faint")
                c.lay.addWidget(self._live_label)
        if st == "failed" and j["message"]:
            c.lay.addWidget(label(j["message"][:300], "Faint", wrap=True))
        return c

    def _update_status(self):
        jobs = RQ.jobs(False)
        n = len(jobs)
        if self.running:
            self.status.setText(f"Rendering · {n} left")
        elif getattr(self, "_scheduled", None):
            self.status.setText("Scheduled for " + time.strftime("%a %H:%M", time.localtime(self._scheduled)))
        else:
            self.status.setText("Queue is idle" if not n else f"{n} render{'s' if n != 1 else ''} ready")
        self.start_btn.setEnabled(not self.running and n > 0)
        self.stop_btn.setEnabled(self.running)
        all_jobs = RQ.jobs()
        tot = sum(max(1, j["frames_total"] or 1) for j in all_jobs) or 1
        done = sum((j["frames_total"] or 1) if j["status"] == "done" else (j["frames_done"] or 0) for j in all_jobs)
        self.total_bar.setValue(int(100 * done / tot) if all_jobs else 0)

    # ------------------------------------------------------------------ add / edit
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile().lower().endswith(".blend")]
        if files:
            self._add(files)

    def add_files(self):
        last = get_db().get_setting("last_dir", str(Path.home()))
        files, _ = QFileDialog.getOpenFileNames(self, "Add Blender files", last, "Blender files (*.blend)")
        if files:
            self._add(files)

    def add_path(self, path: str):
        self._add([path])

    def _add(self, files: list[str]):
        dlg = AddDialog(self, files)
        if dlg.exec() != QDialog.Accepted:
            return
        added = 0
        for j in dlg.jobs():
            try:
                RQ.add(j["file"], j["mode"], j.get("frame"), j.get("frame_start"), j.get("frame_end"),
                       j.get("output_dir"), j["fmt"], j["allow_scripts"])
                added += 1
            except ProRequired:
                if not require_pro("render_queue_pro", self):
                    break
                RQ.add(j["file"], j["mode"], j.get("frame"), j.get("frame_start"), j.get("frame_end"),
                       j.get("output_dir"), j["fmt"], j["allow_scripts"])
                added += 1
            except ValueError as exc:
                QMessageBox.warning(self, "Render queue", str(exc))
        if added:
            state.toast.emit(f"Added {added} render{'s' if added != 1 else ''} to the queue.", "good")
        state.renders_changed.emit()

    def _move(self, j, d):
        RQ.move(j["id"], d)
        state.renders_changed.emit()

    def _remove(self, j):
        RQ.remove(j["id"])
        state.renders_changed.emit()

    def _retry(self, j):
        RQ.retry(j["id"])
        state.renders_changed.emit()

    def _clear(self):
        RQ.clear_finished()
        state.renders_changed.emit()

    def _show(self, j):
        target = j["last_output"] or j["output_dir"] or str(Path(j["file"]).parent)
        folder = target if os.path.isdir(target) else str(Path(target).parent)
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    # ------------------------------------------------------------------ run
    def start(self):
        self._scheduled = None
        self.sched_timer.stop()
        if self.running:
            return
        self.running = True
        self._next()

    def _next(self):
        q = RQ.waiting()
        if not q or not self.running:
            was = self.running
            self.running = False
            self.reload()
            if was:
                state.notify.emit("Renders finished", "Everything in the render queue is done.")
                self._after_queue()
            return
        job = q[0]
        self.current = job["id"]
        self.reload()

        def prog(v, msg):
            if getattr(self, "_live_bar", None) is not None:
                try:
                    self._live_bar.setValue(v)
                    self._live_label.setText(msg)
                except RuntimeError:
                    pass
            self.status_sub.setText(f"{Path(job['file']).name} · {msg}")
            self._update_status()

        def ok(res):
            self.worker = None
            if not res.get("ok"):
                state.toast.emit(f"{Path(job['file']).name} failed — see the queue.", "critical")
            state.renders_changed.emit()
            self._next()

        def fail(msg):
            self.worker = None
            state.renders_changed.emit()
            if msg.strip() == "Cancelled.":
                self.running = False
                self.reload()
                return
            self._next()
        self.worker = run_bg(lambda progress, cancel: RQ.render(job["id"], progress, cancel), ok, fail, prog)

    def stop(self):
        self.running = False
        if self.worker is not None:
            self.worker.cancel.set()
        self.status_sub.setText("Stopped")
        self.reload()

    # ------------------------------------------------------------------ Pro
    def schedule(self):
        if not require_pro("render_queue_pro", self):
            return
        when = self.when.dateTime().toSecsSinceEpoch()
        if when <= time.time():
            self.start()
            return
        self._scheduled = when
        self.sched_timer.start()
        self._update_status()
        state.toast.emit("Scheduled. Keep ProjectIQ open (it can sit in the tray).", "good")

    def _check_schedule(self):
        if getattr(self, "_scheduled", None) and time.time() >= self._scheduled:
            self.start()

    def _after_changed(self, i):
        if i and not require_pro("render_queue_pro", self):
            self.after.setCurrentIndex(0)

    def _after_queue(self):
        i = self.after.currentIndex()
        if i and get_license().has("render_queue_pro"):
            RQ.after_queue_action("sleep" if i == 1 else "shutdown")
