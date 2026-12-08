"""Runs INSIDE Blender: collects a project and everything it uses into one folder, ready to send to someone or
a render farm. The original file is never saved.

blender -b --factory-startup --disable-autoexec <file> --python pack_blend.py -- <dest_dir> <out.json>

dest/<name>.blend          the project, with every path pointing inside the folder (relative)
dest/textures/  images and image sequences      dest/libraries/  linked .blend libraries
dest/sounds/    sounds                           dest/fonts/      fonts
dest/movies/    movie clips                      dest/volumes/    OpenVDB volumes
Packed (embedded) data stays packed. Anything missing on disk is listed, never silently dropped.
"""
import glob
import json
import os
import re
import shutil
import sys

import bpy  # type: ignore

argv = sys.argv[sys.argv.index("--") + 1:]
dest, out = argv[0], argv[1]
os.makedirs(dest, exist_ok=True)
copied, missing, bytes_total = [], [], 0
used_names: dict = {}


def target(sub: str, src: str) -> str:
    """dest/sub/<file name>, renamed if two different files share a name."""
    d = os.path.join(dest, sub)
    os.makedirs(d, exist_ok=True)
    base = os.path.basename(src)
    key = (sub, base.lower())
    if key in used_names and used_names[key] != os.path.normcase(src):
        stem, ext = os.path.splitext(base)
        n = 2
        while (sub, f"{stem}_{n}{ext}".lower()) in used_names:
            n += 1
        base = f"{stem}_{n}{ext}"
        key = (sub, base.lower())
    used_names[key] = os.path.normcase(src)
    return os.path.join(d, base)


def copy(src: str, dst: str) -> None:
    global bytes_total
    if not os.path.exists(dst):
        shutil.copy2(src, dst)
        bytes_total += os.path.getsize(dst)


def rel(dst: str) -> str:
    return "//" + os.path.relpath(dst, dest).replace("\\", "/")


def seq_files(path: str) -> list:
    """All frames of an image sequence like shot_0001.png → shot_*.png with the same digit count."""
    d, base = os.path.split(path)
    m = re.match(r"^(.*?)(\d+)(\.\w+)$", base)
    if not m:
        return [path]
    pat = os.path.join(d, glob.escape(m.group(1)) + "[0-9]" * len(m.group(2)) + glob.escape(m.group(3)))
    return sorted(glob.glob(pat)) or [path]


def handle(db, sub: str, kind: str, attr: str = "filepath", sequence: bool = False):
    if getattr(db, "packed_file", None) is not None or getattr(db, "library", None) is not None:
        return
    raw = getattr(db, attr, "")
    if not raw:
        return
    src = os.path.normpath(bpy.path.abspath(raw, library=getattr(db, "library", None)))
    if sequence:
        files = seq_files(src)
        if not any(os.path.isfile(f) for f in files):
            missing.append({"kind": kind, "name": db.name, "path": src})
            return
        first = None
        for f in files:
            dst = target(sub, f)
            copy(f, dst)
            first = first or dst
        setattr(db, attr, rel(target(sub, src)) if os.path.isfile(src) else rel(first))
        copied.append({"kind": kind, "name": db.name, "files": len(files)})
        return
    if not os.path.isfile(src):
        missing.append({"kind": kind, "name": db.name, "path": src})
        return
    dst = target(sub, src)
    copy(src, dst)
    setattr(db, attr, rel(dst))
    copied.append({"kind": kind, "name": db.name, "files": 1})


res = {"ok": True}
try:
    for img in bpy.data.images:
        if img.source in ("GENERATED", "VIEWER"):
            continue
        handle(img, "textures", "Image", sequence=img.source in ("SEQUENCE", "TILED") or "<UDIM>" in img.filepath)
    for lib in bpy.data.libraries:
        src = os.path.normpath(bpy.path.abspath(lib.filepath))
        if os.path.isfile(src):
            dst = target("libraries", src)
            copy(src, dst)
            lib.filepath = rel(dst)
            copied.append({"kind": "Linked library", "name": lib.name, "files": 1})
        else:
            missing.append({"kind": "Linked library", "name": lib.name, "path": src})
    for snd in bpy.data.sounds:
        handle(snd, "sounds", "Sound")
    for font in bpy.data.fonts:
        if font.filepath and font.filepath != "<builtin>":
            handle(font, "fonts", "Font")
    for clip in bpy.data.movieclips:
        handle(clip, "movies", "Movie clip", sequence=clip.source == "SEQUENCE")
    for vol in getattr(bpy.data, "volumes", []):
        handle(vol, "volumes", "Volume", sequence=getattr(vol, "is_sequence", False))
    name = os.path.basename(bpy.data.filepath) or "project.blend"
    blend_out = os.path.join(dest, name)
    bpy.ops.wm.save_as_mainfile(filepath=blend_out, copy=True, relative_remap=False, compress=True)
    bytes_total += os.path.getsize(blend_out)
    res.update(blend=blend_out, copied=copied, missing=missing, bytes=bytes_total)
except Exception as exc:  # noqa: BLE001
    res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
with open(out, "w", encoding="utf-8") as fh:
    json.dump(res, fh)
