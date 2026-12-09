"""Live sections of the Command Centre: what each creative app is using right now, session recordings with AI
advice, and this workstation's hardware."""
from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QInputDialog, QMessageBox, QProgressBar

from ..perf import hub, recordings
from ..state import state
from ..theme import APP_COLORS, C
from ..viz import fmt_gb, pct
from ..widgets import Card, IconBadge, ago, button, card_header, clear_layout, hbox, label, run_bg, vbox

APP_LABELS = {"blender": "Blender", "resolve": "DaVinci Resolve", "aftereffects": "After Effects",
              "unreal": "Unreal Engine"}


def _bar(value, color):
    b = QProgressBar()
    b.setRange(0, 100)
    b.setValue(int(value or 0))
    b.setTextVisible(False)
    b.setFixedHeight(6)
    b.setStyleSheet(f"QProgressBar{{background:{C['surface3']};border:none;border-radius:3px;}}"
                    f"QProgressBar::chunk{{background:{color};border-radius:3px;}}")
    return b


class AppsCard(Card):
    """Every creative app: installed / running / what's open, and live CPU, RAM, GPU and VRAM while it runs."""

    def __init__(self):
        super().__init__(padding=18, spacing=10)
        self.lay.addLayout(card_header("Creative apps", "What's installed, what's open, and what each app is using "
                                                        "right now"))
        self.box = vbox(spacing=10)
        self.lay.addLayout(self.box)
        self.lay.addStretch(1)
        self.installed: dict = {}
        self.open_projects: dict = {}
        self._rows: dict = {}
        self._sig = None

    def set_static(self, apps: dict, snap: dict):
        self.installed = apps
        self.open_projects = {}
        for it in snap.get("items", []):
            self.open_projects.setdefault(it["app"], []).append(it)
        self._sig = None
        self.update_sample(hub().last)

    def update_sample(self, s):
        running = {a["app"]: a for a in s.apps} if s is not None else {}
        sig = (tuple(sorted(running)), tuple(sorted(self.open_projects)), tuple(sorted(self.installed)))
        if sig != self._sig:
            self._sig = sig
            self._build(running)
        for app_id, a in running.items():
            labels, bars = self._rows.get(app_id, ([], []))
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

    def _build(self, running: dict):
        clear_layout(self.box)
        self._rows = {}
        for app_id, lab in APP_LABELS.items():
            info = self.installed.get(app_id, {})
            col = APP_COLORS.get(app_id, C["accent"])
            its = self.open_projects.get(app_id, [])
            if app_id in running or its:
                status = ("Open: " + ", ".join(i["name"] for i in its[:2])) if its else "Running"
                task = next((i.get("task") for i in its if i.get("task")), None)
                if task:
                    status += f" · {task}"
            elif info.get("installed"):
                status = f"Installed{' · ' + str(info.get('version')) if info.get('version') else ''}"
            else:
                status = "Not found on this PC"
            grid = QGridLayout()
            grid.setHorizontalSpacing(14)
            grid.setVerticalSpacing(4)
            grid.addWidget(IconBadge(app_id, col, 32, 16), 0, 0, 2, 1)
            grid.addWidget(label(lab, "H3"), 0, 1)
            grid.addWidget(label(status, "Faint"), 1, 1)
            grid.setColumnMinimumWidth(1, 190)
            if app_id in running:
                labels, bars = [], []
                for i in range(4):
                    lb, br = label("", "Muted"), _bar(0, col)
                    grid.addWidget(lb, 0, 2 + i)
                    grid.addWidget(br, 1, 2 + i)
                    grid.setColumnStretch(2 + i, 1)
                    labels.append(lb)
                    bars.append(br)
                self._rows[app_id] = (labels, bars)
            else:
                grid.setColumnStretch(2, 1)
                grid.addWidget(label("Idle" if info.get("installed") else "Not installed", "Faint"), 0, 3, 2, 1,
                               Qt.AlignRight | Qt.AlignVCenter)
            self.box.addLayout(grid)


class RecordingsCard(Card):
    """Record a work or render session; keeps peaks and averages, and the AI explains what held the PC back."""

    def __init__(self):
        super().__init__(padding=18, spacing=10)
        self.status = label("", "Muted")
        self.rebuild()
        hub().sample.connect(self._tick)

    def rebuild(self):
        clear_layout(self.lay)
        self.lay.addLayout(card_header("Session recordings", "Record a work or render session — peaks, averages and "
                                                             "free AI advice on what's holding your PC back"))
        self.status = label("", "Muted")
        rec = hub().recording is not None
        self.lay.addLayout(hbox(button("Stop & save" if rec else "Start recording", "Primary", "stop" if rec else "play",
                                       on_click=self._toggle), self.status, None, spacing=10))
        recs = recordings(6)
        if not recs:
            self.lay.addWidget(label("No recordings yet. Start one, then work or render as usual.", "Faint"))
        for r in recs:
            pk = r["peaks"]
            dur = int(r["seconds"])
            line = (f"{ago(r['started'])} · {dur // 60}m {dur % 60:02d}s · peak CPU {pct(pk.get('cpu'))} · RAM "
                    f"{fmt_gb(pk.get('ram'))} · GPU {pct(pk.get('gpu'))} · VRAM {fmt_gb(pk.get('vram'))}")
            self.lay.addLayout(hbox(vbox(label(r["name"], "H3"), label(line, "Faint"), spacing=2), None,
                                    button("AI advice", "Ghost", "sparkle",
                                           on_click=lambda _=False, rr=r: self._advice(rr)), spacing=10))

    def _tick(self, _s):
        try:
            if hub().recording and self.isVisible():
                n = len(hub().recording["samples"])
                self.status.setText(f"Recording “{hub().recording['name']}” · {n // 60}m {n % 60:02d}s")
        except RuntimeError:
            pass

    def _toggle(self):
        if hub().recording is not None:
            rid = hub().stop_recording()
            self.rebuild()
            if rid:
                state.toast.emit("Session saved.", "good")
            return
        name, ok = QInputDialog.getText(self, "Record a session", "Name this session:",
                                        text=time.strftime("Session %d %b %H:%M"))
        if not ok:
            return
        hub().start_recording(name.strip() or "Session")
        self.rebuild()

    def _advice(self, rec: dict):
        from ...core import ai
        dlg = QMessageBox(self)
        dlg.setTextFormat(Qt.MarkdownText)
        dlg.setWindowTitle("AI advice")
        dlg.setText("Thinking…")
        dlg.setStandardButtons(QMessageBox.Close)
        dlg.show()
        from ..ai_ui import run_ai
        run_ai(self, lambda: ai.perf_advice(rec), dlg.setText, dlg.setText, dlg.setText)


class WorkstationCard(Card):
    def __init__(self):
        super().__init__(padding=18, spacing=10)
        self.lay.addLayout(card_header("This workstation", "Used for hardware-aware analysis"))
        self.hw_box = vbox(spacing=10)
        self.lay.addLayout(self.hw_box)
        self.lay.addStretch(1)
        self._load()

    def _load(self):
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
