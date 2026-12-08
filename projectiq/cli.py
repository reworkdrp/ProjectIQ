"""Headless mode used by automated tests of the installed application.

ProjectIQ.exe --analyse-cli <project> --out <report.json> [--blender <blender.exe>]
ProjectIQ.exe --optimise-cli <project> --out <result.json> [--blender <blender.exe>]
ProjectIQ.exe --version-cli --out <file>
"""
from __future__ import annotations

import json
import sys
import traceback


def _arg(argv, name, default=None):
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


def run(argv: list[str]) -> int:
    out = _arg(argv, "--out")
    result: dict
    try:
        from . import __version__
        from .core.apps import set_app_path
        blender = _arg(argv, "--blender")
        if blender:
            set_app_path("blender", blender)
        if "--version-cli" in argv:
            result = {"ok": True, "version": __version__}
        elif "--analyse-cli" in argv:
            from .core.analysis import analyse_file
            pid, rid, report = analyse_file(_arg(argv, "--analyse-cli"))
            result = {"ok": True, "report_id": rid, "health": report["health"], "counts": report["counts"],
                      "finding_ids": [f["id"] for f in report["findings"]],
                      "bottleneck": report["bottleneck"]["primary"], "summary": report["summary"]}
        elif "--optimise-cli" in argv:
            from .core.analysis import analyse_file
            from .core.optimizer import optimise
            pid, rid, report = analyse_file(_arg(argv, "--optimise-cli"))
            fixes = [f["fix"] for f in report["findings"] if f.get("fix") and f["fix"].get("default")]
            res = optimise(pid, rid, report, fixes, compare_renders="--compare" in argv)
            result = {"ok": True, "before_health": res.get("before_health"), "after_health": res.get("after_health"),
                      "output": res.get("output"), "changes": res.get("changes"),
                      "visual": res.get("visual"), "fixes_applied": [f["kind"] for f in fixes]}
        else:
            result = {"ok": False, "error": "unknown command"}
    except Exception as exc:
        result = {"ok": False, "error": str(exc), "trace": traceback.format_exc()}
    text = json.dumps(result, indent=2)
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    return 0 if result.get("ok") else 1


def wants_cli(argv: list[str]) -> bool:
    return any(a in argv for a in ("--analyse-cli", "--optimise-cli", "--version-cli"))


if __name__ == "__main__":
    sys.exit(run(sys.argv))
