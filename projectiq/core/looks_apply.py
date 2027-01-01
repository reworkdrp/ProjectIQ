"""Colour Assistant (Pro): turn chosen looks into finished, graded copies of the project — for every app.

  Blender        <name> - <look>.blend next to the original (compositor grade, exact match to the preview)
  DaVinci Resolve a new timeline "<timeline> - <look>" in the open project with the look's LUT on every clip
                 (Studio); in the free version the look goes into Resolve's LUT browser
  After Effects  <name> - <look>.aep with a "ProjectIQ look" adjustment layer (Lumetri Color) on the main comps,
                 plus the exact .cube LUT
  Unreal         a copy of the level "<Map>_<Look>" with an unbound post-process volume using the look's LUT
Every app also gets the look as a .cube LUT (and Unreal's LUT texture). The original project is never changed.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import looks as L
from .apps import detect_apps
from .licensing import require
from .paths import integration_script
from .runner import RunError, blender_json

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _safe(name: str) -> str:
    return " ".join(re.sub(r"[^\w .-]+", " ", name or "Look", flags=re.UNICODE).split()) or "Look"


def output_folder(src: str) -> Path:
    base = Path(src).parent if not str(src).startswith("resolve://") else Path.home() / "Documents"
    folder = base / "ProjectIQ Looks"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def export_luts(look: dict, folder: str) -> dict:
    """The look as a .cube 3D LUT and an Unreal LUT texture."""
    f = Path(folder)
    f.mkdir(parents=True, exist_ok=True)
    cube = L.write_cube(look, str(f / f"{_safe(look['name'])}.cube"))
    ue = L.write_ue_lut(look, str(f / f"{_safe(look['name'])} (Unreal LUT).png"))
    return {"cube": cube, "unreal_png": ue}


# ------------------------------------------------------------------ Blender
def blender_copies(src: str, chosen: list[dict], cancel=None) -> list[dict]:
    exe = detect_apps()["blender"]["path"]
    folder = output_folder(src)
    plan = []
    for lk in chosen:
        out = folder / f"{Path(src).stem} - {_safe(lk['name'])}.blend"
        i = 2
        while out.exists():
            out = folder / f"{Path(src).stem} - {_safe(lk['name'])} {i}.blend"
            i += 1
        plan.append({**lk, "curves": L.curve_points(lk), "output": str(out)})
    with tempfile.TemporaryDirectory(prefix="piq_look_") as td:
        pf = os.path.join(td, "plan.json")
        Path(pf).write_text(json.dumps({"looks": plan}), encoding="utf-8")
        res = blender_json(exe, src, integration_script("blender", "apply_look.py"), extra=[pf], timeout=1800,
                           cancel=cancel)
    if not res.get("saved"):
        raise RunError("Blender couldn't write the graded copies: " +
                       "; ".join(e.get("error", "") for e in res.get("errors", [])[:3]) or res.get("error", ""))
    out = []
    for s in res["saved"]:
        lk = next(l for l in plan if l["name"] == s["look"])
        luts = export_luts(lk, str(folder))
        note = "" if s.get("match") == "exact" else \
            " (the scene's view Look / gamma can't be reproduced exactly, so the grade is applied to the linear " \
            "image — very close to the preview)"
        out.append({"look": lk["name"], "output": s["output"], "luts": luts, "match": s.get("match"),
                    "note": f"Open {Path(s['output']).name} — the look is in its compositor (node frame "
                            f"“ProjectIQ look”), so every render has it.{note}"})
    return out


# ------------------------------------------------------------------ DaVinci Resolve
def resolve_timelines(chosen: list[dict]) -> list[dict]:
    """A graded timeline per look (Resolve Studio with external scripting). In the free DaVinci Resolve no program
    can reach in from outside, so the looks go into Resolve's own LUT browser instead, ready to drop on clips."""
    from ..integrations.resolve import live
    try:
        return live.ask("looks", {"chosen": chosen}, timeout=900)
    except live.NotConnected:
        return resolve_luts_only(chosen)


def resolve_luts_only(chosen: list[dict]) -> list[dict]:
    from .nodelib import resolve_lut_dir
    folder = output_folder("resolve://")
    out = []
    for lk in chosen:
        luts = export_luts(lk, str(folder))
        where = "in the ProjectIQ Looks folder in your Documents: drag it onto a clip's node on the Color page"
        try:
            d = resolve_lut_dir() / "ProjectIQ"
            d.mkdir(parents=True, exist_ok=True)
            (d / Path(luts["cube"]).name).write_bytes(Path(luts["cube"]).read_bytes())
            where = ("on Resolve's Color page under LUTs › ProjectIQ (right-click the LUT list › Refresh). For the whole "
                     "film: select all clips, right-click one › LUT › ProjectIQ")
        except OSError:
            pass
        out.append({"look": lk["name"], "output": luts["cube"], "luts": luts, "note": f"The look is {where}."})
    return out


def resolve_timelines_here(chosen: list[dict]) -> list[dict]:
    """Runs in the Resolve helper process (live.ask)."""
    from ..integrations.resolve.nodes import graph_of
    from ..integrations.resolve import live
    from .nodelib import resolve_lut_dir
    r = live.connect(retry_after=0)
    if r is None:
        raise live.NotConnected(live.why_not_connected())
    proj = r.GetProjectManager().GetCurrentProject()
    tl = proj.GetCurrentTimeline() if proj else None
    if tl is None:
        raise RunError("Open a timeline in DaVinci Resolve first.")
    lut_dir = resolve_lut_dir() / "ProjectIQ"
    folder = output_folder(f"resolve://{proj.GetName()}")
    out = []
    for lk in chosen:
        luts = export_luts(lk, str(folder))
        target = luts["cube"]
        try:
            lut_dir.mkdir(parents=True, exist_ok=True)
            dst = lut_dir / Path(luts["cube"]).name
            dst.write_bytes(Path(luts["cube"]).read_bytes())
            target = str(dst)
            proj.RefreshLUTList()
        except OSError:
            pass                                  # Resolve also accepts the LUT by its full path
        name = f"{tl.GetName()} - {lk['name']}"
        new = tl.DuplicateTimeline(name)
        if not new:
            raise RunError("Resolve couldn't duplicate the timeline (is it locked or a compound clip?).")
        proj.SetCurrentTimeline(new)
        n = done = 0
        for t in range(1, new.GetTrackCount("video") + 1):
            for item in new.GetItemListInTrack("video", t) or []:
                n += 1
                try:
                    g = graph_of(item)           # Resolve 19 moved SetLUT from the clip to its node graph
                    if g is not None and g.SetLUT(1, target):
                        done += 1
                except Exception:
                    pass
        out.append({"look": lk["name"], "output": f"Timeline “{name}”", "luts": luts,
                    "note": f"New timeline “{name}” in {proj.GetName()}: the look is on node 1 of {done} of {n} "
                            "clips (Color page). Your original timeline is untouched."})
        proj.SetCurrentTimeline(tl)
    return out


# ------------------------------------------------------------------ After Effects
def ae_copies(src: str, chosen: list[dict], comp: str | None = None, timeout: float = 300.0) -> list[dict]:
    from .ae_live import PREF_HINT
    exe = detect_apps()["aftereffects"]["path"]
    if not exe or not Path(exe).exists():
        raise RunError("After Effects wasn't found on this PC. Set its location in Settings › Connected apps.")
    folder = output_folder(src)
    looks = []
    for lk in chosen:
        luts = export_luts(lk, str(folder))
        out = folder / f"{Path(src).stem} - {_safe(lk['name'])}.aep"
        looks.append({"name": lk["name"], "params": L.lumetri_params(lk), "output": str(out), "luts": luts})
    td = Path(tempfile.mkdtemp(prefix="piq_aelook_"))
    res_json = td / "result.json"
    head = ("var PIQ_SRC = " + json.dumps(str(src)) + ";\nvar PIQ_OUT = " + json.dumps(str(res_json)) +
            ";\nvar PIQ_COMP = " + json.dumps(comp) + ";\nvar PIQ_LOOKS = " +
            json.dumps([{k: v for k, v in l.items() if k != "luts"} for l in looks]) + ";\n")
    script = td / "apply_look.jsx"
    script.write_text(head + integration_script("aftereffects", "apply_look.jsx").read_text(encoding="utf-8"),
                      encoding="utf-8")
    from .ae_live import run_script
    run_script(exe, script)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if res_json.exists() and res_json.stat().st_size:
            time.sleep(0.4)
            break
        time.sleep(0.5)
    else:
        raise RunError("After Effects didn't answer. " + PREF_HINT + " Also close any open dialog in After Effects.")
    res = json.loads(res_json.read_text(encoding="utf-8"))
    if res.get("error"):
        raise RunError(res["error"])
    out = []
    for s in res.get("saved", []):
        lk = next(l for l in looks if l["name"] == s["look"])
        out.append({"look": s["look"], "output": s["output"], "luts": lk["luts"],
                    "note": f"{Path(s['output']).name}: a “ProjectIQ look” adjustment layer (Lumetri Color) on "
                            f"{s.get('comps', 1)} comp(s). For an exact match use Effect › Utility › Apply Color "
                            f"LUT with {Path(lk['luts']['cube']).name}."})
    return out


# ------------------------------------------------------------------ Unreal
UE_SCRIPT_PLUGINS = ("PythonScriptPlugin", "EditorScriptingUtilities")


def ensure_ue_plugins(uproject: str, names=UE_SCRIPT_PLUGINS) -> list[str]:
    """Switch on the plugins ProjectIQ's Unreal scripts need, in the project's .uproject (Epic: the Python Editor
    Script Plugin has to be enabled per project). A copy of the original is kept next to it the first time.
    Returns the plugins that were switched on."""
    import shutil
    p = Path(uproject)
    raw = p.read_text(encoding="utf-8-sig")
    desc = json.loads(raw)
    plugins = desc.setdefault("Plugins", [])
    changed = []
    for name in names:
        entry = next((e for e in plugins if e.get("Name") == name), None)
        if entry is None:
            plugins.append({"Name": name, "Enabled": True})
            changed.append(name)
        elif not entry.get("Enabled", False):
            entry["Enabled"] = True
            changed.append(name)
    if changed:
        backup = p.with_name(p.name + ".projectiq-backup")
        if not backup.exists():
            shutil.copy2(p, backup)
        p.write_text(json.dumps(desc, indent="\t"), encoding="utf-8")
    return changed


def unreal_levels(uproject: str, level: str, chosen: list[dict], cancel=None, timeout: int = 1800) -> list[dict]:
    from .apps import unreal_cmd
    exe = unreal_cmd(uproject)
    if not exe:
        raise RunError("The Unreal Editor wasn't found. Set its location in Settings › Connected apps.")
    ensure_ue_plugins(uproject)
    folder = output_folder(uproject)
    items = []
    for lk in chosen:
        luts = export_luts(lk, str(folder))
        items.append({"name": lk["name"], "safe": re.sub(r"[^A-Za-z0-9_]", "_", lk["name"]),
                      "png": luts["unreal_png"], "luts": luts})
    td = Path(tempfile.mkdtemp(prefix="piq_uelook_"))
    plan = td / "plan.json"
    result = td / "result.json"
    plan.write_text(json.dumps({"level": level, "looks": items, "result": str(result)}), encoding="utf-8")
    script = integration_script("unreal", "python/apply_look_ue.py")
    env = dict(os.environ, PIQ_PLAN=str(plan))
    proc = subprocess.Popen([exe, uproject, "-run=pythonscript", f"-script={script}", "-unattended", "-nosplash",
                             "-nullrhi", "-stdout"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env=env, creationflags=_NO_WINDOW)
    t0 = time.time()
    while proc.poll() is None:
        if cancel is not None and cancel.is_set():
            proc.kill()
            raise RunError("Cancelled.")
        if time.time() - t0 > timeout:
            proc.kill()
            raise RunError("The Unreal Editor took too long.")
        time.sleep(0.5)
    if not result.exists():
        raise RunError("The Unreal Editor closed without finishing. Close the project in the Unreal Editor first, "
                       "then try again.")
    res = json.loads(result.read_text(encoding="utf-8"))
    if res.get("error") and not res.get("saved"):
        raise RunError(res["error"])
    out = []
    for s in res.get("saved", []):
        lk = next(i for i in items if i["name"] == s["look"])
        out.append({"look": s["look"], "output": s["level"], "luts": lk["luts"],
                    "note": f"New level {s['level']}: an unbound Post Process Volume uses the look's LUT "
                            f"({s['texture']}). Your original level is untouched."})
    return out


# ------------------------------------------------------------------ entry point
def apply_looks(app: str, path: str, chosen: list[dict], cancel=None, **kw) -> list[dict]:
    """Pro: write each chosen look into a copy of the project (see the module docstring)."""
    require("colour_assistant")
    if not chosen:
        raise RunError("Pick at least one look.")
    if app == "blender":
        return blender_copies(path, chosen, cancel)
    if app == "resolve":
        return resolve_timelines(chosen)
    if app == "aftereffects":
        return ae_copies(path, chosen, kw.get("comp"))
    if app == "unreal":
        if not kw.get("level"):
            raise RunError("Choose the level to grade.")
        return unreal_levels(path, kw["level"], chosen, cancel)
    raise RunError("Unsupported project type.")
