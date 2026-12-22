"""Pack & share: gather a project and everything it uses into one folder (and optionally a .zip), ready to send
to someone or a render farm. The original project is never modified.

* Blender: every texture, image sequence, linked library, sound, font, movie clip and volume is copied in and the
  copy's paths are made relative, so the folder opens anywhere.
* After Effects: the project plus all footage it references, in a "(Footage)" folder. After Effects keeps
  absolute paths, so on another PC relink one missing item and it finds the rest in the same folder.
* Unreal Engine: the project without the folders the editor rebuilds.
* DaVinci Resolve: the project as a .drp plus every file in its Media Pool, in a "Media" folder. Works with the
  project open in Resolve (free or Studio) or with an exported .drp.
"""
from __future__ import annotations

import os
import re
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


# "C:/x/shot.[0001-0240].exr" or "shot_[0001-0240].exr": how Resolve writes an image sequence
_SEQ = re.compile(r"^(.*?)\[(\d+)-(\d+)\](\.[^.\\/]+)$")
_SIDECARS = (".sidecar", ".xml", ".xmp", ".rmd", ".ale")          # camera files Resolve reads next to a clip


def _media_files(path: str) -> tuple[list[str], str]:
    """The files behind one Media Pool path (sequences and camera folders are several) and what kind it is."""
    m = _SEQ.match(path)
    if m:
        head, a, b, ext = m.groups()
        w = len(a)
        return [f for f in (f"{head}{i:0{w}d}{ext}" for i in range(int(a), int(b) + 1)) if os.path.isfile(f)], \
            "Image sequence"
    p = Path(path)
    if not p.is_file():
        return [], "Media"
    if p.suffix.lower() == ".r3d":                       # one RED clip is a set of files in its .RDC folder
        stem = re.sub(r"_\d{3}$", "", p.stem)
        return [str(x) for x in sorted(p.parent.iterdir()) if x.is_file() and x.stem.startswith(stem)], "Media"
    return [str(p)] + [str(p.with_suffix(e)) for e in _SIDECARS if p.with_suffix(e).is_file()], "Media"


def _pack_folders(paths: list[str]) -> dict[str, str]:
    """A short folder inside Media for each source folder: files with the same name from two folders stay apart."""
    out: dict[str, str] = {}
    used: set[str] = set()
    for p in paths:
        d = os.path.dirname(p)
        if d in out:
            continue
        base = re.sub(r"[^\w .-]+", "_", os.path.basename(d.rstrip("/\\")) or "Media").strip() or "Media"
        name, i = base, 2
        while name.lower() in used:
            name, i = f"{base} ({i})", i + 1
        used.add(name.lower())
        out[d] = name
    return out


def pack_resolve(source: str, dest_parent: str, make_zip: bool = False, cancel=None, progress=None,
                 data: dict | None = None) -> dict:
    """`source`: a .drp file, or "resolve://" for the project open in DaVinci Resolve."""
    p = progress or (lambda *_: None)
    if source.startswith("resolve://"):
        if data is None:
            from .analysis import resolve_project_data
            data = resolve_project_data(progress, cancel, need_drp=True)
        name, drp = data["file"], data.get("drp")
        if not drp or not os.path.isfile(drp):
            raise RunError("DaVinci Resolve didn't hand over the project file. In Resolve choose File › Export "
                           "Project, then pack the .drp it saves.")
        media = list(data.get("pool_files") or data.get("media_files") or [])
        media += [c["path"] for c in data.get("clips") or [] if c.get("path")]
    else:
        if not os.path.isfile(source):
            raise RunError(f"File not found: {source}")
        from ..integrations.resolve.analyze_drp import analyse_drp
        name, drp = Path(source).stem, source
        media = analyse_drp(source).get("media_files") or []
        if not media:
            raise RunError("This .drp doesn't list its media in a form ProjectIQ can read. Open the project in "
                           "DaVinci Resolve and use “Use the project open in Resolve” instead — that finds "
                           "everything.")
    media = [m for m in dict.fromkeys(os.path.normpath(m) if m else "" for m in media) if m]
    found, missing, plan = {}, [], []
    for m in media:
        files, kind = _media_files(m)
        if files:
            found[m] = kind
            plan += [(m, f) for f in files]
        else:
            missing.append({"kind": "Media", "name": os.path.basename(m), "path": m})
    need = sum(os.path.getsize(f) for _m, f in plan)
    Path(dest_parent).mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(dest_parent).free
    if need * (2 if make_zip else 1) > free:
        raise RunError(f"This project's media is {fmt_bytes(need)}" + (" (twice that with the .zip)" if make_zip else "")
                       + f" and the drive has {fmt_bytes(free)} free. Choose another drive" +
                       (" or untick the .zip." if make_zip else "."))
    safe = " ".join(re.sub(r'[<>:"/\\|?*]+', " ", name).split()).strip(" .") or "Resolve project"
    dest = _unique_dir(Path(dest_parent), f"{safe} (packed)")
    shutil.copy2(drp, dest / f"{safe}.drp")
    folders = _pack_folders([f for _m, f in plan])
    done, seen, copied = 0, set(), {}
    for m, f in plan:
        if cancel is not None and cancel.is_set():
            shutil.rmtree(dest, ignore_errors=True)
            raise RunError("Cancelled.")
        if f in seen:
            continue
        seen.add(f)
        d = dest / "Media" / folders[os.path.dirname(f)]
        d.mkdir(parents=True, exist_ok=True)
        p(int(95 * done / max(1, need)), f"Copying {os.path.basename(f)}")
        shutil.copy2(f, d / os.path.basename(f))
        done += os.path.getsize(f)
        copied[m] = copied.get(m, 0) + 1
    res = {"ok": True, "folder": str(dest), "missing": missing,
           "copied": [{"kind": "Project", "name": f"{safe}.drp", "files": 1}] +
                     [{"kind": found[m], "name": os.path.basename(m), "files": n} for m, n in copied.items()],
           "bytes": done + os.path.getsize(dest / f"{safe}.drp"),
           "note": "On the other PC: in DaVinci Resolve choose File › Import Project and pick the .drp. Clips show as "
                   "offline — in the Media Pool select them all, right-click › Relink Selected Clips, and choose the "
                   "Media folder from this pack."}
    _readme(dest, name if source.startswith("resolve://") else source, res)
    if make_zip:
        p(96, "Making the .zip")
        res["zip"] = _zip(dest)
    return res


APPS = {".blend": "blender", ".aep": "aftereffects", ".aepx": "aftereffects", ".uproject": "unreal", ".drp": "resolve"}


def pack(source: str, dest: str, make_zip: bool = False, cancel=None, progress=None) -> dict:
    """Pack any supported project: a file, or "resolve://" for the one open in DaVinci Resolve."""
    app = "resolve" if source.startswith("resolve://") else APPS.get(Path(source).suffix.lower())
    if app == "blender":
        return pack_blender(source, dest, make_zip, cancel)
    if app == "unreal":
        return pack_unreal(source, dest, make_zip, cancel)
    if app == "resolve":
        return pack_resolve(source, dest, make_zip, cancel, progress)
    if app == "aftereffects":
        from ..integrations.aftereffects import analyze_aep
        return pack_aftereffects(source, analyze_aep.analyse(source).get("footage") or [], dest, make_zip)
    raise RunError("ProjectIQ packs .blend, .aep, .uproject and .drp projects.")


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
