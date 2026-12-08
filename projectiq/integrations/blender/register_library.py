"""Runs INSIDE Blender with the user's own preferences (no --factory-startup): adds ProjectIQ's Node Library
folder to Preferences › File Paths › Asset Libraries and saves the preferences, so the saved node setups show
up in Blender's Asset Browser, ready to drag into any project.

blender -b --disable-autoexec --python register_library.py -- <folder> <name> <out.json> [check]

With "check" it only reports whether the folder is registered.
"""
import json
import os
import sys

import bpy  # type: ignore

argv = sys.argv[sys.argv.index("--") + 1:]
folder, name, out = argv[0], argv[1], argv[2]
check_only = len(argv) > 3 and argv[3] == "check"


def norm(p):
    return os.path.normcase(os.path.normpath(os.path.abspath(bpy.path.abspath(p or ""))))


res = {"ok": True}
try:
    libs = bpy.context.preferences.filepaths.asset_libraries
    have = [lib for lib in libs if norm(lib.path) == norm(folder)]
    res["already"] = bool(have)
    if not have and not check_only:
        before = len(libs)
        try:
            bpy.ops.preferences.asset_library_add(directory=folder)
        except Exception:  # noqa: BLE001
            pass
        if len(libs) == before:
            new = libs.new(name=name, directory=folder) if hasattr(libs, "new") else None
            if new is None:
                raise RuntimeError("this Blender version can't add asset libraries from a script")
        lib = [lib for lib in libs if norm(lib.path) == norm(folder)][-1]
        lib.name = name
        try:
            lib.import_method = "APPEND"      # dragging adds an editable copy, not a link to the library file
        except Exception:  # noqa: BLE001
            pass
        bpy.ops.wm.save_userpref()
    res["registered"] = any(norm(lib.path) == norm(folder) for lib in libs)
    res["libraries"] = [{"name": lib.name, "path": lib.path} for lib in libs]
    res["blender"] = bpy.app.version_string
except Exception as exc:  # noqa: BLE001
    res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
with open(out, "w", encoding="utf-8") as fh:
    json.dump(res, fh)
