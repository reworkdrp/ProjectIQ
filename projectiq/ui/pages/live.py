"""Live: CPU, RAM, GPU and VRAM of the PC and of each creative app, updated every second (free), plus recorded
sessions with peaks and AI advice (Pro)."""
from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QInputDialog, QMessageBox, QProgressBar, QVBoxLayout, QWidget

from ...core.licensing import get_license
from ..nav import switch
from ..paywall import require_pro
from ..perf import hub, recordings
from ..state import state
from ..theme import APP_COLORS, C
from ..viz import MetricCard, fmt_gb, pct
from ..widgets import (Card, IconBadge, Pill, ago, button, card_header, clear_layout, hbox, label, page_scaffold,
                       pro_tag, run_bg, vbox)


def _bar(value: float | None, color: str) -> QProgressBar:
    b = QProgressBar()
    b.setRange(0, 100)
    b.setValue(int(value or 0))
    b.setTextVisible(False)
    b.setFixedHeight(6)
    b.setStyleSheet(f"QProgressBar{{background:{C['surface3']};border:none;border-radius:3px;}}"
                    f"QProgressBar::chunk{{background:{color};border-radius:3px;}}")
    return b


class LivePage(QWidget):
    def __init__(self):
        super().__init__()
        outer, body, right = page_scaffold("Live", "Your PC and your creative apps, right now — updated every second",
                                           switch=switch("monitor"))
        self.source = label("", "Faint")
        right.layout().addWidget(self.source)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(outer)
        self.body = body

        grid = QGridLayout()
        grid.setSpacing(14)
        self.cpu = MetricCard("CPU", "cpu", "#F5A524", 100)
        self.ram = MetricCard("System memory (RAM)", "memory", "#8B6CFF")
        self.gpu = MetricCard("GPU", "gpu", "#2EC4B6", 100)
        self.vram = MetricCard("Graphics memory (VRAM)", "layers", "#E255C9")
        for i, c in enumerate((self.cpu, self.ram, self.gpu, self.vram)):
            grid.addWidget(c, 0, i)
        body.addLayout(grid)

        self.warn = Card(padding=16, spacing=6)
        body.addWidget(self.warn)

        self.apps = Card(padding=18, spacing=10)
        self.apps.lay.addLayout(card_header("Your creative apps", "What Blender, DaVinci Resolve and After Effects "
                                                                  "are using right now"))
        self.apps_box = vbox(spacing=8)
        self.apps.lay.addLayout(self.apps_box)
        body.addWidget(self.apps)

        self.rec = Card(padding=18, spacing=10)
        body.addWidget(self.rec)
        self.hw_card = Card(padding=18, spacing=10)
        self.hw_card.lay.addLayout(card_header("This workstation", "Used for hardware-aware analysis"))
        self.hw_box = vbox(spacing=10)
        self.hw_card.lay.addLayout(self.hw_box)
        body.addWidget(self.hw_card)
        body.addStretch(1)
        self._hw()
        self._rec_card()
        hub().sample.connect(self._on_sample)
        state.license_changed.connect(self._rec_card)

    def on_show(self):
        hub().start()
        if hub().last is not None:
            self._on_sample(hub().last)

    # ------------------------------------------------------------------ live
    def _on_sample(self, s):
        if not self.isVisible():
            return
        h = list(hub().monitor.history)
        self.cpu.set(pct(s.cpu), f"{len([a for a in s.apps])} creative app{'s' if len(s.apps) != 1 else ''} running",
                     [x.cpu for x in h])
        self.ram.set(fmt_gb(s.ram_used), f"of {fmt_gb(s.ram_total)}" if s.ram_total else "",
                     [x.ram_used for x in h])
        if s.ram_total:
            self.ram.spark.max_value = s.ram_total
        if s.gpu is None and s.vram_used is None:
            self.gpu.set("—", "GPU numbers aren't available on this PC")
            self.vram.set("—", "")
        else:
            self.gpu.set(pct(s.gpu), s.gpu_name or "", [x.gpu for x in h])
            self.vram.set(fmt_gb(s.vram_used), f"of {fmt_gb(s.vram_total)}" if s.vram_total else "",
                          [x.vram_used for x in h])
            if s.vram_total:
                self.vram.spark.max_value = s.vram_total
        src = hub().gpu.source if hub().gpu else "none"
        self.source.setText({"nvidia-smi": "GPU: NVIDIA driver", "windows": "GPU: Windows counters"}.get(src, ""))
        # warnings (rebuilt only when they change)
        ws = hub().monitor.warnings(s)
        if ws != getattr(self, "_last_ws", None):
            self._last_ws = ws
            clear_layout(self.warn.lay)
            if ws:
                for lvl, text in ws:
                    self.warn.lay.addLayout(hbox(IconBadge("alert", C[lvl], 28, 15), label(text, wrap=True),
                                                 spacing=10))
            else:
                self.warn.lay.addLayout(hbox(IconBadge("good", C["good"], 28, 15),
                                             label("Everything has headroom right now.", "Muted"), None, spacing=10))
        # apps (rows rebuilt only when an app opens or closes; otherwise just the numbers move)
        pids = tuple(a["pid"] for a in s.apps)
        if pids != getattr(self, "_pids", None):
            self._pids = pids
            self._rows = {}
            clear_layout(self.apps_box)
            if not s.apps:
                self.apps_box.addWidget(label("None of your creative apps are open. Open Blender, DaVinci Resolve or "
                                              "After Effects and their usage shows up here.", "Muted", wrap=True))
            for a in s.apps:
                col = APP_COLORS.get(a["app"], C["accent"])
                row = QGridLayout()
                row.setHorizontalSpacing(14)
                row.addWidget(IconBadge(a["app"], col, 30, 16), 0, 0, 2, 1)
                row.addWidget(label(a["label"], "H3"), 0, 1)
                row.addWidget(label(f"process {a['pid']}", "Faint"), 1, 1)
                labels, bars = [], []
                for i in range(4):
                    lb, br = label("", "Muted"), _bar(0, col)
                    row.addWidget(lb, 0, 2 + i)
                    row.addWidget(br, 1, 2 + i)
                    labels.append(lb)
                    bars.append(br)
                for c in range(2, 6):
                    row.setColumnStretch(c, 1)
                row.setColumnMinimumWidth(1, 150)
                holder = Card(padding=12, spacing=0)
                holder.lay.addLayout(row)
                self.apps_box.addWidget(holder)
                self._rows[a["pid"]] = (labels, bars)
        for a in s.apps:
            labels, bars = self._rows.get(a["pid"], ([], []))
            if not labels:
                continue
            ram_pct = 100 * a["ram"] / s.ram_total if s.ram_total else 0
            vram_pct = 100 * a["vram"] / s.vram_total if s.vram_total and a.get("vram") else 0
            for lb, br, (name, txt, val) in zip(labels, bars, (("CPU", pct(a["cpu"]), a["cpu"]),
                                                               ("RAM", fmt_gb(a["ram"]), ram_pct),
                                                               ("GPU", pct(a.get("gpu")), a.get("gpu")),
                                                               ("VRAM", fmt_gb(a.get("vram")), vram_pct))):
                lb.setText(f"{name}  {txt}")
                br.setValue(int(val or 0))
        if hub().recording:
            n = len(hub().recording["samples"])
            self.rec_status.setText(f"Recording “{hub().recording['name']}” · {n // 60}m {n % 60:02d}s")

    def _hw(self):
        from ...core.analysis import hardware
        from ...core.hardware import primary_gpu
        from .dashboard import _elide, _storage_rows
        from ..widgets import IconLabel

        def show(hw):
            clear_layout(self.hw_box)
            gpu = primary_gpu(hw)
            for ic, title, sub in (
                ("cpu", hw.get("cpu") or "CPU", f"{hw.get('cpu_cores')} cores · {hw.get('cpu_threads')} threads"),
                ("gpu", gpu["name"] if gpu else "No dedicated GPU detected",
                 f"{gpu['vram_gb']:.0f} GB VRAM" if gpu and gpu.get("vram_gb") else "VRAM unknown"),
                ("memory", f"{hw.get('ram_gb', 0):.0f} GB system memory",
                 f"{hw.get('ram_available_gb', 0):.0f} GB available now"),
            ) + _storage_rows(hw):
                self.hw_box.addLayout(hbox(IconLabel(ic, C["text3"], 17),
                                           vbox(label(_elide(title, 48), "H3"), label(sub, "Faint"), spacing=1),
                                           None, spacing=10))
        run_bg(lambda progress, cancel: hardware()[0], show)

    # ------------------------------------------------------------------ Pro: recordings
    def _rec_card(self):
        clear_layout(self.rec.lay)
        pro = get_license().has("monitor_pro")
        head = card_header("Session recordings", "Record a work or render session: peaks, averages and AI advice "
                                                 "on what's holding your PC back")
        head.addWidget(pro_tag())
        self.rec.lay.addLayout(head)
        self.rec_status = label("", "Muted")
        recording = hub().recording is not None
        start = button("Stop & save" if recording else ("Start recording" if pro else "🔒 Start recording"),
                       "Primary" if pro else None, "stop" if recording else "play", on_click=self._toggle_rec)
        self.rec.lay.addLayout(hbox(start, self.rec_status, None, spacing=10))
        if not pro:
            self.rec.lay.addWidget(label("Pro keeps every session with its peaks, so you can see what a render or a "
                                         "heavy scene really needs — and the AI explains it.", "Faint", wrap=True))
            return
        recs = recordings(8)
        if not recs:
            self.rec.lay.addWidget(label("No recordings yet.", "Faint"))
        for r in recs:
            pk = r["peaks"]
            line = (f"Peak CPU {pct(pk.get('cpu'))} · RAM {fmt_gb(pk.get('ram'))} · GPU {pct(pk.get('gpu'))} · "
                    f"VRAM {fmt_gb(pk.get('vram'))}")
            dur = int(r["seconds"])
            row = hbox(vbox(label(r["name"], "H3"), label(f"{ago(r['started'])} · {dur // 60}m {dur % 60:02d}s · {line}",
                                                          "Faint"), spacing=2), None,
                       button("AI advice", "Ghost", "sparkle", on_click=lambda _=False, rr=r: self._advice(rr)),
                       spacing=10)
            self.rec.lay.addLayout(row)

    def _toggle_rec(self):
        if hub().recording is not None:
            rid = hub().stop_recording()
            self._rec_card()
            if rid:
                state.toast.emit("Session saved.", "good")
            return
        if not require_pro("monitor_pro", self):
            return
        name, ok = QInputDialog.getText(self, "Record a session", "Name this session:",
                                        text=time.strftime("Session %d %b %H:%M"))
        if not ok:
            return
        hub().start_recording(name.strip() or "Session")
        self._rec_card()

    def _advice(self, rec: dict):
        if not require_pro("monitor_pro", self):
            return
        from ...core import ai

        def job(progress=None, cancel=None):
            return ai.perf_advice(rec)
        dlg = QMessageBox(self)
        dlg.setTextFormat(Qt.MarkdownText)
        dlg.setWindowTitle("AI advice")
        dlg.setText("Thinking…")
        dlg.setStandardButtons(QMessageBox.Close)
        dlg.show()
        run_bg(job, lambda txt: dlg.setText(txt), lambda msg: dlg.setText(msg))
