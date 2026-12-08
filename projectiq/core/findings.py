"""Common finding/report structures and the health score."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2, "good": 3}

# User-facing five-level scale. "severity" (critical | warning | info | good) stays the internal/storage field;
# "level" refines it so reports can say informational, low, medium, high or critical.
LEVELS = ("critical", "high", "medium", "low", "info")
LEVEL_LABELS = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low", "info": "Informational"}
LEVEL_ORDER = {lv: i for i, lv in enumerate(LEVELS)}
LEVEL_WEIGHT = {"critical": 14, "high": 8, "medium": 5, "low": 1, "info": 0}
# warnings that usually cost the most time or memory
HIGH_IDS = {"hw.ram", "tex.vram", "geo.total", "tex.oversized", "rv.longgop", "ae.fx", "render.device",
            "geo.subsurf_rd"}
# notes that describe the project rather than a problem
INFO_IDS = {"sec.scripts", "data.orphans", "render.res", "ae.comps", "ae.mb", "rv.retime", "tex.float", "mat.disp",
            "ae.ram", "ok"}


def level_of(fid: str, severity: str) -> str:
    if severity == "critical":
        return "critical"
    if severity == "good" or fid in INFO_IDS:
        return "info"
    if severity == "warning":
        return "high" if fid in HIGH_IDS else "medium"
    return "low"


def finding_level(f: dict) -> str:
    """Level of a stored finding dict (older reports have no "level" field)."""
    lv = f.get("level")
    return lv if lv in LEVEL_ORDER else level_of(f.get("id", ""), f.get("severity", "info"))


def level_counts(findings: list[dict]) -> dict:
    out = {lv: 0 for lv in LEVELS}
    for f in findings:
        if f.get("severity") != "good":
            out[finding_level(f)] += 1
    return out


@dataclass
class Finding:
    id: str
    category: str            # Geometry, Materials, Textures, Lighting, Render, Dependencies, Timeline, Media...
    severity: str            # critical | warning | info | good
    title: str
    detail: str              # what was detected
    why: str                 # why it matters
    recommendation: str      # what to do about it
    impact: list[str] = field(default_factory=list)  # memory | vram | viewport | render | playback | quality
    metric: Any = None
    fix: dict | None = None  # {"kind": ..., "label": ..., "params": {...}, "preserves": "..."}
    workspace: str = "analyse"  # analyse | enhance
    level: str | None = None    # critical | high | medium | low | info (derived from severity when not set)

    def __post_init__(self):
        if self.level not in LEVEL_ORDER:
            self.level = level_of(self.id, self.severity)

    def to_dict(self) -> dict:
        return asdict(self)


def health_score(findings: list[Finding]) -> int:
    penalty = sum(LEVEL_WEIGHT.get(f.level, 0) for f in findings if f.workspace == "analyse" and f.severity != "good")
    return max(0, min(100, 100 - penalty))


def build_report(app: str, path: str, stats: dict, findings: list[Finding], hardware: dict,
                 bottleneck: dict, summary: list[dict], enhance: list[Finding] | None = None,
                 preview: str | None = None) -> dict:
    findings = sorted(findings, key=lambda f: (LEVEL_ORDER.get(f.level, 9), SEVERITY_ORDER.get(f.severity, 9),
                                               f.category))
    counts = {s: sum(1 for f in findings if f.severity == s) for s in ("critical", "warning", "info")}
    levels = {lv: sum(1 for f in findings if f.level == lv and f.severity != "good") for lv in LEVELS}
    return {
        "app": app, "path": path, "health": health_score(findings), "counts": counts, "levels": levels,
        "findings": [f.to_dict() for f in findings],
        "enhance": [f.to_dict() for f in (enhance or [])],
        "summary": summary, "bottleneck": bottleneck, "stats": stats,
        "hardware": {k: hardware.get(k) for k in ("cpu", "ram_gb", "gpus", "fingerprint")},
        "preview": preview,
    }


def fmt_bytes(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def fmt_num(n: float) -> str:
    n = float(n or 0)
    if n >= 1e9:
        return f"{n / 1e9:.2f}B"
    if n >= 1e6:
        return f"{n / 1e6:.2f}M"
    if n >= 1e4:
        return f"{n / 1e3:.1f}K"
    return f"{int(n):,}"
