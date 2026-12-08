"""AI provider layer used by Advanced AI Analysis, AI Scene Doctor Pro and the AI Workflow Assistant.

Providers
  * Anthropic (Claude) and OpenAI, using the customer's own API key (stored encrypted, see credentials.py).
  * "ProjectIQ Cloud" is reserved for a future hosted service; it is listed but reports itself unavailable
    until a hosted endpoint exists — nothing pretends to work.

Privacy: this module never sends anything by itself. The UI asks for consent (showing exactly what will be
sent) before each request unless the user has chosen otherwise in Settings › AI.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import ssl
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
}
DEFAULT_PROVIDER = "anthropic"
DEFAULT_MODEL = PROVIDERS["anthropic"]["default_model"]
MAX_JSON = 60000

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
ASSISTANT = (
    "You are the ProjectIQ Workflow Assistant: a friendly, expert technical director for Blender, DaVinci Resolve and "
    "After Effects. Help with troubleshooting, workflow recommendations, performance and quality. When project "
    "context is attached, ground your answer in it and cite the relevant findings. Give exact UI paths and settings. "
    "If something depends on information you don't have, say what to check — or ask one short clarifying question "
    "when the answer would genuinely differ. Be honest when something isn't possible. Where it helps, point to "
    "ProjectIQ itself: Analyse (full inspection), Fix / Smart Optimizer (changes applied to a safe copy, look-checked), "
    "Scene Doctor (render check), Library and Activity. Use concise Markdown: short paragraphs, numbered steps for "
    "procedures, and the user's hardware when performance is involved.")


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
        return "" if self.available() else f"Add your {self.label} API key in Settings › AI."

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


class CloudProvider(Provider):
    """Placeholder for a future hosted ProjectIQ AI service. Deliberately unavailable."""
    key_name = "cloud"

    def available(self) -> bool:
        return False

    def unavailable_reason(self) -> str:
        return ("ProjectIQ Cloud isn't available yet. Choose Anthropic or OpenAI in Settings › AI and add your own "
                "API key.")

    def chat(self, *a, **k):
        raise AIError(self.unavailable_reason())


_CLASSES = {"anthropic": AnthropicProvider, "openai": OpenAIProvider, "cloud": CloudProvider}


def provider_name() -> str:
    name = get_db().get_setting("ai.provider") or DEFAULT_PROVIDER
    return name if name in _CLASSES else DEFAULT_PROVIDER


def provider(name: str | None = None) -> Provider:
    return _CLASSES[name or provider_name()]()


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
        out["cameras"] = [{k: c.get(k) for k in ("name", "lens", "dof", "fstop", "active")} for c in s.get("cameras") or []]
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


def deep_analysis(report: dict, extras: dict) -> tuple[str, dict]:
    require("ai_analysis")
    payload = {"report": summarise_for_ai(report), **extras}
    msg = "Project analysis data (JSON):\n" + fit(payload)
    return provider().chat(DEEP_ANALYSIS, [{"role": "user", "content": msg}], max_tokens=2600), payload


def scene_critique(report: dict, visual: dict, image: str | None) -> str:
    require("scene_doctor_ai")
    payload = {"report": summarise_for_ai(report), "visual_inspection": visual}
    msg = "Scene data (JSON):\n" + fit(payload)
    return provider().chat(SCENE_DOCTOR, [{"role": "user", "content": msg}], images=[image] if image else None,
                           max_tokens=2200)


def scene_compare(before: dict, after: dict, before_img: str, after_img: str) -> str:
    require("scene_doctor_ai")
    payload = {"before": before, "after": after}
    msg = "Measured statistics (JSON):\n" + json.dumps(payload)
    return provider().chat(SCENE_COMPARE, [{"role": "user", "content": msg}], images=[before_img, after_img],
                           max_tokens=1600)


def assistant_reply(history: list[dict], context: dict | None) -> str:
    """history: alternating user/assistant messages ending with a user message."""
    require("assistant")
    msgs = [dict(m) for m in history[-16:] if m.get("content")]
    while msgs and msgs[0]["role"] != "user":       # conversations must start with the user
        msgs.pop(0)
    if not msgs or msgs[-1]["role"] != "user":
        raise AIError("Type a question first.")
    context = {**(workspace_context()), **(context or {})}
    msgs[-1]["content"] = ("Context (JSON):\n" + fit(context, MAX_JSON // 2) + "\n\nQuestion:\n"
                           + msgs[-1]["content"])
    return provider().chat(ASSISTANT, msgs, max_tokens=1800)


def workspace_context() -> dict:
    """What the Assistant always knows: this PC's hardware and the user's analysed projects (names only)."""
    db = get_db()
    out: dict = {}
    try:
        row = db.one("SELECT data FROM hardware_profiles ORDER BY created_at DESC LIMIT 1")
        if row:
            hw = json.loads(row["data"])
            out["hardware"] = {k: hw.get(k) for k in ("cpu", "cpu_cores", "cpu_threads", "ram_gb", "gpus", "os")}
    except Exception:
        pass
    try:
        out["analysed_projects"] = [{"name": r["name"], "app": r["app"], "health": r["last_health"]}
                                    for r in db.recent_projects(12)]
    except Exception:
        pass
    return out
