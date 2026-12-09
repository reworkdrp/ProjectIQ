"""Pack & share: gather a project and everything it uses into one folder (and optionally a .zip), ready to send
to someone or a render farm. The original project is never modified.

* Blender: every texture, image sequence, linked library, sound, font, movie clip and volume is copied in and the
  copy's paths are made relative, so the folder opens anywhere.
* After Effects: the project plus all footage it references, in a "(Footage)" folder. After Effects keeps
  absolute paths, so on another PC relink one missing item and it finds the rest in the same folder.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from .apps import detect_apps
from .paths import integration_script
from .runner import RunError, blender_json


def _unique_dir(parent: Path, name: str) -> Path:
    d = parent / name
    i = 2
    while d.exists():
        d = parent / f"{name} {i}"
        i += 1
    d.mkdir(parents=True)
    return d


def pack_blender(path: str, dest_parent: str, make_zip: bool = False, cancel=None) -> dict:
    exe = detect_apps()["blender"]["path"]
    if not exe or not Path(exe).exists():
        raise RunError("Blender was not found. Set its location in Settings › Connected apps.")
    if not os.path.isfile(path):
        raise RunError(f"File not found: {path}")
    dest = _unique_dir(Path(dest_parent), f"{Path(path).stem} (packed)")
    res = blender_json(exe, path, integration_script("blender", "pack_blend.py"), extra=[str(dest)],
                       timeout=3600, cancel=cancel)
    res["folder"] = str(dest)
    _readme(dest, path, res)
    if make_zip:
        res["zip"] = _zip(dest)
    return res


def pack_aftereffects(path: str, footage: list[str], dest_parent: str, make_zip: bool = False) -> dict:
    if not os.path.isfile(path):
        raise RunError(f"File not found: {path}")
    dest = _unique_dir(Path(dest_parent), f"{Path(path).stem} (packed)")
    shutil.copy2(path, dest / Path(path).name)
    fdir = dest / "(Footage)"
    fdir.mkdir()
    copied, missing, total = [], [], os.path.getsize(path)
    names: dict = {}
    for f in dict.fromkeys(footage):
        if not os.path.isfile(f):
            missing.append({"kind": "Footage", "name": Path(f).name, "path": f})
            continue
        base = Path(f).name
        if base.lower() in names and names[base.lower()] != os.path.normcase(f):
            base = f"{Path(f).stem}_{len(names)}{Path(f).suffix}"
        names[base.lower()] = os.path.normcase(f)
        shutil.copy2(f, fdir / base)
        total += os.path.getsize(fdir / base)
        copied.append({"kind": "Footage", "name": base, "files": 1})
    res = {"ok": True, "folder": str(dest), "copied": copied, "missing": missing, "bytes": total,
           "note": "Open the .aep from this folder. If After Effects says footage is missing, relink one item "
                   "from (Footage) — it then finds the rest there by itself."}
    _readme(dest, path, res)
    if make_zip:
        res["zip"] = _zip(dest)
    return res


UE_SKIP = {"deriveddatacache", "intermediate", "saved", ".vs", ".vscode", ".idea", ".git", ".svn"}


def pack_unreal(uproject: str, dest_parent: str, make_zip: bool = False, cancel=None) -> dict:
    """An Unreal project without everything the editor rebuilds (DerivedDataCache, Intermediate, Saved, IDE
    folders). Binaries stay for Blueprint-only projects (they hold prebuilt plugin DLLs); C++ projects drop them —
    the other PC rebuilds them from Source."""
    up = Path(uproject)
    if not up.is_file():
        raise RunError(f"File not found: {uproject}")
    root = up.parent
    cpp = (root / "Source").is_dir()
    skip = UE_SKIP | ({"binaries"} if cpp else set())
    dest = _unique_dir(Path(dest_parent), f"{up.stem} (packed)")
    copied, total, n = [], 0, 0
    for dirpath, dirs, files in os.walk(root):
        rel = Path(dirpath).relative_to(root)
        if cancel is not None and cancel.is_set():
            raise RunError("Cancelled.")
        if rel == Path("."):
            dirs[:] = [d for d in dirs if d.lower() not in skip]
        else:
            dirs[:] = [d for d in dirs if d.lower() not in (".vs", ".git", ".svn")]
        if Path(dest).resolve() == Path(dirpath).resolve() or Path(dest).resolve() in Path(dirpath).resolve().parents:
            dirs[:] = []
            continue
        for f in files:
            if rel == Path(".") and f.lower().endswith((".sln", ".vcxproj", ".suo")):
                continue
            s = Path(dirpath) / f
            d = dest / rel / f
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d)
            total += d.stat().st_size
            n += 1
    copied.append({"kind": "Project", "name": up.name, "files": n})
    res = {"ok": True, "folder": str(dest), "copied": copied, "missing": [], "bytes": total,
           "note": "Open the .uproject from this folder with the same engine version. The first start rebuilds "
                   "shaders and caches" + (" and compiles the C++ code." if cpp else ".")}
    _readme(dest, uproject, res)
    if make_zip:
        res["zip"] = _zip(dest)
    return res


def _zip(folder: Path) -> str:
    base = str(folder)
    return shutil.make_archive(base, "zip", root_dir=str(folder.parent), base_dir=folder.name)


def _readme(dest: Path, src: str, res: dict) -> None:
    lines = [f"Packed with ProjectIQ from: {src}", "",
             f"Files collected: {sum(c.get('files', 1) for c in res.get('copied', []))}"]
    if res.get("missing"):
        lines += ["", "Missing on the original PC (not included):"]
        lines += [f"  - {m['kind']}: {m['name']} ({m['path']})" for m in res["missing"]]
    if res.get("note"):
        lines += ["", res["note"]]
    (dest / "PACKED WITH PROJECTIQ.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def fmt_bytes(b: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if b < 1024 or unit == "GB":
            return f"{b:.0f} {unit}" if unit in ("B", "KB") else f"{b:.1f} {unit}"
        b /= 1024
    return f"{b:.1f} GB"
