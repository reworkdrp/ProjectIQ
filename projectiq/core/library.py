"""Local creative asset library. Indexes files IN PLACE — never moves or modifies them."""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import re
import struct
import threading
import time
from pathlib import Path
from typing import Callable

from .db import get_db
from .paths import thumbs_dir

CATEGORIES = {
    "Blender": {".blend"},
    "Resolve": {".drp", ".drt"},
    "After Effects": {".aep", ".aepx"},
    "3D Models": {".fbx", ".obj", ".glb", ".gltf", ".usd", ".usdz", ".usdc", ".abc", ".stl", ".ply", ".3ds", ".dae"},
    "Textures": {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".exr", ".tga", ".bmp", ".webp", ".psd", ".dds"},
    "HDRIs": {".hdr"},
    "Videos": {".mp4", ".mov", ".mxf", ".avi", ".mkv", ".m4v", ".webm", ".braw", ".r3d", ".mts"},
    "Audio": {".wav", ".mp3", ".aif", ".aiff", ".flac", ".m4a", ".ogg", ".aac"},
    "Materials": {".sbsar", ".mtlx", ".mdl", ".mtl"},
    "Other": {".abr", ".cube", ".3dl", ".lut", ".ttf", ".otf", ".vdb", ".ies", ".pdf"},
}
EXT_CAT = {e: c for c, exts in CATEGORIES.items() for e in exts}
REFERENCE_HINT = re.compile(r"(^|[\\/_ -])(ref|refs|reference|references|moodboard|inspo|inspiration)([\\/_ -]|$)", re.I)
HDRI_HINT = re.compile(r"hdri|hdr_|_hdr|skies|sky_|environment", re.I)
PBR_SUFFIX = re.compile(r"[_\- .](basecolor|base_color|albedo|diffuse|diff|col|color|normal|nor|nrm|"
                        r"roughness|rough|metallic|metalness|metal|ao|ambientocclusion|height|disp|"
                        r"displacement|bump|specular|spec|opacity|alpha|emission|emissive)(?:[_\- .].*)?$", re.I)
SKIP_DIRS = {"$recycle.bin", "system volume information", ".git", "node_modules", "__pycache__",
             "cachedata", "cache", "render cache", "optimized media", ".thumbnails"}

Progress = Callable[[int, str], None]


def categorise(path: Path) -> str | None:
    ext = path.suffix.lower()
    cat = EXT_CAT.get(ext)
    if cat is None:
        return None
    s = str(path)
    if cat == "Textures":
        if ext == ".exr" and HDRI_HINT.search(s):
            return "HDRIs"
        if REFERENCE_HINT.search(s):
            return "References"
    return cat


def quick_hash(path: Path, size: int) -> str:
    h = hashlib.sha1(str(size).encode())
    try:
        with open(path, "rb") as fh:
            h.update(fh.read(65536))
            if size > 131072:
                fh.seek(-65536, os.SEEK_END)
                h.update(fh.read(65536))
    except OSError:
        return ""
    return h.hexdigest()


# ------------------------------------------------------------------ dimension sniffers
def exr_size(path: Path) -> tuple[int, int] | None:
    try:
        with open(path, "rb") as fh:
            head = fh.read(65536)
        i = head.find(b"dataWindow\x00box2i\x00")
        if i < 0:
            return None
        j = i + len(b"dataWindow\x00box2i\x00") + 4
        x0, y0, x1, y1 = struct.unpack("<iiii", head[j:j + 16])
        return x1 - x0 + 1, y1 - y0 + 1
    except (OSError, struct.error):
        return None


def hdr_size(path: Path) -> tuple[int, int] | None:
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096).decode("latin-1")
        m = re.search(r"[-+]Y (\d+) [-+]X (\d+)", head)
        return (int(m.group(2)), int(m.group(1))) if m else None
    except OSError:
        return None


# ------------------------------------------------------------------ .blend embedded thumbnail
def blend_thumbnail(path: Path):
    from PIL import Image
    try:
        with open(path, "rb") as fh:
            magic = fh.read(4)
        if magic[:2] == b"\x1f\x8b":
            opener = gzip.open
        elif magic == b"\x28\xb5\x2f\xfd":
            import zstandard
            def opener(p, mode="rb"):
                return zstandard.ZstdDecompressor().stream_reader(open(p, "rb"))
        else:
            opener = open
        with opener(path, "rb") as fh:
            head = fh.read(12)
            if not head.startswith(b"BLENDER"):
                return None
            ptr = 8 if head[7:8] == b"-" else 4
            endian = "<" if head[8:9] == b"v" else ">"
            bhead_size = 16 + ptr
            for _ in range(20000):
                bh = fh.read(bhead_size)
                if len(bh) < bhead_size:
                    return None
                code = bh[:4]
                length = struct.unpack(endian + "i", bh[4:8])[0]
                if code == b"TEST":
                    data = fh.read(length)
                    w, h = struct.unpack(endian + "ii", data[:8])
                    if w <= 0 or h <= 0 or w * h * 4 + 8 > len(data):
                        return None
                    img = Image.frombytes("RGBA", (w, h), data[8:8 + w * h * 4]).transpose(Image.FLIP_TOP_BOTTOM)
                    return img
                if code in (b"REND", b"GLOB") or code[:2] in (b"DN",):
                    pass
                if code == b"ENDB":
                    return None
                fh.read(length)
    except Exception:
        return None
    return None


# ------------------------------------------------------------------ 3D mesh loading (OBJ / GLB / STL)
def load_mesh(path: Path, max_faces: int = 60000) -> tuple[list, list] | None:
    ext = path.suffix.lower()
    try:
        if ext == ".obj":
            verts, faces = [], []
            with open(path, "r", errors="ignore") as fh:
                for line in fh:
                    if line.startswith("v "):
                        p = line.split()
                        verts.append((float(p[1]), float(p[2]), float(p[3])))
                    elif line.startswith("f ") and len(faces) < max_faces:
                        idx = [int(t.split("/")[0]) for t in line.split()[1:]]
                        idx = [i - 1 if i > 0 else len(verts) + i for i in idx]
                        for k in range(1, len(idx) - 1):
                            faces.append((idx[0], idx[k], idx[k + 1]))
            return verts, faces
        if ext in (".glb", ".gltf"):
            return _load_gltf(path, max_faces)
        if ext == ".stl":
            data = path.read_bytes()
            verts, faces = [], []
            if data[:5] != b"solid" or b"facet" not in data[:512]:
                n = struct.unpack("<I", data[80:84])[0]
                for i in range(min(n, max_faces)):
                    o = 84 + i * 50 + 12
                    vs = struct.unpack("<9f", data[o:o + 36])
                    b = len(verts)
                    verts += [vs[0:3], vs[3:6], vs[6:9]]
                    faces.append((b, b + 1, b + 2))
            else:
                for m in re.finditer(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data):
                    verts.append(tuple(float(x) for x in m.groups()))
                faces = [(i, i + 1, i + 2) for i in range(0, min(len(verts), max_faces * 3) - 2, 3)]
            return verts, faces
    except Exception:
        return None
    return None


def _load_gltf(path: Path, max_faces: int):
    raw = path.read_bytes()
    if raw[:4] == b"glTF":
        jlen = struct.unpack("<I", raw[12:16])[0]
        gj = json.loads(raw[20:20 + jlen])
        bin_chunk = raw[20 + jlen + 8:]
    else:
        gj = json.loads(raw)
        buf = gj["buffers"][0].get("uri", "")
        if buf.startswith("data:"):
            import base64
            bin_chunk = base64.b64decode(buf.split(",", 1)[1])
        else:
            bin_chunk = (path.parent / buf).read_bytes()
    comp_fmt = {5126: ("f", 4), 5123: ("H", 2), 5125: ("I", 4), 5121: ("B", 1)}
    ncomp = {"SCALAR": 1, "VEC3": 3}

    def read(acc_i):
        acc = gj["accessors"][acc_i]
        bv = gj["bufferViews"][acc["bufferView"]]
        fmt, size = comp_fmt[acc["componentType"]]
        n = ncomp.get(acc["type"], 1)
        off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        stride = bv.get("byteStride") or size * n
        out = []
        for i in range(acc["count"]):
            o = off + i * stride
            out.append(struct.unpack("<" + fmt * n, bin_chunk[o:o + size * n]))
        return out

    verts, faces = [], []
    for mesh in gj.get("meshes", []):
        for prim in mesh.get("primitives", []):
            if "POSITION" not in prim.get("attributes", {}):
                continue
            base = len(verts)
            verts += read(prim["attributes"]["POSITION"])
            if "indices" in prim:
                idx = [i[0] for i in read(prim["indices"])]
            else:
                idx = list(range(len(verts) - base))
            for k in range(0, len(idx) - 2, 3):
                faces.append((base + idx[k], base + idx[k + 1], base + idx[k + 2]))
                if len(faces) >= max_faces:
                    return verts, faces
    return verts, faces


def render_mesh(verts, faces, size=(320, 240), yaw=0.6, pitch=0.35, bg=(24, 25, 28), up_z=False):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", size, bg)
    if not verts or not faces:
        return img
    xs, ys, zs = zip(*verts)
    cx, cy, cz = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, (min(zs) + max(zs)) / 2
    ext = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)) or 1
    cyaw, syaw, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    proj = []
    for x, y, z in verts:
        x, y, z = (x - cx) / ext, (y - cy) / ext, (z - cz) / ext
        if up_z:
            y, z = z, -y
        x, z = x * cyaw + z * syaw, -x * syaw + z * cyaw
        y, z = y * cp - z * sp, y * sp + z * cp
        proj.append((x, y, z))
    scale = min(size) * 0.8
    ox, oy = size[0] / 2, size[1] / 2
    tris = []
    light = (0.4, 0.7, 0.6)
    ln = math.sqrt(sum(c * c for c in light))
    light = tuple(c / ln for c in light)
    step = max(1, len(faces) // 40000)
    for f in faces[::step]:
        try:
            a, b, c = proj[f[0]], proj[f[1]], proj[f[2]]
        except IndexError:
            continue
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        nl = math.sqrt(nx * nx + ny * ny + nz * nz) or 1
        shade = abs((nx * light[0] + ny * light[1] + nz * light[2]) / nl)
        tris.append(((a[2] + b[2] + c[2]) / 3, shade, a, b, c))
    tris.sort(key=lambda t: t[0])
    d = ImageDraw.Draw(img)
    for _, shade, a, b, c in tris:
        g = int(70 + 150 * shade)
        col = (int(g * 0.92), int(g * 0.95), g)
        d.polygon([(ox + a[0] * scale, oy - a[1] * scale), (ox + b[0] * scale, oy - b[1] * scale),
                   (ox + c[0] * scale, oy - c[1] * scale)], fill=col)
    return img


def material_sphere(albedo_path: Path | None, size: int = 256, normal_path: Path | None = None,
                    bg=(24, 25, 28)):
    """Render a shaded sphere preview using a PBR texture set."""
    from PIL import Image
    tex = Image.open(albedo_path).convert("RGB") if albedo_path else None
    if tex:
        tex.thumbnail((512, 512))
    tw, th = tex.size if tex else (1, 1)
    tp = tex.load() if tex else None
    img = Image.new("RGB", (size, size), bg)
    px = img.load()
    r = size * 0.42
    c = size / 2
    L = (-0.5, 0.6, 0.62)
    for y in range(size):
        for x in range(size):
            dx, dy = (x - c) / r, (c - y) / r
            d2 = dx * dx + dy * dy
            if d2 > 1:
                continue
            dz = math.sqrt(1 - d2)
            u = 0.5 + math.atan2(dx, dz) / (2 * math.pi)
            v = 0.5 - math.asin(dy) / math.pi
            base = tp[int(u * 2 * tw) % tw, int(v * th) % th] if tp else (180, 180, 185)
            diff = max(0.0, dx * L[0] + dy * L[1] + dz * L[2])
            spec = max(0.0, dz * 0.0 + (dx * L[0] + dy * L[1] + dz * L[2])) ** 24 * 0.35
            k = 0.18 + 0.82 * diff
            px[x, y] = tuple(min(255, int(ch * k + 255 * spec)) for ch in base)
    return img


# ------------------------------------------------------------------ thumbnails
def make_thumbnail(path: Path, cat: str, key: str) -> tuple[str | None, int | None, int | None]:
    from PIL import Image
    out = thumbs_dir() / f"{key}.jpg"
    w = h = None
    try:
        img = None
        ext = path.suffix.lower()
        if cat in ("Textures", "References") and ext not in (".exr", ".psd", ".dds"):
            Image.MAX_IMAGE_PIXELS = 400_000_000
            with Image.open(path) as im:
                w, h = im.size
                im.draft("RGB", (512, 512))
                img = im.convert("RGB")
        elif ext == ".psd":
            with Image.open(path) as im:
                w, h = im.size
                img = im.convert("RGB")
        elif ext == ".exr":
            s = exr_size(path)
            w, h = s if s else (None, None)
        elif ext == ".hdr":
            s = hdr_size(path)
            w, h = s if s else (None, None)
        elif cat == "Blender":
            img = blend_thumbnail(path)
            if img is not None:
                bg = Image.new("RGB", img.size, (24, 25, 28))
                bg.paste(img, mask=img.getchannel("A"))
                img = bg
        elif cat == "3D Models":
            mesh = load_mesh(path)
            if mesh and mesh[0]:
                img = render_mesh(*mesh, size=(400, 300), up_z=ext == ".stl")
        elif cat == "Videos" and ext not in (".braw", ".r3d"):
            from .runner import ffmpeg_exe, run_hidden
            ff = ffmpeg_exe()
            if ff:
                tmp = thumbs_dir() / f"{key}_v.jpg"
                run_hidden([ff, "-y", "-loglevel", "error", "-ss", "1", "-i", str(path), "-frames:v", "1",
                            "-vf", "scale=480:-2", str(tmp)], timeout=30)
                if tmp.exists():
                    with Image.open(tmp) as im:
                        img = im.convert("RGB")
                    tmp.unlink(missing_ok=True)
        if img is not None:
            img.thumbnail((400, 300))
            img.save(out, "JPEG", quality=84)
            return str(out), w, h
    except Exception:
        pass
    return None, w, h


# ------------------------------------------------------------------ indexing
def add_root(path: str) -> int:
    db = get_db()
    row = db.one("SELECT id FROM library_roots WHERE path=?", (path,))
    if row:
        return int(row["id"])
    return int(db.execute("INSERT INTO library_roots(path, added_at) VALUES(?,?)", (path, time.time())).lastrowid)


def remove_root(root_id: int) -> None:
    get_db().execute("DELETE FROM library_roots WHERE id=?", (root_id,))


def scan_root(root_id: int, progress: Progress | None = None, cancel: threading.Event | None = None) -> dict:
    db = get_db()
    p = progress or (lambda *_: None)
    root = db.one("SELECT * FROM library_roots WHERE id=?", (root_id,))
    if not root:
        return {}
    base = Path(root["path"])
    p(2, f"Listing files in {base}")
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            if fn.lower().endswith((".blend1", ".blend2", ".tmp")):
                continue
            fp = Path(dirpath) / fn
            if categorise(fp):
                files.append(fp)
        if cancel is not None and cancel.is_set():
            return {}
    existing = {r["path"]: r for r in db.query("SELECT id, path, mtime, size FROM assets WHERE root_id=?", (root_id,))}
    seen = set()
    added = updated = 0
    rows = []
    for i, fp in enumerate(files):
        if cancel is not None and cancel.is_set():
            break
        sp = str(fp)
        seen.add(sp)
        try:
            st = fp.stat()
        except OSError:
            continue
        old = existing.get(sp)
        if old and abs(old["mtime"] - st.st_mtime) < 1 and old["size"] == st.st_size:
            continue
        if i % 5 == 0:
            p(5 + int(90 * i / max(1, len(files))), f"Indexing {fp.name}")
        cat = categorise(fp)
        qh = quick_hash(fp, st.st_size)
        thumb, w, h = make_thumbnail(fp, cat, qh or hashlib.sha1(sp.encode()).hexdigest())
        if cat in ("Textures", "HDRIs") and w and h and fp.suffix.lower() in (".exr", ".hdr") and abs(w / h - 2) < 0.05:
            cat = "HDRIs"
        rows.append((root_id, sp, fp.name, fp.suffix.lower(), cat, st.st_size, st.st_mtime, qh, w, h, thumb))
        if old:
            updated += 1
        else:
            added += 1
        if len(rows) >= 50:
            _flush(db, rows)
            rows = []
    _flush(db, rows)
    removed = [r["id"] for p_, r in existing.items() if p_ not in seen and not p_.endswith(".pbr")]
    if removed and not (cancel is not None and cancel.is_set()):
        db.executemany("DELETE FROM assets WHERE id=?", [(i,) for i in removed])
    _detect_pbr_sets(db, root_id)
    for m in db.query("SELECT id, meta FROM assets WHERE root_id=? AND ext='.pbr'", (root_id,)):
        try:
            maps = json.loads(m["meta"] or "{}")
        except ValueError:
            maps = {}
        if not any(os.path.exists(v) for v in maps.values()):
            db.execute("DELETE FROM assets WHERE id=?", (m["id"],))
    db.execute("UPDATE library_roots SET last_scan=? WHERE id=?", (time.time(), root_id))
    p(100, "Library up to date")
    return {"files": len(files), "added": added, "updated": updated, "removed": len(removed)}


def _flush(db, rows):
    if rows:
        db.executemany(
            "INSERT INTO assets(root_id, path, name, ext, category, size, mtime, quick_hash, width, height, thumb) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET name=excluded.name, ext=excluded.ext, "
            "category=excluded.category, size=excluded.size, mtime=excluded.mtime, quick_hash=excluded.quick_hash, "
            "width=excluded.width, height=excluded.height, thumb=excluded.thumb", rows)


def _detect_pbr_sets(db, root_id: int) -> None:
    """Group texture maps that share a base name into virtual Material assets."""
    texs = db.query("SELECT path, name, thumb FROM assets WHERE root_id=? AND category='Textures'", (root_id,))
    groups: dict[tuple[str, str], dict] = {}
    for t in texs:
        m = PBR_SUFFIX.search(Path(t["name"]).stem)
        if not m:
            continue
        base = Path(t["name"]).stem[:m.start()]
        key = (str(Path(t["path"]).parent), base.lower())
        g = groups.setdefault(key, {"base": base, "maps": {}})
        g["maps"][m.group(1).lower()] = t["path"]
    for (folder, _), g in groups.items():
        maps = g["maps"]
        albedo = next((maps[k] for k in ("basecolor", "base_color", "albedo", "diffuse", "diff", "col", "color")
                       if k in maps), None)
        if not albedo or len(maps) < 2:
            continue
        vpath = f"{folder}{os.sep}{g['base'] or 'material'}.pbr"
        key = hashlib.sha1(vpath.encode()).hexdigest()
        thumb = thumbs_dir() / f"{key}_mat.jpg"
        if not thumb.exists():
            try:
                material_sphere(Path(albedo), 240).save(thumb, "JPEG", quality=86)
            except Exception:
                thumb = None
        db.execute(
            "INSERT INTO assets(root_id, path, name, ext, category, size, mtime, quick_hash, thumb, meta) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET thumb=excluded.thumb, meta=excluded.meta",
            (root_id, vpath, (g["base"] or Path(folder).name).strip("_- ") or "Material", ".pbr", "Materials", 0,
             time.time(), "", str(thumb) if thumb else None, json.dumps(maps)))


# ------------------------------------------------------------------ queries
def search(text: str = "", category: str | None = None, favourites: bool = False, tag: str | None = None,
           collection_id: int | None = None, limit: int = 2000):
    sql = "SELECT a.* FROM assets a"
    params: list = []
    where = []
    if collection_id:
        sql += " JOIN collection_assets ca ON ca.asset_id=a.id"
        where.append("ca.collection_id=?")
        params.append(collection_id)
    if text:
        where.append("(a.name LIKE ? OR a.path LIKE ? OR a.tags LIKE ?)")
        params += [f"%{text}%"] * 3
    if category and category != "All":
        where.append("a.category=?")
        params.append(category)
    if favourites:
        where.append("a.favourite=1")
    if tag:
        where.append("(',' || a.tags || ',') LIKE ?")
        params.append(f"%,{tag},%")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY a.mtime DESC LIMIT ?"
    params.append(limit)
    return get_db().query(sql, params)


def category_counts() -> dict[str, int]:
    return {r["category"]: r["n"] for r in get_db().query("SELECT category, COUNT(*) n FROM assets GROUP BY category")}


def duplicates() -> list[list]:
    db = get_db()
    groups = db.query("SELECT quick_hash, COUNT(*) n, SUM(size) s FROM assets WHERE quick_hash != '' "
                      "AND category NOT IN ('Materials') GROUP BY quick_hash, size HAVING n > 1 ORDER BY s DESC")
    return [db.query("SELECT * FROM assets WHERE quick_hash=? ORDER BY path", (g["quick_hash"],)) for g in groups]


def set_favourite(asset_id: int, fav: bool) -> None:
    get_db().execute("UPDATE assets SET favourite=? WHERE id=?", (1 if fav else 0, asset_id))


def set_tags(asset_id: int, tags: list[str]) -> None:
    clean = ",".join(sorted({t.strip().lower() for t in tags if t.strip()}))
    get_db().execute("UPDATE assets SET tags=? WHERE id=?", (clean, asset_id))


def all_tags() -> list[str]:
    tags = set()
    for r in get_db().query("SELECT tags FROM assets WHERE tags != ''"):
        tags.update(t for t in r["tags"].split(",") if t)
    return sorted(tags)


def touch(asset_id: int) -> None:
    get_db().execute("UPDATE assets SET last_accessed=? WHERE id=?", (time.time(), asset_id))


def collections():
    return get_db().query("SELECT c.*, (SELECT COUNT(*) FROM collection_assets ca WHERE ca.collection_id=c.id) n "
                          "FROM collections c ORDER BY name")


def create_collection(name: str) -> int:
    return int(get_db().execute("INSERT OR IGNORE INTO collections(name) VALUES(?)", (name,)).lastrowid)


def add_to_collection(cid: int, asset_ids: list[int]) -> None:
    get_db().executemany("INSERT OR IGNORE INTO collection_assets VALUES(?,?)", [(cid, a) for a in asset_ids])


def delete_collection(cid: int) -> None:
    get_db().execute("DELETE FROM collections WHERE id=?", (cid,))


def find_by_name(filename: str):
    return get_db().query("SELECT * FROM assets WHERE name=? COLLATE NOCASE", (filename,))


def project_dependencies(report: dict) -> list[dict]:
    """Normalise dependencies from a report and suggest relocations for missing files from the index."""
    app = report.get("app")
    s = report.get("stats", {})
    deps = []
    if app == "blender":
        for d in s.get("dependencies", []):
            deps.append({"type": d["type"], "path": d["path"], "exists": d["exists"]})
    elif app == "resolve":
        missing = set(s.get("missing_media", []))
        deps = [{"type": "media", "path": m, "exists": m not in missing} for m in s.get("media_files", [])]
    else:
        missing = set(s.get("missing_footage", []))
        deps = [{"type": "footage", "path": m, "exists": m not in missing} for m in s.get("footage", [])]
    for d in deps:
        if not d["exists"]:
            name = re.split(r"[\\/]", d["path"])[-1]
            d["candidates"] = [r["path"] for r in find_by_name(name)][:3]
    return deps


def metadata(asset) -> dict:
    p = Path(asset["path"])
    md = {"Name": asset["name"], "Category": asset["category"], "Location": str(p.parent),
          "Size": asset["size"], "Modified": time.strftime("%d %b %Y %H:%M", time.localtime(asset["mtime"]))}
    if asset["width"]:
        md["Dimensions"] = f"{asset['width']} × {asset['height']}"
    if asset["category"] == "Materials" and (asset["meta"] or "").startswith("{"):
        try:
            md["Maps"] = ", ".join(json.loads(asset["meta"]).keys())
        except ValueError:
            pass
    if asset["category"] == "3D Models" and p.suffix.lower() in (".obj", ".glb", ".gltf", ".stl"):
        mesh = load_mesh(p, max_faces=2_000_000)
        if mesh:
            md["Vertices"] = f"{len(mesh[0]):,}"
            md["Triangles"] = f"{len(mesh[1]):,}"
    return md


# ================================================================ Premium Asset Library (Pro)
SORTS = {"newest": "a.mtime DESC", "oldest": "a.mtime ASC", "name": "a.name COLLATE NOCASE ASC",
         "largest": "a.size DESC", "resolution": "COALESCE(a.width * a.height, 0) DESC",
         "recent": "COALESCE(a.last_accessed, 0) DESC"}


def advanced_search(rules: dict, limit: int = 3000):
    """Filter assets with any combination of rules (all optional):
    text, categories [..], exts ['.png', ..], min_width, min_height, size_min_mb, size_max_mb,
    modified_within_days, tags_all [..], tags_any [..], untagged, favourites, duplicates_only, collection_id, sort."""
    r = rules or {}
    sql = "SELECT a.* FROM assets a"
    where, params = [], []
    if r.get("collection_id"):
        sql += " JOIN collection_assets ca ON ca.asset_id=a.id"
        where.append("ca.collection_id=?")
        params.append(int(r["collection_id"]))
    if r.get("text"):
        where.append("(a.name LIKE ? OR a.path LIKE ? OR a.tags LIKE ?)")
        params += [f"%{r['text']}%"] * 3
    cats = [c for c in r.get("categories") or [] if c]
    if cats:
        where.append(f"a.category IN ({','.join('?' * len(cats))})")
        params += cats
    exts = [("." + e.lower().lstrip(".")) for e in r.get("exts") or [] if e]
    if exts:
        where.append(f"LOWER(a.ext) IN ({','.join('?' * len(exts))})")
        params += exts
    if r.get("min_width"):
        where.append("COALESCE(a.width, 0) >= ?")
        params.append(int(r["min_width"]))
    if r.get("min_height"):
        where.append("COALESCE(a.height, 0) >= ?")
        params.append(int(r["min_height"]))
    if r.get("size_min_mb"):
        where.append("a.size >= ?")
        params.append(float(r["size_min_mb"]) * 1024 * 1024)
    if r.get("size_max_mb"):
        where.append("a.size <= ?")
        params.append(float(r["size_max_mb"]) * 1024 * 1024)
    if r.get("modified_within_days"):
        where.append("a.mtime >= ?")
        params.append(time.time() - float(r["modified_within_days"]) * 86400)
    for t in r.get("tags_all") or []:
        where.append("(',' || a.tags || ',') LIKE ?")
        params.append(f"%,{t.strip().lower()},%")
    any_tags = [t.strip().lower() for t in r.get("tags_any") or [] if t.strip()]
    if any_tags:
        where.append("(" + " OR ".join("(',' || a.tags || ',') LIKE ?" for _ in any_tags) + ")")
        params += [f"%,{t},%" for t in any_tags]
    if r.get("untagged"):
        where.append("(a.tags IS NULL OR a.tags = '')")
    if r.get("favourites"):
        where.append("a.favourite=1")
    if r.get("duplicates_only"):
        where.append("a.quick_hash != '' AND a.category != 'Materials' AND EXISTS (SELECT 1 FROM assets b WHERE "
                     "b.quick_hash=a.quick_hash AND b.size=a.size AND b.id != a.id)")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY " + SORTS.get(r.get("sort") or "newest", SORTS["newest"]) + " LIMIT ?"
    params.append(int(limit))
    return get_db().query(sql, params)


def bulk_tag(asset_ids: list[int], add: list[str] | None = None, remove: list[str] | None = None) -> int:
    """Adds/removes tags on many assets at once. Tags only live in ProjectIQ; files are never touched."""
    add_set = {t.strip().lower() for t in add or [] if t.strip()}
    rm_set = {t.strip().lower() for t in remove or [] if t.strip()}
    db = get_db()
    n = 0
    for aid in asset_ids:
        row = db.one("SELECT tags FROM assets WHERE id=?", (aid,))
        if row is None:
            continue
        cur = {t for t in (row["tags"] or "").split(",") if t}
        new = (cur | add_set) - rm_set
        if new != cur:
            db.execute("UPDATE assets SET tags=? WHERE id=?", (",".join(sorted(new)), aid))
            n += 1
    return n


def save_smart_collection(name: str, rules: dict) -> int:
    name = name.strip()
    if not name:
        raise ValueError("Give the smart collection a name.")
    db = get_db()
    db.execute("INSERT INTO smart_collections(name, rules) VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET "
               "rules=excluded.rules", (name, json.dumps(rules)))
    return int(db.one("SELECT id FROM smart_collections WHERE name=?", (name,))["id"])


def smart_collections() -> list[dict]:
    out = []
    for r in get_db().query("SELECT * FROM smart_collections ORDER BY name COLLATE NOCASE"):
        try:
            out.append({"id": r["id"], "name": r["name"], "rules": json.loads(r["rules"])})
        except ValueError:
            pass
    return out


def delete_smart_collection(cid: int) -> None:
    get_db().execute("DELETE FROM smart_collections WHERE id=?", (cid,))


def extensions() -> list[str]:
    return [r["ext"] for r in get_db().query("SELECT DISTINCT LOWER(ext) ext FROM assets ORDER BY ext") if r["ext"]]
