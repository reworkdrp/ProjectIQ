"""Hardware profiling: CPU, GPU(s) + VRAM, RAM and storage.

Every external probe runs hidden (no console window) and fails soft.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

GB = 1024 ** 3
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _run(cmd: list[str], timeout: float = 6.0) -> str:
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            creationflags=_NO_WINDOW, errors="replace",
        )
        return out.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _cpu_name() -> str:
    if sys.platform == "win32":
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                 r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
    if sys.platform == "darwin":
        name = _run(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"]).strip()
        if name:
            return name
    if Path("/proc/cpuinfo").exists():
        for line in Path("/proc/cpuinfo").read_text(errors="ignore").splitlines():
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    return platform.processor() or "Unknown CPU"


_VIRTUAL_ADAPTERS = ("BASIC DISPLAY", "BASIC RENDER", "VIRTUAL", "HYPER-V", "REMOTE DISPLAY", "INDIRECT DISPLAY",
                     "PARSEC", "IDDSAMPLE", "SPACEDESK", "DISPLAYLINK", "VMWARE SVGA", "CITRIX")


def _is_virtual_adapter(name: str) -> bool:
    """Display adapters that are not real GPUs (remote desktop, VMs, screen-sharing drivers)."""
    n = name.upper()
    return any(k in n for k in _VIRTUAL_ADAPTERS)


def _gpus() -> list[dict]:
    gpus: list[dict] = []
    # NVIDIA: exact VRAM via nvidia-smi
    smi = shutil.which("nvidia-smi")
    if not smi and sys.platform == "win32":
        cand = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        smi = str(cand) if cand.exists() else None
    if smi:
        out = _run([smi, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"])
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2:
                try:
                    vram = float(parts[1]) / 1024
                except ValueError:
                    vram = 0
                gpus.append({"name": parts[0], "vram_gb": round(vram, 1), "vendor": "NVIDIA",
                             "driver": parts[2] if len(parts) > 2 else "", "cuda": True})
    if sys.platform == "win32":
        # Registry gives 64-bit VRAM (WMI AdapterRAM caps at 4 GB)
        try:
            import winreg
            base = r"SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
            root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base)
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                if not sub.isdigit():
                    continue
                try:
                    k = winreg.OpenKey(root, sub)
                    name = str(winreg.QueryValueEx(k, "DriverDesc")[0])
                    try:
                        mem = int(winreg.QueryValueEx(k, "HardwareInformation.qwMemorySize")[0])
                    except OSError:
                        mem = 0
                except OSError:
                    continue
                if any(g["name"] == name for g in gpus) or _is_virtual_adapter(name):
                    continue
                vendor = ("NVIDIA" if "NVIDIA" in name.upper() else "AMD" if ("AMD" in name.upper() or "RADEON" in name.upper())
                          else "Intel" if "INTEL" in name.upper() else "Other")
                gpus.append({"name": name, "vram_gb": round(mem / GB, 1) if mem else 0,
                             "vendor": vendor, "driver": "", "cuda": vendor == "NVIDIA"})
        except OSError:
            pass
    elif sys.platform == "darwin":
        gpus += _mac_gpus()
    elif not gpus and shutil.which("lspci"):
        for line in _run(["lspci"]).splitlines():
            if "VGA" in line or "3D controller" in line:
                gpus.append({"name": line.split(":", 2)[-1].strip(), "vram_gb": 0,
                             "vendor": "Other", "driver": "", "cuda": False})
    return gpus


def _mac_gpus() -> list[dict]:
    """macOS graphics. Apple Silicon shares memory with the CPU (unified memory): Metal lets the GPU use about
    three quarters of it, so that is reported as its VRAM. Intel Macs report their GPUs' own VRAM."""
    try:
        data = json.loads(_run(["/usr/sbin/system_profiler", "SPDisplaysDataType", "-json"], timeout=20) or "{}")
    except ValueError:
        return []
    out = []
    ram = psutil.virtual_memory().total / GB if psutil else 0
    for g in data.get("SPDisplaysDataType", []):
        name = str(g.get("sppci_model") or g.get("_name") or "GPU")
        vendor_raw = str(g.get("spdisplays_vendor") or g.get("sppci_vendor") or "").lower()
        apple = "apple" in vendor_raw or name.startswith("Apple")
        vram = 0.0
        for k in ("spdisplays_vram", "spdisplays_vram_shared", "_spdisplays_vram"):
            v = str(g.get(k) or "")
            if v:
                num = float("".join(ch for ch in v.split()[0] if ch.isdigit() or ch == ".") or 0)
                vram = num if "GB" in v.upper() else num / 1024
                break
        if apple:
            vram = round(ram * 0.75, 1)
        vendor = ("Apple" if apple else "AMD" if ("amd" in vendor_raw or "radeon" in name.lower())
                  else "Intel" if "intel" in vendor_raw or "intel" in name.lower() else "NVIDIA"
                  if "nvidia" in vendor_raw else "Other")
        out.append({"name": name, "vram_gb": round(vram, 1), "vendor": vendor, "driver": "", "cuda": False,
                    "metal": True, "unified": apple, "cores": g.get("sppci_cores")})
    from .paths import apple_silicon
    if not out and apple_silicon():
        # every Apple Silicon Mac has its GPU on the chip; some Macs (virtual ones too) don't list it as a display
        chip = (_run(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"]).strip() or "Apple Silicon")
        chip = chip.replace(" (Virtual)", "")
        out.append({"name": f"{chip} GPU", "vram_gb": round(ram * 0.75, 1), "vendor": "Apple", "driver": "",
                    "cuda": False, "metal": True, "unified": True, "cores": None})
    return out


_PS_DISKS = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$d=@{}; Get-PhysicalDisk | ForEach-Object { $d[[string]$_.DeviceId]=@{m=[string]$_.MediaType;b=[string]$_.BusType} };"
    "Get-Partition | Where-Object { $_.DriveLetter } | ForEach-Object {"
    " $x=$d[[string]$_.DiskNumber]; [pscustomobject]@{l=[string]$_.DriveLetter;m=$x.m;b=$x.b} } | ConvertTo-Json -Compress"
)


def _mac_disk_kind(mount: str) -> dict | None:
    out = _run(["/usr/sbin/diskutil", "info", mount], timeout=8)
    if not out:
        return None
    info = {k.strip(): v.strip() for k, _, v in (ln.partition(":") for ln in out.splitlines()) if v}
    solid = info.get("Solid State", "").lower()
    proto = info.get("Protocol", "") or "Unknown"
    media = "SSD" if solid == "yes" else "HDD" if solid == "no" else "Unknown"
    bus = "USB" if "usb" in proto.lower() else "NVMe" if "pci" in proto.lower() or "apple fabric" in proto.lower() \
        else proto
    loc = info.get("Device Location", "") or ("External" if info.get("Removable Media", "").lower() == "removable"
                                               else "")
    return {"media_type": media, "bus": bus, "name": info.get("Volume Name", ""),
            "location": "Internal" if loc.lower().startswith("int") else "External" if loc else ""}


def _disk_kinds() -> dict:
    """Windows only: drive letter -> {"media_type": SSD|HDD|..., "bus": NVMe|SATA|USB|...}."""
    if sys.platform != "win32":
        return {}
    out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_DISKS], timeout=12)
    try:
        rows = json.loads(out) if out.strip() else []
    except ValueError:
        return {}
    if isinstance(rows, dict):
        rows = [rows]
    kinds = {}
    for r in rows:
        letter = str(r.get("l") or "").strip().upper()
        if letter:
            kinds[letter] = {"media_type": str(r.get("m") or "Unknown"), "bus": str(r.get("b") or "Unknown")}
    return kinds


def _storage() -> list[dict]:
    drives = []
    if psutil is None:
        return drives
    kinds = _disk_kinds()
    for part in psutil.disk_partitions(all=False):
        if "cdrom" in part.opts or not part.fstype:
            continue
        try:
            u = psutil.disk_usage(part.mountpoint)
        except (PermissionError, OSError):
            continue
        entry = {"mount": part.mountpoint, "fs": part.fstype,
                 "total_gb": round(u.total / GB, 1), "free_gb": round(u.free / GB, 1)}
        if sys.platform == "darwin" and not (part.mountpoint == "/" or part.mountpoint.startswith("/Volumes/")):
            continue                     # macOS system sub-volumes and asset images aren't separate drives
        k = kinds.get(part.mountpoint[:1].upper()) if sys.platform == "win32" else \
            _mac_disk_kind(part.mountpoint) if sys.platform == "darwin" else None
        if k:
            entry.update(k)
        drives.append(entry)
    return drives[:8]


def drive_for(profile: dict, path: str) -> dict | None:
    """The storage entry whose mount point contains path (case-insensitive on Windows-style paths)."""
    p = str(path).replace("\\", "/").lower()
    best = None
    for d in profile.get("storage") or []:
        m = str(d.get("mount", "")).replace("\\", "/").lower()
        if m and p.startswith(m) and (best is None or len(m) > len(best["mount"])):
            best = d
    return best


def is_slow_drive(d: dict | None) -> bool:
    """Hard disks and USB drives are too slow for smooth playback of high-bitrate media."""
    return bool(d) and (str(d.get("media_type", "")).upper() == "HDD" or str(d.get("bus", "")).upper() == "USB")


def _mac_core_split() -> dict:
    """Apple Silicon has performance and efficiency cores; Blender and Resolve lean on the performance ones."""
    def n(key):
        try:
            return int(_run(["/usr/sbin/sysctl", "-n", key], timeout=5).strip() or 0)
        except ValueError:
            return 0
    p, e = n("hw.perflevel0.physicalcpu"), n("hw.perflevel1.physicalcpu")
    return {"cpu_perf_cores": p, "cpu_eff_cores": e} if p else {}


def detect_hardware() -> dict:
    ram_total = psutil.virtual_memory().total / GB if psutil else 0
    ram_avail = psutil.virtual_memory().available / GB if psutil else 0
    profile = {
        "os": f"{platform.system()} {platform.release()}",
        "cpu": _cpu_name(),
        "cpu_cores": psutil.cpu_count(logical=False) if psutil else os.cpu_count(),
        "cpu_threads": psutil.cpu_count(logical=True) if psutil else os.cpu_count(),
        "ram_gb": round(ram_total, 1),
        "ram_available_gb": round(ram_avail, 1),
        "gpus": _gpus(),
        "storage": _storage(),
    }
    if sys.platform == "darwin":
        profile.update(_mac_core_split())
    fp_src = json.dumps({k: profile[k] for k in ("cpu", "cpu_threads", "ram_gb")}) + \
        json.dumps([(g["name"], g["vram_gb"]) for g in profile["gpus"]])
    profile["fingerprint"] = hashlib.sha1(fp_src.encode()).hexdigest()[:16]
    return profile


def primary_gpu(profile: dict) -> dict | None:
    gpus = profile.get("gpus") or []
    if not gpus:
        return None
    return max(gpus, key=lambda g: (g.get("vram_gb") or 0, g.get("vendor") == "NVIDIA"))
