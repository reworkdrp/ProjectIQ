"""Every node, layer and effect in a project, in one shape for all four apps.

An analysis hands over {"trees": [tree, …], "notes": [str, …]}:
    tree = {"group": "Materials", "name": "Skin", "sub": "Timeline 1", "items": [item, …], "props": […]}
    item = {"name", "type", "off": bool, "unused": bool, "flags": [str], "props": [[name, value], …],
            "links": [str, …], "items": [item, …]}             (empty fields are left out)
It can be far bigger than the rest of a report, so it isn't stored in the database: each project has one compressed
file next to it, replaced by the next analysis, and the report only keeps the counts."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Iterator

from .findings import Finding
from .paths import data_dir


def folder() -> Path:
    return data_dir() / "deep"


def _file(path: str) -> Path:
    return folder() / (hashlib.sha1(os.path.normcase(str(path)).encode("utf-8", "replace")).hexdigest()[:20]
                       + ".json.gz")


def walk(items: list[dict]) -> Iterator[dict]:
    stack = [iter(items or [])]
    while stack:
        it = next(stack[-1], None)
        if it is None:
            stack.pop()
            continue
        yield it
        if it.get("items"):
            stack.append(iter(it["items"]))


def count(deep: dict) -> dict:
    groups: dict[str, dict] = {}
    for t in deep.get("trees") or []:
        g = groups.setdefault(t["group"], {"trees": 0, "items": 0})
        g["trees"] += 1
        g["items"] += sum(1 for _ in walk(t.get("items") or []))
    return groups


def save(path: str, deep: dict) -> dict:
    """Stores it and returns what the report keeps."""
    groups = count(deep)
    summary = {"groups": groups, "items": sum(g["items"] for g in groups.values()),
               "notes": deep.get("notes") or [], "at": time.time()}
    f = _file(path)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".part")
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=4) as fh:
        json.dump(dict(deep, at=summary["at"]), fh, separators=(",", ":"))
    os.replace(tmp, f)
    return summary


def load(path: str) -> dict | None:
    try:
        with gzip.open(_file(path), "rt", encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) and isinstance(d.get("trees"), list) else None
    except (OSError, ValueError, EOFError):
        return None


def remove(path: str) -> None:
    try:
        _file(path).unlink()
    except OSError:
        pass


def text_of(item: dict) -> str:
    """What the search looks through."""
    return " ".join([str(item.get("name") or ""), str(item.get("type") or ""), " ".join(item.get("flags") or []),
                     " ".join(f"{k} {v}" for k, v in item.get("props") or []),
                     " ".join(item.get("links") or [])]).lower()


def _names(hits: list[tuple[dict, dict]], n: int = 5) -> str:
    seen = list(dict.fromkeys(f"{it.get('name')} in {t['name']}" for t, it in hits))
    return ", ".join(seen[:n]) + (f" and {len(seen) - n} more" if len(seen) > n else "")


def _prop(it: dict, name: str):
    return next((v for k, v in it.get("props") or [] if k == name), None)


def insights(app: str, deep: dict) -> list[Finding]:
    """What only reading every node, layer and effect can show."""
    F: list[Finding] = []
    rows = [(t, it) for t in deep.get("trees") or [] for it in walk(t.get("items") or [])]
    where = {"blender": "Blender", "resolve": "Resolve", "aftereffects": "After Effects",
             "unreal": "Unreal"}.get(app, "")

    def add(fid, cat, sev, title, hits, text, why, fix, tags=()):
        if hits:
            F.append(Finding(fid, cat, sev, title, text.format(n=len(hits), names=_names(hits)), why, fix,
                             list(tags), len(hits)))

    if app == "blender":
        add("bl.deep_noimage", "Materials", "warning", "Image nodes with no image",
            [r for r in rows if "no image" in (r[1].get("flags") or []) and not r[1].get("unused")],
            "{n} connected image nodes have no image chosen: {names}.",
            "The render has nothing to read there, so that part of the material comes out wrong.",
            "Open each node and choose its image, or delete the node.", ["render"])
        add("bl.deep_nogroup", "Materials", "warning", "Node groups that are missing",
            [r for r in rows if "group missing" in (r[1].get("flags") or []) and not r[1].get("unused")],
            "{n} group nodes point to a node group that no longer exists: {names}.",
            "A missing group passes nothing on, so everything after it is lost.",
            "Relink the library the group came from, or replace the node.", ["render"])
        add("bl.deep_unused", "Materials", "info", "Nodes that do nothing",
            [r for r in rows if r[1].get("unused")],
            "{n} nodes aren't connected to an output: {names}.",
            "They don't slow the render down, but they make node trees harder to read and can keep unused images in "
            "the file.", "Delete the ones you don't need.")
    elif app == "resolve":
        add("rv.deep_nr", "Color", "info", "Noise reduction in the node trees",
            [r for r in rows if "noise reduction" in str(_prop(r[1], "Tools") or "").lower()],
            "{n} colour nodes use noise reduction: {names}.",
            "Noise reduction is among the slowest tools on the Color page, above all the temporal kind.",
            "Turn on node caching for these nodes (right-click the node › Node Cache › On) so they're worked out "
            "once.", ["playback", "render"])
        add("rv.deep_cacheoff", "Color", "info", "Heavy clips with a long node tree",
            [(t, {"name": t["name"]}) for t in deep.get("trees") or [] if t["group"] == "Clips" and
             sum(1 for it in walk(t.get("items") or []) if it.get("type") == "Colour node") >= 15],
            "{n} clips have 15 or more colour nodes.",
            "Every node is worked out for every frame, so these clips are the first to drop frames.",
            "Turn on the render cache (Playback › Render Cache › Smart) or cache the last heavy node.", ["playback"])
    elif app == "aftereffects":
        add("ae.deep_experr", "Expressions", "warning", "Expressions with an error",
            [r for r in rows if "expression error" in (r[1].get("flags") or [])],
            "{n} properties have a broken expression: {names}.",
            "After Effects switches a broken expression off, so the property stops moving as planned.",
            "Open the property and fix or remove its expression.", ["render"])
        add("ae.deep_offfx", "Effects", "info", "Effects that are switched off",
            [r for r in rows if r[1].get("kind") == "effect" and r[1].get("off")],
            "{n} effects are switched off: {names}.",
            "They cost nothing to render but clutter the project.", "Delete the ones you no longer need.")
    elif app == "unreal":
        add("ue.deep_tick", "Blueprints", "warning", "Blueprints that run every frame",
            [r for r in rows if "runs every frame" in (r[1].get("flags") or [])],
            "{n} Blueprints do work on Event Tick: {names}.",
            "Tick runs its nodes every single frame for every copy of the actor, a common cause of low frame rates.",
            "Use a timer or an event where it doesn't need to run each frame, or raise the tick interval.",
            ["playback"])
        heavy = []
        for t in deep.get("trees") or []:
            if t["group"] == "Materials":
                n = sum(1 for it in walk(t.get("items") or []) if "TextureSample" in str(it.get("type")))
                if n > 16:
                    heavy.append((t, {"name": f"{n} texture samples"}))
        add("ue.deep_samples", "Materials", "warning", "Materials with many texture samples", heavy,
            "{n} materials read more than 16 textures: {names}.",
            "Each texture sample costs GPU time on every pixel, and a material can run out of texture slots.",
            "Pack masks into the channels of one texture and set the Sampler Source to Shared: Wrap.", ["render"])
        add("ue.deep_unused", "Materials", "info", "Material and Blueprint nodes that do nothing",
            [r for r in rows if r[1].get("unused")],
            "{n} nodes aren't connected to anything: {names}.",
            f"{where} leaves them out of the final result, but they make graphs harder to read.",
            "Delete the ones you don't need.")
    return F
