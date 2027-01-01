"""States plainly what an analysis actually inspected, what it could not access, and what is estimated.

Reports must never imply that unavailable data was read. Every report carries this block; it is derived only
from the method used and the fields the integration really returned.
"""
from __future__ import annotations


def _has(d: dict, *keys) -> bool:
    return all(k in d and d[k] is not None for k in keys)


def blender_coverage(d: dict) -> dict:
    t = d.get("totals") or {}
    inspected = [
        "Objects, mesh data-blocks and their visibility",
        "Triangle and vertex counts after modifiers (evaluated by Blender)",
        "Modifier stacks: subdivision levels, Geometry Nodes, arrays and particle systems",
        "Duplicate meshes (exact geometry fingerprint)",
        "Every node in every material, world, light, compositor, Geometry Nodes tree and node group, with its "
        "settings and connections",
        "Volume, transmission and displacement use",
        "Image textures: resolution, channels, bit depth and file size",
        "Lights, power and shadow settings",
        "World settings" + (" and HDRI" if (d.get("world") or {}).get("hdri") else ""),
        "Render engine, samples, denoising, light bounces and output resolution",
        "Cameras",
        "External files (images, libraries, caches, sounds, VDBs) and whether they exist on this PC",
        "Embedded text blocks (listed, never executed)",
    ]
    if "instances" in t:
        inspected.insert(3, "Render-time instances (collections, particles and Geometry Nodes)")
    estimated = [
        "Render memory (textures, geometry and acceleration structures, frame buffers, volumes)",
        "Texture memory uses uncompressed sizes; actual GPU use can be lower if Blender compresses textures",
        "Render/playback cost level and the bottleneck assessment",
    ]
    unavailable = [
        "Actual render time and peak GPU memory: ProjectIQ does not render a full frame during analysis",
        "Contents of linked library files: only their paths are checked",
        "Simulation and cache contents: only their file paths are checked",
    ]
    if "instances" not in t:
        unavailable.append("Render-time instance count: this report predates it; re-analyse to collect it")
    return {"method": f"Opened read-only by Blender {d.get('blender_version') or ''} in a background process "
                      "with automatic script execution disabled.".replace("  ", " "),
            "inspected": inspected, "estimated": estimated, "unavailable": unavailable}


def resolve_coverage(d: dict) -> dict:
    if d.get("source") == "live":
        return {
            "method": "Read from the running DaVinci Resolve through its scripting API.",
            "inspected": ["Timelines and video and audio tracks", "Clips on every track",
                          "Every colour node on every clip: its label, LUT, cache mode and the tools in it, "
                          "OpenFX and noise reduction included (Resolve 19 and later)",
                          "Every Fusion node with its settings and connections",
                          "Transitions, from Resolve's own timeline export",
                          "Linked proxies, clip caches and the project's proxy, optimised media and render cache "
                          "settings", "Source codec and resolution of each clip (media pool)",
                          "Media file paths and whether they exist on this PC"],
            "estimated": ["Media decode cost and the bottleneck assessment"],
            "unavailable": ["Whether a colour node is switched on/off, and the positions of its wheels and curves: "
                            "Resolve has no command that gives these to other programs",
                            "Which clips already have optimised media or rendered cache files: Resolve only gives "
                            "the settings"],
        }
    inspected = ["Media file paths in the project and whether each exists on this PC",
                 "Source resolution and codec information where the project file stores it"]
    estimated = [
        "Counts of timelines, tracks, clips, transitions, Fusion compositions, grading nodes, OpenFX, compound "
        "clips, speed changes and noise reduction are detected from element names in the project XML and can "
        "differ slightly from what Resolve shows",
        "Proxy, optimised media and render cache use is inferred from references in the project file",
        "Media decode cost and the bottleneck assessment",
    ]
    unavailable = [
        "Codec and resolution of clips whose metadata is not stored in the export (Resolve reads it from the "
        "media itself)",
        "Whether proxy, optimised media and render cache files exist on disk",
        "Each colour and Fusion node: open the project in Resolve and analyse it there to see them",
    ]
    return {"method": "Exported .drp archive read as XML without running Resolve. Nothing in it is executed.",
            "inspected": inspected, "estimated": estimated, "unavailable": unavailable}


def ae_coverage(d: dict) -> dict:
    src = d.get("source")
    if src == "jsx":
        return {
            "method": "Exact data written by ProjectIQ_Export.jsx inside After Effects.",
            "inspected": ["Compositions with size, frame rate, duration, layer count and motion blur",
                          "Every layer: switches, blend mode, track matte, parent, timing, keyframes and "
                          "expressions", "Every effect with all its settings, and whether it's switched on",
                          "Precompositions",
                          "Footage paths and whether they exist on this PC", "Project bit depth"],
            "estimated": ["RAM preview capacity", "Relative effect cost and the bottleneck assessment"],
            "unavailable": ["Render queue and output module settings", "Disk cache settings"],
        }
    sizes = any(c.get("width") for c in d.get("compositions") or [])
    inspected = ["Compositions" + (" with frame size and frame rate" if sizes else ""),
                 "Every layer: type, switches, parent, timing, keyframes and expressions",
                 "Every effect with its settings, and whether it's switched on", "Footage paths and whether they exist on this PC"]
    if d.get("bit_depth"):
        inspected.append("Project bit depth")
    estimated = ["Expressions are counted from expression text found in the file",
                 "RAM preview capacity", "Relative effect cost and the bottleneck assessment"]
    if src == "aep" and sizes:
        estimated.insert(0, "Composition sizes and frame rates are read from the binary project at known offsets "
                            "and can be missing or wrong in some After Effects versions")
    unavailable = ["Blend modes and track mattes: open the project in After Effects and read it there",
                   "Motion blur and precomposition nesting per composition",
                   "Render queue, output module and disk cache settings"]
    if not d.get("bit_depth"):
        unavailable.append("Project bit depth")
    method = ("After Effects XML project (.aepx) read without running After Effects."
              if src == "aepx" else
              "Binary .aep project walked chunk by chunk, read-only, without running After Effects.")
    method += " For exact data, run ProjectIQ_Export.jsx in After Effects and analyse the .projectiq.json it writes."
    return {"method": method, "inspected": inspected, "estimated": estimated, "unavailable": unavailable}


def unreal_coverage(d: dict) -> dict:
    return {"method": "Project folder read directly (the .uproject, Config/*.ini, Content, Plugins, cache folders "
                      "and the newest editor log) without starting Unreal Engine.",
            "inspected": ["Engine version, C++ modules and enabled plugins",
                          "Rendering settings: Lumen, hardware ray tracing, Virtual Shadow Maps, Nanite, "
                          "anti-aliasing, texture streaming pool",
                          "Content: asset and map counts, sizes per folder, very large assets, raw source files",
                          "Level Sequences and Movie Render Queue presets (from asset headers)",
                          "Regenerable caches: DerivedDataCache, Intermediate, Saved",
                          "Problems the editor wrote to its latest log (memory, streaming pool, missing assets)"]
            + (["Every node in every material, material function, Blueprint and Niagara asset, with its settings and "
                "connections"] if d.get("deep_read") else []),
            "estimated": ["Which asset class a .uasset is, read from its header names",
                          "The bottleneck assessment"],
            "unavailable": ([] if d.get("deep_read") else ["Material, Blueprint and Niagara nodes: use “Read every "
                                                          "node” below, which opens the project in Unreal in the "
                                                          "background"]) +
                           ["Level Blueprints: Unreal doesn't let scripts export them",
                            "Per-level actor and triangle counts: these need the editor running",
                            "Settings changed only in the editor session and not yet saved to Config"]}


def coverage(app: str, d: dict) -> dict:
    try:
        fn = {"blender": blender_coverage, "resolve": resolve_coverage, "aftereffects": ae_coverage,
              "unreal": unreal_coverage}[app]
        return fn(d or {})
    except Exception:
        return {"method": "", "inspected": [], "estimated": [], "unavailable": []}
