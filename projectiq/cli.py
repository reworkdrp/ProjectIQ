"""Headless mode used by automated tests of the installed application.

ProjectIQ.exe --analyse-cli <project> --out <report.json> [--blender <blender.exe>]
ProjectIQ.exe --optimise-cli <project> --out <result.json> [--blender <blender.exe>]
ProjectIQ.exe --boost-cli <animation.blend> --out <result.json> [--blender <blender.exe>] [--frames-out <folder>]
ProjectIQ.exe --version-cli --out <file>
ProjectIQ.exe --hardware-cli --out <file>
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
        elif "--activate-cli" in argv:
            from .core.licensing import get_license
            ok, text = get_license().activate(_arg(argv, "--activate-cli") or "")
            result = {"ok": ok, "message": text, "plan": get_license().plan}
        elif "--start-trial-cli" in argv:
            from .core.licensing import get_license
            ok = get_license().start_trial()
            result = {"ok": ok, "plan": get_license().plan,
                      **({} if ok else {"error": "The free trial was already used on this PC."})}
        elif "--resolve-task-cli" in argv:
            import os as _os
            from .integrations.resolve import live
            _os.environ[live.HELPER_ENV] = "1"
            task, detail = live.current_task()
            result = {"ok": True, "task": task, "detail": detail}
        elif "--plan-cli" in argv:
            from .core.licensing import get_license
            result = {"ok": True, "plan": get_license().plan}
        elif "--activity-cli" in argv:
            from .core import activity
            result = {"ok": True, "snapshot": activity.scan_open_projects(), "windows": activity.raw_titles()}
        elif "--hardware-cli" in argv:
            from .core.hardware import detect_hardware
            result = {"ok": True, "hardware": detect_hardware()}
        elif "--analyse-cli" in argv:
            from .core.analysis import analyse_file
            from .core.inventory import inventory
            from .core.reporting import report_html
            pid, rid, report = analyse_file(_arg(argv, "--analyse-cli"))
            st = report["stats"]
            html_out = _arg(argv, "--html")
            if html_out:
                from .core.predict import predict_slowdowns, prioritise, render_recommendations
                extras = {"priorities": prioritise(report), "predictions": predict_slowdowns(report),
                          "render_recs": render_recommendations(report)}
                with open(html_out, "w", encoding="utf-8") as fh:
                    from .core.licensing import get_license
                    pro = get_license().has("pro_reports")
                    fh.write(report_html(report, pro=pro, extras=extras if pro else None))
            result = {"ok": True, "report_id": rid, "health": report["health"], "counts": report["counts"],
                      "levels": report["levels"],
                      "finding_levels": {f["id"]: f["level"] for f in report["findings"]},
                      "finding_ids": [f["id"] for f in report["findings"]],
                      "bottleneck": report["bottleneck"]["primary"], "summary": report["summary"],
                      "coverage": report.get("coverage"),
                      "inventory": {s["key"]: s["total"] for s in inventory(report["app"], st)},
                      "totals": st.get("totals"), "world": st.get("world"),
                      "materials": [{k: m.get(k) for k in ("name", "nodes", "images", "groups")}
                                    for m in st.get("materials") or []]}
        elif "--optimise-cli" in argv:
            from .core.analysis import analyse_file
            from .core.optimizer import optimise
            pid, rid, report = analyse_file(_arg(argv, "--optimise-cli"))
            fixes = [f["fix"] for f in report["findings"] if f.get("fix") and f["fix"].get("default")]
            import time as _t
            t0 = _t.time()
            res = optimise(pid, rid, report, fixes, compare_renders="--compare" in argv)
            seconds = round(_t.time() - t0, 1)
            result = {"ok": True, "before_health": res.get("before_health"), "after_health": res.get("after_health"),
                      "output": res.get("output"), "changes": res.get("changes"),
                      "visual": res.get("visual"), "look_check": res.get("look_check"),
                      "fixes_applied": [f["kind"] for f in fixes], "seconds": seconds,
                      "before_png": res.get("before_png"), "after_png": res.get("after_png")}
        elif "--boost-cli" in argv:
            from .core import boost
            blend = _arg(argv, "--boost-cli")
            chk = boost.check(blend)
            run_res = boost.run(blend, _arg(argv, "--frames-out"))
            import os as _os
            files = sorted(_os.listdir(run_res["out_dir"]))
            result = {"ok": True, "check": {k: chk[k] for k in ("score", "level", "points", "keyframes", "frames",
                                                                 "saving", "extra_pass", "preview")},
                      "run": run_res, "files": files}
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
    return any(a in argv for a in ("--analyse-cli", "--optimise-cli", "--boost-cli", "--version-cli", "--hardware-cli",
                                         "--activity-cli", "--activate-cli", "--start-trial-cli", "--plan-cli",
                                         "--resolve-task-cli"))


if __name__ == "__main__":
    sys.exit(run(sys.argv))
