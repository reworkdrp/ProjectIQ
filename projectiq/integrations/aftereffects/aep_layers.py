"""Every composition, layer and effect straight from a saved After Effects project, without After Effects.

An .aep is a tree of binary chunks (RIFX), an .aepx the same tree as XML with the chunk data in hex; both become
(name, data, children) here. Only fields whose meaning is known are shown; blend modes and track mattes need the
project open in After Effects (ProjectIQ_Export.jsx)."""
from __future__ import annotations

import re
import struct
from xml.etree import ElementTree as ET

MAX_LAYERS = 20000
KINDS = {1: "Light layer", 2: "Camera layer", 3: "Text layer", 4: "Shape layer"}
# (byte, bit, name) in the layer's 3 switch bytes
SWITCHES = ((1, 2, "3D layer"), (1, 1, "Adjustment layer"), (1, 7, "Null object"), (2, 3, "Motion blur"),
            (2, 4, "Frame blending"), (2, 7, "Collapse transformations"), (0, 1, "Guide layer"), (1, 3, "Solo"),
            (2, 6, "Shy"), (2, 5, "Locked"))
PLAIN = {"ADBE Position": "Position", "ADBE Position_0": "X Position", "ADBE Position_1": "Y Position",
         "ADBE Position_2": "Z Position", "ADBE Anchor Point": "Anchor Point", "ADBE Scale": "Scale",
         "ADBE Rotate Z": "Rotation", "ADBE Rotate X": "X Rotation", "ADBE Rotate Y": "Y Rotation",
         "ADBE Opacity": "Opacity", "ADBE Orientation": "Orientation", "ADBE Time Remapping": "Time Remap",
         "ADBE Text Document": "Source Text", "ADBE Camera Zoom": "Zoom", "ADBE Light Intensity": "Intensity"}


def _rifx(b: bytes, pos: int, end: int, depth: int = 0) -> list:
    out = []
    while pos + 8 <= end and depth < 80:
        cid = b[pos:pos + 4].decode("latin-1")
        size = struct.unpack(">I", b[pos + 4:pos + 8])[0]
        body = pos + 8
        if body + size > end:
            break
        if cid == "LIST":
            kind = b[body:body + 4].decode("latin-1")
            out.append((kind, b"", [] if kind == "btdk" else _rifx(b, body + 4, body + size, depth + 1)))
        else:
            out.append((cid, b[body:body + size], []))
        pos = body + size + (size & 1)
    return out


def _xml(el) -> list:
    out = []
    for c in el:
        tag = c.tag.rsplit("}", 1)[-1]
        if tag == "string":
            out.append(("Utf8", (c.text or "").encode("utf-8"), []))
            continue
        try:
            data = bytes.fromhex(c.get("bdata") or "")
        except ValueError:
            data = b""
        out.append((tag, data, _xml(c)))
    return out


def _first(nodes: list, name: str):
    return next((n for n in nodes if n[0] == name), None)


def _utf8(data: bytes) -> str:
    return data.split(b"\0", 1)[0].decode("utf-8", "replace")


def _named(node) -> str:
    """fnam and tdsn wrap their text in a Utf8 chunk."""
    if node is None:
        return ""
    kids = node[2] or _rifx(node[1], 0, len(node[1]))
    u = _first(kids, "Utf8")
    s = _utf8(u[1]) if u else ""
    return "" if s == "-_0_/-" else s


def _pairs(nodes: list):
    """(match name, its chunk) for everything in a property group."""
    name = None
    for n in nodes:
        if n[0] == "tdmn":
            name = _utf8(n[1])
        elif name and name != "ADBE Group End" and n[0] in ("tdbs", "tdgp", "sspc", "om-s", "btds", "GCst", "mrst",
                                                              "OvG2", "otst"):
            yield name, n
            name = None


def _params(nodes: list, found: dict):
    """{match name: (name, menu options)} from every effect definition in the file."""
    for n in nodes:
        if n[0] == "parT":
            name = None
            for c in n[2]:
                if c[0] == "tdmn":
                    name = _utf8(c[1])
                elif c[0] == "pard" and name and len(c[1]) >= 48:
                    title = c[1][16:48].split(b"\0", 1)[0].decode("utf-8", "replace")
                    found[name] = [title, struct.unpack(">H", c[1][14:16])[0], None]
                elif c[0] == "pdnm" and name in found:
                    kids = c[2] or _rifx(c[1], 0, len(c[1]))
                    u = _first(kids, "Utf8")
                    if u:
                        text = _utf8(u[1])
                        if "|" in text:
                            found[name][2] = text.split("|")
                        elif text:
                            found[name][0] = text
        elif n[2]:
            _params(n[2], found)


def _property(node) -> tuple[object, int, str]:
    """(value, keyframes, expression) of one property."""
    kids = node[2]
    if node[0] != "tdbs":
        inner = _first(kids, "tdbs")
        kids = inner[2] if inner else []
    head, data, lst, exp = _first(kids, "tdb4"), _first(kids, "cdat"), _first(kids, "list"), _first(kids, "Utf8")
    keys = 0
    if lst is not None:
        h = _first(lst[2], "lhd3")
        if h and len(h[1]) >= 12:
            keys = struct.unpack(">H", h[1][10:12])[0]
    value = None
    if head and data and len(head[1]) >= 4 and not keys:
        n = struct.unpack(">H", head[1][2:4])[0]
        if 1 <= n <= 4 and len(data[1]) >= 8 * n:
            vals = struct.unpack(f">{n}d", data[1][:8 * n])
            if all(abs(v) < 1e12 for v in vals):
                value = float(f"{vals[0]:.5g}") if n == 1 else ", ".join(f"{v:.5g}" for v in vals)
    return value, keys, _utf8(exp[1]) if exp else ""


def _show(value, keys: int, exp: str):
    bits = [] if value is None else [value]
    if keys:
        bits.append(f"{keys} keyframe{'s' if keys != 1 else ''}")
    if exp:
        bits.append("expression: " + exp[:300])
    return bits[0] if len(bits) == 1 else "  ·  ".join(str(b) for b in bits)


def _effect(match: str, node, params: dict) -> dict:
    title = _named(_first(node[2], "fnam")) or match
    grp = _first(node[2], "tdgp")
    d = {"name": title, "type": match, "kind": "effect", "props": []}
    if grp is None:
        return d
    own = _named(_first(grp[2], "tdsn"))
    if own and own != title:
        d["name"] = f"{own} ({title})" if title not in own else own
    flag = _first(grp[2], "tdsb")
    if flag and len(flag[1]) >= 4 and not flag[1][3] & 1:
        d["off"] = True

    def read(g, depth=0):
        for name, n in _pairs(g[2]):
            if n[0] == "tdgp":
                if name != "ADBE Effect Built In Params" and depth < 6:
                    read(n, depth + 1)
                continue
            p = params.get(name)
            if name.endswith("-0000") or len(d["props"]) >= 400:    # the effect itself
                continue
            value, keys, exp = _property(n)
            label = _named(_first(n[2], "tdsn")) or (p[0] if p else "") or name
            if p and isinstance(value, float):
                if p[1] == 7 and p[2] and 1 <= value <= len(p[2]):
                    value = p[2][int(value) - 1]
                elif p[1] == 4:
                    value = "On" if value else "Off"
            if value is not None or keys or exp:
                d["props"].append([label, _show(value, keys, exp)])
    read(grp)
    have = {m for m, _n in _pairs(grp[2])}      # a setting that was never changed isn't stored in the file
    for name, p in params.items():
        if name.startswith(match + "-") and name not in have and not name.endswith("-0000") and p[0] \
                and p[1] not in (13, 14, 15):              # group headings and buttons have no value
            d["props"].append([p[0], "Default"])
    return d


def _secs(b: bytes) -> float | None:
    a, d = struct.unpack(">iI", b)
    return round(a / d, 3) if d else None


def _layer(node, index: int, names: dict, params: dict) -> tuple[dict, int, int]:
    """(item, its id, its parent's id)"""
    head = _first(node[2], "ldta")
    b = head[1] if head else b""
    name = next((_utf8(n[1]) for n in node[2] if n[0] == "Utf8"), "")
    d = {"name": "", "type": "Layer", "kind": "layer", "props": [], "items": []}
    lid = parent = 0
    if len(b) >= 64:
        lid, src = struct.unpack(">I", b[:4])[0], struct.unpack(">I", b[40:44])[0]
        kind = b[131] if len(b) > 131 else 0
        name = name or names.get(src, "")
        sw = b[37:40]
        d["type"] = KINDS.get(kind) or ("Adjustment layer" if sw[1] & 2 else "Null layer" if sw[1] & 128 else
                                        "Footage or composition layer")
        if kind == 0 and src and names.get(src):
            d["props"].append(["Source", names[src]])
        start, tin, tout = _secs(b[12:20]), _secs(b[20:28]), _secs(b[28:36])
        if None not in (start, tin, tout):
            d["props"] += [["In", f"{round(start + tin, 3):g} s"], ["Out", f"{round(start + tout, 3):g} s"]]
            if start:
                d["props"].append(["Start", f"{start:g} s"])
        q = struct.unpack(">H", b[4:6])[0]
        if kind in (0, 3, 4) and q < 2:
            d["props"].append(["Quality", ("Wireframe", "Draft")[q]])
        d["props"] += [[t, True] for byte, bit, t in SWITCHES if sw[byte] >> bit & 1
                       and not (kind and t == "Collapse transformations")]   # always on for text and shapes
        if not sw[2] & 1:
            d["off"] = True
        if not sw[2] & 4:
            d["props"].append(["Effects switch", "Off"])
        if len(b) >= 136:
            parent = struct.unpack(">I", b[132:136])[0]
    d["name"] = f"{index}. {name or 'Layer'}"

    def rest(g, where="", depth=0):             # animated or expression-driven settings outside the effects
        for match, n in _pairs(g[2]):
            if match == "ADBE Effect Parade":
                d["items"] += [_effect(m, e, params) for m, e in _pairs(n[2]) if e[0] == "sspc"]
            elif match == "ADBE Mask Parade":
                for i, (_m, k) in enumerate(_pairs(n[2]), 1):
                    d["items"].append({"name": _named(_first(k[2], "tdsn")) or f"Mask {i}", "type": "Mask",
                                       "kind": "mask"})
            elif n[0] == "tdgp" and depth < 24:
                rest(n, _named(_first(n[2], "tdsn")) or where, depth + 1)
            elif len(d["props"]) < 240:
                _v, keys, exp = _property(n)
                if keys or exp:
                    label = PLAIN.get(match) or _named(_first(n[2], "tdsn")) or match.replace("ADBE ", "")
                    d["props"].append([f"{where} > {label}" if where else label, _show(None, keys, exp)])
    root = _first(node[2], "tdgp")
    if root is not None:
        rest(root)
    return d, lid, parent


def _items(nodes: list):
    for n in nodes:
        if n[0] == "Item":
            yield n
        if n[2] and n[0] not in ("Layr",):
            yield from _items(n[2])


def read(path: str) -> dict:
    """The deep tree (see core/deep.py) of a saved .aep or .aepx."""
    with open(path, "rb") as fh:
        raw = fh.read()
    if raw[:4] == b"RIFX":
        nodes = _rifx(raw, 12, len(raw))
    else:
        nodes = _xml(ET.fromstring(re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"", raw)))
    params: dict = {}
    _params(nodes, params)
    names, comps = {}, []
    for it in _items(nodes):
        idta = _first(it[2], "idta")
        title = next((_utf8(n[1]) for n in it[2] if n[0] == "Utf8"), "")
        if idta and len(idta[1]) >= 20:
            kind, iid = struct.unpack(">H", idta[1][:2])[0], struct.unpack(">I", idta[1][16:20])[0]
            names[iid] = title
            if kind == 4:
                comps.append((title, it))
    trees, notes, total = [], ["Read from the saved file, so blend modes and track mattes aren't listed. Open the project in "
                               "After Effects and use “Read from After Effects” for those."], 0
    for title, it in comps:
        rows, ids = [], {}
        for i, n in enumerate((n for n in it[2] if n[0] == "Layr"), 1):
            if total >= MAX_LAYERS:
                break
            total += 1
            d, lid, parent = _layer(n, i, names, params)
            ids[lid] = d["name"]
            rows.append((d, parent))
        for d, parent in rows:
            if parent and parent in ids:
                d["props"].insert(0, ["Parent", ids[parent]])
        trees.append({"group": "Compositions", "name": title or "Composition", "items": [d for d, _p in rows]})
    if total >= MAX_LAYERS:
        notes.append(f"This project has more than {MAX_LAYERS:,} layers; the ones after that weren't listed.")
    return {"trees": trees, "notes": notes}
