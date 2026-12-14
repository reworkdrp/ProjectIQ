"""Productions: a whole film in one place — its shots (Blender scenes, After Effects comps, Unreal projects), the edit
(DaVinci Resolve) and every rendered frame.

ProjectIQ reads each shot's frame range and output path from the file itself, then looks at the disk to see which
frames exist and whether they are older than the scene (the .blend was saved after its frames were rendered, so they
are out of date). Nothing is ever written into the project files.

Free: one production, up to eight shots, live status, thumbnails, worked time, health, render a shot.
Pro ("Production Control"): unlimited productions and shots; render every out-of-date shot in one click, in the order
that finishes the most shots soonest; a render forecast with a finish time and a deadline check; an animatic of the
film from the latest frames (unrendered shots appear as title cards); a frame-by-frame gap and staleness map; and a
producer's brief from ProjectIQ AI.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Callable

from .db import get_db
from .licensing import get_license, require
from .paths import data_dir

PRO = "productions_pro"
FREE_PRODUCTIONS, FREE_SHOTS = 1, 8
SHOT_EXTS = {".blend": "blender", ".aep": "aftereffects", ".aepx": "aftereffects", ".uproject": "unreal"}
EDIT_EXTS = {".drp": "resolve"}
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".exr", ".tif", ".tiff", ".bmp", ".webp", ".tga", ".dpx", ".hdr")
SKIP_DIRS = ("render boost", "versions", "backup", "_optimised", "optimised", ".git", "__pycache__", "intermediate",
             "saved", "deriveddatacache", "binaries", "boost-work")
Progress = Callable[[int, str], None]

SCHEMA = """
CREATE TABLE IF NOT EXISTS productions (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    folder TEXT,
    deadline REAL,
    fps REAL,
    edit_path TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS prod_shots (
    id INTEGER PRIMARY KEY,
    production_id INTEGER NOT NULL,
    position REAL NOT NULL,
    name TEXT NOT NULL,
    app TEXT NOT NULL,
    path TEXT NOT NULL,
    info TEXT,
    info_mtime REAL,
    notes TEXT DEFAULT '',
    created_at REAL NOT NULL
);
"""


def _db():
    db = get_db()
    if not getattr(db, "_productions_ready", False):
        db.conn.executescript(SCHEMA)
        db.conn.commit()
        db._productions_ready = True
    return db


def pro() -> bool:
    return get_license().has(PRO)


# ------------------------------------------------------------------ productions and shots
def _natural(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def discover(folder: str) -> dict:
    """Shot files (.blend, .aep, .uproject) and edits (.drp) under folder, in natural order (Scene 2 before
    Scene 10). Backups, optimised copies, Render Boost output and Unreal build folders are skipped."""
    shots, edits = [], []
    root = Path(folder)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not any(s in d.lower() for s in SKIP_DIRS)]
        if Path(dirpath).relative_to(root).parts.__len__() > 4:
            dirnames[:] = []
        for f in filenames:
            low = f.lower()
            ext = os.path.splitext(low)[1]
            if ext in (".blend1", ".blend2") or "_optimised" in low or low.startswith("."):
                continue
            if ext in SHOT_EXTS:
                shots.append(os.path.join(dirpath, f))
            elif ext in EDIT_EXTS:
                edits.append(os.path.join(dirpath, f))
    key = lambda p: _natural(os.path.relpath(p, root))
    return {"shots": sorted(shots, key=key), "edits": sorted(edits, key=key)}


def create(name: str, folder: str | None = None, files: list[str] | None = None) -> int:
    db = _db()
    if not pro() and db.one("SELECT COUNT(*) AS n FROM productions")["n"] >= FREE_PRODUCTIONS:
        require(PRO)
    found = discover(folder) if folder else {"shots": [], "edits": []}
    cur = db.execute("INSERT INTO productions(name, folder, edit_path, created_at) VALUES(?,?,?,?)",
                     (name.strip() or Path(folder or "Production").name, folder,
                      found["edits"][0] if found["edits"] else None, time.time()))
    pid = int(cur.lastrowid)
    for f in (files or found["shots"]):
        if not pro() and len(shots(pid)) >= FREE_SHOTS:
            break
        add_shot(pid, f)
    return pid


def productions() -> list[dict]:
    return [dict(r) for r in _db().query("SELECT * FROM productions ORDER BY created_at")]


def get(pid: int) -> dict | None:
    r = _db().one("SELECT * FROM productions WHERE id=?", (pid,))
    return dict(r) if r else None


def update(pid: int, **kw) -> None:
    allowed = {k: v for k, v in kw.items() if k in ("name", "folder", "deadline", "fps", "edit_path")}
    if allowed:
        _db().execute(f"UPDATE productions SET {', '.join(f'{k}=?' for k in allowed)} WHERE id=?",
                      (*allowed.values(), pid))


def delete(pid: int) -> None:
    """Removes the production from ProjectIQ only — no file on disk is touched."""
    _db().execute("DELETE FROM prod_shots WHERE production_id=?", (pid,))
    _db().execute("DELETE FROM productions WHERE id=?", (pid,))


def shots(pid: int) -> list[dict]:
    rows = _db().query("SELECT * FROM prod_shots WHERE production_id=? ORDER BY position", (pid,))
    out = []
    for r in rows:
        d = dict(r)
        d["info"] = json.loads(d["info"]) if d.get("info") else None
        out.append(d)
    return out


def add_shot(pid: int, path: str, name: str | None = None) -> int:
    ext = Path(path).suffix.lower()
    if ext not in SHOT_EXTS:
        raise ValueError("A shot is a .blend, .aep / .aepx or .uproject file.")
    if not pro() and len(shots(pid)) >= FREE_SHOTS:
        require(PRO)
    db = _db()
    if db.one("SELECT 1 AS x FROM prod_shots WHERE production_id=? AND path=?", (pid, path)):
        raise ValueError(f"{Path(path).name} is already in this production.")
    pos = (db.one("SELECT MAX(position) AS m FROM prod_shots WHERE production_id=?", (pid,))["m"] or 0) + 1
    cur = db.execute("INSERT INTO prod_shots(production_id, position, name, app, path, created_at) "
                     "VALUES(?,?,?,?,?,?)", (pid, pos, name or Path(path).stem, SHOT_EXTS[ext], path, time.time()))
    return int(cur.lastrowid)


def remove_shot(shot_id: int) -> None:
    _db().execute("DELETE FROM prod_shots WHERE id=?", (shot_id,))


def move_shot(shot_id: int, delta: int) -> None:
    r = _db().one("SELECT production_id FROM prod_shots WHERE id=?", (shot_id,))
    if not r:
        return
    ids = [s["id"] for s in shots(int(r["production_id"]))]
    i = ids.index(shot_id)
    j = max(0, min(len(ids) - 1, i + delta))
    ids.insert(j, ids.pop(i))
    for n, sid in enumerate(ids):
        _db().execute("UPDATE prod_shots SET position=? WHERE id=?", (n + 1, sid))


def set_notes(shot_id: int, notes: str) -> None:
    _db().execute("UPDATE prod_shots SET notes=? WHERE id=?", (notes, shot_id))


# ------------------------------------------------------------------ reading a shot
def refresh_info(shot: dict, force: bool = False, blender: str | None = None) -> dict | None:
    """Frame range, size, fps and output path, read by Blender (cached until the .blend is saved again)."""
    p = shot["path"]
    try:
        mt = os.path.getmtime(p)
    except OSError:
        return None
    if shot.get("info") and not force and shot.get("info_mtime") and abs(float(shot["info_mtime"]) - mt) < 0.5:
        return shot["info"]
    if shot["app"] != "blender":
        return None
    from . import boost
    inf = boost.info(p, blender)
    _db().execute("UPDATE prod_shots SET info=?, info_mtime=? WHERE id=?", (json.dumps(inf), mt, shot["id"]))
    shot["info"], shot["info_mtime"] = inf, mt
    return inf


def _blender_frame_path(blend: str, inf: dict, frame: int) -> str:
    """The file Blender writes for `frame` with the scene's own output path (// relative, # padding, extension)."""
    fp = inf.get("filepath") or "//"
    base = os.path.dirname(blend)
    if fp.startswith("//"):
        fp = os.path.join(base, fp[2:])
    if fp.endswith(("/", "\\")) or os.path.isdir(fp):
        fp = os.path.join(fp, "")
    head, tail = os.path.split(fp)
    m = list(re.finditer(r"#+", tail))
    if m:
        last = m[-1]
        name = tail[:last.start()] + str(frame).zfill(len(last.group(0))) + tail[last.end():]
    else:
        name = tail + str(frame).zfill(4)
    ext = inf.get("file_extension") or (inf.get("output") or {}).get("ext") or ".png"
    if inf.get("use_file_extension", True) and not name.lower().endswith(ext.lower()):
        name += ext
    return os.path.normpath(os.path.join(head, name))


def _candidates(shot: dict) -> list[Callable[[int], str]]:
    """Every place this shot's frames may be: the scene's output path, ProjectIQ's render queue folders and the
    Render Boost folder."""
    inf = shot.get("info") or {}
    blend = shot["path"]
    stem = Path(blend).stem
    ext = (inf.get("output") or {}).get("ext") or inf.get("file_extension") or ".png"
    out = [lambda f: _blender_frame_path(blend, inf, f)]
    boost_dir = Path(blend).with_name(f"{stem} - Render Boost")
    out.append(lambda f, d=boost_dir: str(d / f"{f:04d}{ext}"))
    try:
        from . import renderqueue
        dirs = {j["output_dir"] for j in renderqueue.jobs() if j["file"] == blend and j.get("output_dir")}
    except Exception:
        dirs = set()
    for d in dirs:
        out.append(lambda f, d=d: os.path.join(d, f"{stem}_{f:04d}{ext}"))
    return out


def frame_map(shot: dict) -> dict[int, tuple[str, float]]:
    """frame → (file, modified time) of the newest copy of each rendered frame."""
    inf = shot.get("info") or {}
    if "start" not in inf:
        return {}
    found: dict[int, tuple[str, float]] = {}
    gens = _candidates(shot)
    listing: dict[str, set] = {}
    for f in range(int(inf["start"]), int(inf["end"]) + 1):
        for g in gens:
            path = g(f)
            d = os.path.dirname(path)
            if d not in listing:
                try:
                    listing[d] = {e.name.lower(): e for e in os.scandir(d)} if os.path.isdir(d) else {}
                except OSError:
                    listing[d] = {}
            e = listing[d].get(os.path.basename(path).lower())
            if e is not None:
                try:
                    mt = e.stat().st_mtime
                except OSError:
                    continue
                if f not in found or mt > found[f][1]:
                    found[f] = (e.path, mt)
    return found


def _video_output(shot: dict) -> str | None:
    inf = shot.get("info") or {}
    if not (inf.get("output") or {}).get("video"):
        return None
    fp = _blender_frame_path(shot["path"], {**inf, "file_extension": ""}, 0)
    head = re.sub(r"0000$", "", fp)
    p = f"{head}{int(inf['start']):04d}-{int(inf['end']):04d}{inf.get('file_extension') or '.mp4'}"
    return p if os.path.exists(p) else None


STATUS_TEXT = {"done": "Rendered", "out_of_date": "Out of date", "partial": "Partly rendered",
               "not_rendered": "Not rendered", "rendering": "Rendering", "queued": "Queued", "missing": "File missing",
               "unknown": "Not read yet"}


def status(shot: dict) -> dict:
    """Where the shot stands: rendered / out of date / partly rendered / not rendered / queued / rendering."""
    p = shot["path"]
    out = {"status": "unknown", "rendered": 0, "total": 0, "stale": 0, "frames": {}, "video": None,
           "blend_mtime": None, "newest": None, "missing_frames": []}
    if not os.path.exists(p):
        out["status"] = "missing"
        return out
    out["blend_mtime"] = os.path.getmtime(p)
    try:
        from . import renderqueue
        jobs = [j for j in renderqueue.jobs(False) if j["file"] == p]
    except Exception:
        jobs = []
    inf = shot.get("info") or {}
    if "start" not in inf:
        if any(j["status"] == "rendering" for j in jobs):
            out["status"] = "rendering"
        elif jobs:
            out["status"] = "queued"
        return out
    total = int(inf["end"]) - int(inf["start"]) + 1
    out["total"] = total
    video = _video_output(shot)
    if video:
        mt = os.path.getmtime(video)
        out.update(video=video, rendered=total, newest=mt, stale=total if mt < out["blend_mtime"] else 0)
        out["status"] = "out_of_date" if out["stale"] else "done"
    else:
        fm = frame_map(shot)
        out["frames"] = fm
        out["rendered"] = len(fm)
        out["stale"] = sum(1 for _, mt in fm.values() if mt + 1 < out["blend_mtime"])
        out["newest"] = max((mt for _, mt in fm.values()), default=None)
        out["missing_frames"] = [f for f in range(int(inf["start"]), int(inf["end"]) + 1) if f not in fm]
        if not fm:
            out["status"] = "not_rendered"
        elif out["stale"]:
            out["status"] = "out_of_date"
        elif len(fm) < total:
            out["status"] = "partial"
        else:
            out["status"] = "done"
    if any(j["status"] == "rendering" for j in jobs):
        out["status"] = "rendering"
        j = next(j for j in jobs if j["status"] == "rendering")
        out["job"] = {"done": j.get("frames_done") or 0, "total": j.get("frames_total") or total}
    elif jobs:
        out["status"] = "queued"
    return out


def needs_render(st: dict) -> bool:
    return st["status"] in ("not_rendered", "out_of_date", "partial")


def worked_seconds(path: str) -> float:
    from .activity import project_key
    r = get_db().one("SELECT COALESCE(SUM(active_seconds),0) AS s FROM work_sessions WHERE project_key=?",
                     (project_key("blender", Path(path).name, path),))
    return float(r["s"] or 0)


def health(path: str) -> int | None:
    r = get_db().one("SELECT last_health FROM projects WHERE path=?", (path,))
    return int(r["last_health"]) if r and r["last_health"] is not None else None


def thumbnail(shot: dict, st: dict) -> str | None:
    """A small picture of the shot: its middle rendered frame (EXR frames are tone-mapped)."""
    fm = st.get("frames") or {}
    if not fm:
        return None
    frames = sorted(fm)
    src, mt = fm[frames[len(frames) // 2]]
    d = data_dir() / "productions" / "thumbs"
    d.mkdir(parents=True, exist_ok=True)
    out = d / (hashlib.sha1(f"{src}|{mt}".encode()).hexdigest()[:16] + ".jpg")
    if out.exists():
        return str(out)
    try:
        img = _load_image(src)
        img.thumbnail((480, 270))
        img.convert("RGB").save(out, quality=88)
        return str(out)
    except Exception:
        return None


def _load_image(path: str):
    from PIL import Image
    if path.lower().endswith(".exr"):
        import numpy as np
        from .boost import read_exr
        ch = read_exr(path)
        lay = next((k[:-2] for k in ch if k.endswith(".R")), None)
        rgb = np.stack([ch[f"{lay}.{c}"] if lay else ch[c] for c in "RGB"], -1) if lay or "R" in ch else None
        if rgb is None:
            raise ValueError("no colour")
        rgb = np.clip(rgb / (1 + rgb), 0, 1) ** (1 / 2.2)          # gentle tone map for a preview
        return Image.fromarray((rgb * 255).astype("uint8"))
    return Image.open(path)


# ------------------------------------------------------------------ the whole production
def render_rate(path: str) -> float | None:
    """Seconds per frame for this file, from its finished renders in the queue (most recent first)."""
    try:
        from . import renderqueue
        rows = [j for j in renderqueue.jobs() if j["file"] == path and j["status"] == "done"
                and j.get("started_at") and j.get("finished_at") and (j.get("frames_done") or 0) > 0]
    except Exception:
        return None
    rows.sort(key=lambda j: -(j["finished_at"] or 0))
    for j in rows:
        return max(0.01, (float(j["finished_at"]) - float(j["started_at"])) / int(j["frames_done"]))
    return None


def overview(pid: int, statuses: dict[int, dict] | None = None) -> dict:
    """Totals for the header: shots done, frames, worked time, forecast and deadline (the last two are Pro)."""
    ss = shots(pid)
    sts = statuses or {s["id"]: status(s) for s in ss}
    done = sum(1 for s in ss if sts[s["id"]]["status"] == "done")
    frames_total = sum(sts[s["id"]]["total"] for s in ss)
    frames_ok = sum(sts[s["id"]]["rendered"] - sts[s["id"]]["stale"] for s in ss)
    worked = sum(worked_seconds(s["path"]) for s in ss)
    o = {"shots": len(ss), "done": done, "frames_total": frames_total, "frames_ok": max(0, frames_ok),
         "percent": (frames_ok / frames_total) if frames_total else 0.0, "worked": worked,
         "needs": [s["id"] for s in ss if needs_render(sts[s["id"]])]}
    if pro():
        o.update(forecast(pid, ss, sts))
    return o


def forecast(pid: int, ss: list[dict] | None = None, sts: dict | None = None) -> dict:
    """How long the rest takes to render and when it would finish (Pro). Shots with no render history yet use
    the production's average speed per frame (by pixel count), and are flagged as estimates."""
    require(PRO)
    ss = ss if ss is not None else shots(pid)
    sts = sts or {s["id"]: status(s) for s in ss}
    rates = {}
    px_rates = []
    for s in ss:
        r = render_rate(s["path"])
        inf = s.get("info") or {}
        px = (inf.get("width") or 1920) * (inf.get("height") or 1080) * ((inf.get("percent") or 100) / 100) ** 2
        if r:
            rates[s["id"]] = r
            px_rates.append(r / max(1.0, px))
    per_px = sorted(px_rates)[len(px_rates) // 2] if px_rates else None
    remaining, estimated, unknown = 0.0, [], []
    per_shot = {}
    for s in ss:
        st = sts[s["id"]]
        if not needs_render(st) and st["status"] not in ("queued", "rendering"):
            continue
        todo = (st["total"] - st["rendered"] + st["stale"]) if st["total"] else 0
        if st["status"] == "rendering" and st.get("job"):
            todo = max(0, st["job"]["total"] - st["job"]["done"])
        inf = s.get("info") or {}
        r = rates.get(s["id"])
        if r is None and per_px is not None:
            px = (inf.get("width") or 1920) * (inf.get("height") or 1080) * ((inf.get("percent") or 100) / 100) ** 2
            r = per_px * px
            estimated.append(s["id"])
        if r is None:
            unknown.append(s["id"])
            continue
        per_shot[s["id"]] = todo * r
        remaining += todo * r
    p = get(pid) or {}
    finish = time.time() + remaining
    out = {"remaining_seconds": remaining, "finish_at": finish if not unknown else None,
           "per_shot_seconds": per_shot, "estimated": estimated, "unknown": unknown}
    if p.get("deadline"):
        dl = float(p["deadline"])
        out["deadline"] = dl
        out["deadline_ok"] = (finish <= dl) if not unknown else None
        out["deadline_margin"] = dl - finish
    return out


def render_order(pid: int, sts: dict | None = None) -> list[dict]:
    """Shots that need rendering, quickest first — so the most shots are finished soonest (Pro)."""
    require(PRO)
    ss = shots(pid)
    sts = sts or {s["id"]: status(s) for s in ss}
    fc = forecast(pid, ss, sts)["per_shot_seconds"]
    todo = [s for s in ss if needs_render(sts[s["id"]])]
    return sorted(todo, key=lambda s: (fc.get(s["id"], float("inf")), s["position"]))


def render_all(pid: int, sts: dict | None = None) -> list[int]:
    """Queue every shot that is out of date, partly rendered or not rendered, quickest first (Pro). Partly
    rendered shots only render their missing frames when those are one continuous run."""
    require(PRO)
    from . import renderqueue
    ids = []
    sts = sts or {s["id"]: status(s) for s in shots(pid)}
    for s in render_order(pid, sts):
        st = sts[s["id"]]
        start = end = None
        miss = st.get("missing_frames") or []
        if st["status"] == "partial" and miss and miss == list(range(miss[0], miss[-1] + 1)):
            start, end = miss[0], miss[-1]
        ids.append(renderqueue.add(s["path"], "animation", frame_start=start, frame_end=end))
    return ids


def gap_map(st: dict, inf: dict) -> list[str]:
    """One letter per frame: R rendered and current, S stale (older than the scene), M missing (Pro)."""
    if "start" not in (inf or {}):
        return []
    fm = st.get("frames") or {}
    bm = st.get("blend_mtime") or 0
    out = []
    for f in range(int(inf["start"]), int(inf["end"]) + 1):
        if f not in fm:
            out.append("M")
        elif fm[f][1] + 1 < bm:
            out.append("S")
        else:
            out.append("R")
    return out


# ------------------------------------------------------------------ animatic (Pro)
def animatic(pid: int, out_path: str, progress: Progress | None = None, cancel: threading.Event | None = None,
             width: int = 1280) -> dict:
    """The film so far as one video: every shot's latest frames in order; a shot without frames appears as a
    title card for its length. Frames of different sizes are fitted into one frame size, letterboxed."""
    require(PRO)
    import imageio_ffmpeg
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    p = progress or (lambda *_: None)
    ss = shots(pid)
    prod = get(pid) or {}
    sts = {s["id"]: status(s) for s in ss}
    fps = float(prod.get("fps") or next(((s.get("info") or {}).get("fps") for s in ss if (s.get("info") or {}).get("fps")), 24) or 24)
    height = int(round(width * 9 / 16 / 2) * 2)
    total = sum(max(1, sts[s["id"]]["total"] or int(fps * 2)) for s in ss)
    try:
        font = ImageFont.truetype("arial.ttf", 36)
        small = ImageFont.truetype("arial.ttf", 20)
    except OSError:
        font = small = ImageFont.load_default()

    def fit(img):
        img = img.convert("RGB")
        img.thumbnail((width, height))
        canvas = Image.new("RGB", (width, height), (0, 0, 0))
        canvas.paste(img, ((width - img.width) // 2, (height - img.height) // 2))
        return canvas

    def card(title, sub):
        c = Image.new("RGB", (width, height), (18, 18, 24))
        d = ImageDraw.Draw(c)
        d.text((width // 2, height // 2 - 20), title, fill=(235, 235, 240), font=font, anchor="mm")
        d.text((width // 2, height // 2 + 30), sub, fill=(150, 150, 170), font=small, anchor="mm")
        return c
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    w = imageio_ffmpeg.write_frames(out_path, (width, height), fps=fps, codec="libx264", quality=8,
                                    macro_block_size=2, output_params=["-pix_fmt", "yuv420p"])
    w.send(None)
    n = 0
    covered = missing = 0
    try:
        for s in ss:
            st = sts[s["id"]]
            inf = s.get("info") or {}
            fm = st.get("frames") or {}
            length = st["total"] or int(fps * 2)
            if not fm:
                c = np.asarray(card(s["name"], STATUS_TEXT.get(st["status"], "") + f" · {length} frames"))
                for _ in range(length):
                    w.send(c.tobytes())
                    n += 1
                missing += 1
                p(int(100 * n / max(1, total)), f"{s['name']}: title card")
                continue
            covered += 1
            last = None
            start = int(inf.get("start", min(fm)))
            for f in range(start, start + length):
                if cancel is not None and cancel.is_set():
                    raise RuntimeError("Cancelled.")
                if f in fm:
                    try:
                        last = np.asarray(fit(_load_image(fm[f][0])))
                    except Exception:
                        pass
                frame = last if last is not None else np.asarray(card(s["name"], f"frame {f} not rendered"))
                w.send(frame.tobytes())
                n += 1
                if n % 12 == 0:
                    p(int(100 * n / max(1, total)), f"{s['name']}: frame {f}")
    finally:
        w.close()
    return {"path": out_path, "frames": n, "seconds": n / fps, "shots_with_frames": covered,
            "title_cards": missing, "fps": fps}


# ------------------------------------------------------------------ producer's brief (Pro, ProjectIQ AI)
BRIEF = """You are the producer of a short film made in Blender, After Effects, Unreal Engine and DaVinci Resolve.
You get the production as JSON: each shot with its status (rendered / out of date / partly rendered / not rendered /
queued), frames rendered of total, stale frames, health score from ProjectIQ's analysis, hours worked, last saved,
notes, plus the render forecast and deadline. Write a short status brief: 1) where the film stands in one line with
the numbers; 2) the risks (out-of-date shots, low health, shots with no renders, deadline) in order of importance;
3) the next 3–5 concrete actions, naming shots. Markdown, short, no preamble."""


def brief_payload(pid: int) -> dict:
    ss = shots(pid)
    sts = {s["id"]: status(s) for s in ss}
    o = overview(pid, sts)
    prod = get(pid) or {}
    return {"production": prod.get("name"), "deadline": time.strftime("%Y-%m-%d %H:%M", time.localtime(
        float(prod["deadline"]))) if prod.get("deadline") else None,
            "forecast_hours_left": round(o.get("remaining_seconds", 0) / 3600, 1) if "remaining_seconds" in o else None,
            "shots": [{"name": s["name"], "app": s["app"], "status": STATUS_TEXT[sts[s["id"]]["status"]],
                       "frames": f"{sts[s['id']]['rendered']}/{sts[s['id']]['total']}",
                       "stale_frames": sts[s["id"]]["stale"], "health": health(s["path"]),
                       "hours_worked": round(worked_seconds(s["path"]) / 3600, 1),
                       "last_saved": time.strftime("%Y-%m-%d %H:%M", time.localtime(sts[s["id"]]["blend_mtime"]))
                       if sts[s["id"]]["blend_mtime"] else None, "notes": s.get("notes") or ""} for s in ss]}


def brief(pid: int) -> str:
    from . import ai
    require(PRO)
    ai._feature.name = PRO
    return ai.provider().chat(BRIEF, [{"role": "user", "content": "Production (JSON):\n" +
                                       ai.fit(brief_payload(pid))}], max_tokens=900)
