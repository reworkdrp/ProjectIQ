"""Productions: a whole film at a glance — every shot, what's rendered, what's out of date, and (Pro) what it takes to
finish: one-click render of everything stale, a forecast with a finish time and deadline, a frame-by-frame map,
an animatic of the film so far and a producer's brief."""
from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox, QFileDialog, QGridLayout,
                               QInputDialog, QMenu, QMessageBox, QVBoxLayout, QWidget)

from ...core import productions as P
from ...core.activity import fmt_dur
from ..paywall import require_pro
from ..state import state
from ..theme import APP_COLORS, C
from ..viz import Gauge
from ..widgets import (Card, IconBadge, Pill, StatTile, ThumbLabel, button, card_header, clear_layout, hbox, label,
                       page_scaffold, pro_tag, run_bg, vbox)

STATUS_COLOUR = {"done": "good", "out_of_date": "warning", "partial": "warning", "not_rendered": "text3",
                 "rendering": "accent", "queued": "info", "missing": "critical", "unknown": "text3"}


def _ago(t: float | None) -> str:
    if not t:
        return "—"
    d = time.time() - t
    return "just now" if d < 90 else f"{int(d // 60)} min ago" if d < 3600 else \
        f"{int(d // 3600)} h ago" if d < 86400 else f"{int(d // 86400)} days ago"


class FrameMap(QWidget):
    """Every frame of a shot as a thin stripe: rendered and current, stale (older than the scene) or missing."""

    COLOURS = {"R": "good", "S": "warning", "M": "surface3"}

    def __init__(self, cells: list[str]):
        super().__init__()
        self.cells = cells
        self.setFixedHeight(8)
        self.setToolTip("Every frame: green rendered · amber older than the scene · grey missing")

    def paintEvent(self, _):
        if not self.cells:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        w = self.width() / len(self.cells)
        runs, start = [], 0
        for i in range(1, len(self.cells) + 1):
            if i == len(self.cells) or self.cells[i] != self.cells[start]:
                runs.append((start, i, self.cells[start]))
                start = i
        for a, b, c in runs:
            p.fillRect(QRectF(a * w, 0, max(1.0, (b - a) * w), self.height()), QColor(C[self.COLOURS[c]]))
        p.end()


class ShotCard(Card):
    def __init__(self, page: "ProductionsPage", shot: dict, st: dict, fc: dict | None, n: int):
        super().__init__(padding=14, spacing=8)
        self.page, self.shot, self.st = page, shot, st
        thumb = ThumbLabel(300, 169, 10)
        path = P.thumbnail(shot, st)
        if path:
            thumb.setPixmapDirect(QPixmap(path))
        else:
            thumb.setPixmapDirect(None)
            thumb.setText(P.STATUS_TEXT.get(st["status"], ""))
            thumb.setAlignment(Qt.AlignCenter)
        self.lay.addWidget(thumb, 0, Qt.AlignHCenter)
        col = C[STATUS_COLOUR.get(st["status"], "text3")]
        self.lay.addLayout(hbox(label(f"{n:02d}", "Faint"), IconBadge(shot["app"], APP_COLORS.get(shot["app"],
                                                                                                   C["accent"]), 22, 12),
                                label(shot["name"], "H3"), None, Pill(P.STATUS_TEXT.get(st["status"], ""), col),
                                spacing=8))
        inf = shot.get("info") or {}
        if st["total"]:
            bits = [f"{st['rendered']}/{st['total']} frames"]
            if st["stale"]:
                bits.append(f"{st['stale']} older than the scene")
            if st.get("job"):
                bits.append(f"rendering {st['job']['done']}/{st['job']['total']}")
            self.lay.addWidget(label(" · ".join(bits), "Faint"))
        if P.pro() and inf.get("start") is not None and not st.get("video"):
            self.lay.addWidget(FrameMap(P.gap_map(st, inf)))
        meta = []
        h = P.health(shot["path"])
        if h is not None:
            meta.append(f"health {h}")
        w = P.worked_seconds(shot["path"])
        if w >= 60:
            meta.append(f"worked {fmt_dur(w)}")
        meta.append(f"saved {_ago(st.get('blend_mtime'))}")
        if fc and shot["id"] in fc.get("per_shot_seconds", {}):
            est = fc["per_shot_seconds"][shot["id"]]
            meta.append(("≈ " if shot["id"] in fc.get("estimated", []) else "") + f"{fmt_dur(est)} to render")
        self.lay.addWidget(label(" · ".join(meta), "Faint", wrap=True))
        if shot.get("notes"):
            self.lay.addWidget(label("“" + shot["notes"] + "”", "Muted", wrap=True))
        acts = hbox(spacing=6)
        if shot["app"] == "blender":
            acts.addWidget(button("Render", "Primary" if P.needs_render(st) else None, "render",
                                  on_click=lambda: page.render_shot(shot)))
            acts.addWidget(button("Boost", None, "bolt", tip="Render Boost: every other frame, the rest built",
                                  on_click=lambda: page.boost_shot(shot)))
        acts.addWidget(button("Open", None, "external", on_click=lambda: page.open_shot(shot)))
        acts.addStretch(1)
        more = button("", "Ghost", "chevron-down", on_click=lambda: self._menu(more))
        acts.addWidget(more)
        self.lay.addLayout(acts)

    def _menu(self, anchor):
        m = QMenu(self)
        m.addAction("Analyse", lambda: (state.navigate.emit("analyse"), state.analyse_path.emit(self.shot["path"])))
        if self.st.get("frames"):
            first = next(iter(self.st["frames"].values()))[0]
            m.addAction("Show frames in Explorer", lambda: QDesktopServices.openUrl(
                QUrl.fromLocalFile(os.path.dirname(first))))
        m.addAction("Notes…", lambda: self.page.edit_notes(self.shot))
        m.addSeparator()
        m.addAction("Move earlier", lambda: (P.move_shot(self.shot["id"], -1), self.page.reload()))
        m.addAction("Move later", lambda: (P.move_shot(self.shot["id"], 1), self.page.reload()))
        m.addAction("Read the scene again", lambda: self.page.refresh(force=True))
        m.addSeparator()
        m.addAction("Remove from production", lambda: (P.remove_shot(self.shot["id"]), self.page.reload()))
        m.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))


class ProductionsPage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, right = page_scaffold(
            "Productions", "Your whole film in one place — every shot, what's rendered, what's out of date and what "
                           "it takes to finish")
        self.picker = QComboBox()
        self.picker.setMinimumWidth(240)
        self.picker.activated.connect(lambda i: self.show_production(self.picker.itemData(i)))
        right.layout().addWidget(self.picker)
        right.layout().addWidget(button("New production", "Primary", "plus", on_click=self.new_production))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.body = body
        self.pid: int | None = None
        self.statuses: dict[int, dict] = {}
        self.header = Card(padding=18, spacing=10)
        body.addWidget(self.header)
        self.pro_bar = Card(padding=16, spacing=8)
        body.addWidget(self.pro_bar)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(14)
        body.addWidget(self.grid_host)
        body.addStretch(1)
        self._busy = False
        self._timer = QTimer(self)
        self._timer.setInterval(6000)
        self._timer.timeout.connect(self._tick)
        state.renders_changed.connect(lambda *_: self.isVisible() and self.reload())

    # ------------------------------------------------------------------ lifecycle
    def on_show(self):
        self._fill_picker()
        if self.pid is None:
            ps = P.productions()
            self.pid = ps[0]["id"] if ps else None
        self.reload()
        self.refresh()
        self._timer.start()

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _tick(self):
        if self.isVisible() and not self._busy:
            self.reload()

    def _fill_picker(self):
        self.picker.clear()
        for p in P.productions():
            self.picker.addItem(p["name"], p["id"])
        if self.pid is not None:
            i = self.picker.findData(self.pid)
            if i >= 0:
                self.picker.setCurrentIndex(i)
        self.picker.setVisible(self.picker.count() > 0)

    def show_production(self, pid):
        self.pid = pid
        self.reload()
        self.refresh()

    # ------------------------------------------------------------------ data
    def refresh(self, force: bool = False):
        """Read every shot's frame range and output from its file (in the background; cached until saved)."""
        if self.pid is None or self._busy:
            return
        self._busy = True
        pid = self.pid

        def job(progress=None, cancel=None):
            ss = P.shots(pid)
            for i, s in enumerate(ss):
                if cancel is not None and cancel.is_set():
                    break
                progress(int(100 * i / max(1, len(ss))), f"Reading {s['name']}")
                try:
                    P.refresh_info(s, force=force)
                except Exception:
                    pass
            return True

        def done(_):
            self._busy = False
            self.reload()

        def failed(_):
            self._busy = False
            self.reload()
        run_bg(job, done, failed)

    def reload(self):
        if self.pid is None or P.get(self.pid) is None:
            self.pid = None
            self._empty()
            return
        ss = P.shots(self.pid)
        self.statuses = {s["id"]: P.status(s) for s in ss}
        ov = P.overview(self.pid, self.statuses)
        self._header(ov)
        self._pro_bar(ov)
        clear_layout(self.grid)
        fc = ov if P.pro() else None
        for i, s in enumerate(ss):
            self.grid.addWidget(ShotCard(self, s, self.statuses[s["id"]], fc, i + 1), i // 3, i % 3)
        if not ss:
            self.grid.addWidget(label("No shots yet — add .blend, .aep or .uproject files.", "Faint"), 0, 0)

    # ------------------------------------------------------------------ header
    def _empty(self):
        clear_layout(self.header.lay)
        clear_layout(self.pro_bar.lay)
        clear_layout(self.grid)
        self.pro_bar.hide()
        self.header.lay.addLayout(hbox(IconBadge("film", C["accent"], 44, 22),
                                       vbox(label("Start a production", "H1"),
                                            label("Choose your film's folder. ProjectIQ finds every Blender scene, "
                                                  "After Effects comp, Unreal project and Resolve edit in it, reads "
                                                  "each shot's frames and output, and shows what's rendered and "
                                                  "what's out of date. Nothing in your files is changed.",
                                                  "Muted", wrap=True), spacing=4), None, spacing=14))
        self.header.lay.addLayout(hbox(button("Choose film folder…", "Primary", "folder",
                                              on_click=self.new_production), None))

    def _header(self, ov: dict):
        clear_layout(self.header.lay)
        prod = P.get(self.pid) or {}
        gauge = Gauge(220, "Frames ready")
        gauge.set_score(round(ov["percent"] * 100))
        left = vbox(label(prod["name"], "H1"), label(prod.get("folder") or "", "Mono", sel=True), spacing=2)
        if prod.get("edit_path"):
            left.addWidget(label(f"Edit: {Path(prod['edit_path']).name}", "Faint"))
        tiles = QGridLayout()
        tiles.setSpacing(10)
        t = [StatTile("Shots done", f"{ov['done']}/{ov['shots']}", "rendered and current", "check", C["good"]),
             StatTile("Frames", f"{ov['frames_ok']:,}/{ov['frames_total']:,}", "ready", "film"),
             StatTile("Worked", fmt_dur(ov["worked"]) if ov["worked"] >= 60 else "0 min", "across all shots",
                      "clock")]
        if P.pro():
            if ov.get("unknown"):
                f_txt, f_sub = "—", "needs one finished render to learn the speed"
            elif ov.get("remaining_seconds", 0) <= 0:
                f_txt, f_sub = "Nothing left", "every shot is rendered"
            else:
                f_txt = fmt_dur(ov["remaining_seconds"])
                f_sub = "done by " + time.strftime("%a %H:%M", time.localtime(ov["finish_at"])) + \
                        (" (estimated)" if ov.get("estimated") else "")
            t.append(StatTile("To render", f_txt, f_sub, "render", C["accent"]))
            if ov.get("deadline"):
                ok = ov.get("deadline_ok")
                d_txt = time.strftime("%d %b %H:%M", time.localtime(ov["deadline"]))
                d_sub = ("on track" if ok else "renders run past it" if ok is False else "forecast incomplete")
                t.append(StatTile("Deadline", d_txt, d_sub, "clock", C["good"] if ok else C["warning"]))
        for i, w in enumerate(t):
            tiles.addWidget(w, i // 3, i % 3)
        right = vbox(spacing=8)
        right.addLayout(tiles)
        self.header.lay.addLayout(hbox(vbox(left, gauge, spacing=6), right, spacing=18))
        acts = hbox(spacing=8)
        acts.addWidget(button("Add shots…", None, "plus", on_click=self.add_shots))
        acts.addWidget(button("Scan folder again", None, "refresh", on_click=self.rescan))
        acts.addStretch(1)
        acts.addWidget(button("Rename", "Ghost", on_click=self.rename))
        acts.addWidget(button("Remove production", "Ghost", "trash", on_click=self.remove))
        self.header.lay.addLayout(acts)

    def _pro_bar(self, ov: dict):
        clear_layout(self.pro_bar.lay)
        self.pro_bar.show()
        pro = P.pro()
        lock = "" if pro else "🔒 "
        self.pro_bar.lay.addLayout(hbox(label("Production Control", "H2"), pro_tag(), None, spacing=8))
        self.pro_bar.lay.addWidget(label(
            "Render every out-of-date shot in one click (quickest first, so the most shots finish soonest) · a "
            "forecast with a finish time and deadline · a frame-by-frame map of every shot · an animatic of the film "
            "so far · a producer's brief from ProjectIQ AI" if not pro else
            f"{len(ov['needs'])} shot{'s' if len(ov['needs']) != 1 else ''} need rendering.", "Faint", wrap=True))
        acts = hbox(spacing=8)
        acts.addWidget(button(lock + f"Render everything out of date ({len(ov['needs'])})", "Primary", "render",
                              on_click=self.render_all))
        acts.addWidget(button(lock + "Make animatic", None, "film", on_click=self.make_animatic))
        acts.addWidget(button(lock + "Producer's brief", None, "sparkle", on_click=self.producer_brief))
        acts.addWidget(button(lock + "Deadline…", None, "clock", on_click=self.set_deadline))
        acts.addStretch(1)
        self.pro_bar.lay.addLayout(acts)

    # ------------------------------------------------------------------ actions
    def new_production(self):
        d = QFileDialog.getExistingDirectory(self, "Choose the film's folder")
        if not d:
            return
        found = P.discover(d)
        if not found["shots"]:
            QMessageBox.information(self, "Productions", "No .blend, .aep or .uproject files were found in that "
                                    "folder (or the four folders below it).")
            return
        name, ok = QInputDialog.getText(self, "New production", "Name:", text=Path(d).name)
        if not ok:
            return
        if not P.pro() and P.productions() and not require_pro(P.PRO, self):
            return
        pid = P.create(name, d)
        if not P.pro() and len(found["shots"]) > P.FREE_SHOTS:
            QMessageBox.information(self, "Productions", f"The free plan shows {P.FREE_SHOTS} shots per production; "
                                    f"{len(found['shots']) - P.FREE_SHOTS} more were found. ProjectIQ Pro shows "
                                    "them all.")
        self.pid = pid
        self._fill_picker()
        self.reload()
        self.refresh()

    def add_shots(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Add shots", (P.get(self.pid) or {}).get("folder") or "",
                                                "Shots (*.blend *.aep *.aepx *.uproject)")
        for f in files:
            try:
                P.add_shot(self.pid, f)
            except ValueError as exc:
                QMessageBox.information(self, "Add shots", str(exc))
            except Exception:
                if not require_pro(P.PRO, self):
                    break
                P.add_shot(self.pid, f)
        self.reload()
        self.refresh()

    def rescan(self):
        prod = P.get(self.pid) or {}
        if not prod.get("folder"):
            return
        have = {s["path"] for s in P.shots(self.pid)}
        added = 0
        for f in P.discover(prod["folder"])["shots"]:
            if f not in have:
                try:
                    P.add_shot(self.pid, f)
                    added += 1
                except Exception:
                    break
        state.toast.emit(f"{added} new shot{'s' if added != 1 else ''} found" if added else "No new shots", "info")
        self.reload()
        self.refresh()

    def rename(self):
        prod = P.get(self.pid) or {}
        name, ok = QInputDialog.getText(self, "Rename production", "Name:", text=prod.get("name", ""))
        if ok and name.strip():
            P.update(self.pid, name=name.strip())
            self._fill_picker()
            self.reload()

    def remove(self):
        if QMessageBox.question(self, "Remove production", "Remove this production from ProjectIQ? Your files and "
                                "renders stay exactly where they are.") == QMessageBox.Yes:
            P.delete(self.pid)
            ps = P.productions()
            self.pid = ps[0]["id"] if ps else None
            self._fill_picker()
            self.reload()

    def edit_notes(self, shot):
        text, ok = QInputDialog.getMultiLineText(self, "Notes", shot["name"], shot.get("notes") or "")
        if ok:
            P.set_notes(shot["id"], text.strip())
            self.reload()

    def render_shot(self, shot):
        from ...core import renderqueue
        st = self.statuses.get(shot["id"]) or {}
        miss = st.get("missing_frames") or []
        start = end = None
        if st.get("status") == "partial" and miss == list(range(miss[0], miss[-1] + 1)):
            start, end = miss[0], miss[-1]
        try:
            renderqueue.add(shot["path"], "animation", frame_start=start, frame_end=end)
        except Exception as exc:
            if "Pro" in str(exc) and require_pro("render_queue_pro", self):
                renderqueue.add(shot["path"], "animation", frame_start=start, frame_end=end)
            elif "Pro" not in str(exc):
                QMessageBox.warning(self, "Render", str(exc))
                return
            else:
                return
        state.renders_changed.emit()
        state.toast.emit(f"{shot['name']} added to the render queue" + (f" (frames {start}–{end})" if start else ""),
                         "good")

    def boost_shot(self, shot):
        state.navigate.emit("boost")
        win = self.window()
        if hasattr(win, "pages") and "boost" in win.pages:
            win.pages["boost"].set_path(shot["path"])

    def open_shot(self, shot):
        from ...core.openin import open_project
        try:
            open_project(shot["path"])
        except Exception:
            QDesktopServices.openUrl(QUrl.fromLocalFile(shot["path"]))

    # ------------------------------------------------------------------ Pro
    def render_all(self):
        if not require_pro(P.PRO, self):
            return
        order = P.render_order(self.pid, self.statuses)
        if not order:
            state.toast.emit("Every shot is rendered and current", "good")
            return
        names = ", ".join(s["name"] for s in order[:6]) + ("…" if len(order) > 6 else "")
        if QMessageBox.question(self, "Render everything out of date",
                                f"Add {len(order)} shot{'s' if len(order) != 1 else ''} to the render queue, "
                                f"quickest first?\n\n{names}") != QMessageBox.Yes:
            return
        ids = P.render_all(self.pid, self.statuses)
        state.renders_changed.emit()
        state.toast.emit(f"{len(ids)} shots queued — the render queue starts them one after another", "good")

    def set_deadline(self):
        if not require_pro(P.PRO, self):
            return
        from PySide6.QtCore import QDateTime
        prod = P.get(self.pid) or {}
        dlg = QDialog(self)
        dlg.setWindowTitle("Deadline")
        v = QVBoxLayout(dlg)
        v.addWidget(label("When must every shot be rendered?", "H3"))
        ed = QDateTimeEdit(QDateTime.fromSecsSinceEpoch(int(prod.get("deadline") or time.time() + 3 * 86400)))
        ed.setCalendarPopup(True)
        v.addWidget(ed)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        clear = bb.addButton("No deadline", QDialogButtonBox.ResetRole)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        clear.clicked.connect(lambda: (P.update(self.pid, deadline=None), dlg.reject(), self.reload()))
        v.addWidget(bb)
        if dlg.exec() == QDialog.Accepted:
            P.update(self.pid, deadline=float(ed.dateTime().toSecsSinceEpoch()))
            self.reload()

    def make_animatic(self):
        if not require_pro(P.PRO, self):
            return
        prod = P.get(self.pid) or {}
        default = os.path.join(prod.get("folder") or str(Path.home()), f"{prod.get('name', 'Film')} - animatic.mp4")
        out, _ = QFileDialog.getSaveFileName(self, "Save animatic", default, "Video (*.mp4)")
        if not out:
            return
        pid = self.pid
        state.toast.emit("Making the animatic…", "info")
        run_bg(lambda progress, cancel: P.animatic(pid, out, progress, cancel),
               lambda r: (state.toast.emit(f"Animatic ready: {r['seconds']:.0f} s, {r['title_cards']} title "
                                           f"card(s)", "good"), QDesktopServices.openUrl(QUrl.fromLocalFile(out))),
               lambda m: QMessageBox.warning(self, "Animatic", m.split("\n\n")[0]))

    def producer_brief(self):
        if not require_pro(P.PRO, self):
            return
        from ..ai_ui import answer_view, run_ai
        dlg = QDialog(self)
        dlg.setWindowTitle("Producer's brief")
        dlg.resize(720, 560)
        v = QVBoxLayout(dlg)
        view = answer_view("_Reading the production…_", 420)
        v.addWidget(view)
        pid = self.pid
        dlg.show()
        run_ai(dlg, lambda: P.brief(pid), view.setMarkdown, lambda m: view.setMarkdown(f"**{m}**"),
               view.setMarkdown)
