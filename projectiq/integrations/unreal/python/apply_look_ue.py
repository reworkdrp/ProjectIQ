"""Runs INSIDE the Unreal Editor (UnrealEditor-Cmd <project> -run=pythonscript -script=<this file>), launched by
ProjectIQ with PIQ_PLAN pointing at a JSON plan. For each look it imports the LUT texture into
/Game/ProjectIQ/Looks, duplicates the chosen level as <Level>_<Look> and adds an unbound Post Process Volume that
uses the LUT. The original level is never modified.
"""
import json
import os
import traceback

import unreal  # type: ignore


def spawn(cls):
    """Place an actor in the open level — the Editor Actor Subsystem (UE 5.x); the old Editor Level Library only
    if a build lacks the subsystem."""
    sub = unreal.get_editor_subsystem(unreal.EditorActorSubsystem) if hasattr(unreal, "EditorActorSubsystem") else None
    if sub is not None:
        return sub.spawn_actor_from_class(cls, unreal.Vector(0, 0, 0))
    return unreal.EditorLevelLibrary.spawn_actor_from_class(cls, unreal.Vector(0, 0, 0))

plan = json.load(open(os.environ["PIQ_PLAN"], encoding="utf-8"))
res = {"saved": [], "errors": []}


def import_lut(png, name):
    task = unreal.AssetImportTask()
    task.filename = png
    task.destination_path = "/Game/ProjectIQ/Looks"
    task.destination_name = "LUT_" + name
    task.automated = True
    task.replace_existing = True
    task.save = True
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    path = f"/Game/ProjectIQ/Looks/LUT_{name}"
    tex = unreal.EditorAssetLibrary.load_asset(path)
    if tex is None:
        raise RuntimeError("the LUT texture couldn't be imported")
    tex.set_editor_property("lod_group", unreal.TextureGroup.TEXTUREGROUP_COLOR_LOOKUP_TABLE)
    tex.set_editor_property("srgb", False)
    tex.set_editor_property("mip_gen_settings", unreal.TextureMipGenSettings.TMGS_NO_MIPMAPS)
    tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_VECTOR_DISPLACEMENTMAP)
    unreal.EditorAssetLibrary.save_asset(path)
    return tex, path


try:
    level = plan["level"]
    for lk in plan["looks"]:
        try:
            tex, tex_path = import_lut(lk["png"], lk["safe"])
            new_level = f"{level}_{lk['safe']}"
            if unreal.EditorAssetLibrary.does_asset_exist(new_level):
                unreal.EditorAssetLibrary.delete_asset(new_level)
            if not unreal.EditorAssetLibrary.duplicate_asset(level, new_level):
                raise RuntimeError(f"couldn't duplicate {level}")
            les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem) if hasattr(unreal, "LevelEditorSubsystem") \
                else None
            if les is not None:
                les.load_level(new_level)
            else:
                unreal.EditorLoadingAndSavingUtils.load_map(new_level)
            vol = spawn(unreal.PostProcessVolume)
            vol.set_actor_label("ProjectIQ look - " + lk["name"])
            vol.set_editor_property("unbound", True)
            vol.set_editor_property("priority", 100.0)
            s = vol.get_editor_property("settings")
            s.set_editor_property("override_color_grading_lut", True)
            s.set_editor_property("color_grading_lut", tex)
            s.set_editor_property("override_color_grading_intensity", True)
            s.set_editor_property("color_grading_intensity", 1.0)
            vol.set_editor_property("settings", s)
            les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem) if hasattr(unreal, "LevelEditorSubsystem") \
                else None
            if les is not None:
                les.save_current_level()
            else:
                unreal.EditorLoadingAndSavingUtils.save_current_level()
            res["saved"].append({"look": lk["name"], "level": new_level, "texture": tex_path})
        except Exception as exc:
            res["errors"].append(f"{lk['name']}: {exc}")
except Exception as exc:
    res["error"] = f"{exc}\n{traceback.format_exc()}"
with open(plan["result"], "w", encoding="utf-8") as fh:
    json.dump(res, fh)
