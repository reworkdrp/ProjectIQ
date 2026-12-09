"""Node Library: keep Blender node setups (Geometry Nodes, shader / compositor groups, materials) and DaVinci
Resolve Fusion node trees in one place, and drop them straight back into Blender or Resolve.

* Blender items are small .blend files, one per node setup, marked as assets with their images packed in.
  Dropping the file on Blender offers Append; once the folder is added to Blender's Asset Browser
  (register_blender_library) they can be dragged from there into any node editor.
* Fusion items are .setting files (the plain-text format Fusion uses for copy / paste). Dropping one on the
  Fusion page's Node Editor adds the nodes; copying its text and pasting in Fusion (Ctrl+V) does the same.

Library folder: %LOCALAPPDATA%\\ProjectIQ\\Node Library\\{Blender,Fusion}
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from .apps import detect_apps
from .db import get_db
from .paths import data_dir, integration_script
from .runner import RunError, blender_json

KIND_LABEL = {"GeometryNodeTree": "Geometry Nodes", "ShaderNodeTree": "Shader group",
              "CompositorNodeTree": "Compositor group", "TextureNodeTree": "Texture group",
              "Material": "Material", "fusion": "Fusion nodes", "ffx": "After Effects preset",
              "lut": "Colour LUT"}
LIBRARY_NAME = "ProjectIQ Node Library"


# ------------------------------------------------------------------ storage
def library_dir() -> Path:
    p = data_dir() / "Node Library"
    for sub in ("Blender", "Fusion", "After Effects", "LUTs"):
        (p / sub).mkdir(parents=True, exist_ok=True)
    return p


def blender_dir() -> Path:
    return library_dir() / "Blender"


def fusion_dir() -> Path:
    return library_dir() / "Fusion"


def safe_name(name: str) -> str:
    """A file name that works everywhere (letters, digits, spaces, . _ -)."""
    s = re.sub(r"[^\w .-]+", " ", name, flags=re.UNICODE).strip(" .") or "Node setup"
    return re.sub(r"\s+", " ", s)[:80]


def _unique(folder: Path, stem: str, ext: str) -> Path:
    p = folder / f"{stem}{ext}"
    i = 2
    while p.exists():
        p = folder / f"{stem} {i}{ext}"
        i += 1
    return p


def items(app: str | None = None, query: str = "") -> list[dict]:
    """app: blender | resolve (Fusion nodes + LUTs) | aftereffects | None for everything."""
    db = get_db()
    sql, args = "SELECT * FROM node_items", []
    where = []
    if app:
        apps = ["fusion", "resolve"] if app in ("resolve", "fusion") else [app]
        where.append("app IN (%s)" % ",".join("?" * len(apps)))
        args += apps
    if query:
        where.append("(name LIKE ? OR summary LIKE ? OR tags LIKE ? OR kind LIKE ?)")
        args += [f"%{query}%"] * 4
    if where:
        sql += " WHERE " + " AND ".join(where)
    rows = [dict(r) for r in db.query(sql + " ORDER BY created_at DESC", args)]
    for r in rows:
        r["label"] = KIND_LABEL.get(r["kind"], r["kind"])
        r["missing"] = not os.path.exists(r["file"])
    return rows


def get(item_id: int) -> dict | None:
    r = get_db().one("SELECT * FROM node_items WHERE id=?", (item_id,))
    return dict(r) if r else None


def _add(app: str, kind: str, name: str, file: str, source: str, nodes: int, summary: str, tags: str = "") -> int:
    cur = get_db().execute(
        "INSERT INTO node_items(app, kind, name, file, source, nodes, summary, tags, created_at, block) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)", (app, kind, name, file, source, nodes, summary, tags, time.time(), name))
    if app == "blender":
        write_blender_index()
    return int(cur.lastrowid)


# ------------------------------------------------------------------ Blender: index, clipboard, inbox
def write_blender_index() -> None:
    """The list the Blender helper's Node Library panel shows (file, editor type, datablock name)."""
    rows = [{"file": r["file"], "kind": r["kind"], "name": r["block"] or r["name"], "label": r["name"]}
            for r in get_db().query("SELECT * FROM node_items WHERE app='blender' ORDER BY name")]
    p = library_dir() / "blender_index.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows), encoding="utf-8")
    os.replace(tmp, p)


def copy_for_blender(item_id: int) -> dict:
    """'Copy' in ProjectIQ → Ctrl+Shift+V in any Blender node editor pastes it (via the ProjectIQ helper)."""
    it = get(item_id)
    if not it or it["app"] != "blender" or not os.path.exists(it["file"]):
        raise FileNotFoundError("That node setup's file is missing.")
    clip = {"file": it["file"], "kind": it["kind"], "name": it.get("block") or it["name"], "t": time.time()}
    (library_dir() / "clipboard.json").write_text(json.dumps(clip), encoding="utf-8")
    used(item_id)
    return clip


def import_inbox() -> int:
    """Node setups saved from inside Blender (helper panel › Save selected nodes) join the library."""
    inbox = library_dir() / "inbox"
    if not inbox.is_dir():
        return 0
    n = 0
    for f in sorted(inbox.glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            if os.path.exists(d.get("file", "")) and not get_db().one(
                    "SELECT id FROM node_items WHERE file=?", (d["file"],)):
                _add("blender", d.get("kind") or "GeometryNodeTree", d.get("name") or Path(d["file"]).stem,
                     d["file"], d.get("source") or "Blender", int(d.get("nodes") or 0),
                     f"{int(d.get('nodes') or 0)} nodes, saved from Blender")
                n += 1
        except (OSError, ValueError, KeyError):
            pass
        try:
            f.unlink()
        except OSError:
            pass
    return n


def rename(item_id: int, name: str) -> None:
    name = name.strip()
    if name:
        db = get_db()
        db.execute("UPDATE node_items SET block=COALESCE(block, name) WHERE id=?", (item_id,))  # keep the real name
        db.execute("UPDATE node_items SET name=? WHERE id=?", (name, item_id))
        if (get(item_id) or {}).get("app") == "blender":
            write_blender_index()


def set_tags(item_id: int, tags: str) -> None:
    clean = ", ".join(t.strip() for t in tags.split(",") if t.strip())
    get_db().execute("UPDATE node_items SET tags=? WHERE id=?", (clean, item_id))


def used(item_id: int) -> None:
    get_db().execute("UPDATE node_items SET uses=uses+1 WHERE id=?", (item_id,))


def delete(item_id: int) -> None:
    it = get(item_id)
    if not it:
        return
    get_db().execute("DELETE FROM node_items WHERE id=?", (item_id,))
    if it["app"] == "blender":
        write_blender_index()
    f = Path(it["file"])
    try:
        if f.exists() and library_dir() in f.resolve().parents:   # only files the library itself made
            f.unlink()
            for extra in (f.with_suffix(f.suffix + "1"),):        # Blender's .blend1 backup, if any
                if extra.exists():
                    extra.unlink()
    except OSError:
        pass


# ------------------------------------------------------------------ After Effects presets / LUTs
def ae_presets_dir() -> Path | None:
    """The newest After Effects 'User Presets' folder (presets there show in Effects & Presets › User Presets)."""
    docs = Path.home() / "Documents" / "Adobe"
    if not docs.exists():
        return None
    cands = sorted((p for p in docs.glob("After Effects *") if p.is_dir()), key=lambda p: p.name, reverse=True)
    return (cands[0] / "User Presets") if cands else None


def resolve_lut_dir() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Blackmagic Design" / "DaVinci Resolve" / \
            "Support" / "LUT"
    return Path("/Library/Application Support/Blackmagic Design/DaVinci Resolve/LUT")


def lut_summary(path: str) -> tuple[str, str]:
    """(title, '33-point 3D LUT') from a .cube / .3dl file."""
    title, kind = Path(path).stem, "LUT"
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for _ in range(60):
                line = fh.readline()
                if not line:
                    break
                u = line.strip()
                if u.upper().startswith("TITLE"):
                    title = u.split(None, 1)[1].strip().strip('"') or title
                elif u.upper().startswith("LUT_3D_SIZE"):
                    kind = f"{u.split()[1]}-point 3D LUT"
                elif u.upper().startswith("LUT_1D_SIZE"):
                    kind = f"{u.split()[1]}-point 1D LUT"
    except OSError:
        pass
    if Path(path).suffix.lower() == ".3dl" and kind == "LUT":
        kind = "3D LUT (.3dl)"
    return title, kind


def import_preset_file(path: str) -> int:
    """.ffx (After Effects), .cube/.3dl (LUT), .setting/.comp (Fusion). Returns the item id."""
    ext = Path(path).suffix.lower()
    if ext in (".setting", ".comp"):
        return import_setting_file(path)
    if ext == ".ffx":
        head = Path(path).read_bytes()[:16]
        if not head.startswith(b"RIFX"):
            raise ValueError(f"{Path(path).name} isn't an After Effects preset.")
        dst = _unique(library_dir() / "After Effects", safe_name(Path(path).stem), ".ffx")
        shutil.copy2(path, dst)
        return _add("aftereffects", "ffx", Path(path).stem, str(dst), path, 0, "Animation / effect preset")
    if ext in (".cube", ".3dl"):
        title, kind = lut_summary(path)
        dst = _unique(library_dir() / "LUTs", safe_name(Path(path).stem), ext)
        shutil.copy2(path, dst)
        return _add("resolve", "lut", title, str(dst), path, 0, kind)
    raise ValueError(f"{Path(path).name}: ProjectIQ keeps .ffx presets, .cube / .3dl LUTs and Fusion .setting files.")


def install(item_id: int) -> str:
    """Put an After Effects preset into AE's User Presets, or a LUT into Resolve's LUT folder. Returns the path."""
    it = get(item_id)
    if not it or not os.path.exists(it["file"]):
        raise FileNotFoundError("The saved file is missing.")
    if it["kind"] == "ffx":
        base = ae_presets_dir()
        if base is None:
            raise FileNotFoundError("After Effects' presets folder wasn't found (Documents › Adobe › After Effects …). "
                                    "Open After Effects once, then try again.")
        dest = base / "ProjectIQ"
    elif it["kind"] == "lut":
        dest = resolve_lut_dir() / "ProjectIQ"
    else:
        raise ValueError("Only After Effects presets and LUTs are installed this way.")
    try:
        dest.mkdir(parents=True, exist_ok=True)
        dst = dest / Path(it["file"]).name
        shutil.copy2(it["file"], dst)
    except PermissionError as exc:
        raise PermissionError(f"Windows didn't allow writing to {dest}. Copy the file there yourself, or run "
                              "ProjectIQ once as administrator.") from exc
    used(item_id)
    return str(dst)


# ------------------------------------------------------------------ Fusion
FUSION_HINT = re.compile(r"Tools\s*=\s*ordered\s*\(\s*\)\s*\{|Tools\s*=\s*\{", re.S)


def looks_like_fusion(text: str) -> bool:
    t = (text or "").strip()
    return t.startswith("{") and t.endswith("}") and bool(FUSION_HINT.search(t))


def _block_after(text: str, start: int) -> tuple[int, int] | None:
    """(open, close) indexes of the {...} block starting at the first brace from start, skipping strings."""
    i = text.find("{", start)
    if i < 0:
        return None
    depth, j, n = 0, i, len(text)
    in_str = None
    while j < n:
        c = text[j]
        if in_str:
            if c == "\\":
                j += 2
                continue
            if c == in_str:
                in_str = None
        elif c in "\"'":
            in_str = c
        elif c == "[" and text.startswith("[[", j):        # Lua long string
            end = text.find("]]", j + 2)
            j = (end + 2) if end >= 0 else n
            continue
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i, j
        j += 1
    return None


TOOL_RE = re.compile(r'(?:\["?([^"\]]+)"?\]|([A-Za-z_]\w*))\s*=\s*([A-Za-z_][\w.]*)\s*\{')


def fusion_tools(text: str) -> list[tuple[str, str]]:
    """[(node name, node type)] of the top-level nodes in a Fusion clipboard / .setting text."""
    m = FUSION_HINT.search(text or "")
    if not m:
        return []
    blk = _block_after(text, m.end() - 1)
    if not blk:
        return []
    body_start, body_end = blk[0] + 1, blk[1]
    out, pos = [], body_start
    while pos < body_end:
        tm = TOOL_RE.search(text, pos, body_end)
        if not tm:
            break
        name, typ = tm.group(1) or tm.group(2), tm.group(3)
        sub = _block_after(text, tm.end() - 1)
        out.append((name, typ))
        pos = (sub[1] + 1) if sub else tm.end()
    return out


def fusion_summary(text: str) -> tuple[int, str]:
    from collections import Counter
    tools = fusion_tools(text)
    c = Counter(t for _, t in tools)
    return len(tools), ", ".join(f"{k} ×{v}" if v > 1 else k for k, v in c.most_common(6))


def save_fusion(text: str, name: str = "", source: str = "Fusion clipboard") -> int:
    """Store a Fusion node tree (clipboard text or .setting contents). Returns the item id."""
    if not looks_like_fusion(text):
        raise ValueError("That isn't a Fusion node setup. In Resolve's Fusion page, select the nodes, press "
                         "Ctrl+C, then try again.")
    n, summary = fusion_summary(text)
    if not name:
        tools = fusion_tools(text)
        name = tools[0][0] if len(tools) == 1 else (f"{tools[0][0]} + {len(tools) - 1} more" if tools else
                                                    "Fusion setup")
    path = _unique(fusion_dir(), safe_name(name), ".setting")
    path.write_text(text.strip() + "\n", encoding="utf-8")
    return _add("fusion", "fusion", name, str(path), source, n, summary)


def import_setting_file(path: str) -> int:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    return save_fusion(text, Path(path).stem, source=path)


def fusion_text(item_id: int) -> str:
    it = get(item_id)
    if not it or not os.path.exists(it["file"]):
        raise FileNotFoundError("The saved node file is missing.")
    return Path(it["file"]).read_text(encoding="utf-8", errors="replace")


def fusion_macros_dir() -> Path | None:
    """Resolve's own Macros folder (macros there appear in Fusion's Add Tool › Macros menu)."""
    base = os.environ.get("APPDATA")
    if not base:
        return None
    for sub in (r"Blackmagic Design\DaVinci Resolve\Support\Fusion\Macros",
                r"Blackmagic Design\DaVinci Resolve\Fusion\Macros"):
        p = Path(base) / sub
        if p.parent.exists():
            return p
    return None


# ------------------------------------------------------------------ Blender
def _blender() -> str:
    exe = detect_apps()["blender"]["path"]
    if not exe or not Path(exe).exists():
        raise RunError("Blender was not found. Set its location in Settings › Connected apps.")
    return exe


def list_blend(path: str, cancel=None) -> list[dict]:
    """The node groups and node materials inside a .blend (read-only)."""
    if not os.path.exists(path):
        raise RunError(f"File not found: {path}")
    res = blender_json(_blender(), path, integration_script("blender", "list_nodes.py"), timeout=600, cancel=cancel)
    return res["items"]


def save_blender(path: str, chosen: list[dict], cancel=None) -> list[int]:
    """Save the chosen node setups of a .blend into the library. chosen: items from list_blend()."""
    if not chosen:
        return []
    plan_items = []
    for it in chosen:
        f = _unique(blender_dir(), safe_name(it["name"]), ".blend")
        plan_items.append({"kind": it["kind"], "name": it["name"], "file": str(f)})
    with tempfile.TemporaryDirectory(prefix="piq_nodes_") as td:
        plan = os.path.join(td, "plan.json")
        Path(plan).write_text(json.dumps({"items": plan_items}), encoding="utf-8")
        res = blender_json(_blender(), path, integration_script("blender", "save_nodes.py"), extra=[plan],
                           timeout=900, cancel=cancel)
    by_name = {(c["kind"], c["name"]): c for c in chosen}
    ids = []
    for s in res.get("saved", []):
        src = by_name.get((s["kind"], s["name"])) or {}
        summary = src.get("summary", "")
        if s.get("linked"):
            summary = (summary + " · " if summary else "") + f"{len(s['linked'])} large image(s) linked by path"
        ids.append(_add("blender", s["kind"], s["name"], s["file"], path, int(src.get("nodes") or 0), summary))
    if res.get("errors") and not ids:
        raise RunError(res.get("error") or "Blender couldn't save those node setups.")
    return ids


def register_blender_library(check_only: bool = False, cancel=None) -> dict:
    """Add the library to Blender's Preferences › Asset Libraries (Blender should be closed, or it may write its
    old preferences back when it quits)."""
    with tempfile.TemporaryDirectory(prefix="piq_lib_") as td:
        out = os.path.join(td, "out.json")
        from .runner import run_blender
        log = run_blender(_blender(), None, integration_script("blender", "register_library.py"),
                          [str(blender_dir()), LIBRARY_NAME, out] + (["check"] if check_only else []),
                          timeout=180, cancel=cancel, factory=False)
        if not os.path.exists(out):
            raise RunError("Blender closed without answering.\n\n" + "\n".join(log.strip().splitlines()[-8:]))
        res = json.loads(Path(out).read_text(encoding="utf-8"))
    if not res.get("ok"):
        raise RunError(res.get("error") or "Blender couldn't add the library.")
    if not check_only:
        get_db().set_setting("nodes.blender_library", str(blender_dir()))
    return res


def export_copy(item_id: int, dest_folder: str) -> str:
    """Copy an item's file somewhere else (to share it). Returns the new path."""
    it = get(item_id)
    if not it or not os.path.exists(it["file"]):
        raise FileNotFoundError("The saved node file is missing.")
    src = Path(it["file"])
    dst = _unique(Path(dest_folder), safe_name(it["name"]), src.suffix)
    shutil.copy2(src, dst)
    return str(dst)


# ------------------------------------------------------------------ After Effects: expressions & user presets
KIND_LABEL["expression"] = "Expression"
AE_SNIPPETS = [
    ("Wiggle (smooth shake)", "Position / Rotation / any property",
     "// frequency (per second), amount (in the property's units)\nwiggle(2, 25);"),
    ("Wiggle on one axis only", "Position",
     "w = wiggle(2, 30);\n[w[0], value[1]];"),
    ("Loop keyframes forever", "Any keyframed property",
     "loopOut(\"cycle\");"),
    ("Ping-pong loop", "Any keyframed property",
     "loopOut(\"pingpong\");"),
    ("Bounce after the last keyframe", "Position / Scale / Rotation",
     "// overshoot that settles after the last keyframe\namp = .06; freq = 2.5; decay = 6;\n"
     "n = 0;\nif (numKeys > 0) { n = nearestKey(time).index; if (key(n).time > time) n--; }\n"
     "if (n == 0) { value; } else {\n  t = time - key(n).time;\n"
     "  v = velocityAtTime(key(n).time - thisComp.frameDuration / 10);\n"
     "  value + v * amp * Math.sin(freq * t * 2 * Math.PI) / Math.exp(decay * t);\n}"),
    ("Inertia (settle) for scale", "Scale",
     "amp = .1; freq = 2; decay = 5;\nn = numKeys ? nearestKey(time).index : 0;\n"
     "if (n && key(n).time > time) n--;\nt = n ? time - key(n).time : 0;\n"
     "if (n && t < 2) { v = velocityAtTime(key(n).time - .001);\n"
     "  value + v * amp * Math.sin(freq * t * 2 * Math.PI) / Math.exp(decay * t); } else value;"),
    ("Constant rotation", "Rotation",
     "// degrees per second\ntime * 90;"),
    ("Blink on / off", "Opacity",
     "// blinks per second\nMath.round(time * 2) % 2 ? 0 : 100;"),
    ("Fade in and out at layer ends", "Opacity",
     "fade = .5; // seconds\nMath.min(linear(time, inPoint, inPoint + fade, 0, 100),\n"
     "         linear(time, outPoint - fade, outPoint, 100, 0));"),
    ("Counting number", "Source Text",
     "start = 0; end = 1000; dur = 2; // seconds\n"
     "Math.round(linear(time, inPoint, inPoint + dur, start, end)).toLocaleString();"),
    ("Clock / timer text", "Source Text",
     "s = Math.floor(time);\nm = Math.floor(s / 60);\n"
     "(\"0\" + m).slice(-2) + \":\" + (\"0\" + (s % 60)).slice(-2);"),
    ("Follow another layer (with delay)", "Position",
     "delay = .15; // seconds\nthisComp.layer(\"Leader\").transform.position.valueAtTime(time - delay);"),
    ("Look at a layer", "Rotation",
     "target = thisComp.layer(\"Target\").transform.position;\n"
     "d = target - transform.position;\nradiansToDegrees(Math.atan2(d[1], d[0]));"),
    ("Keep stroke width constant when scaling", "Shape › Stroke Width",
     "value / (length(toComp([0, 0]), toComp([0.7071, 0.7071])) || 0.001);"),
    ("Scale to fit the comp", "Scale",
     "r = sourceRectAtTime(time);\ns = Math.min(thisComp.width / r.width, thisComp.height / r.height) * 100;\n[s, s];"),
    ("Text box auto-size (padding)", "Shape › Rectangle Size",
     "r = thisComp.layer(\"Text\").sourceRectAtTime(time);\npad = 30;\n[r.width + pad * 2, r.height + pad * 2];"),
    ("Snap to whole pixels", "Position",
     "[Math.round(value[0]), Math.round(value[1])];"),
    ("Map a slider to a range", "Any property",
     "s = effect(\"Slider Control\")(\"Slider\");\nlinear(s, 0, 100, 0, 360);"),
    ("Random value per layer (stable)", "Any property",
     "seedRandom(index, true);\nrandom(0, 100);"),
    ("Time remap: hold last frame", "Time Remap",
     "Math.min(time, source.duration - thisComp.frameDuration);"),
    ("Audio-driven scale", "Scale",
     "a = thisComp.layer(\"Audio Amplitude\").effect(\"Both Channels\")(\"Slider\");\n"
     "s = 100 + linear(a, 0, 30, 0, 40);\n[s, s];"),
    ("Typewriter cursor", "Source Text",
     "t = text.sourceText; n = Math.floor(linear(time, inPoint, inPoint + 2, 0, t.length));\n"
     "t.substr(0, n) + (Math.round(time * 2) % 2 ? \"|\" : \"\");"),
]


def _expr_dir() -> Path:
    p = library_dir() / "After Effects" / "Expressions"
    p.mkdir(parents=True, exist_ok=True)
    return p


def save_snippet(name: str, code: str, where: str = "", source: str = "You", tags: str = "") -> int:
    name = (name or "").strip() or "Expression"
    f = _unique(_expr_dir(), safe_name(name), ".txt")
    f.write_text(code, encoding="utf-8")
    return _add("aftereffects", "expression", name, str(f), source, 0, where, tags)


def seed_snippets() -> int:
    """Put ProjectIQ's ready-made expressions in the library once (the user can delete or edit them)."""
    db = get_db()
    if db.get_setting("nodes.snippets_seeded"):
        return 0
    n = 0
    for name, where, code in AE_SNIPPETS:
        save_snippet(name, code, where, "ProjectIQ", "built-in")
        n += 1
    db.set_setting("nodes.snippets_seeded", True)
    return n


def snippet_text(item_id: int) -> str:
    it = get(item_id)
    if not it:
        raise FileNotFoundError("That expression is missing.")
    used(item_id)
    return Path(it["file"]).read_text(encoding="utf-8")


def ae_user_preset_files() -> list[str]:
    """Every .ffx in After Effects' User Presets folders (all versions), newest version first."""
    docs = Path.home() / "Documents" / "Adobe"
    out, seen = [], set()
    for d in sorted(docs.glob("After Effects *"), key=lambda p: p.name, reverse=True) if docs.exists() else []:
        for f in (d / "User Presets").rglob("*.ffx") if (d / "User Presets").is_dir() else []:
            if f.name.lower() not in seen and "projectiq" not in str(f.parent).lower():
                seen.add(f.name.lower())
                out.append(str(f))
    return out


def import_ae_user_presets() -> tuple[int, int]:
    """Import the user's own After Effects presets that aren't in the library yet. Returns (added, found)."""
    db = get_db()
    have = {r["source"] for r in db.query("SELECT source FROM node_items WHERE kind='ffx'")}
    found = ae_user_preset_files()
    added = 0
    for f in found:
        if f in have:
            continue
        try:
            import_preset_file(f)
            added += 1
        except (OSError, ValueError):
            continue
    return added, len(found)
