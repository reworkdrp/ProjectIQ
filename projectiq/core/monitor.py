"""Live performance monitor: CPU, RAM, GPU and VRAM of the whole PC and of the Blender / Resolve / After Effects
process you're working in, sampled every second or two.

GPU numbers come from (in order): NVIDIA's nvidia-smi (exact, any NVIDIA card), then Windows' own GPU
performance counters (every vendor on Windows 10/11: per-process GPU use and dedicated VRAM). If neither is
available the GPU fields are None and the UI says so instead of guessing.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None

from .activity import PROCESS_APPS, APP_LABELS

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
HISTORY = 300                     # samples kept for the graphs (5 min at 1 s)


@dataclass
class Sample:
    t: float
    cpu: float | None = None          # whole PC, %
    ram_used: float | None = None     # bytes
    ram_total: float | None = None
    gpu: float | None = None          # whole PC, %
    vram_used: float | None = None    # bytes
    vram_total: float | None = None
    gpu_name: str = ""
    apps: list = field(default_factory=list)   # [{app, label, pid, cpu, ram, gpu, vram}]


# ------------------------------------------------------------------ GPU sources
def _nvidia_smi() -> str | None:
    exe = shutil.which("nvidia-smi")
    if exe:
        return exe
    if sys.platform == "win32":
        for p in (r"C:\Windows\System32\nvidia-smi.exe",
                  r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"):
            if os.path.exists(p):
                return p
    return None


def parse_nvidia(gpu_csv: str, apps_csv: str = "") -> dict:
    """Parse nvidia-smi CSV output (noheader, nounits). Totals add up every NVIDIA GPU."""
    util, used, total, names = [], 0.0, 0.0, []
    for line in gpu_csv.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 4:
            continue
        try:
            util.append(float(parts[0]))
            used += float(parts[1]) * 1024 ** 2
            total += float(parts[2]) * 1024 ** 2
            names.append(parts[3])
        except ValueError:
            continue
    per_pid = {}
    for line in (apps_csv or "").strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2:
            try:
                per_pid[int(parts[0])] = per_pid.get(int(parts[0]), 0.0) + float(parts[1]) * 1024 ** 2
            except ValueError:
                pass
    if not util:
        return {}
    return {"gpu": max(util), "vram_used": used, "vram_total": total, "gpu_name": " + ".join(names),
            "vram_by_pid": per_pid}


def parse_win_counters(payload: str) -> dict:
    """Parse the JSON printed by the PowerShell GPU counter loop (see WIN_GPU_SCRIPT)."""
    try:
        d = json.loads(payload)
    except (ValueError, TypeError):
        return {}
    util_by_pid, vram_by_pid = {}, {}
    total_util = {}
    for e in d.get("engines") or []:
        name, val = e.get("n", ""), float(e.get("v") or 0)
        pid = _pid_from_instance(name)
        eng = name.split("engtype_")[-1] if "engtype_" in name else "?"
        if pid is not None:
            util_by_pid[pid] = max(util_by_pid.get(pid, 0.0), val)
        total_util[eng] = total_util.get(eng, 0.0) + val
    for m in d.get("mem") or []:
        pid = _pid_from_instance(m.get("n", ""))
        if pid is not None:
            vram_by_pid[pid] = vram_by_pid.get(pid, 0.0) + float(m.get("v") or 0)
    out = {"gpu_by_pid": util_by_pid, "vram_by_pid": vram_by_pid}
    if total_util:
        out["gpu"] = min(100.0, max(total_util.values()))
    if d.get("vram_used") is not None:
        out["vram_used"] = float(d["vram_used"])
    if d.get("vram_total"):
        out["vram_total"] = float(d["vram_total"])
    return out


def _pid_from_instance(name: str) -> int | None:
    # instance names look like "pid_1234_luid_0x..._phys_0_eng_0_engtype_3D"
    if "pid_" not in name:
        return None
    try:
        return int(name.split("pid_")[1].split("_")[0])
    except (IndexError, ValueError):
        return None


WIN_GPU_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$total = 0
Get-CimInstance Win32_VideoController | ForEach-Object { if ($_.AdapterRAM -gt $total) { $total = [double]$_.AdapterRAM } }
try { $q = Get-ItemProperty 'HKLM:\SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0*' -Name 'HardwareInformation.qwMemorySize' -ErrorAction SilentlyContinue
      foreach ($x in $q) { $v = [double]$x.'HardwareInformation.qwMemorySize'; if ($v -gt $total) { $total = $v } } } catch {}
while ($true) {
  $eng = Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine |
         Where-Object { $_.UtilizationPercentage -gt 0 } | ForEach-Object { @{ n = $_.Name; v = $_.UtilizationPercentage } }
  $mem = Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory |
         Where-Object { $_.DedicatedUsage -gt 0 } | ForEach-Object { @{ n = $_.Name; v = [double]$_.DedicatedUsage } }
  $ad = Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory |
        Measure-Object -Property DedicatedUsage -Sum
  @{ engines = @($eng); mem = @($mem); vram_used = $ad.Sum; vram_total = $total } | ConvertTo-Json -Compress -Depth 4
  [Console]::Out.Flush()
  Start-Sleep -Milliseconds 1500
}
"""


def _run_quiet(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5, errors="replace").stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_mac_ioreg(text: str) -> dict:
    """GPU busy % and memory in use from macOS's IOAccelerator statistics (no permission needed). On Apple Silicon the
    GPU shares RAM; its usable share (about three quarters, as Metal allows) is reported as the VRAM total."""
    import re
    util = [float(m) for m in re.findall(r'"Device Utilization %"\s*=\s*(\d+)', text)]
    used = [float(m) for m in re.findall(r'"In use system memory"\s*=\s*(\d+)', text)]
    vram_used = [float(m) for m in re.findall(r'"VRAM,totalMB"\s*=\s*(\d+)', text)]
    if not util and not used:
        return {}
    total = None
    if psutil and not vram_used:
        total = float(psutil.virtual_memory().total) * 0.75
    elif vram_used:
        total = vram_used[0] * 1024 ** 2
    return {"gpu": max(util) if util else None, "vram_used": sum(used) if used else None, "vram_total": total,
            "gpu_name": ""}


class GpuReader:
    """Keeps the latest GPU numbers fresh on a background thread (never blocks the UI)."""

    def __init__(self):
        self.latest: dict = {}
        self.source = "none"
        self._stop = threading.Event()
        self._proc = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._proc is not None:
            try:
                self._proc.kill()
            except Exception:
                pass

    def _run(self):
        smi = _nvidia_smi()
        if smi:
            self.source = "nvidia-smi"
            while not self._stop.is_set():
                try:
                    g = subprocess.run([smi, "--query-gpu=utilization.gpu,memory.used,memory.total,name",
                                        "--format=csv,noheader,nounits"], capture_output=True, text=True,
                                       timeout=5, creationflags=_NO_WINDOW).stdout
                    a = subprocess.run([smi, "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
                                       capture_output=True, text=True, timeout=5, creationflags=_NO_WINDOW).stdout
                    got = parse_nvidia(g, a)
                    if got:
                        self.latest = {**got, "t": time.time()}
                except Exception:
                    pass
                self._stop.wait(1.5)
            return
        if sys.platform == "darwin":
            self.source = "macos"
            while not self._stop.is_set():
                got = parse_mac_ioreg(_run_quiet(["/usr/sbin/ioreg", "-r", "-d", "1", "-c", "IOAccelerator"]))
                if got:
                    self.latest = {**got, "t": time.time()}
                self._stop.wait(1.5)
            return
        if sys.platform != "win32":
            return
        try:
            self._proc = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", WIN_GPU_SCRIPT],
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                          creationflags=_NO_WINDOW)
            self.source = "windows"
            for line in self._proc.stdout:  # type: ignore[union-attr]
                if self._stop.is_set():
                    break
                got = parse_win_counters(line)
                if got:
                    self.latest = {**got, "t": time.time()}
        except Exception:
            self.source = "none"


class Monitor:
    """Call sample() once a second from a timer (cheap: psutil only; GPU comes from GpuReader)."""

    def __init__(self, gpu: GpuReader | None = None):
        self.gpu = gpu
        self.history: deque[Sample] = deque(maxlen=HISTORY)
        self._procs: dict[int, object] = {}
        if psutil:
            psutil.cpu_percent(None)

    def _app_processes(self) -> list[tuple[str, object]]:
        out = []
        if psutil is None:
            return out
        for p in psutil.process_iter(["name"]):
            app = PROCESS_APPS.get((p.info.get("name") or "").lower())
            if not app:
                continue
            try:
                cmd = p.cmdline()
            except Exception:
                cmd = []
            if app == "blender" and any(c in ("-b", "--background") for c in cmd[1:]):
                continue  # ProjectIQ's own background runs aren't what you're working in
            out.append((app, p))
        return out

    def sample(self) -> Sample:
        s = Sample(t=time.time())
        if psutil:
            s.cpu = psutil.cpu_percent(None)
            vm = psutil.virtual_memory()
            s.ram_used, s.ram_total = float(vm.total - vm.available), float(vm.total)
        g = self.gpu.latest if self.gpu else {}
        if g and time.time() - g.get("t", 0) < 10:
            s.gpu = g.get("gpu")
            s.vram_used, s.vram_total = g.get("vram_used"), g.get("vram_total")
            s.gpu_name = g.get("gpu_name", "")
        ncpu = (psutil.cpu_count() or 1) if psutil else 1
        seen = set()
        for app, p in self._app_processes():
            seen.add(p.pid)
            proc = self._procs.get(p.pid)
            if proc is None:
                proc = p
                self._procs[p.pid] = proc
                try:
                    proc.cpu_percent(None)        # first call primes the counter
                except Exception:
                    pass
            try:
                cpu = proc.cpu_percent(None) / ncpu
                ram = float(proc.memory_info().rss)
            except Exception:
                continue
            s.apps.append({"app": app, "label": APP_LABELS[app], "pid": p.pid, "cpu": cpu, "ram": ram,
                           "gpu": (g.get("gpu_by_pid") or {}).get(p.pid) if g else None,
                           "vram": (g.get("vram_by_pid") or {}).get(p.pid) if g else None})
        for pid in list(self._procs):
            if pid not in seen:
                self._procs.pop(pid, None)
        self.history.append(s)
        return s

    def warnings(self, s: Sample) -> list[tuple[str, str]]:
        """(level, text) for things worth knowing right now."""
        out = []
        mac = sys.platform == "darwin"
        if s.ram_total and s.ram_used / s.ram_total > 0.9:
            out.append(("critical", "Memory is over 90% full — macOS is compressing memory and swapping to disk, so "
                                    "everything slows down (Activity Monitor › Memory shows the pressure). Close "
                                    "other apps or lower texture / cache sizes." if mac else
                        "System memory is over 90% full — Windows will start swapping to disk, which "
                        "makes everything crawl. Close other apps or lower texture / cache sizes."))
        if s.vram_total and s.vram_used and s.vram_used / s.vram_total > 0.9:
            out.append(("critical", "The GPU is using nearly all the memory macOS lets it have — on a Mac that memory "
                                    "is shared, so the whole system slows and renders may fail. Smaller textures, "
                                    "fewer subdivision levels or simplify settings help." if mac else
                        "Graphics memory (VRAM) is over 90% full — renders may fall back to the CPU or "
                        "fail. Smaller textures, fewer subdivision levels or simplify settings help."))
        if s.cpu is not None and s.cpu > 95 and len(self.history) >= 10 and \
                all((h.cpu or 0) > 90 for h in list(self.history)[-10:]):
            out.append(("warning", "The CPU has been flat out for 10+ seconds. If you're not rendering, a "
                                   "simulation, a heavy modifier or a background app may be the cause."))
        return out


def peaks(history: list[Sample]) -> dict:
    """Peak values over a period, for summaries."""
    def mx(vals):
        vals = [v for v in vals if v is not None]
        return max(vals) if vals else None
    return {"cpu": mx(h.cpu for h in history), "ram": mx(h.ram_used for h in history),
            "gpu": mx(h.gpu for h in history), "vram": mx(h.vram_used for h in history)}
