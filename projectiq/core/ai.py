"""AI Scene Doctor: combines the technical report with a rendered preview.

Two layers:
  1. Built-in visual inspection (always available in Pro/trial): exposure, contrast, colour cast,
     saturation and composition measured from the preview image (see preview.py + rules).
  2. Optional AI critique via a pluggable provider. The bundled provider calls Anthropic's Messages API
     using the user's own API key (Settings › AI). Nothing is sent anywhere unless a key is configured
     and the user clicks "Ask AI".
"""
from __future__ import annotations

import base64
import json
import ssl
import urllib.request
from pathlib import Path

from .db import get_db

DEFAULT_MODEL = "claude-sonnet-5-5"
SYSTEM = (
    "You are ProjectIQ Scene Doctor, a senior lighting, look-development and compositing supervisor. "
    "You receive a technical scene report from a creative application plus (optionally) a preview render. "
    "Give specific, actionable creative and technical recommendations that preserve the artist's intent. "
    "Never suggest changing the subject matter or style unless asked. Structure the answer as: "
    "1) What works, 2) Top 5 improvements (each: issue → why it matters → exact steps in the host app), "
    "3) Performance notes. Be concise and concrete; refer to settings by their exact UI names."
)


class Provider:
    name = "base"

    def available(self) -> bool:
        return False

    def critique(self, report_summary: dict, image_path: str | None) -> str:
        raise NotImplementedError


class AnthropicProvider(Provider):
    name = "Anthropic Claude"

    def __init__(self):
        db = get_db()
        from .credentials import get_secret
        self.key = get_secret(db, "ai.anthropic_key")
        self.model = db.get_setting("ai.model") or DEFAULT_MODEL

    def available(self) -> bool:
        return bool(self.key)

    def critique(self, report_summary: dict, image_path: str | None) -> str:
        content: list[dict] = []
        if image_path and Path(image_path).exists():
            data = base64.b64encode(Path(image_path).read_bytes()).decode()
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}})
        content.append({"type": "text", "text": "Scene report (JSON):\n" + json.dumps(report_summary)[:60000]})
        body = json.dumps({"model": self.model, "max_tokens": 1800, "system": SYSTEM,
                           "messages": [{"role": "user", "content": content}]}).encode()
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, method="POST", headers={
            "x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        try:
            ctx = ssl.create_default_context()
            try:
                import certifi
                ctx.load_verify_locations(certifi.where())
            except Exception:
                pass
            with urllib.request.urlopen(req, timeout=120, context=ctx) as resp:
                j = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="ignore")
            raise RuntimeError(f"The AI service returned an error ({e.code}). {msg[:300]}") from e
        except OSError as e:
            raise RuntimeError(f"Couldn't reach the AI service: {e}") from e
        return "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")


def provider() -> Provider:
    return AnthropicProvider()


def summarise_for_ai(report: dict) -> dict:
    s = report.get("stats", {})
    out = {"app": report["app"], "health": report["health"], "summary": report.get("summary"),
           "bottleneck": report.get("bottleneck"),
           "findings": [{k: f[k] for k in ("severity", "category", "title", "detail")} for f in report["findings"]],
           "enhance": [{k: f[k] for k in ("category", "title", "detail")} for f in report.get("enhance", [])]}
    if report["app"] == "blender":
        out["render"] = s.get("render")
        out["cameras"] = s.get("cameras")
        out["world"] = s.get("world")
        out["lights"] = [{"name": o["name"], **(o.get("light") or {})} for o in s.get("objects", []) if o["type"] == "LIGHT"]
        out["materials"] = [{"name": m["name"], "nodes": m["nodes"], "volume": m["volume"]} for m in s.get("materials", [])][:60]
    return out
