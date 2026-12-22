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


PREVIEW_MAX_PX = 1600      # long edge of the before/after renders
PREVIEW_SAMPLES = 128      # Cycles cap (adaptive + denoised): looks like the final render, finishes quickly
PREVIEW_VERSION = 4        # bump when render_preview.py changes, so cached renders are redone


def render_preview(blend: str, out_png: str, cancel: threading.Event | None = None,
                   max_px: int = PREVIEW_MAX_PX, samples: int = PREVIEW_SAMPLES) -> str | None:
    exe = detect_apps()["blender"]["path"]
    log = ""
    for device in ("auto", "cpu"):       # graphics card first; if it can't render (driver, virtual GPU), the processor
        try:
            log = run_blender(exe, blend, integration_script("blender", "render_preview.py"),
                              [out_png, str(max_px), str(samples), device], timeout=600, cancel=cancel)
        except RunError as exc:
            if cancel is not None and cancel.is_set():
                raise
            log = str(exc)
        if os.path.exists(out_png):
            return out_png
    lines = [ln for ln in log.splitlines() if ln.strip()]
    LAST_PREVIEW_ERROR["text"] = "\n".join(lines[-25:])       # why Blender didn't produce the picture
    return None


LAST_PREVIEW_ERROR = {"text": ""}


def _preview_cache(src: str) -> Path | None:
    """Where the original's render is kept, keyed by the file's size and modified time: optimising the same
    unchanged project again skips that render."""
    try:
        st = os.stat(src)
    except OSError:
        return None
    import hashlib
    key = hashlib.sha1(f"{os.path.normcase(os.path.abspath(src))}|{st.st_size}|{st.st_mtime_ns}|"
                       f"{PREVIEW_VERSION}|{PREVIEW_MAX_PX}|{PREVIEW_SAMPLES}".encode()).hexdigest()[:20]
    from .paths import data_dir
    d = data_dir() / "preview-cache"
    if d.exists():  # keep the cache small: newest 40 renders
        old = sorted(d.glob("*.png"), key=lambda f: f.stat().st_mtime)[:-40]
        for f in old:
            try:
                f.unlink()
            except OSError:
                pass
    return d / f"{key}.png"


def render_original(src: str, out_png: str, cancel: threading.Event | None = None) -> str | None:
    cached = _preview_cache(src)
    if cached and cached.exists() and cached.stat().st_size > 0:
        shutil.copyfile(cached, out_png)
        return out_png
    got = render_preview(src, out_png, cancel)
    if got and cached:
        try:
            cached.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(got, cached)
        except OSError:
            pass
    return got


def render_quick(src: str, out_png: str, cancel: threading.Event | None = None) -> str | None:
    """A small, fast render (960 px, up to 32 denoised samples) for judging colour, kept until the file changes. If
    the full-size preview of this file is already there, that is used instead."""
    full = _preview_cache(src)
    quick = full.with_name(full.stem + "_quick.png") if full else None
    for c in (full, quick):
        if c and c.exists() and c.stat().st_size > 0:
            shutil.copyfile(c, out_png)
            return out_png
    got = render_preview(src, out_png, cancel, max_px=960, samples=32)
    if got and quick:
        try:
            quick.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(got, quick)
        except OSError:
            pass
    return got


class _Bg:
    """Runs fn on a thread; .get() returns its result or re-raises its error."""

    def __init__(self, fn, *args):
        self.res, self.err = None, None
        self.t = threading.Thread(target=self._run, args=(fn, *args), daemon=True)
        self.t.start()

    def _run(self, fn, *args):
        try:
            self.res = fn(*args)
        except BaseException as exc:  # noqa: BLE001 — handed to the caller
            self.err = exc

    def get(self):
        self.t.join()
        if self.err is not None:
            raise self.err
        return self.res


class _Stop:
    """Cancel flag that also trips when the user cancels: lets a failed step stop the helper runs it started."""

    def __init__(self, outer):
        self.outer, self.ev = outer, threading.Event()

    def set(self):
        self.ev.set()

    def is_set(self) -> bool:
        return self.ev.is_set() or (self.outer is not None and self.outer.is_set())


def _parallel_ok() -> bool:
    """Two Blender processes at once (render + apply) need memory; on small PCs they run one after another."""
    try:
        import psutil
        return psutil.virtual_memory().available > 6 * 1024 ** 3
    except Exception:
        return True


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
    elif app == "unreal":
        result = _optimise_unreal(report, folder, fixes, p, cancel)
    else:
        result = _optimise_ae(report, folder, fixes, p, cancel)

    db = get_db()
    after_id = None
    if result.get("output") and app == "blender" and os.path.exists(result["output"]):
        pre = result.pop("_after_analysis", None)
        if pre is not None:
            _, after_id, after = pre
        else:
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
    stop = _Stop(cancel)
    try:
        return _optimise_blender_run(exe, src, folder, out, tex_dir, fixes, p, stop)
    finally:
        stop.set()  # an error part-way through also stops a render still running alongside


def _optimise_blender_run(exe, src, folder, out, tex_dir, fixes, p, cancel) -> dict:
    from .analysis import analyse_file
    par = _parallel_ok()
    p(8, "Rendering the original and applying the optimisations")

    def before_job():
        try:
            return render_original(src, str(folder / "before.png"), cancel)
        except RunError as exc:
            if "Cancelled" in str(exc):
                raise
            return None                                  # no camera / render failed: can't verify the look
    before_bg = _Bg(before_job) if par else None
    before_png = None if par else before_job()
    kept = list(fixes)
    removed: list[dict] = []
    res, visual, after_png, analysis = None, None, None, None
    for attempt in range(5):
        if attempt:
            p(30 + attempt * 10, f"Rebuilding the copy without '{removed[-1]['label']}' to keep the look")
        res = _apply_blender(exe, src, out, tex_dir, kept, cancel)
        if before_bg is not None:
            p(40, "Finishing the render of the original")
            before_png = before_bg.get()
            before_bg = None
        if not before_png:
            break                                        # no camera / preview failed: can't verify
        p(50 + attempt * 10, "Rendering the copy and comparing the look")
        # the copy is analysed while it renders; if the look check sends it back, that analysis is discarded
        ana_bg = _Bg(lambda: analyse_file(res["output"], cancel=cancel)) if par else None
        after_png = render_preview(res["output"], str(folder / "after.png"), cancel)
        visual = compare(before_png, after_png) if after_png else None
        if ana_bg is not None:
            try:
                analysis = ana_bg.get()
            except Exception as exc:  # noqa: BLE001 — the copy is analysed again afterwards
                if cancel is not None and cancel.is_set():
                    raise RunError("Cancelled.") from exc
                analysis = None
        if visual is None or look_ok(visual):
            break
        analysis = None
        drop = _riskiest(kept)
        if drop is None:
            break                                        # only look-neutral fixes left
        removed.append(drop)
        kept = [f for f in kept if f is not drop]
        if not kept:
            break
    if not kept:
        # every change altered the look: hand back an untouched copy rather than a different-looking scene
        analysis = None
        res = _apply_blender(exe, src, out, tex_dir, [], cancel)
        visual = None
        if before_png:
            after_png = render_preview(res["output"], str(folder / "after.png"), cancel)
            visual = compare(before_png, after_png) if after_png else None
    result = {"output": res["output"], "changes": res.get("changes", []), "kind": "blend"}
    if analysis is not None:
        result["_after_analysis"] = analysis
    if before_png and after_png:
        result["before_png"], result["after_png"] = before_png, after_png
    if visual:
        result["visual"] = visual
    elif LAST_PREVIEW_ERROR["text"]:
        result["preview_error"] = LAST_PREVIEW_ERROR["text"][-1500:]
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
        from .ae_live import run_script
        run_script(ae, script)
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


# ------------------------------------------------------------------ Unreal Engine
def unreal_open(uproject: str) -> bool:
    """True while the Unreal Editor has this project open (its settings and caches must not change underneath it)."""
    try:
        import psutil
    except Exception:
        return False
    want = os.path.normcase(os.path.abspath(uproject))
    for pr in psutil.process_iter(["name"]):
        try:
            if (pr.info.get("name") or "").lower() not in ("unrealeditor.exe", "unrealeditor"):
                continue
            if any(os.path.normcase(os.path.abspath(a)) == want for a in pr.cmdline()[1:]
                   if a.lower().endswith(".uproject")):
                return True
        except Exception:
            continue
    return False


def set_ini_values(ini: Path, section: str, values: dict) -> list[dict]:
    """Set key=value inside [section] of an Unreal .ini, keeping everything else (comments, order, other sections)
    exactly as it was. Returns the changes."""
    text = ini.read_text(encoding="utf-8-sig") if ini.exists() else ""
    lines = text.splitlines()
    changes = []
    start = next((i for i, l in enumerate(lines) if l.strip() == f"[{section}]"), None)
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{section}]")
        start = len(lines) - 1
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip().startswith("[")), len(lines))
    for key, val in values.items():
        hit = None
        for i in range(start + 1, end):
            k = lines[i].split("=", 1)[0].strip().lstrip("+-.!")
            if "=" in lines[i] and k == key and not lines[i].strip().startswith(";"):
                hit = i
        if hit is not None:
            old = lines[hit].split("=", 1)[1].strip()
            if old != str(val):
                lines[hit] = f"{key}={val}"
                changes.append({"action": "setting", "target": key, "before": old, "after": str(val)})
        else:
            ins = end
            while ins > start + 1 and not lines[ins - 1].strip():
                ins -= 1
            lines.insert(ins, f"{key}={val}")
            end += 1
            changes.append({"action": "setting", "target": key, "before": "default", "after": str(val)})
    ini.parent.mkdir(parents=True, exist_ok=True)
    ini.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return changes


def _optimise_unreal(report: dict, folder: Path, fixes: list[dict], p: Progress, cancel) -> dict:
    """Unreal projects are too big to copy, so changes go into the project itself with a full backup of its
    Config folder (Undo puts it back). Caches that get deleted are rebuilt by the editor; raw source files are
    moved, never deleted."""
    up = Path(report["path"])
    root = up.parent
    if unreal_open(str(up)):
        raise RunError("Close the project in the Unreal Editor first — it would overwrite these changes when it "
                       "saves its settings.")
    backup = folder / "Config backup"
    if (root / "Config").is_dir():
        shutil.copytree(root / "Config", backup, dirs_exist_ok=True)
    changes: list[dict] = [{"action": "backup", "target": "Config", "before": "", "after": str(backup)}]
    cvars = {}
    for fx in fixes:
        if fx.get("kind") == "ue_cvars":
            cvars.update((fx.get("params") or {}).get("cvars") or {})
    if cvars:
        p(20, "Updating rendering settings")
        changes += set_ini_values(root / "Config" / "DefaultEngine.ini", "/Script/Engine.RendererSettings", cvars)
    for fx in fixes:
        if cancel is not None and cancel.is_set():
            raise RunError("Cancelled.")
        if fx.get("kind") == "ue_clean":
            p(45, "Clearing regenerable caches")
            for rel in (fx.get("params") or {}).get("dirs", []):
                d = (root / rel).resolve()
                if root.resolve() not in d.parents or not d.is_dir():
                    continue
                size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
                shutil.rmtree(d, ignore_errors=True)
                changes.append({"action": "clean", "target": rel, "before": f"{size / 1024 ** 3:.2f} GB",
                                "after": "removed (rebuilt by the editor)"})
        elif fx.get("kind") == "ue_move_raw":
            p(70, "Moving raw source files out of Content")
            dest_root = root / "SourceArt"
            for rel in (fx.get("params") or {}).get("files", []):
                srcf = root / "Content" / rel
                if not srcf.is_file():
                    continue
                dst = dest_root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(srcf), str(dst))
                changes.append({"action": "move", "target": rel, "before": "Content", "after": str(dst)})
    (folder / "undo_unreal.json").write_text(json.dumps({"project": str(up), "config_backup": str(backup),
                                                         "moved": [c["after"] for c in changes
                                                                   if c["action"] == "move"]}), encoding="utf-8")
    return {"output": str(up), "changes": changes, "kind": "unreal", "undo": str(folder / "undo_unreal.json")}


def undo_unreal(undo_file: str) -> int:
    """Put an Unreal project's Config back as it was and move raw files back into Content."""
    d = json.loads(Path(undo_file).read_text(encoding="utf-8"))
    root = Path(d["project"]).parent
    if unreal_open(d["project"]):
        raise RunError("Close the project in the Unreal Editor first.")
    n = 0
    if Path(d["config_backup"]).is_dir():
        shutil.copytree(d["config_backup"], root / "Config", dirs_exist_ok=True)
        n += 1
    for moved in d.get("moved", []):
        m = Path(moved)
        try:
            rel = m.relative_to(root / "SourceArt")
        except ValueError:
            continue
        if m.exists():
            (root / "Content" / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(m), str(root / "Content" / rel))
            n += 1
    return n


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
