"""The Deliver tab: Export Check (find and repair faults in finished exports) and Convert."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QLabel, QLineEdit, QMessageBox,
                               QProgressBar, QVBoxLayout, QWidget)

from ...core import convert as CV
from ...core import mediacheck as K
from ...core.db import get_db
from ...core.findings import fmt_bytes
from ...core.licensing import get_license
from ...core.media import IMAGE_EXTS, VIDEO_EXTS, fmt_clock
from ..nav import switch
from ..paywall import require_pro
from ..state import state
from ..theme import C
from ..viz import Gauge
from ..widgets import (Card, IconBadge, Pill, button, card_header, clear_layout, hbox, label, page_scaffold, pro_tag,
                       run_bg, vbox)

FILTER = ("Video or image sequence (" + " ".join("*" + e for e in sorted(VIDEO_EXTS | IMAGE_EXTS)) + ")")
FPS = (("23.976", 24000 / 1001), ("24", 24), ("25", 25), ("29.97", 30000 / 1001), ("30", 30), ("50", 50), ("60", 60))
SEV = {"critical": ("critical", "critical", "Fix this"), "warning": ("alert", "warning", "Worth fixing"),
       "info": ("info", "text3", "Good to know")}


def is_pics(path: str) -> bool:
    return os.path.isdir(path) or Path(path).suffix.lower() in IMAGE_EXTS


def show_file(path: str):
    """Open the folder a result is in."""
    QDesktopServices.openUrl(QUrl.fromLocalFile(path if os.path.isdir(path) else str(Path(path).parent)))


class MediaPage(QWidget):
    """What both pages share: dropping files, running a job with progress and Stop."""
    title = ""

    def _bottom(self, card: Card):
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.busy = label("", "Muted", wrap=True)
        card.lay.addWidget(self.bar)
        card.lay.addWidget(self.busy)
        self.worker = None
        self.setAcceptDrops(True)
        self._busy(False)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.set_files([u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()])

    def _busy(self, on: bool, text: str = ""):
        self.go.setEnabled(not on)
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
            self._busy(False, "Stopped." if msg == "Cancelled." else "")
            if msg != "Cancelled.":
                QMessageBox.warning(self, self.title, msg)

        def prog(v, m=""):
            self.bar.setValue(v)
            if m:
                self.busy.setText(m)
        self.worker = run_bg(job, ok, bad, prog)


def fps_box() -> QComboBox:
    b = QComboBox()
    for n, v in FPS:
        b.addItem(f"{n} fps", v)
    b.setCurrentIndex(1)
    b.setToolTip("The frame rate these pictures play at")
    return b


class CheckPage(MediaPage):
    title = "Export Check"

    def __init__(self):
        super().__init__()
        outer, body, _r = page_scaffold("Export Check", "Catch black frames, glitches, missing frames and bad sound before anyone "
                                                        "else does — for exports from any app", switch=switch("deliver"))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.tmp = tempfile.mkdtemp(prefix="piq_check_")
        self.res: dict | None = None
        c = Card(padding=20, spacing=12)
        c.lay.addLayout(card_header("Your export", "A video, or any picture of an image sequence"))
        self.src = QLineEdit()
        self.src.setPlaceholderText("Drop a video, a picture of a sequence or its folder here…")
        self.src.textChanged.connect(lambda t: self.fps.setVisible(is_pics(t.strip())))
        c.lay.addLayout(hbox(self.src, button("Choose…", None, "file", on_click=self._pick), spacing=8))
        self.target = QComboBox()
        for k, t in K.TARGETS.items():
            self.target.addItem(t["name"], k)
        self.target.setCurrentIndex(max(0, self.target.findData(get_db().get_setting("check_target", "youtube"))))
        self.fps = fps_box()
        self.fps.hide()
        self.go = button("Check it", "Primary", "search", on_click=self.run)
        self.stop = button("Stop", "Ghost", "stop", on_click=self._stop)
        c.lay.addLayout(hbox(label("It's going to", "Muted"), self.target, self.fps, self.go, self.stop, None, spacing=8))
        self._bottom(c)
        body.addWidget(c)
        self.out_lay = vbox(spacing=12)
        body.addLayout(self.out_lay)
        body.addStretch(1)

    def set_files(self, paths: list[str]):
        if paths:
            self.src.setText(paths[0])

    def _pick(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose an export", get_db().get_setting("last_dir", str(Path.home())), FILTER)
        if f:
            self.src.setText(f)

    def run(self):
        path, key = self.src.text().strip().strip('"'), self.target.currentData()
        if not os.path.exists(path):
            QMessageBox.information(self, self.title, "Choose a video or an image sequence first.")
            return
        get_db().set_setting("check_target", key)
        fps = self.fps.currentData() if is_pics(path) else None
        tmp = self.tmp

        def job(progress=None, cancel=None):
            r = K.check(path, key, fps, progress, cancel)
            n = 0
            for i in r["issues"]:                            # the frame itself, next to the problem
                if i["times"] and i["severity"] != "info" and n < 8:
                    i["thumb"] = K.thumb(r["media"], i["times"][0], os.path.join(tmp, f"t{n}.png"))
                    n += 1
            return r
        self._start(job, self.show_result, "Reading the file…")

    def show_result(self, r: dict):
        self.res = r
        m, n = r["media"], r["counts"]
        clear_layout(self.out_lay)
        top = Card(padding=18, spacing=8)
        g = Gauge(150, "Ready")
        g.setFixedWidth(160)
        g.set_score(r["score"], "Ready")
        head = ("Ready to deliver" if not n["critical"] and not n["warning"] else
                "Don't send it yet" if n["critical"] else "Good, with a few things to improve")
        facts = [f"{m.width}×{m.height}", f"{m.fps:.3f}".rstrip("0").rstrip(".") + " fps", fmt_clock(m.duration),
                 m.codec.upper(), fmt_bytes(m.size)]
        if m.audio:
            facts.append(f"{m.audio.upper()} {m.channels}")
        if r["facts"].get("lufs", -99) > -65:
            facts.append(f"{r['facts']['lufs']:.1f} LUFS")
        fix = button(("" if get_license().has("check_pro") else "🔒 ") + "Make a fixed copy", "Primary", "fix", on_click=self.fix)
        row = hbox(fix, pro_tag(), None, spacing=8)
        self.fix_btn = fix
        box = vbox(label(head, "H1"), label(m.name, "Muted", wrap=True), label("  ·  ".join(facts), "Faint", wrap=True), spacing=4)
        if r["fixable"]:
            box.addLayout(row)
            box.addWidget(label("Can be repaired: " + ", ".join(i["title"][0].lower() + i["title"][1:] for i in r["fixable"]) + ".", "Faint", wrap=True))
        top.lay.addLayout(hbox(g, box, spacing=18))
        self.out_lay.addWidget(top)
        for i in r["issues"]:
            self.out_lay.addWidget(self._issue(i))
        if not r["issues"]:
            self.out_lay.addWidget(label("Every frame was checked and nothing is wrong.", "Muted"))

    def _issue(self, i: dict) -> Card:
        ic, col, word = SEV[i["severity"]]
        c = Card(padding=14, spacing=6)
        when = ""
        if i["times"]:
            when = "At " + ", ".join(fmt_clock(t) for t in i["times"][:6]) + (" …" if len(i["times"]) > 6 else "")
        text = vbox(hbox(label(i["title"], "H3"), Pill(word, C[col], i["severity"] != "info"), None, spacing=8),
                    label(i["text"], "Muted", wrap=True), *([label(when, "Faint")] if when else []), spacing=3)
        row = hbox(IconBadge(ic, C[col], 32, 16), spacing=12)
        row.addLayout(text, 1)
        if i.get("thumb"):
            t = QLabel()
            t.setPixmap(QPixmap(i["thumb"]).scaled(168, 96, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            row.addWidget(t)
        c.lay.addLayout(row)
        return c

    def fix(self):
        if not self.res or not require_pro("check_pro", self):
            return
        res, folder = self.res, str(Path(self.res["media"].path).parent)
        if res["media"].kind == "sequence":
            folder = str(Path(folder).parent)
        shape = True
        if any(i["fix"] == "shape" for i in res["issues"]):
            a = K.TARGETS[res["target"]]["aspect"]
            shape = QMessageBox.question(self, self.title, f"Also crop it to {a[0]}:{a[1]}, following the subject? The sides of the "
                                         "picture will be cut off.") == QMessageBox.Yes
        self._start(lambda progress=None, cancel=None: K.repair(res, folder, shape, progress, cancel), self._fixed,
                    "Repairing…")

    def _fixed(self, r: dict):
        c = Card(padding=16, spacing=6)
        c.lay.addLayout(hbox(IconBadge("check", C["good"], 32, 16), label(f"Saved {Path(r['out']).name}", "H3"), None,
                             button("Show in folder", None, "folder", on_click=lambda: show_file(r["out"])),
                             button("Check the copy", "Ghost", "search", on_click=lambda: (self.src.setText(r["out"]), self.run())),
                             spacing=8))
        for d in r["done"]:
            c.lay.addWidget(label("•  " + d, "Muted", wrap=True))
        if r["left"]:
            c.lay.addWidget(label("Still needs you: " + "; ".join(r["left"]) + ".", "Faint", wrap=True))
        self.out_lay.insertWidget(1, c)
        state.toast.emit("Fixed copy saved next to the original", "good")


class ConvertPage(MediaPage):
    title = "Convert"

    def __init__(self):
        super().__init__()
        outer, body, _r = page_scaffold("Convert", "Image sequences to video, masters, editing proxies, GIFs and vertical versions "
                                                   "— the original stays as it is", switch=switch("convert"))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.files: list[str] = []
        c = Card(padding=20, spacing=12)
        c.lay.addLayout(card_header("1. Files", "Videos, or any picture of an image sequence"))
        self.names = label("Drop files here, or add them.", "Muted", wrap=True)
        c.lay.addLayout(hbox(button("Add files…", None, "plus", on_click=self._pick),
                             button("Clear", "Ghost", "trash", on_click=lambda: self.set_files([], True)), label("Several at once", "Faint"),
                             pro_tag(), None, spacing=8))
        c.lay.addWidget(self.names)
        c.lay.addLayout(card_header("2. What you need"))
        self.fmt = QComboBox()
        for k, (n, _d, _e) in CV.FORMATS.items():
            self.fmt.addItem(n, k)
        self.about = label("", "Faint", wrap=True)
        self.shape = QComboBox()
        for k, (n, _a) in CV.SHAPES.items():
            self.shape.addItem(n, k)
        self.fps = fps_box()
        c.lay.addLayout(hbox(self.fmt, self.shape, self.fps, None, spacing=8))
        c.lay.addWidget(self.about)
        self.follow = QCheckBox("Keep the subject in frame when cropping")
        self.limit = QCheckBox("Fit into")
        self.mb = QDoubleSpinBox()
        self.mb.setRange(1, 4000)
        self.mb.setDecimals(0)
        self.mb.setValue(25)
        self.mb.setSuffix(" MB")
        self.loud = QCheckBox("Set the loudness for the web (-14 LUFS)")
        self.sound = ""
        self.sound_btn = button("Add sound…", "Ghost", "audio", on_click=self._pick_sound,
                                tip="Put a music or voice file under an image sequence, or replace a video's sound")
        c.lay.addLayout(hbox(self.follow, pro_tag(), None, spacing=8))
        c.lay.addLayout(hbox(self.limit, self.mb, pro_tag(), None, spacing=8))
        c.lay.addLayout(hbox(self.loud, pro_tag(), self.sound_btn, None, spacing=8))
        c.lay.addLayout(card_header("3. Where to"))
        self.dest = QLineEdit()
        self.dest.setPlaceholderText("Next to the original")
        c.lay.addLayout(hbox(self.dest, button("Choose…", None, "folder", on_click=self._pick_dest), spacing=8))
        self.go = button("Convert", "Primary", "refresh", on_click=self.run)
        self.stop = button("Stop", "Ghost", "stop", on_click=self._stop)
        c.lay.addLayout(hbox(self.go, self.stop, None, spacing=8))
        self._bottom(c)
        body.addWidget(c)
        self.result = Card(padding=18, spacing=8)
        self.result.hide()
        body.addWidget(self.result)
        body.addStretch(1)
        self.fmt.currentIndexChanged.connect(self._sync)
        self.shape.currentIndexChanged.connect(self._sync)
        self._sync()

    def _sync(self, *_):
        k = self.fmt.currentData()
        self.about.setText(CV.FORMATS[k][1])
        pics = any(is_pics(f) for f in self.files)
        self.fps.setVisible(pics)
        self.shape.setEnabled(k != "wav")
        self.follow.setEnabled(k != "wav" and self.shape.currentData() != "keep")
        self.limit.setEnabled(k.startswith("mp4"))
        self.mb.setEnabled(k.startswith("mp4"))
        self.loud.setEnabled(k not in ("gif", "png", "wav"))
        self.sound_btn.setEnabled(k not in ("gif", "png", "wav"))
        self.sound_btn.setText(Path(self.sound).name if self.sound else "Add sound…")

    def set_files(self, paths: list[str], clear: bool = False):
        ok = [p for p in paths if os.path.isdir(p) or Path(p).suffix.lower() in VIDEO_EXTS | IMAGE_EXTS]
        pics: set[str] = set()                                # many pictures of one folder are one sequence
        keep = []
        for p in ([] if clear else self.files) + ok:
            if is_pics(p):
                key = p if os.path.isdir(p) else str(Path(p).parent)
                if key in pics:
                    continue
                pics.add(key)
            if p not in keep:
                keep.append(p)
        self.files = keep
        self.names.setText("\n".join(Path(f).name + ("  (image sequence)" if is_pics(f) else "") for f in keep[:12])
                           + (f"\nand {len(keep) - 12} more" if len(keep) > 12 else "") or "Drop files here, or add them.")
        if clear:
            self.sound = ""
        self._sync()

    def _pick(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "Add files", get_db().get_setting("last_dir", str(Path.home())), FILTER)
        self.set_files(fs)

    def _pick_sound(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose the sound", str(Path.home()),
                                           "Sound (*.wav *.mp3 *.m4a *.aac *.flac *.ogg *.aif *.aiff)")
        self.sound = f
        self._sync()

    def _pick_dest(self):
        d = QFileDialog.getExistingDirectory(self, "Where to save", self.dest.text() or str(Path.home()))
        if d:
            self.dest.setText(d)

    def options(self) -> dict:
        k = self.fmt.currentData()
        return {"fmt": k, "shape": self.shape.currentData() if k != "wav" else "keep",
                "follow": self.follow.isEnabled() and self.follow.isChecked(),
                "target_mb": self.mb.value() if self.limit.isEnabled() and self.limit.isChecked() else None,
                "loud": self.loud.isEnabled() and self.loud.isChecked(),
                "sound": self.sound if self.sound and self.sound_btn.isEnabled() else None, "fps": self.fps.currentData()}

    def run(self):
        if not self.files:
            QMessageBox.information(self, self.title, "Add a video or an image sequence first.")
            return
        o, files, dest = self.options(), list(self.files), self.dest.text().strip()
        if (len(files) > 1 or o["follow"] or o["target_mb"] or o["loud"]) and not require_pro("convert_pro", self):
            return

        def job(progress=None, cancel=None):
            out = []
            for i, f in enumerate(files):                      # each may go next to its own original
                p = Path(f)
                folder = dest or str(p.parent if p.is_dir() or not is_pics(f) else p.parent.parent)

                def part(v, t="", i=i):
                    if progress:
                        progress(int((i + v / 100) * 100 / len(files)), (f"{i + 1} of {len(files)}: " if len(files) > 1 else "") + t)
                try:
                    out += CV.batch([f], part, cancel, out_dir=folder, **o)
                except RuntimeError as e:
                    if str(e) == "Cancelled." or len(files) == 1:
                        raise
                    out.append({"source": f, "error": str(e)})
            return out
        self._start(job, self.show_result, "Starting…")

    def show_result(self, items: list[dict]):
        clear_layout(self.result.lay)
        self.result.show()
        ok = [i for i in items if "error" not in i]
        self.result.lay.addLayout(card_header("Done" if len(ok) == len(items) else f"{len(ok)} of {len(items)} converted"))
        for i in items:
            if "error" in i:
                self.result.lay.addLayout(hbox(IconBadge("alert", C["warning"], 28, 14), label(
                    f"{Path(i['source']).name}: {i['error']}", "Muted", wrap=True), spacing=10))
            else:
                self.result.lay.addLayout(hbox(IconBadge("check", C["good"], 28, 14), label(Path(i["out"]).name, "H3"),
                                               label(f"{fmt_bytes(i['bytes'])} (was {fmt_bytes(i['before'])})", "Faint"), None,
                                               button("Show in folder", "Ghost", "folder",
                                                      on_click=lambda _=False, o=i["out"]: show_file(o)), spacing=10))
