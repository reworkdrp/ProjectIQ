"""Common finding/report structures and the health score."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2, "good": 3}
SEVERITY_WEIGHT = {"critical": 14, "warning": 5, "info": 1, "good": 0}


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

    def to_dict(self) -> dict:
        return asdict(self)


def health_score(findings: list[Finding]) -> int:
    penalty = sum(SEVERITY_WEIGHT.get(f.severity, 0) for f in findings if f.workspace == "analyse")
    return max(0, min(100, 100 - penalty))


def build_report(app: str, path: str, stats: dict, findings: list[Finding], hardware: dict,
                 bottleneck: dict, summary: list[dict], enhance: list[Finding] | None = None,
                 preview: str | None = None) -> dict:
    findings = sorted(findings, key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.category))
    counts = {s: sum(1 for f in findings if f.severity == s) for s in ("critical", "warning", "info")}
    return {
        "app": app, "path": path, "health": health_score(findings), "counts": counts,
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
