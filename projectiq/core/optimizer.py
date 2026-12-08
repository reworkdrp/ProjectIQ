"""Fix / Smart Optimizer.

Golden rule: the original project is NEVER modified. Every change lands in a new copy under
Documents/ProjectIQ Optimised/<project>/<timestamp>/, with a JSON + HTML change log.
"""
from __future__ import annotations

import html
import json
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

from .apps import detect_apps
from .db import get_db
from .licensing import require
from .paths import integration_script, optimised_dir
from .preview import compare
from .runner import RunError, blender_json, ffmpeg_exe, run_blender, run_hidden

Progress = Callable[[int, str], None]
PRO_ONLY_KINDS = {"make_proxies", "ae_proxy_heavy"}   # proxy optimisation is Smart Optimizer (Pro)
FREE_MAX_FIXES = 2                                     # the free Fix workspace applies up to two fixes per copy


def _out_folder(src: str) -> Path:
    stem = Path(src.replace("resolve://", "")).stem
    folder = optimised_dir() / stem / time.strftime("%Y-%m-%d %H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def render_preview(blend: str, out_png: str, cancel: threading.Event | None = None) -> str | None:
    exe = detect_apps()["blender"]["path"]
    run_blender(exe, blend, integration_script("blender", "render_preview.py"), [out_png],
                timeout=1200, cancel=cancel)
    return out_png if os.path.exists(out_png) else None


def optimise(project_id: int, before_report_id: int, report: dict, fixes: list[dict],
             compare_renders: bool = False, progress: Progress | None = None,
             cancel: threading.Event | None = None) -> dict:
    p = progress or (lambda *_: None)
    if len(fixes) > FREE_MAX_FIXES or any(f.get("kind") in PRO_ONLY_KINDS for f in fixes):
        require("smart_optimizer")      # 3+ fixes at once / proxies are Smart Optimizer (Pro)
    app = report["app"]
    src = report["path"]
    folder = _out_folder(src)
    if app == "blender":
        result = _optimise_blender(src, folder, fixes, compare_renders, p, cancel)
    elif app == "resolve":
        result = _optimise_resolve(report, folder, fixes, p, cancel)
    else:
        result = _optimise_ae(report, folder, fixes, p, cancel)

    db = get_db()
    after_id = None
    if result.get("output") and app == "blender" and os.path.exists(result["output"]):
        p(88, "Re-analysing the optimised copy")
        from .analysis import analyse_file
        _, after_id, after = analyse_file(result["output"], cancel=cancel)
        result["after_health"] = after["health"]
        result["after_memory_gb"] = after["bottleneck"].get("memory_estimate_gb")
        result["after_tris"] = after["stats"]["totals"]["tris_evaluated"]
    result["before_health"] = report["health"]
    result["before_memory_gb"] = report["bottleneck"].get("memory_estimate_gb")
    if app == "blender":
        result["before_tris"] = report["stats"]["totals"]["tris_evaluated"]
    _write_changelog(folder, src, result)
    db.save_optimisation(project_id, src, result.get("output") or str(folder), before_report_id, after_id,
                         result.get("changes", []))
    result["folder"] = str(folder)
    result["before_report_id"] = before_report_id
    result["after_report_id"] = after_id
    p(100, "Done")
    return result


def default_fixes(report: dict) -> list[dict]:
    """The recommended (pre-selected) fixes of a report, de-duplicated — used by batch optimisation."""
    seen, out = set(), []
    for f in report.get("findings", []):
        fx = f.get("fix")
        if fx and fx.get("default") and (fx["kind"], fx["label"]) not in seen:
            seen.add((fx["kind"], fx["label"]))
            out.append(fx)
    return out


def batch_optimise(items: list[tuple[int, int]], progress: Progress | None = None,
                   cancel: threading.Event | None = None) -> list[dict]:
    """items: [(project_id, report_id)]. Applies each project's recommended fixes to a new copy, one after another.
    A failure in one project is recorded and the batch continues. Originals are never modified."""
    p = progress or (lambda *_: None)
    require("batch_optimise")
    db = get_db()
    results = []
    n = max(1, len(items))
    for i, (pid, rid) in enumerate(items):
        if cancel is not None and cancel.is_set():
            break
        rep = db.report_data(rid)
        name = Path(rep["path"].replace("resolve://", "")).name if rep else f"report {rid}"
        base = int(i * 100 / n)

        def sub(v, m, base=base, name=name):
            p(base + int(v / n), f"{name}: {m}")
        entry = {"project": name, "report_id": rid, "ok": False}
        try:
            if not rep:
                raise RunError("The analysis for this project no longer exists.")
            fixes = default_fixes(rep)
            if not fixes:
                entry.update(ok=True, skipped=True, note="No recommended fixes", changes=0)
            else:
                res = optimise(pid, rid, rep, fixes, compare_renders=False, progress=sub, cancel=cancel)
                entry.update(ok=True, output=res.get("output"), changes=len(res.get("changes", [])),
                             before_health=res.get("before_health"), after_health=res.get("after_health"),
                             after_report_id=res.get("after_report_id"))
        except Exception as exc:  # keep going with the next project
            entry["error"] = str(exc).split("\n")[0]
        results.append(entry)
    p(100, "Batch finished")
    return results


# ------------------------------------------------------------------ Blender
# Fixes that cannot change what a render looks like
LOOK_SAFE = {"purge_unused", "link_duplicates", "viewport_subdiv"}
# If the look changes, these are taken out first (most visible first)
RISK_ORDER = ["decimate", "cap_subdivision", "downscale_textures", "volume_step", "render_settings"]
LOOK_MIN_SIMILARITY = 0.97
LOOK_MAX_CHANGED = 0.05


def look_ok(visual: dict | None) -> bool:
    return bool(visual) and visual["similarity"] >= LOOK_MIN_SIMILARITY and \
        visual["changed_pixels"] <= LOOK_MAX_CHANGED


def _riskiest(fixes: list[dict]) -> dict | None:
    risky = [f for f in fixes if f["kind"] not in LOOK_SAFE]
    if not risky:
        return None
    rank = {k: i for i, k in enumerate(RISK_ORDER)}
    return min(risky, key=lambda f: rank.get(f["kind"], -1))


def _apply_blender(exe: str, src: str, out: Path, tex_dir: Path, fixes: list[dict], cancel) -> dict:
    if tex_dir.exists():
        shutil.rmtree(tex_dir, ignore_errors=True)
    plan = {"output": str(out), "texture_dir": str(tex_dir),
            "actions": [{"kind": f["kind"], **(f.get("params") or {})} for f in fixes]}
    with tempfile.TemporaryDirectory(prefix="piq_opt_") as td:
        plan_path = os.path.join(td, "plan.json")
        Path(plan_path).write_text(json.dumps(plan), encoding="utf-8")
        return blender_json(exe, src, integration_script("blender", "optimise_blend.py"), extra=[plan_path],
                            timeout=1800, cancel=cancel)


def _optimise_blender(src: str, folder: Path, fixes: list[dict], compare_renders: bool, p: Progress,
                      cancel) -> dict:
    """Apply the fixes to a copy, then prove the copy still looks the same: a quick render of the original and of
    the copy are compared, and while they differ the most visible change is taken out and the copy rebuilt."""
    exe = detect_apps()["blender"]["path"]
    if not exe or not Path(exe).exists():
        raise RunError("Blender was not found. Set its location in Settings › Connected apps, then try again.")
    out = folder / (Path(src).stem + "_optimised.blend")
    tex_dir = folder / "textures"
    p(8, "Rendering a preview of the original (look check)")
    before_png = None
    try:
        before_png = render_preview(src, str(folder / "before.png"), cancel)
    except RunError as exc:
        if "Cancelled" in str(exc):
            raise
    kept = list(fixes)
    removed: list[dict] = []
    res, visual, after_png = None, None, None
    for attempt in range(5):
        p(30 + attempt * 10, "Applying the optimisations to a copy" if attempt == 0 else
          f"Rebuilding the copy without '{removed[-1]['label']}' to keep the look")
        res = _apply_blender(exe, src, out, tex_dir, kept, cancel)
        if not before_png:
            break                                    # no camera / preview failed: can't verify
        p(50 + attempt * 10, "Rendering the copy and comparing the look")
        after_png = render_preview(res["output"], str(folder / "after.png"), cancel)
        visual = compare(before_png, after_png) if after_png else None
        if visual is None or look_ok(visual):
            break
        drop = _riskiest(kept)
        if drop is None:
            break                                    # only look-neutral fixes left
        removed.append(drop)
        kept = [f for f in kept if f is not drop]
        if not kept:
            break
    if not kept:
        # every change altered the look: hand back an untouched copy rather than a different-looking scene
        res = _apply_blender(exe, src, out, tex_dir, [], cancel)
        visual = None
        if before_png:
            after_png = render_preview(res["output"], str(folder / "after.png"), cancel)
            visual = compare(before_png, after_png) if after_png else None
    result = {"output": res["output"], "changes": res.get("changes", []), "kind": "blend"}
    if before_png and after_png:
        result["before_png"], result["after_png"] = before_png, after_png
    if visual:
        result["visual"] = visual
    result["look_check"] = {
        "status": "unverified" if not before_png else ("passed" if look_ok(visual) else "changed"),
        "removed": [f.get("label", f["kind"]) for f in removed],
        "note": "" if before_png else "The scene has no camera to render from, so the look couldn't be checked.",
    }
    for f in removed:
        result["changes"].append({"action": "kept_original", "target": f.get("label", f["kind"]),
                                  "before": "", "after": "Not applied: it changed how the scene looks"})
    return result


# ------------------------------------------------------------------ Resolve
PROXY_ARGS = {
    "prores_proxy": ["-c:v", "prores_ks", "-profile:v", "0", "-pix_fmt", "yuv422p10le"],
    "dnxhr_lb": ["-c:v", "dnxhd", "-profile:v", "dnxhr_lb", "-pix_fmt", "yuv422p"],
}
DECODABLE = {".mp4", ".mov", ".mkv", ".m4v", ".avi", ".mts", ".mxf", ".webm"}


def _make_proxies(files: list[str], dest: Path, codec: str, max_h: int, p: Progress, cancel,
                  start: int = 10, span: int = 70) -> list[dict]:
    ff = ffmpeg_exe()
    if not ff:
        raise RunError("The bundled video encoder (ffmpeg) is missing.")
    dest.mkdir(parents=True, exist_ok=True)
    changes = []
    todo = [f for f in files if Path(f).suffix.lower() in DECODABLE and os.path.exists(f)]
    for i, f in enumerate(todo):
        if cancel is not None and cancel.is_set():
            raise RunError("Cancelled.")
        p(start + int(span * i / max(1, len(todo))), f"Creating proxy {i + 1}/{len(todo)}: {Path(f).name}")
        out = dest / (Path(f).stem + ".mov")
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", f,
               "-vf", f"scale=-2:'min({max_h},ih)'", *PROXY_ARGS[codec],
               "-c:a", "pcm_s16le", "-map", "0:v:0", "-map", "0:a?", str(out)]
        rc = run_hidden(cmd, timeout=7200, cancel=cancel)
        changes.append({"action": "proxy", "target": Path(f).name,
                        "before": Path(f).suffix.upper().strip("."), "after": f"{out.name} ({codec})",
                        **({} if rc == 0 else {"error": "ffmpeg could not convert this file"})})
    if not todo:
        changes.append({"action": "proxy", "target": "media", "before": "", "after":
                        "No offline-decodable source files were found (media may be RAW, offline or on another drive)."})
    skipped = [f for f in files if f not in todo]
    if skipped:
        changes.append({"action": "proxy", "target": f"{len(skipped)} file(s)", "before": "skipped",
                        "after": "RAW or offline media — use Resolve's own Generate Optimized Media"})
    return changes


RESOLVE_GUIDE = {
    "smart_cache": ("Enable Smart render cache",
                    "Playback › Render Cache › Smart. In Project Settings › Master Settings › Optimized Media "
                    "and Render Cache, choose ProRes 422 or DNxHR SQ and put the cache on your fastest SSD."),
    "node_cache_nr": ("Cache noise-reduction nodes",
                      "In the Color page, right-click the node that contains Noise Reduction › Node Cache › On. "
                      "The grade looks identical; it is simply rendered once."),
    "proxies": ("Link the generated proxies",
                "In the Media Pool, select the original clips › right-click › Link Proxy Media… and choose the "
                "Proxy folder created by ProjectIQ. Enable Playback › Proxy Handling › Prefer Proxies."),
    "timeline_res": ("Edit on a lighter timeline",
                     "Optionally set Playback › Timeline Proxy Resolution › Half while editing."),
}


def _optimise_resolve(report: dict, folder: Path, fixes: list[dict], p: Progress, cancel) -> dict:
    changes: list[dict] = []
    steps = []
    kinds = {f["kind"] for f in fixes}
    if "make_proxies" in kinds:
        params = next(f for f in fixes if f["kind"] == "make_proxies").get("params", {})
        media = report["stats"].get("media_files", [])
        changes += _make_proxies(media, folder / "Proxy", params.get("codec", "prores_proxy"),
                                 int(params.get("max_height", 1080)), p, cancel)
        steps.append(RESOLVE_GUIDE["proxies"])
    for f in fixes:
        if f["kind"] == "resolve_checklist":
            for item in f.get("params", {}).get("items", []):
                if item in RESOLVE_GUIDE and RESOLVE_GUIDE[item] not in steps:
                    steps.append(RESOLVE_GUIDE[item])
    steps.append(RESOLVE_GUIDE["timeline_res"])
    for title, body in steps:
        changes.append({"action": "guide", "target": title, "before": "", "after": body})
    return {"output": str(folder), "changes": changes, "kind": "folder"}


# ------------------------------------------------------------------ After Effects
AE_JSX = r"""
(function () {
  var src = new File(%(src)s); var dst = new File(%(dst)s);
  app.beginSuppressDialogs();
  app.open(src);
  app.project.save(dst);               // work on the COPY from here on
  var proxies = %(proxies)s;
  for (var i = 1; i <= app.project.numItems; i++) {
    var it = app.project.item(i);
    if (it instanceof FootageItem && it.file) {
      var p = proxies[it.file.fsName];
      if (p) { try { it.setProxy(new File(p)); it.useProxy = true; } catch (e) {} }
    }
  }
  %(purge)s
  app.project.save(dst);
  app.endSuppressDialogs(false);
  var log = new File(%(done)s); log.open("w"); log.write("ok"); log.close();
})();
"""


def _optimise_ae(report: dict, folder: Path, fixes: list[dict], p: Progress, cancel) -> dict:
    src = report["path"]
    footage = report["stats"].get("footage", [])
    heavy = [f for f in footage if Path(f).suffix.lower() in DECODABLE]
    changes = _make_proxies(heavy, folder / "Proxies", "prores_proxy", 1080, p, cancel, 10, 55)
    proxies = {f: str(folder / "Proxies" / (Path(f).stem + ".mov")) for f in heavy
               if (folder / "Proxies" / (Path(f).stem + ".mov")).exists()}
    dst = folder / (Path(src).stem + "_optimised" + (".aepx" if src.lower().endswith(".aepx") else ".aep"))
    done = folder / "ae_done.txt"
    jsx = AE_JSX % {"src": json.dumps(src), "dst": json.dumps(str(dst)), "proxies": json.dumps(proxies),
                    "purge": "app.project.removeUnusedFootage();", "done": json.dumps(str(done))}
    script = folder / "ProjectIQ_apply.jsx"
    script.write_text(jsx, encoding="utf-8")
    ae = detect_apps()["aftereffects"]["path"]
    if ae:
        p(70, "Applying changes to a copy in After Effects")
        import subprocess
        subprocess.Popen([ae, "-r", str(script)], creationflags=0x08000000 if os.name == "nt" else 0)
        for _ in range(600):
            if done.exists():
                break
            if cancel is not None and cancel.is_set():
                raise RunError("Cancelled.")
            time.sleep(1)
        if done.exists():
            changes.append({"action": "copy", "target": dst.name, "before": Path(src).name,
                            "after": "Optimised copy with proxies attached and unused footage removed"})
            done.unlink(missing_ok=True)
            return {"output": str(dst), "changes": changes, "kind": "aep"}
        changes.append({"action": "copy", "target": "After Effects", "before": "",
                        "after": "After Effects didn't confirm in time. Run ProjectIQ_apply.jsx from "
                                 "File › Scripts › Run Script File to finish."})
    else:
        changes.append({"action": "copy", "target": "ProjectIQ_apply.jsx", "before": "",
                        "after": "After Effects wasn't found. Open it and run this script (File › Scripts › Run "
                                 "Script File) to create the optimised copy."})
    for t in ("Pre-render heavy effect layers: Composition › Pre-render, then replace with the render.",
              "Enable Disk Cache on an SSD: Edit › Preferences › Media & Disk Cache.",
              "Preview at Half or Quarter resolution with Adaptive Resolution enabled."):
        changes.append({"action": "guide", "target": "Recommendation", "before": "", "after": t})
    return {"output": str(folder), "changes": changes, "kind": "folder"}


# ------------------------------------------------------------------ change log
def _write_changelog(folder: Path, src: str, result: dict) -> None:
    (folder / "ProjectIQ changes.json").write_text(json.dumps({"source": src, **result}, indent=2),
                                                    encoding="utf-8")
    rows = "".join(
        f"<tr><td>{html.escape(str(c.get('action', '')))}</td><td>{html.escape(str(c.get('target', '')))}</td>"
        f"<td>{html.escape(str(c.get('before', '')))}</td><td>{html.escape(str(c.get('after', '')))}"
        f"{'<br><b>Error:</b> ' + html.escape(c['error']) if c.get('error') else ''}</td></tr>"
        for c in result.get("changes", []))
    doc = f"""<!doctype html><meta charset="utf-8"><title>ProjectIQ — optimisation log</title>
<style>body{{font:14px Segoe UI,sans-serif;background:#111214;color:#e7e7ea;padding:32px}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #2a2b30;padding:8px;text-align:left;vertical-align:top}}
th{{color:#8d8f99;font-weight:500}}h1{{font-weight:600}}</style>
<h1>Optimisation log</h1><p>Source (unchanged): {html.escape(src)}<br>Output: {html.escape(str(result.get('output')))}</p>
<table><tr><th>Action</th><th>Target</th><th>Before</th><th>After</th></tr>{rows}</table>"""
    (folder / "ProjectIQ changes.html").write_text(doc, encoding="utf-8")


def restore_note() -> str:
    return ("Your original project was never modified. To undo, simply keep using the original file — "
            "or delete the optimised folder.")


def remove_optimised(folder: str) -> None:
    f = Path(folder)
    if optimised_dir() in f.parents:
        shutil.rmtree(f, ignore_errors=True)
