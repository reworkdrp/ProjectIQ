"""One live-performance feed for the whole app (Command Centre, Live monitor, radial toolbar).
Samples once a second while ProjectIQ is visible; stops (including the GPU reader) when it's hidden."""
from __future__ import annotations

import json
import time

from PySide6.QtCore import QObject, QTimer, Signal

from ..core.monitor import GpuReader, Monitor, peaks


class PerfHub(QObject):
    sample = Signal(object)          # core.monitor.Sample

    def __init__(self, parent=None):
        super().__init__(parent)
        self.gpu: GpuReader | None = None
        self.monitor = Monitor(None)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)
        self.users = 0
        self.recording: dict | None = None      # Pro: {"key", "name", "started", "samples": [...]}
        self.last = None

    def start(self):
        if self.gpu is None:
            try:
                self.gpu = GpuReader()
            except Exception:
                self.gpu = None
            self.monitor.gpu = self.gpu
        if not self.timer.isActive():
            self.timer.start()
            self._tick()

    def stop(self):
        if self.recording:
            return                     # a Pro recording keeps sampling in the background
        self.timer.stop()
        if self.gpu is not None:
            self.gpu.stop()
            self.gpu = None
            self.monitor.gpu = None

    def shutdown(self):
        self.recording = None
        self.stop()

    def _tick(self):
        try:
            s = self.monitor.sample()
        except Exception:
            return
        self.last = s
        if self.recording is not None:
            self.recording["samples"].append(s)
        self.sample.emit(s)

    # ------------------------------------------------------------------ Pro recordings
    def start_recording(self, name: str):
        from ..core.licensing import require
        require("monitor_pro")
        self.recording = {"name": name, "started": time.time(), "samples": []}
        self.start()

    def stop_recording(self) -> int | None:
        rec, self.recording = self.recording, None
        if not rec or not rec["samples"]:
            return None
        from ..core.db import get_db
        s = rec["samples"]
        pk = peaks(s)

        def avg(vals):
            vals = [v for v in vals if v is not None]
            return sum(vals) / len(vals) if vals else None
        summary = {"name": rec["name"], "seconds": time.time() - rec["started"], "peaks": pk,
                   "avg": {"cpu": avg(x.cpu for x in s), "ram": avg(x.ram_used for x in s),
                           "gpu": avg(x.gpu for x in s), "vram": avg(x.vram_used for x in s)},
                   "ram_total": s[-1].ram_total, "vram_total": s[-1].vram_total, "gpu_name": s[-1].gpu_name,
                   "series": {"cpu": [x.cpu for x in s][::max(1, len(s) // 240)],
                              "ram": [x.ram_used for x in s][::max(1, len(s) // 240)],
                              "gpu": [x.gpu for x in s][::max(1, len(s) // 240)],
                              "vram": [x.vram_used for x in s][::max(1, len(s) // 240)]}}
        db = get_db()
        db.conn.execute("CREATE TABLE IF NOT EXISTS perf_recordings (id INTEGER PRIMARY KEY, name TEXT, "
                        "started REAL, data TEXT)")
        cur = db.execute("INSERT INTO perf_recordings(name, started, data) VALUES(?,?,?)",
                         (rec["name"], rec["started"], json.dumps(summary)))
        return int(cur.lastrowid)


def recordings(limit: int = 30) -> list[dict]:
    from ..core.db import get_db
    db = get_db()
    db.conn.execute("CREATE TABLE IF NOT EXISTS perf_recordings (id INTEGER PRIMARY KEY, name TEXT, started REAL, "
                    "data TEXT)")
    out = []
    for r in db.query("SELECT * FROM perf_recordings ORDER BY started DESC LIMIT ?", (limit,)):
        d = json.loads(r["data"])
        d["id"], d["started"] = r["id"], r["started"]
        out.append(d)
    return out


_HUB: PerfHub | None = None


def hub() -> PerfHub:
    global _HUB
    if _HUB is None:
        _HUB = PerfHub()
    return _HUB
