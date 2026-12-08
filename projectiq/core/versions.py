"""Auto version backups: every time a Blender or After Effects project is saved, a timestamped copy is kept, so
any earlier state can be restored in one click. Copies live in Documents/ProjectIQ Versions/<project>/.

Restoring never overwrites anything silently: the version is copied next to the original as
"<name> (restored <date>).<ext>", or — only when asked — replaces the original after the current file is backed
up as a version first.
"""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from .db import get_db
from .licensing import get_license

EXTS = (".blend", ".aep", ".aepx")
FREE_KEEP = 10          # versions kept per project on the Free plan
PRO_KEEP = 200          # practically unlimited on Pro
MIN_GAP = 20            # seconds: autosaves seconds apart are one version


def root() -> Path:
    base = get_db().get_setting("versions.folder") or str(Path.home() / "Documents" / "ProjectIQ Versions")
    p = Path(base)
    p.mkdir(parents=True, exist_ok=True)
    return p


def enabled() -> bool:
    return bool(get_db().get_setting("versions.enabled", True))


def keep_limit() -> int:
    if get_license().has("versions_pro"):
        return int(get_db().get_setting("versions.keep", PRO_KEEP) or PRO_KEEP)
    return FREE_KEEP


def _folder_for(path: str) -> Path:
    import hashlib
    p = Path(path)
    tag = hashlib.sha1(os.path.normcase(os.path.abspath(path)).encode()).hexdigest()[:6]
    d = root() / f"{p.stem} ({tag})"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_versions(path: str) -> list[dict]:
    """Newest first: [{file, time, size, label}]."""
    d = _folder_for(path)
    ext = Path(path).suffix.lower()
    labels = _labels(d)
    out = []
    for f in d.iterdir():
        if f.suffix.lower() == ext and f.is_file():
            st = f.stat()
            out.append({"file": str(f), "time": st.st_mtime, "size": st.st_size, "label": labels.get(f.name, "")})
    out.sort(key=lambda v: -v["time"])
    return out


def _labels(d: Path) -> dict:
    import json
    f = d / "labels.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except (OSError, ValueError):
        return {}


def set_label(version_file: str, label: str) -> None:
    import json
    from .licensing import require
    require("versions_pro")
    d = Path(version_file).parent
    labels = _labels(d)
    if label.strip():
        labels[Path(version_file).name] = label.strip()
    else:
        labels.pop(Path(version_file).name, None)
    (d / "labels.json").write_text(json.dumps(labels, indent=1), encoding="utf-8")


def snapshot(path: str, reason: str = "save", force: bool = False) -> str | None:
    """Copy the project as it is on disk now. Returns the version's path, or None when skipped."""
    if not path or Path(path).suffix.lower() not in EXTS or not os.path.isfile(path):
        return None
    if not force and not enabled():
        return None
    existing = list_versions(path)
    st = os.stat(path)
    if existing and not force:
        last = existing[0]
        if abs(st.st_mtime - last["time"]) < MIN_GAP and st.st_size == last["size"]:
            return None             # same save seen twice
    stamp = time.strftime("%Y-%m-%d %H%M%S", time.localtime(st.st_mtime))
    p = Path(path)
    dst = _folder_for(path) / f"{p.stem} {stamp}{p.suffix}"
    i = 2
    while dst.exists():
        dst = dst.with_name(f"{p.stem} {stamp} ({i}){p.suffix}")
        i += 1
    tmp = dst.with_suffix(dst.suffix + ".part")
    shutil.copy2(path, tmp)
    os.replace(tmp, dst)
    os.utime(dst, (st.st_atime, st.st_mtime))
    prune(path)
    get_db().set_setting("versions.last", {"path": path, "file": str(dst), "time": time.time(), "reason": reason})
    return str(dst)


def prune(path: str) -> int:
    """Drop the oldest unlabelled versions beyond the plan's limit. Returns how many were removed."""
    vs = list_versions(path)
    limit = keep_limit()
    removed = 0
    for v in vs[limit:]:
        if v["label"]:
            continue
        try:
            os.remove(v["file"])
            removed += 1
        except OSError:
            pass
    return removed


def restore_copy(version_file: str, original: str) -> str:
    """Put the version next to the original as a new file. Returns its path."""
    o = Path(original)
    stamp = time.strftime("%Y-%m-%d %H%M", time.localtime(os.stat(version_file).st_mtime))
    dst = o.with_name(f"{o.stem} (restored {stamp}){o.suffix}")
    i = 2
    while dst.exists():
        dst = o.with_name(f"{o.stem} (restored {stamp} {i}){o.suffix}")
        i += 1
    shutil.copy2(version_file, dst)
    return str(dst)


def restore_replace(version_file: str, original: str) -> str:
    """Replace the original with the version; the current file is kept as a version first."""
    if os.path.isfile(original):
        snapshot(original, reason="before restore", force=True)
    tmp = original + ".piq-restore"
    shutil.copy2(version_file, tmp)
    os.replace(tmp, original)
    return original


def tracked_projects() -> list[dict]:
    """Projects that have versions: [{path, name, count, latest}]."""
    out = []
    seen = set()
    rows = get_db().query("SELECT DISTINCT path FROM work_sessions WHERE path IS NOT NULL "
                          "UNION SELECT path FROM projects")
    for r in rows:
        path = r["path"]
        if not path or path in seen or Path(path).suffix.lower() not in EXTS:
            continue
        seen.add(path)
        d = root()
        import hashlib
        tag = hashlib.sha1(os.path.normcase(os.path.abspath(path)).encode()).hexdigest()[:6]
        folder = d / f"{Path(path).stem} ({tag})"
        if not folder.exists():
            continue
        vs = [f for f in folder.iterdir() if f.suffix.lower() == Path(path).suffix.lower()]
        if vs:
            out.append({"path": path, "name": Path(path).name, "count": len(vs),
                        "latest": max(f.stat().st_mtime for f in vs)})
    out.sort(key=lambda x: -x["latest"])
    return out
