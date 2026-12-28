"""Dashboard: overview of projects, health, apps, recent analyses, assets and hardware."""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ...core.analysis import hardware
from ...core.apps import detect_apps
from ...core.db import get_db
from ...core.findings import LEVEL_ORDER, finding_level
from ...core.hardware import primary_gpu
from ...core import library as lib
from ..state import state
from ..theme import APP_COLORS, APP_LABELS, C, health_color
from ..widgets import (Card, ClickCard, HealthRing, IconBadge, IconLabel, LineChart, Pill, StatTile, ThumbLabel,
                       ago, button, card_header, clear_layout, hbox, label, level_pill, page_scaffold, run_bg, vbox)


def render_device(gpu: dict | None, mac: bool) -> str:
    """How Blender's Cycles (and Resolve) will use this computer's graphics, in the words the apps use."""
    if mac:
        if gpu and gpu.get("vendor") in ("Apple", "AMD"):
            return "Blender and Resolve render on it with Metal"
        return "Blender renders on the processor"
    if not gpu:
        return "Blender renders on the processor"
    name, vendor = gpu.get("name", ""), gpu.get("vendor", "")
    if vendor == "NVIDIA":
        return "Blender: OptiX (RTX ray tracing)" if any(t in name for t in ("RTX", "Quadro RTX", "A2000", "A4000",
                                                                              "A5000", "A6000", "Ada")) \
            else "Blender: CUDA"
    if vendor == "AMD":
        return "Blender: HIP"
    if vendor == "Intel" and "Arc" in name:
        return "Blender: oneAPI"
    return "Blender renders on the processor"


def workstation_rows(hw: dict, mac: bool | None = None) -> tuple:
    """The 'This workstation' lines, in each system's own terms. A Mac: chip, performance + efficiency cores, GPU
    cores, unified memory shared with the GPU, Metal, named volumes. Windows: CPU threads, GPU with its own VRAM and
    the Blender backend (OptiX / CUDA / HIP / oneAPI), system memory, drive letters."""
    import sys as _sys
    from ...core.hardware import primary_gpu
    mac = _sys.platform == "darwin" if mac is None else mac
    gpu = primary_gpu(hw)
    ram, avail = hw.get("ram_gb", 0) or 0, hw.get("ram_available_gb", 0) or 0
    if mac:
        unified = bool(gpu and gpu.get("unified"))
        p, e = hw.get("cpu_perf_cores"), hw.get("cpu_eff_cores")
        cores = (f"{p + e}-core CPU · {p} performance + {e} efficiency" if p and e
                 else f"{hw.get('cpu_cores')} cores · {hw.get('cpu_threads')} threads")
        chip = (hw.get("cpu") or "Mac").replace("(R)", "").replace("(TM)", "")
        if gpu:
            gname = gpu["name"] if not unified else (f"{gpu['cores']}-core GPU" if gpu.get("cores") else
                                                     "Built-in GPU")
            gsub = (f"Uses up to {gpu['vram_gb']:.0f} GB of the shared memory · {render_device(gpu, True)}"
                    if unified else f"{gpu['vram_gb']:.0f} GB graphics memory · {render_device(gpu, True)}")
        else:
            gname, gsub = "No graphics found", render_device(None, True)
        mem = (f"{ram:.0f} GB unified memory", f"Shared by the CPU and GPU · {avail:.0f} GB free now") if unified \
            else (f"{ram:.0f} GB memory", f"{avail:.0f} GB free now")
        rows = (("cpu", chip, cores), ("gpu", gname, gsub), ("memory",) + mem)
    else:
        rows = (("cpu", hw.get("cpu") or "CPU", f"{hw.get('cpu_cores')} cores · {hw.get('cpu_threads')} threads"),
                ("gpu", gpu["name"] if gpu else "No dedicated GPU detected",
                 (f"{gpu['vram_gb']:.0f} GB VRAM · " if gpu and gpu.get("vram_gb") else "")
                 + render_device(gpu, False)),
                ("memory", f"{ram:.0f} GB system memory", f"{avail:.0f} GB available now"))
    return rows + _storage_rows(hw, mac)


def _storage_rows(hw: dict, mac: bool = False) -> tuple:
    """Up to two real drives (largest first), with their type. A Mac names volumes ("Macintosh HD") and says
    internal / external; Windows shows the drive letter and SSD / HDD · NVMe / SATA / USB."""
    drives = [d for d in hw.get("storage") or [] if (d.get("total_gb") or 0) >= 16]
    rows = []
    for d in sorted(drives, key=lambda d: (d.get("mount") != "/", -(d.get("total_gb") or 0)))[:2]:
        if mac:
            name = d.get("name") or ("Macintosh HD" if d.get("mount") == "/" else
                                     str(d.get("mount", "")).rstrip("/").rsplit("/", 1)[-1] or "Drive")
            kind = " ".join(x for x in (d.get("location") or ("Internal" if d.get("mount") == "/" else ""),
                                        d.get("media_type") if d.get("media_type") not in ("Unknown", None) else "")
                            if x) + (f" · {d['bus']}" if d.get("bus") == "USB" else "")
            rows.append(("disk", f"{name}  {d['free_gb']:.0f} GB free of {d['total_gb']:.0f} GB",
                         kind.strip() or "Drive"))
            continue
        kind = " · ".join(x for x in (d.get("media_type"), d.get("bus"))
                          if x and x not in ("Unknown", "Unspecified"))
        rows.append(("disk", f"{d['mount']}  {d['free_gb']:.0f} GB free of {d['total_gb']:.0f} GB",
                     kind or "Drive type not reported"))
    return tuple(rows)


def _project_row(p) -> QWidget:
    row = ClickCard(padding=10, spacing=0)
    row.setObjectName("Inset")
    ring = HealthRing(40, 4, show_label=True)
    ring.setHealth(p["last_health"], animate=False)
    exists = p["path"].startswith("resolve://") or Path(p["path"]).exists()
    row.lay.addLayout(hbox(ring, vbox(label(p["name"], "H3"),
                                      label(f"{APP_LABELS.get(p['app'], p['app'])} · {ago(p['last_opened'])}"
                                            + ("" if exists else " · file moved"), "Faint"), spacing=1),
                           None, button("Re-analyse", "Ghost", "refresh",
                                        on_click=lambda: state.analyse_path.emit(p["path"])), spacing=12))
    latest = get_db().latest_report(p["id"])
    if latest:
        row.clicked.connect(lambda rid=latest[0]: state.open_report.emit(rid))
    return row


def _empty(title: str, sub: str, action: str | None = None, fn=None) -> QWidget:
    w = QWidget()
    l = vbox(label(title, "H3"), label(sub, "Faint", wrap=True), spacing=4, margins=(4, 10, 4, 10))
    if action:
        l.addWidget(button(action, icon_name="plus", on_click=fn), 0, Qt.AlignLeft)
    w.setLayout(l)
    return w


def _cat_icon(cat: str) -> str:
    return {"Blender": "blender", "Resolve": "resolve", "After Effects": "aftereffects", "3D Models": "cube",
            "Textures": "image", "HDRIs": "sun", "Videos": "film", "Audio": "audio", "Materials": "sphere",
            "References": "image"}.get(cat, "file")


def _elide(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"
