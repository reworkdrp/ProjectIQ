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
        "INSERT INTO node_items(app, kind, name, file, source, nodes, summary, tags, created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)", (app, kind, name, file, source, nodes, summary, tags, time.time()))
    return int(cur.lastrowid)


def rename(item_id: int, name: str) -> None:
    name = name.strip()
    if name:
        get_db().execute("UPDATE node_items SET name=? WHERE id=?", (name, item_id))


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
