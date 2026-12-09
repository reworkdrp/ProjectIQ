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
              "lut": "Colour LUT", "uasset": "Unreal asset", "ue_nodes": "Unreal nodes"}
LIBRARY_NAME = "ProjectIQ Node Library"


# ------------------------------------------------------------------ storage
def library_dir() -> Path:
    p = data_dir() / "Node Library"
    for sub in ("Blender", "Fusion", "After Effects", "LUTs", "Unreal"):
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
        pv = r["file"] + ".preview.png"
        r["preview"] = pv if os.path.exists(pv) else None
    return rows


def get(item_id: int) -> dict | None:
    r = get_db().one("SELECT * FROM node_items WHERE id=?", (item_id,))
    return dict(r) if r else None


def _add(app: str, kind: str, name: str, file: str, source: str, nodes: int, summary: str, tags: str = "",
         block: str | None = None) -> int:
    cur = get_db().execute(
        "INSERT INTO node_items(app, kind, name, file, source, nodes, summary, tags, created_at, block) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)", (app, kind, name, file, source, nodes, summary, tags, time.time(),
                                        block or name))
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
    # only files the library itself made (both sides resolved: Windows may spell a folder with a short 8.3 name)
    ours = f.exists() and library_dir().resolve() in f.resolve().parents
    # the preview is always ProjectIQ's own, even next to a preset in After Effects' folder
    for x in ([f, f.with_suffix(f.suffix + "1")] if ours else []) + [Path(str(f) + ".preview.png")]:
        try:
            if x.exists():
                x.unlink()
        except OSError:
            pass
    if ours and it["kind"] == "uasset":                           # its own folder (see import_uassets)
        try:
            f.parent.rmdir()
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
    if ext == ".uasset":
        return import_uassets([path])[0]
    if ext == ".ffx":
        head = Path(path).read_bytes()[:16]
        if not head.startswith(b"RIFX"):
            raise ValueError(f"{Path(path).name} isn't an After Effects preset.")
        dst = _unique(library_dir() / "After Effects", safe_name(Path(path).stem), ".ffx")
        shutil.copy2(path, dst)
        return _add("aftereffects", "ffx", Path(path).stem, str(dst), path, 0, "Animation / effect preset")
    if ext in (".cube", ".3dl"):
        if ext == ".cube" and not cube_check(Path(path).read_text(encoding="utf-8", errors="replace"))[0]:
            raise ValueError(f"{Path(path).name} is incomplete or damaged, so Resolve couldn't use it.")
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
def _expr_dir() -> Path:
    p = library_dir() / "After Effects" / "Expressions"
    p.mkdir(parents=True, exist_ok=True)
    return p


def save_snippet(name: str, code: str, where: str = "", source: str = "You", tags: str = "") -> int:
    name = (name or "").strip() or "Expression"
    f = _unique(_expr_dir(), safe_name(name), ".txt")
    f.write_text(code, encoding="utf-8")
    return _add("aftereffects", "expression", name, str(f), source, 0, where, tags)


def remove_builtin_snippets() -> int:
    """Earlier 2.0 builds added ready-made expressions to the library; they're gone — only your own items stay."""
    db = get_db()
    rows = db.query("SELECT id FROM node_items WHERE kind='expression' AND source='ProjectIQ' AND tags LIKE "
                    "'%built-in%'")
    for r in rows:
        delete(r["id"])
    return len(rows)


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



# ------------------------------------------------------------------ Unreal Engine assets
UE_KINDS = (("MaterialFunction", "Material function"), ("MaterialInstanceConstant", "Material instance"),
            ("Material", "Material"), ("NiagaraSystem", "Niagara system"), ("NiagaraEmitter", "Niagara emitter"),
            ("WidgetBlueprint", "Widget Blueprint"), ("AnimBlueprint", "Anim Blueprint"), ("Blueprint", "Blueprint"),
            ("PostProcess", "Post-process"), ("Texture2D", "Texture"), ("StaticMesh", "Static mesh"),
            ("CurveFloat", "Curve"), ("SoundCue", "Sound cue"))


def uasset_class(path: str) -> str:
    """The asset's type from the class names in its header (no engine needed)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(262144)
    except OSError:
        return "Asset"
    for key, nice in UE_KINDS:
        if key.encode() in head:
            return nice
    return "Asset"


def uasset_thumbnail(path: str) -> bytes | None:
    """Unreal saves a thumbnail inside each .uasset (PNG or JPEG bytes) — the editor's own preview of the asset."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    i = data.find(b"\x89PNG\r\n\x1a\n")
    if i >= 0:
        j = data.find(b"IEND", i)
        if j > 0:
            return data[i:j + 8]
    i = data.find(b"\xff\xd8\xff")
    if i >= 0:
        j = data.find(b"\xff\xd9", i + 3)
        if j > 0:
            return data[i:j + 2]
    return None


_UE_INFO: dict = {}


def uasset_info(path: str) -> dict:
    """What an asset needs, read from its header (no engine needed):
    deps    — other project assets it uses (/Game/...). Engine and plugin content is always there, so it isn't listed.
    version — the Unreal version that saved it ("5.3"), when the file says."""
    try:
        key = (path, os.path.getmtime(path))
    except OSError:
        return {"deps": [], "version": None, "package": None}
    if key in _UE_INFO:
        return _UE_INFO[key]
    with open(path, "rb") as fh:
        head = fh.read(8 * 1024 * 1024)                      # the name table sits near the start
    import re
    m = re.search(rb"\+\+UE([45])\+Release-(\d+)\.(\d+)", head)
    version = f"{int(m.group(2))}.{int(m.group(3))}" if m else None
    stem = Path(path).stem
    deps, package = [], None
    for raw in re.findall(rb"/Game/[A-Za-z0-9_\-/ ]+", head):
        pkg = raw.decode("ascii", "ignore").rstrip("/ ")
        if pkg.rsplit("/", 1)[-1] == stem:                     # itself: the folder it was saved in
            package = package or pkg
            continue
        if pkg.count("/") < 2 or pkg in deps:                  # a bare folder
            continue
        deps.append(pkg)
    _UE_INFO[key] = info = {"deps": deps, "version": version, "package": package}
    return info


def ue_project_version(uproject: str) -> str | None:
    """The engine a .uproject is set to ("5.3"); None for source builds (a GUID) or when unreadable."""
    try:
        eng = str(json.loads(Path(uproject).read_text(encoding="utf-8")).get("EngineAssociation", ""))
    except (OSError, ValueError):
        return None
    parts = eng.split(".")
    return eng if len(parts) == 2 and all(x.isdigit() for x in parts) else None


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in v.split("."))


def ue_fit(item: dict, uproject: str) -> str | None:
    """Why this asset can't simply be copied into that project — None when it can."""
    info = uasset_info(item["file"])
    if info["deps"]:
        names = ", ".join(d.rsplit("/", 1)[-1] for d in info["deps"][:4]) + ("…" if len(info["deps"]) > 4 else "")
        return (f"{item['name']} uses {len(info['deps'])} other asset{'s' if len(info['deps']) != 1 else ''} from its "
                f"project ({names}). Copying the file alone would leave those missing — open the source project and "
                f"use Unreal's Migrate (right-click the asset › Asset Actions › Migrate), which brings them along.")
    target = ue_project_version(uproject)
    if info["version"] and target and _ver(info["version"]) > _ver(target):
        return (f"{item['name']} was saved with Unreal {info['version']}; {Path(uproject).stem} uses {target}. "
                f"Unreal can't open assets from a newer version.")
    return None


def _ue_project_of(path: str) -> str | None:
    """The .uproject an asset lives in (the nearest folder above it that has one)."""
    for parent in Path(path).resolve().parents:
        ups = list(parent.glob("*.uproject"))
        if ups:
            return str(ups[0])
    return None


def import_uassets(paths: list[str]) -> list[int]:
    """Save Unreal assets (.uasset) into the library. Self-contained assets (material functions, materials that
    only use engine content, Niagara systems, curves) work in any project of the same engine version."""
    ids = []
    for p in paths:
        if Path(p).suffix.lower() != ".uasset":
            raise ValueError(f"{Path(p).name} isn't an Unreal asset (.uasset).")
        head = Path(p).read_bytes()[:4]
        if head != b"\xc1\x83\x2a\x9e":                   # every .uasset starts with this tag
            raise ValueError(f"{Path(p).name} isn't a valid Unreal asset.")
        # the file name must stay exactly as it is — Unreal matches it to the asset inside — so each asset gets
        # its own folder instead of being renamed
        n, box = 1, library_dir() / "Unreal" / Path(p).stem
        while box.exists():
            n += 1
            box = library_dir() / "Unreal" / f"{Path(p).stem} {n}"
        box.mkdir(parents=True)
        dst = box / Path(p).name
        shutil.copy2(p, dst)
        src = _ue_project_of(p) or p
        ids.append(_add("unreal", "uasset", Path(p).stem, str(dst), src, 0, uasset_class(p)))
    return ids


def install_uasset(item_id: int, uproject: str) -> str:
    """Copy an Unreal asset into a project, into the same Content folder it was saved in (Unreal assets remember
    their folder). The open editor picks it up by itself. Never overwrites an asset that's already there."""
    it = get(item_id)
    if not it or not os.path.exists(it["file"]):
        raise FileNotFoundError("The saved asset is missing.")
    pkg = uasset_info(it["file"]).get("package")
    rel = Path(*pkg.split("/")[2:-1]) if pkg else Path("ProjectIQ")
    dest = Path(uproject).parent / "Content" / rel
    dst = dest / Path(it["file"]).name
    if dst.exists():
        raise FileExistsError(f"{Path(uproject).stem} already has {dst.stem} in Content/{rel.as_posix()} — "
                              f"it wasn't replaced.")
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(it["file"], dst)
    used(item_id)
    return str(dst)


# ------------------------------------------------------------------ Blender: Ctrl+C in Blender → Ctrl+V in ProjectIQ
# The ProjectIQ helper in Blender adds to Ctrl+C in every node editor: Blender copies the nodes as usual, and the
# helper also saves them as a small .blend (Node Library/Copied) and puts this text on the system clipboard.
BLENDER_CLIP_MARK = "ProjectIQ Blender nodes"


def blender_clip(text: str) -> dict | None:
    """The copied-in-Blender info, if the clipboard holds nodes copied in Blender (and their file still exists)."""
    t = (text or "").strip()
    if not t.startswith(BLENDER_CLIP_MARK):
        return None
    try:
        info = json.loads(t[t.index("{"):])
    except ValueError:
        return None
    if info.get("piq") != "blender-nodes" or not os.path.exists(info.get("file", "")):
        return None
    return info


def save_blender_clip(info: dict, name: str = "") -> int:
    """Keep nodes copied in Blender: the .blend moves into the library, named like the item."""
    name = (name or info.get("name") or "Blender nodes").strip()
    dst = _unique(blender_dir(), safe_name(name), ".blend")
    shutil.copy2(info["file"], dst)
    try:
        os.remove(info["file"])
    except OSError:
        pass
    n = int(info.get("nodes") or 0)
    summary = info.get("summary") or f"{n} nodes, copied in Blender"
    return _add("blender", info.get("kind") or "GeometryNodeTree", name, str(dst),
                info.get("source") or "Blender (copied)", n, summary, block=info.get("block") or name)


# ------------------------------------------------------------------ Unreal: Ctrl+C in a graph → Ctrl+V in ProjectIQ
# Unreal copies graph nodes (materials, Blueprints, Niagara, MetaSounds, PCG…) as plain "T3D" text; pasting the
# same text into a matching graph with Ctrl+V recreates them. Items are kept as .t3d text files.
_UE_GRAPHS = (("MaterialGraphNode", "Material"), ("/Script/AnimGraph.", "Animation Blueprint"),
              ("/Script/NiagaraEditor.", "Niagara"), ("/Script/MetasoundEditor.", "MetaSound"),
              ("/Script/PCGEditor.", "PCG"), ("/Script/ControlRig", "Control Rig"),
              ("/Script/BlueprintGraph.", "Blueprint"), ("/Script/UnrealEd.EdGraphNode", "Blueprint"))
_UE_TOP = re.compile(r'^Begin Object Class=(\S+) Name="?([^"\s]+)"?.*?$(.*?)^End Object\s*$', re.M | re.S)


def looks_like_unreal(text: str) -> bool:
    t = (text or "").lstrip()
    return t.startswith("Begin Object Class=") and bool(_UE_TOP.search(t))


def unreal_nodes(text: str) -> list[dict]:
    """Every top-level node: name, class, readable title, position and the nodes it links to."""
    out = []
    for m in _UE_TOP.finditer((text or "").replace("\r\n", "\n")):
        cls, name, body = m.group(1), m.group(2), m.group(3)
        short = cls.rsplit(".", 1)[-1]
        inner = re.search(r"^\s+Begin Object Class=(\S+)", body, re.M)
        title = short
        if inner and "MaterialExpression" in inner.group(1):
            title = inner.group(1).rsplit(".", 1)[-1].replace("MaterialExpression", "")
        fn = re.search(r'(?:FunctionReference|MemberReference|VariableReference)=\([^)]*MemberName="([^"]+)"', body)
        ev = re.search(r'EventReference=\([^)]*MemberName="([^"]+)"', body) or \
            re.search(r'CustomFunctionName="([^"]+)"', body)
        if ev:                                   # how Unreal shows it: "Event BeginPlay"
            nm = ev.group(1)
            title = "Event " + (nm[7:] if nm.startswith("Receive") and len(nm) > 7 else nm)
        elif fn:
            title = fn.group(1)
        elif "Comment" in short:
            c = re.search(r'NodeComment="([^"]*)"', body)
            title = "Comment" + (f": {c.group(1)}" if c and c.group(1) else "")
        else:
            for pre in ("K2Node_", "NiagaraNode", "MetasoundEditorGraph", "PCGEditorGraphNode", "MaterialGraphNode_",
                        "AnimGraphNode_"):
                title = title.replace(pre, "") or title
        x = int((re.search(r"NodePosX=(-?\d+)", body) or [0, 0])[1])
        y = int((re.search(r"NodePosY=(-?\d+)", body) or [0, 0])[1])
        links = re.findall(r"LinkedTo=\(([^)]*)\)", body)
        to = []
        for grp in links:
            for ref in grp.split(","):
                ref = ref.strip().split(" ")[0]
                if ref and ref != name:
                    to.append(ref)
        out.append({"name": name, "cls": cls, "title": title, "x": x, "y": y, "links": list(dict.fromkeys(to)),
                    "comment": "Comment" in short})
    return out


def unreal_graph(text: str) -> str:
    for key, graph in _UE_GRAPHS:
        if key in (text or ""):
            return graph
    return "Unreal graph"


def unreal_summary(text: str) -> tuple[int, str]:
    from collections import Counter
    nodes = [n for n in unreal_nodes(text) if not n["comment"]]
    c = Counter(n["title"] for n in nodes)
    return len(nodes), f"{unreal_graph(text)}: " + ", ".join(f"{k} ×{v}" if v > 1 else k
                                                            for k, v in c.most_common(6))


def save_unreal(text: str, name: str = "", source: str = "Unreal clipboard") -> int:
    """Store nodes copied in an Unreal graph editor (clipboard text or a .t3d file). Returns the item id."""
    if not looks_like_unreal(text):
        raise ValueError("That isn't Unreal nodes. In the Unreal Editor, select nodes in a material, Blueprint or "
                         "Niagara graph, press Ctrl+C, then try again.")
    n, summary = unreal_summary(text)
    if not name:
        nodes = [x for x in unreal_nodes(text) if not x["comment"]]
        name = (nodes[0]["title"] if len(nodes) == 1 else f"{unreal_graph(text)} nodes")
    path = _unique(library_dir() / "Unreal", safe_name(name), ".t3d")
    path.write_text(text.strip().replace("\r\n", "\n") + "\n", encoding="utf-8")
    return _add("unreal", "ue_nodes", name, str(path), source, n, summary)


def unreal_text(item_id: int) -> str:
    it = get(item_id)
    if not it or not os.path.exists(it["file"]):
        raise FileNotFoundError("The saved node file is missing.")
    text = Path(it["file"]).read_text(encoding="utf-8", errors="replace")
    used(item_id)
    return text.replace("\n", "\r\n") if os.name == "nt" else text


# ------------------------------------------------------------------ LUTs: Ctrl+V of a copied .cube (file or text)
def cube_check(text: str) -> tuple[bool, str, str]:
    """(usable, '33-point 3D LUT', title) for .cube text — usable only when every row of the table is there, so a
    LUT that would fail in Resolve never enters the library."""
    size3 = size1 = 0
    title, rows = "", 0
    for raw in (text or "").splitlines():
        u = raw.strip()
        if not u or u.startswith("#"):
            continue
        key = u.split()[0].upper()
        if key == "TITLE":
            title = u.split(None, 1)[1].strip().strip('"') if len(u.split(None, 1)) > 1 else ""
        elif key == "LUT_3D_SIZE":
            size3 = int(float(u.split()[1]))
        elif key == "LUT_1D_SIZE":
            size1 = int(float(u.split()[1]))
        elif key in ("DOMAIN_MIN", "DOMAIN_MAX", "LUT_3D_INPUT_RANGE", "LUT_1D_INPUT_RANGE"):
            continue
        else:
            parts = u.split()
            try:
                if len(parts) != 3:
                    return False, "", title
                [float(p) for p in parts]
            except ValueError:
                return False, "", title
            rows += 1
    if size3 and 2 <= size3 <= 256 and rows == size3 ** 3:
        return True, f"{size3}-point 3D LUT", title
    if size1 and 2 <= size1 <= 65536 and rows == size1:
        return True, f"{size1}-point 1D LUT", title
    return False, "", title


def looks_like_cube(text: str) -> bool:
    t = (text or "")[:4000].upper()
    return "LUT_3D_SIZE" in t or "LUT_1D_SIZE" in t


def save_lut_text(text: str, name: str = "", source: str = "Clipboard") -> int:
    """Store a LUT pasted as text (.cube contents). Raises ValueError if it isn't a complete, usable LUT."""
    ok, kind, title = cube_check(text)
    if not ok:
        raise ValueError("That LUT is incomplete or damaged (the number of colour rows doesn't match its size), "
                         "so Resolve couldn't use it.")
    name = (name or title or "Pasted LUT").strip()
    dst = _unique(library_dir() / "LUTs", safe_name(name), ".cube")
    dst.write_text(text.strip().replace("\r\n", "\n") + "\n", encoding="utf-8")
    return _add("resolve", "lut", name, str(dst), source, 0, kind)
