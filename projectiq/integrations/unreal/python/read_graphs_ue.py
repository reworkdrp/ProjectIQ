"""Runs INSIDE the Unreal Editor (UnrealEditor-Cmd <project> -run=pythonscript -script=<this file>), launched by
ProjectIQ. Saves each material, material function, Blueprint and Niagara asset as text (the same as Asset Actions ›
Export in the Content Browser) into a temporary folder, which ProjectIQ reads the nodes from. Nothing in the project is
saved or changed.

PIQ_GRAPHS = {"out": folder, "seconds": time budget}"""
import json
import os
import time

import unreal  # type: ignore

GROUPS = {"Material": "Materials", "MaterialFunction": "Material functions",
          "MaterialFunctionMaterialLayer": "Material functions", "MaterialFunctionMaterialLayerBlend": "Material functions",
          "MaterialInstanceConstant": "Material instances", "Blueprint": "Blueprints",
          "WidgetBlueprint": "Widget Blueprints", "AnimBlueprint": "Animation Blueprints",
          "EditorUtilityBlueprint": "Blueprints", "EditorUtilityWidgetBlueprint": "Widget Blueprints",
          "GameplayAbilityBlueprint": "Blueprints", "NiagaraSystem": "Niagara systems",
          "NiagaraEmitter": "Niagara emitters", "NiagaraScript": "Niagara modules"}


def class_of(data):
    try:
        return str(data.asset_class_path.asset_name)        # 5.1 and later
    except Exception:
        return str(data.asset_class)


def export(obj, path):
    for make in (getattr(unreal, "ObjectExporterT3D", None), None):
        try:
            task = unreal.AssetExportTask()
            task.set_editor_property("object", obj)
            task.set_editor_property("filename", path)
            task.set_editor_property("automated", True)
            task.set_editor_property("prompt", False)
            task.set_editor_property("replace_identical", True)
            if make is not None:
                task.set_editor_property("exporter", make())
            unreal.Exporter.run_asset_export_task(task)
        except Exception:
            pass
        if os.path.exists(path) and os.path.getsize(path):
            return True
    return False


def write(path, data):
    with open(path + ".part", "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(path + ".part", path)


def main():
    plan = json.loads(os.environ["PIQ_GRAPHS"])
    out, until = plan["out"], time.time() + plan["seconds"]
    done, failed, left = [], [], 0
    result = {"ok": False}
    try:
        reg = unreal.AssetRegistryHelpers.get_asset_registry()
        reg.search_all_assets(True)
        found = [a for a in reg.get_assets_by_path("/Game", recursive=True) or [] if class_of(a) in GROUPS]
        order = list(dict.fromkeys(GROUPS.values()))
        found.sort(key=lambda a: (order.index(GROUPS[class_of(a)]), str(a.package_name)))
        for i, a in enumerate(found):
            if time.time() > until:
                left = len(found) - i
                break
            name = str(a.package_name)
            obj = None
            try:
                obj = a.get_asset()
            except Exception:
                pass
            f = os.path.join(out, "%06d.t3d" % i)
            if obj is not None and export(obj, f):
                done.append({"file": os.path.basename(f), "path": name, "name": str(a.asset_name),
                             "group": GROUPS[class_of(a)]})
            else:
                failed.append(name)
            obj = None
            if i % 10 == 0:
                write(os.path.join(out, "progress.json"), {"done": i + 1, "total": len(found), "name": str(a.asset_name)})
            if i % 100 == 99:
                unreal.SystemLibrary.collect_garbage()
        result = {"ok": True}
    except Exception as exc:
        result = {"ok": False, "error": str(exc)}
    result.update(assets=done, failed=failed, left=left)
    write(os.path.join(out, "result.json"), result)


main()
