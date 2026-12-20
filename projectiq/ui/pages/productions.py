"""Productions: a whole film at a glance — every shot, what's rendered, what's out of date, and (Pro) what it takes to
finish: one-click render of everything stale, a forecast with a finish time and deadline, a frame-by-frame map,
an animatic of the film so far and a producer's brief."""
from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox, QFileDialog, QGridLayout,
                               QInputDialog, QMenu, QMessageBox, QVBoxLayout, QWidget)

from ...core import productions as P
from ...core.activity import fmt_dur
from ..paywall import require_pro
from ..state import state
from ..theme import APP_COLORS, C
from ..widgets import (Card, IconBadge, button, clear_layout, hbox, label, page_scaffold, pro_tag, run_bg, vbox)

STATUS_COLOUR = {"done": "good", "out_of_date": "warning", "partial": "info", "not_rendered": "text3",
                 "rendering": "accent", "queued": "accent", "missing": "critical", "unknown": "text3"}

# what each state means, in a sentence (shown on the shot)
def _explain(st: dict) -> str:
    s = st["status"]
    if s == "done":
        return "Rendered and up to date"
    if s == "out_of_date":
        return "Out of date — the scene was saved after these frames were rendered"
    if s == "partial":
        miss = st["total"] - st["rendered"]
        return f"{st['rendered']} of {st['total']} frames rendered — {miss} still to do"
    if s == "not_rendered":
        return "Not rendered yet"
    if s == "rendering":
        j = st.get("job") or {}
        return f"Rendering now — {j.get('done', 0)} of {j.get('total', st['total'])} frames"
    if s == "queued":
        return "Waiting in the render queue"
    if s == "missing":
        return "The file isn't there any more — it was moved, renamed or deleted"
    return "Reading the scene…"


# the order shots are grouped in on the page, and each group's heading
GROUPS = [("todo", "Needs rendering", ("out_of_date", "partial", "not_rendered")),
          ("busy", "In the render queue", ("rendering", "queued")),
          ("done", "Finished", ("done",)),
          ("other", "Needs a look", ("missing", "unknown"))]

LEGEND = [("done", "Finished"), ("out_of_date", "Out of date"), ("partial", "Partly rendered"),
          ("not_rendered", "Not rendered"), ("queued", "In the queue")]


def _ago(t: float | None) -> str:
    if not t:
        return "—"
    d = time.time() - t
    return "just now" if d < 90 else f"{int(d // 60)} min ago" if d < 3600 else \
        f"{int(d // 3600)} h ago" if d < 86400 else f"{int(d // 86400)} days ago"


class FilmStrip(QWidget):
    """The whole film as one strip: every shot in order, as wide as it is long, coloured by where it stands;
    the bright part of each segment is the frames that exist."""

    def __init__(self, items: list[tuple[str, int, str, float]]):
        super().__init__()
        self.items = items            # (name, frames, status, ready fraction)
        self.setFixedHeight(30)
        self.setMouseTracking(True)
        self._rects: list[QRectF] = []

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        total = sum(max(1, it[1]) for it in self.items) or 1
        gap = 3.0
        avail = self.width() - gap * max(0, len(self.items) - 1)
        x, self._rects = 0.0, []
        for name, n, stt, ready in self.items:
            w = max(6.0, avail * max(1, n) / total)
            r = QRectF(x, 0, w, self.height())
            self._rects.append(r)
            col = QColor(C[STATUS_COLOUR.get(stt, "text3")])
            dim = QColor(col)
            dim.setAlphaF(0.22)
            path = QPainterPath()
            path.addRoundedRect(r, 6, 6)
            p.fillPath(path, dim)
            if ready > 0:
                p.save()
                p.setClipPath(path)
                p.fillRect(QRectF(r.x(), 0, r.width() * min(1.0, ready), self.height()), col)
                p.restore()
            x += w + gap
        p.end()

    def mouseMoveEvent(self, e):
        for r, it in zip(self._rects, self.items):
            if r.contains(e.position()):
                self.setToolTip(f"{it[0]} — {P.STATUS_TEXT.get(it[2], '')}")
                return
        self.setToolTip("")


class FrameMap(QWidget):
    """Every frame of a shot as a thin stripe: rendered and current, stale (older than the scene) or missing."""

    COLOURS = {"R": "good", "S": "warning", "M": "surface3"}

    def __init__(self, cells: list[str]):
        super().__init__()
        self.cells = cells
        self.setFixedHeight(6)
        self.setToolTip("Every frame: green rendered · amber older than the scene · grey not rendered")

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


class ReadyBar(QWidget):
    """How much of the shot is ready, as one bar (free plan; Pro shows the frame-by-frame map)."""

    def __init__(self, frac: float, color: str):
        super().__init__()
        self.frac, self.color = frac, color
        self.setFixedHeight(6)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["surface3"]))
        p.drawRoundedRect(r, 3, 3)
        if self.frac > 0:
            p.setBrush(QColor(self.color))
            p.drawRoundedRect(QRectF(0, 0, r.width() * min(1.0, self.frac), r.height()), 3, 3)
        p.end()


class Thumb(QWidget):
    """The shot's picture, filling the card's width at 16:9; scaled once per size, not on every repaint."""

    def __init__(self, path: str | None, text: str):
        super().__init__()
        self.src = QPixmap(path) if path else None
        if self.src is not None and self.src.isNull():
            self.src = None
        self.text = text
        self._cache: QPixmap | None = None
        self.setMinimumHeight(120)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return int(w * 9 / 16)

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(320, 180)

    def resizeEvent(self, e):
        self._cache = None
        super().resizeEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 10, 10)
        p.setClipPath(path)
        p.fillRect(self.rect(), QColor(C["surface2"]))
        if self.src is not None:
            if self._cache is None:
                dpr = self.devicePixelRatioF()
                self._cache = self.src.scaled(self.size() * dpr, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                self._cache.setDevicePixelRatio(dpr)
            c = self._cache
            p.drawPixmap(int((self.width() - c.width() / c.devicePixelRatio()) / 2),
                         int((self.height() - c.height() / c.devicePixelRatio()) / 2), c)
        else:
            p.setPen(QColor(C["text3"]))
            p.drawText(self.rect(), Qt.AlignCenter, self.text)
        p.end()


class ShotCard(Card):
    def __init__(self, page: "ProductionsPage", shot: dict, st: dict, fc: dict | None, n: int):
        super().__init__(padding=14, spacing=8)
        self.page, self.shot, self.st = page, shot, st
        self.setMinimumWidth(280)
        self.lay.addWidget(Thumb(P.thumbnail(shot, st), P.STATUS_TEXT.get(st["status"], "")))
        col = C[STATUS_COLOUR.get(st["status"], "text3")]
        self.lay.addLayout(hbox(label(f"{n:02d}", "Faint"),
                                IconBadge(shot["app"], APP_COLORS.get(shot["app"], C["accent"]), 22, 12),
                                label(shot["name"], "H3"), None, spacing=8))
        why = label(_explain(st), wrap=True)
        why.setStyleSheet(f"color:{col};")
        self.lay.addWidget(why)
        inf = shot.get("info") or {}
        if st["total"]:
            if P.pro() and inf.get("start") is not None and not st.get("video"):
                self.lay.addWidget(FrameMap(P.gap_map(st, inf)))
            else:
                ok = max(0, st["rendered"] - st["stale"])
                self.lay.addWidget(ReadyBar(ok / max(1, st["total"]), C["good"]))
        meta = []
        if st["total"]:
            meta.append(f"{st['total']} frames")
        meta.append(f"saved {_ago(st.get('blend_mtime'))}")
        w = P.worked_seconds(shot["path"])
        if w >= 60:
            meta.append(f"worked {fmt_dur(w)}")
        if fc and shot["id"] in fc.get("per_shot_seconds", {}):
            est = fc["per_shot_seconds"][shot["id"]]
            meta.append(("about " if shot["id"] in fc.get("estimated", []) else "") + f"{fmt_dur(est)} to render")
        self.lay.addWidget(label(" · ".join(meta), "Faint", wrap=True))
        if shot.get("notes"):
            self.lay.addWidget(label("“" + shot["notes"] + "”", "Muted", wrap=True))
        acts = hbox(spacing=6)
        main = self._main_action()
        if main:
            acts.addWidget(main)
        acts.addStretch(1)
        more = button("", "Ghost", "more", tip="More for this shot")
        more.clicked.connect(lambda: self._menu(more))
        acts.addWidget(more)
        self.lay.addLayout(acts)
        self.lay.addStretch(1)

    def _main_action(self):
        """The one thing this shot needs, as its button; everything else is in the ⋯ menu."""
        s, page, shot = self.st["status"], self.page, self.shot
        if shot["app"] == "blender" and s in ("out_of_date", "partial", "not_rendered"):
            text = {"out_of_date": "Render again", "partial": "Render the rest",
                    "not_rendered": "Render"}[s]
            return button(text, "Primary", "render", on_click=lambda: page.render_shot(shot))
        if s == "missing":
            return button("Remove from film", None, "trash",
                          on_click=lambda: (P.remove_shot(shot["id"]), page.reload()))
        return button("Open", None, "external", on_click=lambda: page.open_shot(shot))

    def _menu(self, anchor):
        m = QMenu(self)
        shot, page = self.shot, self.page
        m.addAction("Open in its app", lambda: page.open_shot(shot))
        if shot["app"] == "blender":
            if self.st["status"] == "done":
                m.addAction("Render again", lambda: page.render_shot(shot))
            m.addAction("Render Boost (every other frame, the rest built)", lambda: page.boost_shot(shot))
        m.addAction("Analyse", lambda: (state.navigate.emit("analyse"), state.analyse_path.emit(shot["path"])))
        if self.st.get("frames"):
            first = next(iter(self.st["frames"].values()))[0]
            m.addAction("Show rendered frames", lambda: QDesktopServices.openUrl(
                QUrl.fromLocalFile(os.path.dirname(first))))
        m.addAction("Notes…", lambda: page.edit_notes(shot))
        m.addSeparator()
        m.addAction("Move earlier in the film", lambda: (P.move_shot(shot["id"], -1), page.reload()))
        m.addAction("Move later in the film", lambda: (P.move_shot(shot["id"], 1), page.reload()))
        m.addAction("Read the scene again", lambda: page.refresh(force=True))
        m.addSeparator()
        m.addAction("Remove from this film", lambda: (P.remove_shot(shot["id"]), page.reload()))
        m.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))


class ProductionsPage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, right = page_scaffold(
            "Productions", "What's finished, what needs rendering, and how long the rest will take")
        self.picker = QComboBox()
        self.picker.setMinimumWidth(220)
        self.picker.setToolTip("Switch film")
        self.picker.activated.connect(lambda i: self.show_production(self.picker.itemData(i)))
        right.layout().addWidget(self.picker)
        right.layout().addWidget(button("New production", "Primary", "plus", on_click=self.new_production))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.body = body
        self.pid: int | None = None
        self.statuses: dict[int, dict] = {}
        self.header = Card(padding=20, spacing=12)
        body.addWidget(self.header)
        self.pro_bar = Card(padding=16, spacing=8)        # kept for callers; the film tools live in the header now
        self.pro_bar.hide()
        self.groups_host = QWidget()
        self.groups = QVBoxLayout(self.groups_host)
        self.groups.setContentsMargins(0, 0, 0, 0)
        self.groups.setSpacing(12)
        body.addWidget(self.groups_host)
        self.grid = self.groups                             # cleared together with the groups
        body.addStretch(1)
        self._cards: list[tuple[QGridLayout, list]] = []
        self._cols = 0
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

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._columns() != self._cols and self._cards:
            self._place()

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
        self.picker.setVisible(self.picker.count() > 1)       # only worth showing with more than one film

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
        self._header(ov, ss)
        clear_layout(self.groups)
        self._cards = []
        fc = ov if P.pro() else None
        number = {s["id"]: i + 1 for i, s in enumerate(ss)}
        for key, title, kinds in GROUPS:
            members = [s for s in ss if self.statuses[s["id"]]["status"] in kinds]
            if not members:
                continue
            self.groups.addWidget(label(f"{title.upper()}  ·  {len(members)}", "SectionLabel"))
            grid = QGridLayout()
            grid.setContentsMargins(0, 0, 0, 6)
            grid.setSpacing(14)
            self.groups.addLayout(grid)
            self._cards.append((grid, [ShotCard(self, s, self.statuses[s["id"]], fc, number[s["id"]])
                                       for s in members]))
        if not ss:
            self.groups.addWidget(label("No shots yet — use ⋯ › Add shots to add .blend, .aep or .uproject "
                                        "files.", "Faint"))
        self._place()

    def _columns(self) -> int:
        w = self.groups_host.width() or (self.width() - 80)
        return max(1, min(4, (w + 14) // 314))

    def _place(self):
        self._cols = cols = self._columns()
        for grid, cards in self._cards:
            for c in range(4):
                grid.setColumnStretch(c, 1 if c < cols else 0)
            for i, card in enumerate(cards):
                grid.addWidget(card, i // cols, i % cols)

    # ------------------------------------------------------------------ header
    def _empty(self):
        clear_layout(self.header.lay)
        clear_layout(self.groups)
        self._cards = []
        self.header.lay.addLayout(hbox(IconBadge("film", C["accent"], 44, 22),
                                       vbox(label("Start a production", "H1"),
                                            label("Choose your film's folder. ProjectIQ finds every Blender scene, "
                                                  "After Effects comp, Unreal project and Resolve edit in it, reads "
                                                  "each shot's frames and output, and shows what's rendered and "
                                                  "what's out of date. Nothing in your files is changed.",
                                                  "Muted", wrap=True), spacing=4), spacing=14))
        self.header.lay.addLayout(hbox(button("Choose film folder…", "Primary", "folder",
                                              on_click=self.new_production), None))

    def _header(self, ov: dict, ss: list[dict]):
        clear_layout(self.header.lay)
        prod = P.get(self.pid) or {}
        pro = P.pro()
        # title row: the film's name, its folder, and a menu for managing it
        more = button("", "Ghost", "more", tip="Manage this production")
        more.clicked.connect(lambda: self._prod_menu(more))
        folder = label(prod.get("folder") or "", "Faint", sel=True)
        folder.setToolTip(prod.get("folder") or "")
        self.header.lay.addLayout(hbox(vbox(label(prod["name"], "H1"), folder, spacing=0), None, more, spacing=8))
        # the film strip, with its legend
        items = []
        for s in ss:
            st = self.statuses[s["id"]]
            # how much of the shot exists (stale frames count: the segment is then amber, "out of date")
            ready = (st["rendered"] / st["total"]) if st["total"] else (1.0 if st["status"] == "done" else 0.0)
            items.append((s["name"], st["total"] or 1, st["status"], ready))
        if items:
            self.header.lay.addWidget(FilmStrip(items))
            counts = {}
            for s in ss:
                k = self.statuses[s["id"]]["status"]
                k = "queued" if k == "rendering" else k
                counts[k] = counts.get(k, 0) + 1
            leg = hbox(spacing=16)
            for k, text in LEGEND:
                if counts.get(k):
                    dot = label("●")
                    dot.setStyleSheet(f"color:{C[STATUS_COLOUR[k]]};")
                    leg.addLayout(hbox(dot, label(f"{text}  {counts[k]}", "Muted"), spacing=5))
            leg.addStretch(1)
            leg.addWidget(label(f"{ov['frames_ok']:,} of {ov['frames_total']:,} frames ready", "Faint"))
            self.header.lay.addLayout(leg)
        # where the film stands, in one sentence, and the one thing to do next
        n, done, todo = ov["shots"], ov["done"], len(ov["needs"])
        if not n:
            headline = "No shots yet"
        elif todo == 0 and done == n:
            headline = "Every shot is finished and up to date"
        else:
            headline = f"{done} of {n} shots finished" + (f"  ·  {todo} need rendering" if todo else "")
        sub = ""
        if pro and todo:
            if ov.get("unknown"):
                sub = "The time left appears once one shot has finished rendering in ProjectIQ."
            elif ov.get("remaining_seconds", 0) > 0:
                sub = f"About {fmt_dur(ov['remaining_seconds'])} of rendering left — done by " + \
                      time.strftime("%a %H:%M", time.localtime(ov["finish_at"])) + \
                      (" (estimated)" if ov.get("estimated") else "") + "."
            if ov.get("deadline"):
                ok = ov.get("deadline_ok")
                d_txt = time.strftime("%a %d %b %H:%M", time.localtime(ov["deadline"]))
                sub += f"  Deadline {d_txt}: " + ("on track." if ok else "renders would run past it." if ok is False
                                                  else "needs a forecast first.")
        if ov["worked"] >= 60:
            sub += ("  " if sub else "") + f"You've worked {fmt_dur(ov['worked'])} on this film."
        self.header.lay.addSpacing(4)
        self.header.lay.addWidget(label(headline, "H2"))
        if sub:
            self.header.lay.addWidget(label(sub.strip(), "Muted", wrap=True))
        acts = hbox(spacing=8)
        nxt = next((s for s in ss if s["id"] in ov["needs"] and s["app"] == "blender"), None)
        if todo and pro:
            acts.addWidget(button(f"Render the {todo} shot{'s' if todo != 1 else ''} that need it", "Primary",
                                  "render", on_click=self.render_all,
                                  tip="Adds them to the render queue, quickest first, so the most shots finish "
                                      "soonest"))
        elif nxt is not None:
            acts.addWidget(button(f"Render the next shot: {nxt['name']}", "Primary", "render",
                                  on_click=lambda: self.render_shot(nxt)))
        acts.addStretch(1)
        lock = "" if pro else "🔒 "
        acts.addWidget(label("Film tools", "Faint"))
        if not pro:
            acts.addWidget(pro_tag())
        acts.addWidget(button(lock + "Animatic", None, "film", on_click=self.make_animatic,
                              tip="The film so far as one video: every shot's latest frames, in order"))
        acts.addWidget(button(lock + "Producer's brief", None, "sparkle", on_click=self.producer_brief,
                              tip="A written status report of the film from ProjectIQ AI"))
        acts.addWidget(button(lock + "Deadline", None, "clock", on_click=self.set_deadline,
                              tip="Set a date and see whether the renders finish in time"))
        self.header.lay.addLayout(acts)

    def _prod_menu(self, anchor):
        m = QMenu(self)
        m.addAction("Add shots…", self.add_shots)
        m.addAction("Find new shots in the folder", self.rescan)
        m.addAction("Read every scene again", lambda: self.refresh(force=True))
        prod = P.get(self.pid) or {}
        if prod.get("folder"):
            m.addAction("Open the film's folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(prod["folder"])))
        m.addSeparator()
        m.addAction("Rename…", self.rename)
        m.addAction("Remove production…", self.remove)
        m.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))

    def _pro_bar(self, ov: dict):
        """Kept for compatibility: the film tools are part of the header now."""
        self.pro_bar.hide()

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
