"""Render Forecast (Analyse tab): a short real test render → time per frame, the whole animation, finish time, memory.
Pro: the whole animation sampled, and a finder for faster settings that still look the same."""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QFileDialog, QLineEdit, QMessageBox, QProgressBar, QVBoxLayout, QWidget

from ...core import forecast as F
from ...core.db import get_db
from ...core.licensing import get_license
from ..fx import FlipLabel
from ..nav import switch
from ..paywall import require_pro
from ..state import state
from ..theme import C
from ..widgets import (Card, FlowGrid, IconBadge, Pill, StackBar, button, card_header, clear_layout, hbox,
                       label, page_scaffold, pro_tag, run_bg, vbox)
from .colour import CompareView


def stat(title: str, value: str, sub: str = "") -> Card:
    c = Card(padding=16, spacing=4)
    c.lay.addWidget(label(title, "StatLabel"))
    c.lay.addWidget(FlipLabel(value))
    c.lay.addWidget(label(sub, "Faint", wrap=True))
    return c


def finish_text(seconds: float) -> str:
    t = time.localtime(time.time() + seconds)
    day = (time.mktime(t[:3] + (0,) * 5 + (-1,)) - time.mktime(time.localtime()[:3] + (0,) * 5 + (-1,))) / 86400
    clock = time.strftime("%H:%M", t)
    return clock + (" today" if day < .5 else " tomorrow" if day < 1.5 else time.strftime(" on %a %d %b", t))


class ForecastPage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, _r = page_scaffold("Render Forecast", "Know how long a render will take before you start it — measured "
                                                           "on this PC, not guessed", switch=switch("forecast"))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.tmp = tempfile.mkdtemp(prefix="piq_forecast_")
        self.worker = None
        self.res: dict | None = None
        self.found: dict | None = None
        c = Card(padding=20, spacing=12)
        c.lay.addLayout(card_header("Blender project", "Close other heavy apps for the most accurate result"))
        self.src = QLineEdit()
        self.src.setPlaceholderText("Drop a .blend here, or choose one…")
        c.lay.addLayout(hbox(self.src, button("Choose…", None, "file", on_click=self._pick),
                             button("Open in Blender now", "Ghost", "blender", on_click=self.use_open), spacing=8))
        self.go = button("Test one frame", "Primary", "clock", on_click=lambda: self.run(1))
        self.go_all = button("Test the whole animation", None, "film", on_click=lambda: self.run(6))
        self.stop = button("Stop", "Ghost", "stop", on_click=self._stop)
        c.lay.addLayout(hbox(self.go, self.go_all, pro_tag(), self.stop, None, spacing=8))
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.busy = label("", "Muted", wrap=True)
        c.lay.addWidget(self.bar)
        c.lay.addWidget(self.busy)
        c.lay.addWidget(label("One frame tests the middle of the animation. The whole-animation test measures 6 frames from "
                              "start to end, so slow shots count too. Your project is only read, never changed.", "Faint",
                              wrap=True))
        body.addWidget(c)
        self.out = QWidget()
        self.out_lay = vbox(spacing=16)
        self.out.setLayout(self.out_lay)
        body.addWidget(self.out)
        body.addStretch(1)
        self.setAcceptDrops(True)
        self._busy(False)

    # ------------------------------------------------------------------ choosing
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if u.toLocalFile().lower().endswith(".blend"):
                self.set_path(u.toLocalFile())
                return

    def set_path(self, path: str):
        if path != self.src.text():
            self.src.setText(path)
            self.res = self.found = None
            clear_layout(self.out_lay)

    def use_open(self):
        from ...core import activity
        its = [i for i in activity.scan_open_projects(tracking=False)["items"] if i["app"] == "blender" and i.get("path")]
        if its:
            self.set_path(its[0]["path"])
        else:
            QMessageBox.information(self, "Render Forecast", "No saved project is open in Blender. Open and save it first, or "
                                                             "choose the file.")

    def _pick(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose a Blender project",
                                           get_db().get_setting("last_dir", str(Path.home())), "Blender (*.blend)")
        if f:
            self.set_path(f)

    # ------------------------------------------------------------------ running
    def _busy(self, on: bool, text: str = ""):
        self.go.setEnabled(not on)
        self.go_all.setEnabled(not on)
        self.stop.setVisible(on)
        self.bar.setVisible(on)
        self.bar.setValue(0)
        self.busy.setVisible(bool(text))
        self.busy.setText(text)

    def _stop(self):
        if self.worker is not None:
            self.worker.cancel.set()

    def _start(self, job, done, text: str):
        if self.worker is not None:
            return
        self._busy(True, text)

        def ok(r):
            self.worker = None
            self._busy(False)
            done(r)

        def bad(msg):
            self.worker = None
            self._busy(False, "" if msg != "Cancelled." else "Stopped.")
            if msg != "Cancelled.":
                QMessageBox.warning(self, "Render Forecast", msg)

        def prog(v, m=""):
            self.bar.setValue(v)
            if m:
                self.busy.setText(m)
        self.worker = run_bg(job, ok, bad, prog)

    def run(self, frames: int):
        path = self.src.text().strip().strip('"')
        if not path.lower().endswith(".blend") or not os.path.isfile(path):
            QMessageBox.information(self, "Render Forecast", "Choose a .blend file first.")
            return
        if frames > 1 and not require_pro("forecast_pro", self):
            return
        self.found = None
        last = F.last(path)
        rng = tuple(last["range"]) if last else None
        self._start(lambda progress=None, cancel=None: F.forecast(path, self.tmp, frames, rng, progress, cancel),
                    self.show_result, "Opening the project in the background…")

    def find(self):
        if not self.res or not require_pro("forecast_pro", self):
            return
        res = self.res
        self._start(lambda progress=None, cancel=None: F.find_settings(res["path"], self.tmp, res, progress, cancel),
                    self.show_found, "Trying faster settings…")

    def save(self, variant: dict):
        if not self.res or not require_pro("forecast_pro", self):
            return
        path = self.res["path"]
        self._start(lambda progress=None, cancel=None: F.save_copy(path, variant, progress, cancel),
                    lambda out: state.toast.emit(f"Saved {Path(out).name} next to your project", "good"), "Saving a copy…")

    # ------------------------------------------------------------------ results
    def show_result(self, res: dict):
        self.res = res
        s = res["summary"]
        clear_layout(self.out_lay)
        grid = FlowGrid(min_w=210, spacing=12)
        host = QWidget()
        host.setLayout(grid)
        n = s["frames"]
        cards = [stat("ONE FRAME", F.fmt_time(s["per_frame"]), f"{res['width']}×{res['height']}, your settings, on the "
                      + ("graphics card" if res["device"] != "CPU" else "processor")),
                 stat("WHOLE ANIMATION" if n > 1 else "THE RENDER", F.fmt_time(s["total"]),
                      f"{n} frames, {n / res['fps']:.1f} s of video" if n > 1 else "One still image"),
                 stat("START NOW, DONE AT", finish_text(s["total"]), "If the PC isn't doing anything else")]
        if n > 1:
            cards.append(stat("PREPARING EACH FRAME", F.fmt_time(s["prep"]), f"{s['prep_share']:.0%} of the time: modifiers, "
                              "nodes and loading"))
        grid.setItems(cards)
        self.out_lay.addWidget(host)
        self.grid = grid
        self._layout()

        m = Card(padding=18, spacing=8)
        m.lay.addLayout(card_header("Memory it really used", "Measured during the test, not estimated"))
        hw = get_db().one("SELECT data FROM hardware_profiles ORDER BY created_at DESC LIMIT 1")
        import json
        from ...core.hardware import primary_gpu
        prof = json.loads(hw["data"]) if hw else {}
        gpu, ram = primary_gpu(prof) or {}, prof.get("ram_gb")
        for title, mb, cap, name, col in (
                ("GRAPHICS CARD MEMORY (VRAM)" if res["device"] != "CPU" else "RENDER ENGINE'S OWN MEMORY",
                 res.get("memory_mb"), gpu.get("vram_gb") if res["device"] != "CPU" else None, "VRAM", "#7C7CF8"),
                ("PC MEMORY (RAM) FOR BLENDER", res.get("ram_mb"), ram, "RAM", "#3FB8A9")):
            if mb:
                bar = StackBar()
                bar.setData([(title, mb / 1024, col)], cap, name)
                bar.word = "Used"
                m.lay.addWidget(label(title, "StatLabel"))
                m.lay.addWidget(bar)
        if res["device"] != "CPU" and gpu.get("vram_gb") and res.get("memory_mb"):
            free = gpu["vram_gb"] - res["memory_mb"] / 1024
            m.lay.addWidget(label("Fits, with room to spare." if free > gpu["vram_gb"] * .3 else
                                  "Fits, but close Resolve, games and browsers while it renders." if free > .8 else
                                  "Too tight: expect slow renders or an out-of-memory error. Analyse shows what to cut.", "Muted",
                                  wrap=True))
        self.out_lay.addWidget(m)

        if len(res["tests"]) > 1:
            ch = Card(padding=18, spacing=8)
            ch.lay.addLayout(card_header("Where the time goes", "Seconds per frame along the animation"))
            for t in res["tests"]:
                k = t["seconds"] / max(x["seconds"] for x in res["tests"])
                b = StackBar(10)
                b.setData([("Preparing", t["prep"], "#E0A64B"), ("Rendering", t["render"], "#7C7CF8")],
                          max(x["seconds"] for x in res["tests"]), "", " s")
                b.plain = f"Frame {t['frame']}: {F.fmt_time(t['seconds'])}" + ("  · slowest" if k == 1 else "")
                ch.lay.addWidget(b)
            ch.lay.addWidget(label("Orange is preparing the frame, violet is rendering it.", "Faint"))
            self.out_lay.addWidget(ch)
        for tip in s["tips"]:
            t = Card(padding=14, spacing=4)
            t.lay.addLayout(hbox(IconBadge("info", C["accent"], 30, 15), label(tip, "Muted", wrap=True), spacing=10))
            self.out_lay.addWidget(t)

        f = Card(padding=18, spacing=10)
        pro = get_license().has("forecast_pro")
        f.lay.addLayout(hbox(vbox(label("Make it faster", "H2"),
                                  label("Renders your slowest frame with several settings, times each one and measures how much "
                                        "the picture changes. You pick; it saves a copy.", "Faint", wrap=True), spacing=2), None,
                             button(("" if pro else "🔒 ") + "Find faster settings", "Primary", "bolt", on_click=self.find),
                             pro_tag(), spacing=10))
        self.find_card = f
        self.out_lay.addWidget(f)

    def show_found(self, found: dict):
        self.found = found
        f = self.find_card
        while f.lay.count() > 1:
            it = f.lay.takeAt(1)
            if it.widget():
                it.widget().hide()
                it.widget().deleteLater()
            elif it.layout():
                clear_layout(it.layout())
        vs = found["variants"]
        self.view = CompareView()
        self.view.names = ("Now", "New")
        self.before = QImage(vs[0]["image"])
        best = found["best"]
        head = (f"Best choice: {vs[best]['name']} — {vs[best]['faster']:.1f}× faster, {vs[best]['verdict'].lower()}." if best else
                "Your settings are already a good balance: nothing tried was clearly faster and still looked the same.")
        f.lay.addWidget(label(head, "H3", wrap=True))
        f.lay.addWidget(self.view)
        self.rows = []
        for i, x in enumerate(vs):
            col = C["good"] if x["diff"] < 1.6 else C["warning"]
            row = Card(padding=10, spacing=0)
            save = button("Save a copy", "Primary" if i == best else None, "download",
                          on_click=lambda _=False, x=x: self.save(x))
            save.setVisible(i > 0)
            row.lay.addLayout(hbox(vbox(label(x["name"], "H3"), label(
                f"{F.fmt_time(x['seconds'])} a frame · {F.fmt_time(x['total'])} in total"
                + (f" · {x['faster']:.1f}× faster" if x["faster"] > 1.05 else " · no faster" if i else ""), "Faint"), spacing=1), None,
                Pill(x["verdict"], col if i else C["text3"], bool(i)),
                button("Compare", "Ghost", "compare", on_click=lambda _=False, i=i: self.look(i)), save, spacing=8))
            f.lay.addWidget(row)
            self.rows.append(row)
        self.look(best or min(1, len(vs) - 1))

    def look(self, i: int):
        self.view.names = ("Now", self.found["variants"][i]["name"])
        self.view.set_images(self.before, QImage(self.found["variants"][i]["image"]))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.res is not None:
            self._layout()

    def _layout(self):
        self.grid.cols = 0
        self.grid.relayout(max(300, self.width() - 80))
