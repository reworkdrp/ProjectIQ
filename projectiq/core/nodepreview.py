"""What a saved preset / node setup actually DOES, as a picture — made in the app it comes from where possible:

  Blender      a real render in Blender: materials & shader groups on a sample sphere, Geometry Nodes applied to
               a sample object, compositor groups on a sample image (integrations/blender/preview_node_item.py)
  Fusion       the node graph, drawn from the .setting text (which nodes, how they connect)
  LUT          before / after on a sample image, using the LUT's own numbers
  Expression   the value over time (built-in expressions, and simple ones of your own), as a small graph
  AE preset    the effects and properties it contains, read from the .ffx
The preview is saved next to the item ("<file>.preview.png"). Pro: the AI looks at that output and writes what the
item does (ai_note), so it's easy to tell items apart.
"""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
from pathlib import Path

import numpy as np

from .db import get_db

SIZE = 320


def preview_path(item: dict) -> Path:
    return Path(item["file"] + ".preview.png")


def has_preview(item: dict) -> bool:
    p = preview_path(item)
    return p.exists() and p.stat().st_size > 0


# ------------------------------------------------------------------ sample image (for LUTs / compositor groups)
def sample_image(w: int = SIZE, h: int = 180) -> np.ndarray:
    """A neutral test picture: sky gradient, skin-ish patch, greys, saturated swatches — shows any grade clearly."""
    x, y = np.meshgrid(np.linspace(0, 1, w), np.linspace(0, 1, h))
    img = np.stack([0.55 + 0.35 * (1 - y), 0.62 + 0.25 * (1 - y), 0.85 - 0.1 * y], -1)
    ground = y > 0.62
    img[ground] = np.stack([0.32 + 0.1 * x, 0.30 + 0.05 * x, 0.22 + 0 * x], -1)[ground]
    sw = [(0.85, 0.2, 0.2), (0.95, 0.75, 0.2), (0.25, 0.7, 0.3), (0.2, 0.45, 0.9), (0.85, 0.62, 0.5)]
    for i, c in enumerate(sw):
        x0 = int(w * (0.06 + i * 0.18))
        img[int(h * 0.7):int(h * 0.92), x0:x0 + int(w * 0.13)] = c
    for i in range(8):                                   # grey ramp
        img[int(h * 0.05):int(h * 0.15), int(w * (0.5 + i * 0.06)):int(w * (0.56 + i * 0.06))] = i / 7
    return np.clip(img, 0, 1).astype(np.float32)


def _save(arr: np.ndarray, out: Path) -> str:
    from PIL import Image
    Image.fromarray((np.clip(arr, 0, 1) * 255 + 0.5).astype(np.uint8)).save(out)
    return str(out)


# ------------------------------------------------------------------ LUT
def lut_preview(item: dict) -> str | None:
    from .looks import read_cube
    if not item["file"].lower().endswith(".cube"):
        return None
    size, rows = read_cube(item["file"])
    if not size or rows.shape[0] != size ** 3:
        return None
    img = sample_image()
    lut = rows.reshape(size, size, size, 3)              # [b][g][r]
    idx = np.clip(np.rint(img * (size - 1)).astype(int), 0, size - 1)
    graded = lut[idx[..., 2], idx[..., 1], idx[..., 0]]
    half = img.shape[1] // 2
    out = np.concatenate([img[:, :half], graded[:, half:]], 1)
    out[:, half - 1:half + 1] = 1.0
    return _save(out, preview_path(item))


# ------------------------------------------------------------------ Fusion node graph
def fusion_links(text: str) -> list[tuple[str, str]]:
    """(from node, to node) for every SourceOp connection in a Fusion .setting text."""
    from .nodelib import _block_after, fusion_tools
    out = []
    for name, _typ in fusion_tools(text):
        m = re.search(r'(?:\["?' + re.escape(name) + r'"?\]|\b' + re.escape(name) + r')\s*=\s*[A-Za-z_][\w.]*\s*\{',
                      text)
        if not m:
            continue
        blk = _block_after(text, m.end() - 1)
        body = text[blk[0]:blk[1]] if blk else ""
        for src in re.findall(r'SourceOp\s*=\s*"([^"]+)"', body):
            if src != name:
                out.append((src, name))
    return list(dict.fromkeys(out))


def fusion_preview(item: dict) -> str | None:
    from PIL import Image, ImageDraw, ImageFont
    from .nodelib import fusion_tools
    text = Path(item["file"]).read_text(encoding="utf-8", errors="replace")
    tools = fusion_tools(text)
    if not tools:
        return None
    links = fusion_links(text)
    names = [n for n, _ in tools]
    depth = {n: 0 for n in names}
    for _ in range(len(names)):                          # longest path from a source = column
        for a, b in links:
            if a in depth and b in depth and depth[b] < depth[a] + 1:
                depth[b] = depth[a] + 1
    cols: dict[int, list[str]] = {}
    for n in names:
        cols.setdefault(depth[n], []).append(n)
    ncol = max(cols) + 1
    nrow = max(len(v) for v in cols.values())
    W, H = max(SIZE, ncol * 120 + 20), max(180, nrow * 46 + 30)
    im = Image.new("RGB", (W, H), (24, 24, 30))
    d = ImageDraw.Draw(im)
    try:
        font = ImageFont.truetype("arial.ttf", 11)
    except OSError:
        font = ImageFont.load_default()
    pos = {}
    for c, ns in cols.items():
        for r, n in enumerate(ns):
            x = 10 + c * (W - 20) / max(1, ncol)
            y = 15 + r * 46 + (H - 30 - len(ns) * 46) / 2
            pos[n] = (x, y)
    typ = dict(tools)
    for a, b in links:
        if a in pos and b in pos:
            (x1, y1), (x2, y2) = pos[a], pos[b]
            d.line([(x1 + 100, y1 + 16), (x2, y2 + 16)], fill=(120, 140, 220), width=2)
    for n, (x, y) in pos.items():
        d.rounded_rectangle([x, y, x + 100, y + 32], 7, fill=(48, 50, 66), outline=(95, 105, 160))
        d.text((x + 6, y + 3), n[:15], fill=(235, 235, 245), font=font)
        d.text((x + 6, y + 17), typ.get(n, "")[:16], fill=(150, 155, 175), font=font)
    im.save(preview_path(item))
    return str(preview_path(item))


# ------------------------------------------------------------------ Unreal graph nodes (copied with Ctrl+C)
def unreal_preview(item: dict) -> str | None:
    """The copied graph, laid out where the nodes sat in Unreal (NodePosX/Y), with their connections."""
    from PIL import Image, ImageDraw, ImageFont
    from .nodelib import unreal_graph, unreal_nodes
    text = Path(item["file"]).read_text(encoding="utf-8", errors="replace")
    nodes = [n for n in unreal_nodes(text) if not n["comment"]]
    if not nodes:
        return None
    W, H, bw, bh = SIZE, 180, 96, 30
    xs, ys = [n["x"] for n in nodes], [n["y"] for n in nodes]
    sx = (W - 20 - bw) / max(1, max(xs) - min(xs))
    sy = (H - 40 - bh) / max(1, max(ys) - min(ys))
    pos = {n["name"]: (10 + (n["x"] - min(xs)) * sx, 26 + (n["y"] - min(ys)) * sy) for n in nodes}
    if len(nodes) > 1 and max(ys) == min(ys):            # all on one row: centre it
        pos = {k: (x, (H - bh) / 2 + 8) for k, (x, _) in pos.items()}
    im = Image.new("RGB", (W, H), (22, 24, 28))
    d = ImageDraw.Draw(im)
    try:
        font = ImageFont.truetype("arial.ttf", 11)
    except OSError:
        font = ImageFont.load_default()
    d.text((10, 6), unreal_graph(text), fill=(150, 160, 185), font=font)
    for n in nodes:
        for to in n["links"]:
            if to in pos and n["name"] in pos:
                (x1, y1), (x2, y2) = pos[n["name"]], pos[to]
                a, b = ((x1 + bw, y1 + bh / 2), (x2, y2 + bh / 2)) if x1 <= x2 else ((x2 + bw, y2 + bh / 2),
                                                                                    (x1, y1 + bh / 2))
                d.line([a, b], fill=(200, 200, 210), width=2)
    for n in nodes:
        x, y = pos[n["name"]]
        d.rounded_rectangle([x, y, x + bw, y + bh], 6, fill=(40, 44, 54), outline=(110, 120, 140))
        d.rounded_rectangle([x, y, x + bw, y + 9], 6, fill=(70, 110, 170))
        d.text((x + 5, y + 12), n["title"][:15], fill=(235, 235, 240), font=font)
    im.save(preview_path(item))
    return str(preview_path(item))


# ------------------------------------------------------------------ After Effects expression (value over time)
def _wiggle(t, freq, amp, seed=1.0):
    s = 0.0
    for k in range(1, 5):                               # smooth noise: a few sines at related frequencies
        s += math.sin(t * freq * 2 * math.pi * (0.71 + 0.37 * k) + seed * 2.3 * k) / k
    return s * amp / 1.6


def eval_expression(code: str, t: float, value: float = 0.0) -> float | None:
    """Evaluate a SIMPLE After Effects expression at time t (one number). Supports time, value, Math.*, wiggle,
    linear/ease, seedRandom/random, loopOut (as the value). Returns None when it can't be evaluated safely."""
    import ast
    src = re.sub(r"//[^\n]*", "", code)
    if '"' in src or "'" in src:                       # strings (layer names, text) need a real comp
        return None
    lines = [st.strip() for ln in src.replace("\r", "").split("\n") for st in ln.split(";") if st.strip()]
    env = {"time": t, "value": value, "index": 1, "inPoint": 0.0, "outPoint": 5.0, "thisComp": None}
    funcs = {
        "wiggle": lambda f, a, *r: value + _wiggle(t, f, a), "linear": None, "ease": None,
        "sin": math.sin, "cos": math.cos, "abs": abs, "min": min, "max": max, "round": round,
        "floor": math.floor, "ceil": math.ceil, "sqrt": math.sqrt, "pow": pow, "exp": math.exp,
        "random": lambda a=0, b=1: (a + b) / 2, "seedRandom": lambda *a: 0, "loopOut": lambda *a: value,
        "degreesToRadians": math.radians, "radiansToDegrees": math.degrees, "clamp": lambda v, a, b: min(max(v, a), b),
    }

    def lin(tv, a, b, c=None, d=None):
        if c is None:                                    # linear(t, v1, v2) over 0..1
            a, b, c, d = 0.0, 1.0, a, b
        if b == a:
            return d
        k = min(1.0, max(0.0, (tv - a) / (b - a)))
        return c + (d - c) * k
    funcs["linear"] = lin
    funcs["ease"] = lambda tv, a, b, c=None, d=None: lin(tv, a, b, c, d)
    ok_nodes = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Call, ast.Name, ast.Load, ast.Constant, ast.Add,
                ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.Pow, ast.USub, ast.UAdd, ast.Compare, ast.Lt, ast.Gt,
                ast.LtE, ast.GtE, ast.Eq, ast.NotEq, ast.IfExp, ast.BoolOp, ast.And, ast.Or)
    last = None
    for ln in lines:
        ln = re.sub(r"\bMath\.", "", ln).replace("&&", " and ").replace("||", " or ").replace("===", "==")
        ln = re.sub(r"^(?:var|let|const)\s+", "", ln)
        m = re.match(r"^([A-Za-z_]\w*)\s*=\s*(.+)$", ln)
        target, expr = (m.group(1), m.group(2)) if m and not ln.startswith("==") else (None, ln)
        tern = re.match(r"^(.+?)\?(.+?):(.+)$", expr)
        if tern:
            expr = f"({tern.group(2)}) if ({tern.group(1)}) else ({tern.group(3)})"
        try:
            tree = ast.parse(expr, mode="eval")
        except SyntaxError:
            return None
        for node in ast.walk(tree):
            if not isinstance(node, ok_nodes):
                return None
            if isinstance(node, ast.Name) and node.id not in env and node.id not in funcs:
                return None
            if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name) and node.func.id in funcs):
                return None
        try:
            v = eval(compile(tree, "<expr>", "eval"), {"__builtins__": {}}, {**funcs, **env})
        except Exception:
            return None
        if isinstance(v, bool):
            v = float(v)
        if not isinstance(v, (int, float)):
            return None
        if target:
            env[target] = float(v)
        last = float(v)
    return last


def expression_preview(item: dict) -> str | None:
    from PIL import Image, ImageDraw
    ts = np.linspace(0, 4, 160)
    code = Path(item["file"]).read_text(encoding="utf-8", errors="replace")
    vals = [eval_expression(code, float(t), 50.0) for t in ts]
    if any(v is None for v in vals) or not vals:
        return None
    v = np.array(vals, float)
    W, H = SIZE, 150
    im = Image.new("RGB", (W, H), (24, 24, 30))
    d = ImageDraw.Draw(im)
    for gx in range(0, W, 40):
        d.line([(gx, 0), (gx, H)], fill=(36, 36, 46))
    lo, hi = float(v.min()), float(v.max())
    span = (hi - lo) or 1.0
    pts = [(10 + i * (W - 20) / (len(v) - 1), H - 15 - (x - lo) / span * (H - 30)) for i, x in enumerate(v)]
    d.line(pts, fill=(126, 126, 242), width=3)
    d.text((10, 4), "value over 4 seconds", fill=(150, 150, 170))
    im.save(preview_path(item))
    return str(preview_path(item))


# ------------------------------------------------------------------ After Effects .ffx
FX_NAMES = {"ADBE Glo2": "Glow", "ADBE Gaussian Blur 2": "Gaussian Blur", "ADBE Fast Blur": "Fast Blur",
            "ADBE Easy Levels2": "Levels", "ADBE CurvesCustom": "Curves", "ADBE Lumetri": "Lumetri Color",
            "ADBE Tint": "Tint", "ADBE HUE SATURATION": "Hue/Saturation", "ADBE Exposure2": "Exposure",
            "ADBE Drop Shadow": "Drop Shadow", "ADBE Fill": "Fill", "ADBE Ramp": "Gradient Ramp",
            "ADBE Fractal Noise": "Fractal Noise", "ADBE Turbulent Displace": "Turbulent Displace",
            "ADBE Motion Blur": "Directional Blur", "ADBE Camera Lens Blur": "Camera Lens Blur",
            "ADBE Slider Control": "Slider Control", "ADBE Point Control": "Point Control",
            "ADBE Checkbox Control": "Checkbox Control", "ADBE Color Control": "Color Control",
            "ADBE Stroke": "Stroke", "ADBE Venetian Blinds": "Venetian Blinds", "ADBE Radial Blur": "Radial Blur",
            "ADBE Displacement Map": "Displacement Map", "ADBE Echo": "Echo", "ADBE Posterize Time": "Posterize Time",
            "ADBE Position_0": "Position", "ADBE Scale": "Scale", "ADBE Rotate Z": "Rotation",
            "ADBE Opacity": "Opacity", "ADBE Anchor Point": "Anchor Point", "ADBE Text Animator": "Text Animator"}


def ffx_contents(path: str) -> list[str]:
    data = Path(path).read_bytes()
    names = []
    for m in re.finditer(rb"ADBE [A-Za-z0-9 _/.-]{2,40}", data):
        k = m.group().decode("latin-1").strip()
        names.append(FX_NAMES.get(k, k.replace("ADBE ", "")))
    keys = len(re.findall(rb"(?:ldat|keyf)", data))
    out = list(dict.fromkeys(names))[:12]
    if keys:
        out.append(f"{keys} keyframe block{'s' if keys != 1 else ''}")
    return out


def ffx_preview(item: dict) -> str | None:
    from PIL import Image, ImageDraw
    parts = ffx_contents(item["file"])
    if not parts:
        return None
    W, H = SIZE, 40 + 24 * ((len(parts) + 1) // 2)
    im = Image.new("RGB", (W, H), (24, 24, 30))
    d = ImageDraw.Draw(im)
    d.text((10, 8), "Contains", fill=(150, 150, 170))
    for i, p in enumerate(parts):
        x, y = 10 + (i % 2) * 155, 30 + (i // 2) * 24
        d.rounded_rectangle([x, y, x + 148, y + 19], 9, fill=(48, 46, 88))
        d.text((x + 8, y + 3), p[:22], fill=(220, 220, 250))
    im.save(preview_path(item))
    return str(preview_path(item))


# ------------------------------------------------------------------ Blender (a real render)
def blender_preview(item: dict, cancel=None) -> str | None:
    from .apps import detect_apps
    from .paths import integration_script
    from .runner import blender_json
    exe = detect_apps()["blender"]["path"]
    if not exe:
        return None
    res = blender_json(exe, item["file"], integration_script("blender", "preview_node_item.py"),
                       extra=[json.dumps({"kind": item["kind"], "name": item.get("block") or item["name"],
                                          "out": str(preview_path(item)), "size": SIZE})],
                       timeout=600, cancel=cancel)
    return str(preview_path(item)) if res.get("ok") and has_preview(item) else None


# ------------------------------------------------------------------ entry points
def make_preview(item: dict, cancel=None) -> str | None:
    """Make (or remake) the preview for one library item. Returns its path, or None when this kind can't show
    its output (the card then just shows the item's details)."""
    kind = item["kind"]
    try:
        if item["app"] == "blender":
            return blender_preview(item, cancel)
        if kind == "lut":
            return lut_preview(item)
        if kind == "fusion":
            return fusion_preview(item)
        if kind == "expression":
            return expression_preview(item)
        if kind == "ffx":
            return ffx_preview(item)
        if kind == "ue_nodes":
            return unreal_preview(item)
        if kind == "uasset":
            from .nodelib import uasset_thumbnail
            data = uasset_thumbnail(item["file"])
            if data:
                from io import BytesIO
                from PIL import Image
                Image.open(BytesIO(data)).convert("RGB").save(preview_path(item))
                return str(preview_path(item))
            return None
    except Exception:
        return None
    return None


def describe(item: dict) -> str:
    """Pro: the AI looks at the item's real output (the preview) and its contents and says what it does, in one or
    two sentences. Saved on the item."""
    from . import ai
    ai._need("ai_analysis")
    text = ""
    if item["kind"] in ("expression", "fusion", "ue_nodes"):
        text = Path(item["file"]).read_text(encoding="utf-8", errors="replace")[:6000]
    elif item["kind"] == "ffx":
        text = "Contains: " + ", ".join(ffx_contents(item["file"]))
    payload = {"app": {"blender": "Blender", "fusion": "DaVinci Resolve (Fusion)", "resolve": "DaVinci Resolve",
                       "aftereffects": "After Effects", "unreal": "Unreal Engine 5"}.get(item["app"], item["app"]),
               "kind": item.get("label") or item["kind"], "name": item["name"], "contents": text}
    img = str(preview_path(item)) if has_preview(item) else None
    note = ai.provider().chat(
        "You describe saved presets and node setups for artists. You get the item's kind, name, its contents and, "
        "when available, a picture of its real output rendered by the app (a sample object, image or graph). "
        "Say in at most two short sentences what it does and when to use it, from what you can actually see. "
        "No preamble, no markdown.",
        [{"role": "user", "content": "Item (JSON):\n" + json.dumps(payload)[:8000]}],
        images=[img] if img else None, max_tokens=160).strip()
    get_db().execute("UPDATE node_items SET ai_note=? WHERE id=?", (note[:400], item["id"]))
    return note
