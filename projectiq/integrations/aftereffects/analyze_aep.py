"""After Effects project analysis.

.aepx  — XML project: parsed structurally.
.aep   — binary RIFX container: walked chunk by chunk (read-only), collecting comps, layers,
         effect match-names, expressions and footage references.
Nothing in the project is executed. For exact results users can also run the bundled
ProjectIQ_Export.jsx inside After Effects, which writes a JSON file ProjectIQ can read.
"""
from __future__ import annotations

import json
import os
import re
import struct
from collections import Counter
from pathlib import Path

EXPENSIVE_EFFECTS = {
    "ADBE Gaussian Blur 2": ("Gaussian Blur", 2), "ADBE Camera Lens Blur": ("Camera Lens Blur", 5),
    "ADBE Box Blur2": ("Fast Box Blur", 1), "ADBE Motion Blur": ("Directional Blur", 2),
    "ADBE Radial Blur": ("Radial Blur", 4), "ADBE Glo2": ("Glow", 3),
    "ADBE Turbulent Displace": ("Turbulent Displace", 3), "ADBE Fractal Noise": ("Fractal Noise", 3),
    "ADBE Particle Systems II": ("CC Particle Systems II", 3), "CC Particle World": ("CC Particle World", 4),
    "ADBE Shatter": ("Shatter", 5), "ADBE Card Dance": ("Card Dance", 4), "ADBE Caustics": ("Caustics", 5),
    "ADBE Pixel Motion Blur": ("Pixel Motion Blur", 5), "ADBE Timewarp": ("Timewarp", 5),
    "ADBE Warp Stabilizer": ("Warp Stabilizer", 4), "ADBE MESH WARP": ("Mesh Warp", 3),
    "ADBE Roto Brush": ("Roto Brush", 4), "ADBE AE Roto Brush 2": ("Roto Brush 2", 5),
    "ADBE Content Aware Fill": ("Content-Aware Fill", 4), "ADBE Denoise": ("Reduce Noise", 4),
    "ADBE Liquify": ("Liquify", 3), "ADBE Echo": ("Echo", 4), "ADBE Ray-traced 3D": ("Ray-traced 3D", 5),
    "VIDEOCOPILOT OpticalFlares": ("Optical Flares", 4), "tc Particular": ("Trapcode Particular", 4),
    "tc Form": ("Trapcode Form", 4), "VIDEOCOPILOT 3DArray": ("Element 3D", 5),
    "Sapphire": ("Sapphire effect", 3), "ADBE Cineware": ("Cinema 4D Cineware", 5),
}

FOOTAGE_EXT = {".mov", ".mp4", ".mxf", ".avi", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".exr", ".psd",
               ".ai", ".wav", ".mp3", ".aif", ".dpx", ".gif", ".c4d", ".r3d", ".braw", ".webm", ".m4a"}


def _summarise(effects: Counter, comps: list[dict], footage: list[str], expressions: int,
               layers: int, extra: dict) -> dict:
    expensive = []
    for mn, n in effects.items():
        for key, (label, weight) in EXPENSIVE_EFFECTS.items():
            if mn.startswith(key) or key.lower() in mn.lower():
                expensive.append({"match_name": mn, "label": label, "count": n, "cost": weight})
                break
    footage = sorted(set(footage))
    missing = [f for f in footage if (re.match(r"^[A-Za-z]:", f) or f.startswith("/")) and not os.path.exists(f)]
    out = {
        "compositions": comps, "comp_count": len(comps), "layer_count": layers,
        "effects": dict(effects.most_common(60)), "effect_instances": sum(effects.values()),
        "expensive_effects": sorted(expensive, key=lambda e: -e["cost"] * e["count"]),
        "expressions": expressions, "footage": footage[:5000], "footage_count": len(footage),
        "missing_footage": missing[:200],
    }
    out.update(extra)
    return out


# ------------------------------------------------------------------ .aepx (XML)
def analyse_aepx(path: str) -> dict:
    raw = Path(path).read_text(encoding="utf-8", errors="replace")
    effects = Counter(m for m in re.findall(r'(?:matchname|match_name)="([^"]+)"', raw, re.I)
                      if not m.startswith("ADBE Transform") and "Group" not in m)
    effects.update(re.findall(r'<string>(ADBE [^<]{3,60}|tc [^<]{2,40}|VIDEOCOPILOT [^<]{2,40})</string>', raw))
    footage = re.findall(r'fullpath="([^"]+)"', raw, re.I)
    comps = [{"name": n} for n in re.findall(r'<Item[^>]*>.*?<string>([^<]+)</string>.*?<cdta', raw, re.S)][:500]
    layers = len(re.findall(r"<Layr[\s>]", raw))
    expressions = len(re.findall(r"<exprs?|<expr\b|<string>[^<]*(?:wiggle|loopOut|valueAtTime|thisComp)", raw))
    bpc = re.search(r'bpc="(\d+)"', raw)
    return _summarise(effects, comps or [{"name": f"Comp {i+1}"} for i in range(raw.count("<cdta"))],
                      footage, expressions, layers,
                      {"source": "aepx", "file": path, "file_size": os.path.getsize(path),
                       "bit_depth": int(bpc.group(1)) if bpc else None})


# ------------------------------------------------------------------ .aep (RIFX)
class _Rifx:
    def __init__(self, buf: bytes):
        self.buf = buf
        self.effects: Counter = Counter()
        self.footage: list[str] = []
        self.comps: list[dict] = []
        self.layers = 0
        self.expressions = 0
        self.bit_depth = None
        self._pending_name = None

    def walk(self, start: int, end: int, depth: int = 0):
        b = self.buf
        pos = start
        while pos + 8 <= end and depth < 64:
            cid = b[pos:pos + 4]
            size = struct.unpack(">I", b[pos + 4:pos + 8])[0]
            body = pos + 8
            if body + size > end:
                break
            if cid == b"LIST":
                ltype = b[body:body + 4]
                if ltype == b"Layr":
                    self.layers += 1
                if ltype == b"btdk":
                    pass
                else:
                    self.walk(body + 4, body + size, depth + 1)
            elif cid == b"Utf8":
                s = b[body:body + size].decode("utf-8", errors="ignore")
                self._pending_name = s
                if s.startswith("{") and "fullpath" in s:
                    try:
                        j = json.loads(s)
                        fp = j.get("fullpath")
                        if fp:
                            self.footage.append(fp)
                    except ValueError:
                        m = re.search(r'"fullpath"\s*:\s*"([^"]+)"', s)
                        if m:
                            self.footage.append(m.group(1).replace("\\\\", "\\"))
                elif any(k in s for k in ("wiggle(", "loopOut", "thisComp", "valueAtTime", "thisLayer", "linear(", "ease(")):
                    self.expressions += 1
            elif cid == b"tdmn":
                mn = b[body:body + size].split(b"\x00", 1)[0].decode("ascii", errors="ignore")
                if mn and not mn.startswith(("ADBE Group End", "ADBE Effect Parade", "ADBE Transform",
                                              "ADBE Root Vectors", "ADBE Vector", "ADBE Text", "ADBE Marker",
                                              "ADBE Time Remapping", "ADBE Audio", "ADBE Mask", "ADBE Layer Styles",
                                              "ADBE Extrsn", "ADBE Plane", "ADBE Material", "ADBE Light",
                                              "ADBE Camera", "ADBE Position", "ADBE Anchor", "ADBE Scale",
                                              "ADBE Rotate", "ADBE Opacity", "ADBE Orientation", "ADBE Envir",
                                              "ADBE Source", "ADBE Iris", "ADBE Data Group", "ADBE Essential",
                                              "ADBE MTrackers", "ADBE Effect Built In", "ADBE Float")) \
                        and ("ADBE" in mn or " " in mn) and "-" not in mn[:2]:
                    self.effects[mn] += 1
            elif cid == b"cdta":
                d = b[body:body + size]
                comp = {"name": self._pending_name or f"Comp {len(self.comps) + 1}"}
                try:
                    # width/height live at offsets 140/142 in modern versions (best effort)
                    w, h = struct.unpack(">HH", d[140:144])
                    if 16 <= w <= 30000 and 16 <= h <= 30000:
                        comp["width"], comp["height"] = w, h
                    fr = struct.unpack(">I", d[4:8])[0]
                    div = struct.unpack(">I", d[8:12])[0]
                    if div and 1 <= fr / max(div, 1) <= 240:
                        comp["fps"] = round(fr / div, 3)
                except struct.error:
                    pass
                self.comps.append(comp)
            elif cid == b"nnhd":
                try:
                    bpc_flag = b[body + 15]
                    self.bit_depth = {0: 8, 1: 16, 2: 32}.get(bpc_flag, self.bit_depth)
                except IndexError:
                    pass
            pos = body + size + (size & 1)


def analyse_aep(path: str) -> dict:
    buf = Path(path).read_bytes()
    if buf[:4] != b"RIFX":
        raise ValueError("This .aep file is not a readable After Effects project (missing RIFX header).")
    r = _Rifx(buf)
    r.walk(12, len(buf))
    # Fallback: effect match-names also appear as plain strings
    if not r.effects:
        for mn in re.findall(rb"(ADBE [A-Za-z0-9 ]{3,40}|tc Particular|VIDEOCOPILOT [A-Za-z0-9]+)\x00", buf):
            r.effects[mn.decode("ascii", "ignore")] += 1
    return _summarise(r.effects, r.comps, r.footage, r.expressions, r.layers,
                      {"source": "aep", "file": path, "file_size": len(buf), "bit_depth": r.bit_depth})


def analyse_export_json(path: str) -> dict:
    """Read the JSON written by ProjectIQ_Export.jsx inside After Effects."""
    j = json.loads(Path(path).read_text(encoding="utf-8"))
    effects = Counter(j.get("effects", {}))
    return _summarise(effects, j.get("compositions", []), j.get("footage", []),
                      int(j.get("expressions", 0)), int(j.get("layers", 0)),
                      {"source": "jsx", "file": j.get("project") or path,
                       "file_size": 0, "bit_depth": j.get("bitsPerChannel"),
                       "motion_blur_comps": j.get("motionBlurComps", 0),
                       "precomps": j.get("precomps", 0),
                       # v2 export: what the inspectors use
                       "comp_detail": j.get("compositions", [])[:400],
                       "expression_list": j.get("expression_list", []),
                       "edges": j.get("edges", []),
                       "render_queue": j.get("render_queue", []),
                       "footage_detail": j.get("footage_detail", [])[:1500],
                       "ae_version": j.get("aeVersion"), "deep": j.get("deep")})


def _with_layers(d: dict, path: str) -> dict:
    """Adds every layer and effect read from the saved file (never loses the report over it)."""
    from .aep_layers import read
    try:
        d["deep"] = read(path)
    except Exception as exc:
        d["deep"] = {"trees": [], "notes": [f"The layers couldn't be read from this file ({exc})."]}
    return d


def analyse(path: str) -> dict:
    ext = Path(path).suffix.lower()
    if ext == ".aepx":
        return _with_layers(analyse_aepx(path), path)
    if ext == ".json":
        return analyse_export_json(path)
    # a fresh ProjectIQ export next to the project holds far more detail than the binary file
    side = Path(path).with_suffix("").as_posix() + ".projectiq.json"
    if os.path.exists(side) and os.path.getmtime(side) >= os.path.getmtime(path) - 5:
        d = analyse_export_json(side)
        d["file"] = path
        d["file_size"] = os.path.getsize(path)
        return d
    return _with_layers(analyse_aep(path), path)
