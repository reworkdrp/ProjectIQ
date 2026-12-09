"""Scene Enhance: apply look upgrades to a COPY of a Blender scene and show a before / after render.

Free: one of the one-click looks (Bright & clean, Cinematic, Moody) at the standard strength, or up to two single
enhancements. Pro: any number of enhancements, your own strengths and styles, several variations side by side,
and AI Enhance (the AI looks at your render, chooses and tunes the enhancements, optionally following a direction
you type, e.g. "golden hour, warmer").

Your original scene is never modified: copies go to Documents/ProjectIQ Enhanced/<project>/<time>/.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import tempfile
import time
from pathlib import Path

from .apps import detect_apps
from .licensing import get_license, require
from .paths import integration_script
from .runner import RunError, blender_json

FREE_STRENGTH = 0.6
FREE_MAX_ACTIONS = 2

ACTIONS = {
    "color_management": ("Filmic colour (AgX)", "Real-camera highlight roll-off and contrast instead of 'Standard'"),
    "exposure": ("Auto exposure", "Brightens or darkens the image to a balanced level, measured from your render"),
    "fill_light": ("Soft fill light", "Opens up dark shadows on the side away from your key light"),
    "rim_light": ("Rim light", "A light behind the subject that separates it from the background"),
    "world_light": ("Ambient sky light", "Gentle light from all around, so nothing falls to pure black"),
    "glow": ("Glow / bloom", "Bright areas bleed softly, like a real lens"),
    "vignette": ("Vignette", "Darkens the corners to pull the eye to the centre"),
    "color_grade": ("Colour grade", "A finishing grade: teal & orange, warm, cool or golden"),
    "dof": ("Depth of field", "Focuses on what's at the centre of the frame and softens the rest"),
    "ambient_occlusion": ("Ambient occlusion", "Contact shadows in creases and corners (Eevee)"),
}
GRADE_STYLES = {"teal_orange": "Teal & orange", "warm": "Warm", "cool": "Cool", "golden": "Golden hour",
                "neutral": "Neutral"}

PRESETS = {
    "bright": {"label": "Bright & clean", "desc": "Even, airy light and true colours — product shots, interiors",
               "actions": [{"kind": "color_management", "look": "Base Contrast"}, {"kind": "exposure"},
                           {"kind": "fill_light"}, {"kind": "world_light"}]},
    "cinematic": {"label": "Cinematic", "desc": "Film-like contrast, teal & orange grade, soft glow and vignette",
                  "actions": [{"kind": "color_management", "look": "Medium High Contrast"},
                              {"kind": "color_grade", "style": "teal_orange"}, {"kind": "glow"},
                              {"kind": "vignette"}, {"kind": "dof"}]},
    "moody": {"label": "Moody", "desc": "Darker, cooler and dramatic, with a rim light to carve out the subject",
              "actions": [{"kind": "color_management", "look": "High Contrast"},
                          {"kind": "exposure", "bias": -0.5}, {"kind": "color_grade", "style": "cool"},
                          {"kind": "rim_light"}, {"kind": "vignette", "strength": 0.8}]},
}


def preset_actions(key: str, strength: float = FREE_STRENGTH) -> list[dict]:
    return [{**a, "strength": a.get("strength", strength)} for a in PRESETS[key]["actions"]]


def check_plan(actions: list[dict], preset: str | None) -> None:
    """Free plan: one preset as-is, or up to two single enhancements, at the standard strength."""
    if get_license().has("scene_enhance_pro"):
        return
    if preset in PRESETS and actions == preset_actions(preset):
        return
    if len(actions) > FREE_MAX_ACTIONS or \
            any(abs(float(a.get("strength", FREE_STRENGTH)) - FREE_STRENGTH) > 1e-6 for a in actions):
        require("scene_enhance_pro")


def exposure_delta(mean_luma: float, strength: float, bias: float = 0.0) -> float:
    """Stops to move a render whose mean brightness is mean_luma (0..1, display) towards a balanced 0.42."""
    m = max(0.01, min(0.99, mean_luma))
    stops = math.log2(0.42 / m) * 0.9
    return max(-1.5, min(1.5, stops * strength)) + bias * strength


def _out_folder(src: str) -> Path:
    base = Path.home() / "Documents" / "ProjectIQ Enhanced" / Path(src).stem / time.strftime("%Y-%m-%d %H%M%S")
    base.mkdir(parents=True, exist_ok=True)
    return base


def _blender() -> str:
    exe = detect_apps()["blender"]["path"]
    if not exe or not Path(exe).exists():
        raise RunError("Blender was not found. Set its location in Settings › Connected apps.")
    return exe


def apply(src: str, actions: list[dict], out_blend: str, before_stats: dict | None = None, cancel=None) -> dict:
    """Write an enhanced copy of src. Exposure deltas are filled in from before_stats (mean brightness)."""
    final = []
    for a in actions:
        a = dict(a)
        if a["kind"] == "exposure" and "delta" not in a:
            if not before_stats:
                continue
            a["delta"] = exposure_delta(before_stats.get("mean", 0.42), a.get("strength", FREE_STRENGTH),
                                        a.get("bias", 0.0))
        final.append(a)
    with tempfile.TemporaryDirectory(prefix="piq_enh_") as td:
        plan = os.path.join(td, "plan.json")
        Path(plan).write_text(json.dumps({"output": out_blend, "actions": final}), encoding="utf-8")
        return blender_json(_blender(), src, integration_script("blender", "enhance_blend.py"), extra=[plan],
                            timeout=900, cancel=cancel)


def enhance(src: str, variants: list[dict], progress=None, cancel=None) -> dict:
    """variants: [{"name": "Cinematic", "preset": "cinematic" | None, "actions": [...]}]. More than one variant is
    Pro. Returns {folder, before_png, before_stats, variants: [{name, output, after_png, changes, skipped, stats}]}."""
    from .optimizer import render_original, render_preview
    from .preview import image_stats
    p = progress or (lambda *a: None)
    if not os.path.isfile(src):
        raise RunError(f"File not found: {src}")
    if not variants:
        raise ValueError("Choose at least one enhancement.")
    if len(variants) > 1:
        require("scene_enhance_pro")
    for v in variants:
        check_plan(v["actions"], v.get("preset"))
    folder = _out_folder(src)
    p(5, "Rendering your scene as it is now")
    before = render_original(src, str(folder / "before.png"), cancel)
    if not before:
        raise RunError("The scene has no camera to render from, so there's nothing to compare. Add a camera and "
                       "try again.")
    stats = image_stats(before)
    out = {"folder": str(folder), "before_png": before, "before_stats": stats, "variants": []}
    n = len(variants)
    for i, v in enumerate(variants):
        base = 15 + int(80 * i / n)
        safe = "".join(ch if ch.isalnum() or ch in " _-" else " " for ch in v["name"]).strip() or f"variant {i+1}"
        blend = folder / f"{Path(src).stem} - {safe}.blend"
        p(base, f"Applying “{v['name']}”")
        res = apply(src, v["actions"], str(blend), stats, cancel)
        p(base + int(40 / n), f"Rendering “{v['name']}”")
        after = render_preview(str(blend), str(folder / f"after - {safe}.png"), cancel)
        if not after:
            from .optimizer import LAST_PREVIEW_ERROR
            res.setdefault("skipped", []).append({"kind": "preview", "why": "Blender couldn't render the preview: " +
                                                  (LAST_PREVIEW_ERROR["text"][-1500:] or "no output")})
        out["variants"].append({"name": v["name"], "output": str(blend), "after_png": after,
                                "changes": res.get("changes", []), "skipped": res.get("skipped", []),
                                "stats": image_stats(after) if after else None})
    p(100, "Done")
    return out


def save_copy(variant_output: str, dest_folder: str) -> str:
    dst = Path(dest_folder) / Path(variant_output).name
    i = 2
    while dst.exists():
        dst = Path(dest_folder) / f"{Path(variant_output).stem} {i}.blend"
        i += 1
    shutil.copy2(variant_output, dst)
    return str(dst)


# ------------------------------------------------------------------ Pro: AI Enhance
AI_SYSTEM = """You are a senior lighting artist and colourist reviewing a Blender render.
Choose look enhancements that make the image better while respecting what it already is. Use ONLY these actions:
color_management {look: one of "Base Contrast","Medium Contrast","Medium High Contrast","High Contrast","Punchy"},
exposure {bias: stops added after auto-exposure, -1..1}, fill_light, rim_light, world_light, glow, vignette,
color_grade {style: one of "teal_orange","warm","cool","golden","neutral"}, dof, ambient_occlusion.
Every action takes "strength" 0.1–1.0. Use 2–6 actions. Don't add lights the image doesn't need.
Reply with JSON only: {"summary": "<one sentence on the look>", "actions": [{"kind": ..., "strength": ..., ...}],
"why": ["<one short reason per action>"]}"""


def ai_plan(before_png: str, report: dict | None = None, direction: str = "") -> dict:
    from . import ai
    ai._need("scene_enhance_pro")
    payload = {"direction": direction or "make it look its best", "scene": ai.summarise_for_ai(report) if report else {}}
    text = ai.provider().chat(AI_SYSTEM, [{"role": "user", "content": "Scene (JSON):\n" + ai.fit(payload)}],
                              images=[before_png], max_tokens=900, json_mode=True)
    return parse_ai_plan(text)


def parse_ai_plan(text: str) -> dict:
    s = text.strip()
    if "```" in s:
        s = s.split("```")[1]
        s = s[4:] if s.lower().startswith("json") else s
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end < 0:
        raise RunError("The AI didn't return a plan. Try again.")
    data = json.loads(s[start:end + 1])
    acts = []
    for a in data.get("actions", []):
        k = a.get("kind")
        if k not in ACTIONS:
            continue
        a = {key: val for key, val in a.items() if key in ("kind", "strength", "look", "style", "bias")}
        a["strength"] = max(0.1, min(1.0, float(a.get("strength", 0.6))))
        if k == "color_grade" and a.get("style") not in GRADE_STYLES:
            a["style"] = "neutral"
        if "bias" in a:
            a["bias"] = max(-1.0, min(1.0, float(a["bias"])))
        acts.append(a)
    if not acts:
        raise RunError("The AI's plan had no usable enhancements. Try again or pick them yourself.")
    return {"summary": str(data.get("summary", ""))[:300], "actions": acts[:8],
            "why": [str(w)[:200] for w in data.get("why", [])][:8]}
