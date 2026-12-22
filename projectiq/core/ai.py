"""AI provider layer used by Advanced AI Analysis, AI Scene Doctor Pro and the AI Workflow Assistant.

Provider
  * ProjectIQ AI (LocalProvider): an open model running on this computer through llama.cpp (see localai.py).
    No key, no account, no server, and projects never leave the PC. The older online providers below are kept
    only so their code paths stay importable; the app never selects them and never asks anyone for a key.

Privacy: this module never sends anything by itself. The UI asks for consent (showing exactly what will be
sent) before each request unless the user has chosen otherwise in Settings › AI.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import ssl
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .licensing import require
from .db import get_db

PROVIDERS = {
    "anthropic": {"label": "Anthropic Claude", "default_model": "claude-sonnet-5-5", "key_setting": "ai.anthropic_key",
                  "key_hint": "sk-ant-…", "own_key": True},
    "openai": {"label": "OpenAI", "default_model": "gpt-5.5", "key_setting": "ai.openai_key",
               "key_hint": "sk-…", "own_key": True},
    "cloud": {"label": "ProjectIQ Cloud (coming later)", "default_model": "", "key_setting": "",
              "key_hint": "", "own_key": False},
    "local": {"label": "ProjectIQ AI (on this computer)", "default_model": "qwen3-vl-4b", "key_setting": "",
              "key_hint": "", "own_key": False},
}
DEFAULT_PROVIDER = "local"
DEFAULT_MODEL = PROVIDERS["anthropic"]["default_model"]
MAX_JSON = 16000          # project data per request, sized for the local model's 16k-token reading window

# ------------------------------------------------------------------ prompts
SCENE_DOCTOR = (
    "You are ProjectIQ Scene Doctor, a senior lighting, look-development and compositing supervisor. You receive a "
    "technical project report from Blender, DaVinci Resolve or After Effects, measured image statistics and (if "
    "provided) a rendered image. Assess lighting balance, exposure, contrast, colour grading and colour casts, "
    "composition and camera framing, material appearance, atmosphere and depth, shadows, visual balance and overall "
    "coherence. Preserve the artist's intent; never suggest changing subject matter or style unless asked. Use the "
    "measured statistics as ground truth for exposure and clipping. Structure the answer in Markdown:\n"
    "## What works\n## Priority improvements\nA numbered list, most important first. For each: the issue → why it "
    "matters → exact steps in the host application (use real UI names).\n## Materials & atmosphere\n"
    "## Quick wins\nBe concrete, never vague ('make it better' is not allowed). Give numbers the artist can type in "
    "(e.g. 'raise the key light from 800 W to 1200 W', 'Filmic → AgX, Look: Medium High Contrast'). If no image is "
    "attached, say your critique is based on the measurements and project data only.")
SCENE_COMPARE = (
    "You are ProjectIQ Scene Doctor. You receive two renders of the same scene: BEFORE (first image) and AFTER "
    "(second image), with measured statistics for both. Explain in Markdown what improved, what got worse, and the "
    "next three concrete steps. Use the measurements as ground truth for exposure, contrast and clipping.")
DEEP_ANALYSIS = (
    "You are ProjectIQ's senior technical director for Blender, DaVinci Resolve and After Effects. You receive a "
    "project analysis report (measured data, estimates clearly marked), the user's hardware profile, the predicted "
    "slowdown risks and a hardware-prioritised list of findings. Write a deep analysis in Markdown:\n"
    "## Summary\nTwo or three sentences on the project's health and the single biggest limiter.\n"
    "## Bottlenecks and why they happen\nFor each real bottleneck: cause → mechanism (what the software actually "
    "does) → evidence from the report.\n## Prioritised plan for this hardware\nNumbered steps, most impact first, "
    "each with the expected effect and exact steps in the host app.\n## Predicted slowdowns\nWhen and where the user "
    "will feel them (viewport, render, playback, export).\n## Keep as is\nExpensive features that look intentional "
    "and are worth keeping.\n## What ProjectIQ can do for you\nWhich of these issues the Fix or Smart Optimizer "
    "workspaces can apply automatically to a safe copy.\nNever invent numbers that are not in the report; say "
    "'estimate' when you use estimates. Refer to settings by their exact names in the user's application version.")
GROUNDING = (" Ground rules: only state facts that are in the data you were given, and never claim something is "
             "missing just because a field is absent or empty. For Blender, 'camera_status' is the authority on "
             "cameras — if it says a camera exists, it exists. Only talk about the application named in 'app'.")
SCENE_DOCTOR += GROUNDING
DEEP_ANALYSIS += GROUNDING


class AIError(RuntimeError):
    pass


def _ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except Exception:
        pass
    return ctx


RETRY_CODES = {408, 409, 425, 429, 500, 502, 503, 504, 529}


def _post(url: str, headers: dict, body: dict, timeout: int = 180, retries: int = 2) -> dict:
    """POST with automatic retries for temporary problems (rate limits, overloaded or restarting servers)."""
    import time as _t
    for attempt in range(retries + 1):
        try:
            return _post_once(url, headers, body, timeout)
        except _Retryable as e:
            if attempt == retries:
                raise AIError(str(e)) from e
            _t.sleep(min(20.0, e.wait or 2.0 * (attempt + 1) ** 2))
    raise AIError("The AI service didn't answer.")


class _Retryable(Exception):
    def __init__(self, msg, wait=None):
        super().__init__(msg)
        self.wait = wait


def _post_once(url: str, headers: dict, body: dict, timeout: int) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={**headers, "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="ignore")
        try:
            detail = json.loads(detail).get("error", {}).get("message", detail)
        except Exception:
            pass
        if e.code in (401, 403):
            raise AIError("The AI service rejected the API key. Check it in Settings › AI.") from e
        if e.code == 400 and "credit" in str(detail).lower():
            raise AIError("Your AI account is out of credit. Add credit with your AI provider, then try again.") from e
        if e.code == 404 and "model" in str(detail).lower():
            raise AIError("The AI model set in Settings › AI isn't available on your account. Choose another model "
                          "or reset it to the default.") from e
        if e.code in RETRY_CODES:
            try:
                wait = float(e.headers.get("retry-after") or 0) or None
            except (TypeError, ValueError):
                wait = None
            msg = ("The AI service is busy or rate-limiting this key (or its credit ran out). Try again shortly."
                   if e.code == 429 else f"The AI service is temporarily unavailable ({e.code}). Try again shortly.")
            raise _Retryable(msg, wait) from e
        raise AIError(f"The AI service returned an error ({e.code}): {str(detail)[:300]}") from e
    except TimeoutError as e:
        raise _Retryable("The AI service took too long to answer. Try again.") from e
    except (urllib.error.URLError, OSError) as e:
        raise AIError(f"Couldn't reach the AI service. Check your internet connection. ({e})") from e


def _image_b64(path: str) -> tuple[str, str]:
    p = Path(path)
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    if mime not in ("image/png", "image/jpeg", "image/webp", "image/gif"):
        # convert anything else (tif, bmp, exr previews…) to PNG
        from PIL import Image
        import io
        buf = io.BytesIO()
        Image.open(p).convert("RGB").save(buf, "PNG")
        return "image/png", base64.b64encode(buf.getvalue()).decode()
    return mime, base64.b64encode(p.read_bytes()).decode()


class Provider:
    key_name = ""

    def __init__(self):
        db = get_db()
        info = PROVIDERS[self.key_name]
        self.label = info["label"]
        legacy = db.get_setting("ai.model") if self.key_name == "anthropic" else None   # v1.x setting
        self.model = db.get_setting(f"ai.model.{self.key_name}") or legacy or info["default_model"]
        self.key = ""
        if info["key_setting"]:
            from .credentials import get_secret
            self.key = get_secret(db, info["key_setting"])

    def available(self) -> bool:
        return bool(self.key)

    def unavailable_reason(self) -> str:
        return "" if self.available() else not_connected_text()

    def chat(self, system: str, messages: list[dict], images: list[str] | None = None,
             max_tokens: int = 2000) -> str:
        """messages: [{"role": "user"|"assistant", "content": str}]. images attach to the last user message."""
        raise NotImplementedError

    def build_request(self, system, messages, images, max_tokens) -> tuple[str, dict, dict]:
        raise NotImplementedError


class AnthropicProvider(Provider):
    key_name = "anthropic"

    def build_request(self, system, messages, images, max_tokens):
        msgs = []
        for i, m in enumerate(messages):
            content: list[dict] = []
            if images and i == len(messages) - 1 and m["role"] == "user":
                for img in images:
                    mime, data = _image_b64(img)
                    content.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}})
            content.append({"type": "text", "text": m["content"]})
            msgs.append({"role": m["role"], "content": content})
        body = {"model": self.model, "max_tokens": max_tokens, "system": system, "messages": msgs}
        headers = {"x-api-key": self.key, "anthropic-version": "2023-06-01"}
        return "https://api.anthropic.com/v1/messages", headers, body

    def chat(self, system, messages, images=None, max_tokens=2000):
        if not self.available():
            raise AIError(self.unavailable_reason())
        url, headers, body = self.build_request(system, messages, images, max_tokens)
        j = _post(url, headers, body)
        text = "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")
        if not text:
            raise AIError("The AI service returned an empty answer.")
        return text


class OpenAIProvider(Provider):
    key_name = "openai"

    def build_request(self, system, messages, images, max_tokens):
        msgs = [{"role": "system", "content": system}]
        for i, m in enumerate(messages):
            if images and i == len(messages) - 1 and m["role"] == "user":
                parts = [{"type": "text", "text": m["content"]}]
                for img in images:
                    mime, data = _image_b64(img)
                    parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{data}"}})
                msgs.append({"role": "user", "content": parts})
            else:
                msgs.append({"role": m["role"], "content": m["content"]})
        # newer OpenAI models take max_completion_tokens (max_tokens is rejected) and fixed temperature
        body = {"model": self.model, "messages": msgs, "max_completion_tokens": max_tokens}
        headers = {"authorization": f"Bearer {self.key}"}
        return "https://api.openai.com/v1/chat/completions", headers, body

    def chat(self, system, messages, images=None, max_tokens=2000):
        if not self.available():
            raise AIError(self.unavailable_reason())
        url, headers, body = self.build_request(system, messages, images, max_tokens)
        j = _post(url, headers, body)
        try:
            text = j["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            text = ""
        if not text:
            raise AIError("The AI service returned an empty answer.")
        return text


_feature = threading.local()
FREE_AI = ("perf_advice", "palette_mood")          # free for everyone, no limit in the app


def _need(feature: str) -> None:
    """Pro gate + remembers which feature this thread is asking for (the relay needs it)."""
    if feature not in FREE_AI:
        require(feature)
    _feature.name = feature


class RelayProvider(Provider):
    """ProjectIQ's own AI: requests go through the ProjectIQ service, which holds the owner's key. Customers never
    see or type a key. Free features are checked by the service; Pro features carry this PC's signed licence."""
    key_name = "relay"

    def __init__(self):
        self.label = "ProjectIQ AI"
        self.model = "managed"
        self.key = ""

    def available(self) -> bool:
        from . import store
        return store.configured()

    def unavailable_reason(self) -> str:
        return "" if self.available() else not_connected_text()

    def _auth(self) -> dict:
        from . import store
        from .licensing import get_license
        lic = get_license()
        db = get_db()
        return {"install": store.install_id(),
                "token": db.get_setting("license_key") or db.get_setting("store_token") or None,
                "trial": lic.plan == "trial"}

    def chat(self, system, messages, images=None, max_tokens=2000):
        from . import store
        imgs = []
        for img in images or []:
            mime, data = _image_b64(img)
            imgs.append({"media_type": mime, "data": data})
        body = {"feature": getattr(_feature, "name", "") or "ai_analysis", "system": system,
                "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
                "images": imgs, "max_tokens": max_tokens, **self._auth()}
        try:
            res = store._call("/ai", body=body, timeout=180)
        except store.StoreError as e:
            raise AIError(str(e)) from e
        text = res.get("text") or ""
        if not text:
            raise AIError(res.get("error") or "The AI service returned an empty answer.")
        return text


def not_connected_text() -> str:
    """Why AI can't run yet. Never asks anyone for a key."""
    return LocalProvider().unavailable_reason() if "LocalProvider" in globals() else \
        "ProjectIQ AI needs its one-time setup."


class CloudProvider(Provider):
    """Placeholder for a future hosted ProjectIQ AI service. Deliberately unavailable."""
    key_name = "cloud"

    def available(self) -> bool:
        return False

    def unavailable_reason(self) -> str:
        return not_connected_text()

    def chat(self, *a, **k):
        raise AIError(self.unavailable_reason())


class LocalProvider(Provider):
    """ProjectIQ AI on this computer (localai.py). Needs a one-time download; never a key."""
    key_name = "local"

    def available(self) -> bool:
        from . import localai
        return localai.installed()

    def unavailable_reason(self) -> str:
        from . import localai
        if self.available():
            return ""
        ok, why = localai.supported()
        if not ok:
            return why
        return (f"ProjectIQ AI runs on this computer. It needs a one-time download of about "
                f"{localai.download_size() / 1e9:.1f} GB — no account or key.")

    def chat(self, system, messages, images=None, max_tokens=2000, json_mode=False):
        from . import localai
        try:
            return localai.chat(system, messages, images, max_tokens=min(max_tokens, 1500), json_mode=json_mode)
        except localai.LocalAIError as e:
            if str(e) == "needs-setup":
                raise AIError(self.unavailable_reason()) from e
            raise AIError(str(e)) from e


_CLASSES = {"anthropic": AnthropicProvider, "openai": OpenAIProvider, "cloud": CloudProvider, "local": LocalProvider}


def provider_name() -> str:
    return "local"


def provider(name: str | None = None) -> Provider:
    """ProjectIQ AI on this computer. (A name is only passed by tests of the old provider classes.)"""
    return _CLASSES[name or "local"]()


def connect(key: str) -> str:
    """One-time Connect AI: stores a Claude (sk-ant-…) or OpenAI (sk-…) key, encrypted, and tests it."""
    from .credentials import set_secret
    key = key.strip()
    name = "anthropic" if key.startswith("sk-ant-") else "openai"
    db = get_db()
    old_name, old_key = db.get_setting("ai.provider"), db.get_setting(PROVIDERS[name]["key_setting"])
    set_secret(db, PROVIDERS[name]["key_setting"], key)
    db.set_setting("ai.provider", name)
    try:
        test_connection(name)
    except AIError:
        db.set_setting(PROVIDERS[name]["key_setting"], old_key)
        db.set_setting("ai.provider", old_name)
        raise
    return PROVIDERS[name]["label"]


def test_connection(name: str | None = None) -> str:
    """Sends a tiny request (no project data) and returns the model's short reply."""
    return provider(name).chat("Reply with exactly: OK", [{"role": "user", "content": "Connection test."}],
                               max_tokens=16)


# ------------------------------------------------------------------ what gets sent
def summarise_for_ai(report: dict) -> dict:
    """Compact report summary for AI requests. Includes file names but not folder paths."""
    s = report.get("stats", {}) or {}
    out = {"app": report["app"], "project": Path(report["path"].replace("resolve://", "")).name,
           "health": report["health"], "summary": report.get("summary"),
           "bottleneck": {k: v for k, v in (report.get("bottleneck") or {}).items() if k != "breakdown"},
           "findings": [{k: f.get(k) for k in ("level", "severity", "category", "title", "detail", "impact")}
                        for f in report["findings"]],
           "enhance": [{k: f.get(k) for k in ("category", "title", "detail")} for f in report.get("enhance", [])],
           "hardware": {k: (report.get("hardware") or {}).get(k) for k in ("cpu", "ram_gb", "gpus")}}
    if report["app"] == "blender":
        out["render"] = s.get("render")
        cams = s.get("cameras") or []
        out["cameras"] = [{k: c.get(k) for k in ("name", "lens", "dof", "fstop", "active", "marker")} for c in cams]
        act = next((c for c in cams if c.get("active")), None)
        if act:
            out["camera_status"] = f"Active scene camera: {act['name']} ({act.get('lens', 0):.0f} mm). It exists."
        elif cams:
            out["camera_status"] = (f"{len(cams)} camera(s) exist ({', '.join(c['name'] for c in cams[:5])}); none is "
                                    "set as the scene camera" + (" (cameras are switched by timeline markers)."
                                                                 if any(c.get("marker") for c in cams) else "."))
        elif any(o.get("type") == "CAMERA" for o in s.get("objects", [])):
            out["camera_status"] = "The scene has a camera."
        else:
            out["camera_status"] = "The scene has no camera object."
        out["world"] = s.get("world")
        out["totals"] = s.get("totals")
        out["lights"] = [{"name": o["name"], **(o.get("light") or {})} for o in s.get("objects", []) if o["type"] == "LIGHT"]
        out["materials"] = [{"name": m["name"], "nodes": m["nodes"], "volume": m["volume"],
                             "transmission": m.get("transmission"), "displacement": m.get("displacement")}
                            for m in s.get("materials", [])][:60]
        out["heaviest_objects"] = [{"name": o["name"], "tris": (o.get("evaluated") or {}).get("tris")}
                                   for o in sorted(s.get("objects", []), key=lambda o: -((o.get("evaluated") or {})
                                                                                         .get("tris", 0)))[:12]]
        out["textures"] = [{"name": i["name"], "size": f"{i['width']}x{i['height']}", "float": i.get("float")}
                           for i in sorted(s.get("images", []), key=lambda i: -i.get("memory_bytes", 0))[:20]]
    elif report["app"] == "resolve":
        out["project_stats"] = {k: s.get(k) for k in ("timelines", "video_tracks", "video_clips", "audio_clips",
                                                      "transitions", "fusion_comps", "ofx_effects", "color_nodes",
                                                      "compound_clips", "nested_timelines", "noise_reduction",
                                                      "proxies", "optimized_media", "render_cache", "codecs",
                                                      "resolutions")}
    else:
        out["project_stats"] = {k: s.get(k) for k in ("comp_count", "layer_count", "effect_instances", "expressions",
                                                      "footage_count", "bit_depth", "motion_blur_comps", "precomps")}
        out["expensive_effects"] = (s.get("expensive_effects") or [])[:20]
    return out


def payload_preview(payload: dict, images: list[str] | None = None) -> str:
    """Human-readable description of exactly what a request will contain (shown in the consent dialog)."""
    text = json.dumps(payload, indent=2)[:MAX_JSON]
    if images:
        text += "\n\nImages: " + ", ".join(Path(i).name for i in images)
    return text


def fit(payload: dict, limit: int = MAX_JSON) -> str:
    """JSON that always stays valid: long lists are shortened (largest first) until it fits, never cut mid-way."""
    import copy
    p = copy.deepcopy(payload)
    text = json.dumps(p)
    guard = 0
    while len(text) > limit and guard < 400:
        guard += 1
        lists = []

        def walk(o):
            if isinstance(o, dict):
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                if len(o) > 3:
                    lists.append(o)
                for v in o:
                    walk(v)
        walk(p)
        if not lists:
            break
        biggest = max(lists, key=lambda lst: len(json.dumps(lst)))
        del biggest[max(3, len(biggest) * 2 // 3):]
        text = json.dumps(p)
    if len(text) > limit:   # still too big (huge strings): fall back to a summary-only payload
        text = json.dumps({"note": "Data shortened to fit.", "summary": str(payload)[:limit - 200]})
    return text


# ------------------------------------------------------------------ only real, matching project files reach the AI
APP_NAMES = {"blender": "Blender", "aftereffects": "After Effects", "unreal": "Unreal Engine",
             "resolve": "DaVinci Resolve"}
PROJECT_KINDS = {".blend": "blender", ".aep": "aftereffects", ".aepx": "aftereffects", ".uproject": "unreal",
                 ".drp": "resolve"}


def validate_project_file(path: str, app: str | None = None) -> str | None:
    """None when `path` is a real project of the expected app; otherwise a plain-language reason. Checks the file's
    own signature, not just its name (a renamed file or an export of the wrong app is refused)."""
    if not path:
        return "No project file was found. Analyse a project first."
    if str(path).startswith("resolve://"):
        return None if app in (None, "resolve") else \
            f"This is a DaVinci Resolve project, not {APP_NAMES.get(app, app)}."
    p = Path(path)
    if p.name.lower().endswith(".projectiq.json"):
        return None                                   # After Effects export written by ProjectIQ's own script
    kind = PROJECT_KINDS.get(p.suffix.lower())
    if kind is None:
        return f"{p.name} isn't a project ProjectIQ works with (.blend, .aep/.aepx, .uproject, .drp)."
    if app and kind != app:
        return f"{p.name} is a {APP_NAMES[kind]} project, but this is for {APP_NAMES.get(app, app)} — pick the " \
               "right project."
    if not p.is_file():
        return f"{p.name} can't be found any more — it may have been moved, renamed or deleted. Analyse it again."
    try:
        with open(p, "rb") as fh:
            head = fh.read(4096)
    except OSError as e:
        return f"{p.name} can't be read ({e.strerror or e})."
    if not head:
        return f"{p.name} is empty."
    ok = {"blender": head.startswith(b"BLENDER") or head[:2] == b"\x1f\x8b" or head[:4] == b"\x28\xb5\x2f\xfd",
          "aftereffects": head.startswith(b"RIFX") if p.suffix.lower() == ".aep" else b"AfterEffectsProject" in head
          or b"<?xml" in head[:64],
          "unreal": head.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"{") and (b"FileVersion" in head or
                                                                           b"EngineAssociation" in head),
          "resolve": head.startswith(b"PK")}[kind]
    if not ok:
        return f"{p.name} doesn't look like a real {APP_NAMES[kind]} project file (it may be damaged or renamed)."
    return None


def require_valid(report: dict) -> None:
    """Raise a friendly AIError unless the report's project is a real file of the right app."""
    problem = validate_project_file(report.get("path", ""), report.get("app"))
    if problem:
        raise AIError(problem)


def deep_analysis(report: dict, extras: dict) -> tuple[str, dict]:
    _need("ai_analysis")
    require_valid(report)
    payload = {"report": summarise_for_ai(report), **extras}
    msg = "Project analysis data (JSON):\n" + fit(payload)
    return provider().chat(DEEP_ANALYSIS, [{"role": "user", "content": msg}], max_tokens=2600), payload


def scene_critique(report: dict, visual: dict, image: str | None) -> str:
    _need("scene_doctor_ai")
    require_valid(report)
    payload = {"report": summarise_for_ai(report), "visual_inspection": visual}
    msg = "Scene data (JSON):\n" + fit(payload)
    return provider().chat(SCENE_DOCTOR, [{"role": "user", "content": msg}], images=[image] if image else None,
                           max_tokens=2200)


def scene_compare(before: dict, after: dict, before_img: str, after_img: str) -> str:
    _need("scene_doctor_ai")
    payload = {"before": before, "after": after}
    msg = "Measured statistics (JSON):\n" + json.dumps(payload)
    return provider().chat(SCENE_COMPARE, [{"role": "user", "content": msg}], images=[before_img, after_img],
                           max_tokens=1600)


# ---------------------------------------------------------------- v1.6 Pro helpers
PERF_ADVICE = """You are a technical director who tunes workstations for Blender, DaVinci Resolve and After Effects.
You get a recorded session: peak and average CPU %, system RAM, GPU % and VRAM, the PC's totals and GPU name, and
the hardware profile. Explain in plain words what limited the session (CPU, RAM, GPU or VRAM — or nothing), with
the numbers, then give 3–6 specific, practical fixes in order of impact (settings in the apps, not 'buy hardware'
unless it's truly the only fix). Markdown, short headings, no preamble."""

COLOUR_ADVICE = """You are a senior colourist working in DaVinci Resolve. You get frames from one project (images) and
measured statistics per frame (brightness, contrast, saturation, warmth/tint, clipping), plus which frames stand
out from the rest. 1) Say how consistent the shots are and which ones break the match, with the numbers.
2) For each outlier, give exact Resolve Color page steps to match it (Primaries wheels / Lift-Gamma-Gain, Offset,
Temp/Tint, Contrast/Pivot, Saturation — with approximate values). 3) Suggest a look that suits the material
(node structure: e.g. Node 1 balance, Node 2 match, Node 3 look) and any LUT/colour-space advice.
Markdown, concise, no preamble. If a direction is given, follow it."""

EXPRESSION_FIX = """You are an After Effects expressions expert. For each expression you get its layer, property,
code, any error After Effects reported and the issues ProjectIQ detected. Explain each problem in one or two
sentences and give a corrected, faster expression in a code block (JavaScript engine syntax). Keep the
behaviour the same unless it was broken. Markdown, no preamble."""

PALETTE_MOOD = """You are a colourist and lighting artist. You get a colour palette (hex, share, names) and its
measured warmth, saturation and contrast, and sometimes the image it came from. Describe the mood in one line, then
give: complementary accent colours (hex), a grading direction for Resolve (wheels/temperature), and lighting
colours for Blender (key / fill / rim hex and rough Kelvin). Markdown, short, no preamble."""


def _hardware() -> dict:
    """This PC, as last measured by ProjectIQ."""
    try:
        row = get_db().one("SELECT data FROM hardware_profiles ORDER BY created_at DESC LIMIT 1")
        hw = json.loads(row["data"]) if row else {}
        return {k: hw.get(k) for k in ("cpu", "cpu_cores", "cpu_threads", "ram_gb", "gpus", "os")}
    except Exception:                                      # noqa: BLE001
        return {}


def perf_advice(recording: dict) -> str:
    _need("perf_advice")
    payload = {"session": {k: recording.get(k) for k in ("name", "seconds", "peaks", "avg", "ram_total",
                                                         "vram_total", "gpu_name")},
               "hardware": _hardware()}
    return provider().chat(PERF_ADVICE, [{"role": "user", "content": "Session (JSON):\n" + fit(payload)}],
                           max_tokens=1400)


def colour_advice(frames: list[dict], images: list[str], direction: str = "") -> str:
    _need("colour_assistant")
    payload = {"direction": direction, "frames": frames}
    return provider().chat(COLOUR_ADVICE, [{"role": "user", "content": "Frames (JSON):\n" + fit(payload)}],
                           images=[i for i in images if i and Path(i).exists()][:3] or None, max_tokens=2200)


def expression_fixes(items: list[dict]) -> str:
    _need("expression_ai")
    return provider().chat(EXPRESSION_FIX, [{"role": "user", "content": "Expressions (JSON):\n" + fit({"items": items[:25]})}],
                           max_tokens=2400)


def palette_mood(colours: list[dict], mood: dict, image: str | None = None) -> str:
    _need("palette_mood")
    payload = {"palette": [{k: c[k] for k in ("hex", "share", "name")} for c in colours], "measured": mood}
    return provider().chat(PALETTE_MOOD, [{"role": "user", "content": "Palette (JSON):\n" + fit(payload)}],
                           images=[image] if image and Path(image).exists() else None, max_tokens=900)
