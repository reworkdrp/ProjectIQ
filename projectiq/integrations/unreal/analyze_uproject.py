"""Reads an Unreal Engine 5 project folder directly (no engine needed): the .uproject, Config/*.ini, Content,
Plugins and the regenerable cache folders, plus the newest editor log for real problems the editor reported."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

CACHE_DIRS = ("DerivedDataCache", "Intermediate", "Saved", "Binaries", ".vs")
RAW_EXTS = {".fbx", ".obj", ".png", ".jpg", ".jpeg", ".tga", ".psd", ".exr", ".hdr", ".tif", ".tiff", ".wav",
            ".mp3", ".mp4", ".mov", ".abc", ".usd", ".usda", ".usdc", ".blend", ".max", ".ma", ".mb", ".zip"}
HEAVY_PLUGINS = {"HairStrands", "Water", "ChaosCloth", "ChaosVehiclesPlugin", "Niagara", "MovieRenderPipeline",
                 "VirtualProductionUtilities", "nDisplay", "PixelStreaming", "OpenXR", "MetaHuman", "Groom",
                 "ProceduralContentGeneration", "PCG", "ModelingToolsEditorMode", "Landmass", "GeometryScripting",
                 "DMXEngine", "LiveLink", "RigLogic", "ChaosCaching", "Fracture", "MLDeformerFramework"}
LOG_PATTERNS = {
    "streaming_pool": re.compile(r"texture streaming pool over|streaming pool over budget|over budget", re.I),
    "shader_compile": re.compile(r"Compiling\s+(\d+)\s+shaders", re.I),
    "out_of_memory": re.compile(r"out of video memory|ran out of memory|OutOfMemory|D3D12.*DEVICE_REMOVED", re.I),
    "missing_asset": re.compile(r"Failed to load|Can't find file|Couldn't find", re.I),
    "lumen_df": re.compile(r"Mesh distance fields are disabled|requires.*distance fields", re.I),
}


def _ini(path: Path) -> dict:
    """{section: {key: last value}} — UE ini allows +Key/-Key/.Key array syntax; the last plain value wins."""
    out: dict = {}
    sec = None
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            sec = line[1:-1]
            out.setdefault(sec, {})
            continue
        if "=" in line and sec is not None:
            k, v = line.split("=", 1)
            k = k.strip().lstrip("+-.!")
            out[sec][k] = v.strip()
    return out


def _dir_size(p: Path, cap_files: int = 400_000) -> tuple[int, int]:
    size = n = 0
    for root, _dirs, files in os.walk(p):
        for f in files:
            try:
                size += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
            n += 1
            if n >= cap_files:
                return size, n
    return size, n


def cvar(cfg: dict, name: str, default=None):
    """Console variable from [/Script/Engine.RendererSettings] or [SystemSettings]."""
    for sec in ("/Script/Engine.RendererSettings", "SystemSettings", "ConsoleVariables"):
        v = cfg.get(sec, {}).get(name)
        if v is not None:
            return v
    return default


def _truthy(v) -> bool | None:
    if v is None:
        return None
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _asset_kind(path: Path) -> str | None:
    """Best-effort class of a .uasset from the names in its header (no engine needed)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(65536)
    except OSError:
        return None
    for kind in ("LevelSequence", "MoviePipelinePrimaryConfig", "MoviePipelineMasterConfig", "Texture2D",
                 "StaticMesh", "SkeletalMesh", "Material", "NiagaraSystem", "SoundWave"):
        if kind.encode() in head:
            return kind
    return None


def analyse(uproject: str) -> dict:
    up = Path(uproject)
    root = up.parent
    try:
        desc = json.loads(up.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise ValueError(f"This .uproject file couldn't be read ({e}).")
    if not isinstance(desc, dict) or "FileVersion" not in desc and "EngineAssociation" not in desc:
        raise ValueError("This isn't an Unreal Engine project file.")
    engine_cfg = _ini(root / "Config" / "DefaultEngine.ini")
    game_cfg = _ini(root / "Config" / "DefaultGame.ini")
    plugins_enabled = [p.get("Name") for p in desc.get("Plugins", []) if p.get("Enabled")]
    plugins_disabled = [p.get("Name") for p in desc.get("Plugins", []) if p.get("Enabled") is False]
    project_plugins = sorted(p.name for p in (root / "Plugins").glob("*") if p.is_dir()) if (root / "Plugins").is_dir() else []

    # ---- Content
    content = root / "Content"
    assets = maps = 0
    content_size = 0
    raw = []
    big = []
    sequences, mrq_presets = [], []
    by_folder: dict[str, int] = {}
    scanned = 0
    if content.is_dir():
        for r, _d, files in os.walk(content):
            for f in files:
                fp = Path(r) / f
                try:
                    sz = fp.stat().st_size
                except OSError:
                    continue
                content_size += sz
                rel = fp.relative_to(content)
                top = rel.parts[0] if len(rel.parts) > 1 else "(root)"
                by_folder[top] = by_folder.get(top, 0) + sz
                ext = fp.suffix.lower()
                if ext == ".uasset":
                    assets += 1
                    if sz > 150 * 1024 ** 2:
                        big.append({"path": str(rel).replace("\\", "/"), "bytes": sz})
                    if scanned < 4000 and sz < 8 * 1024 ** 2:      # class from the header: sequences & MRQ presets
                        scanned += 1
                        kind = _asset_kind(fp)
                        game_path = "/Game/" + str(rel.with_suffix("")).replace("\\", "/")
                        if kind == "LevelSequence":
                            sequences.append(game_path)
                        elif kind in ("MoviePipelinePrimaryConfig", "MoviePipelineMasterConfig"):
                            mrq_presets.append(game_path)
                elif ext == ".umap":
                    maps += 1
                elif ext in RAW_EXTS:
                    raw.append({"path": str(rel).replace("\\", "/"), "bytes": sz})
    map_list = sorted("/Game/" + str(p.relative_to(content).with_suffix("")).replace("\\", "/")
                      for p in content.rglob("*.umap"))[:200] if content.is_dir() else []

    # ---- caches (all regenerated by the editor)
    caches = {}
    for d in CACHE_DIRS:
        p = root / d
        if p.is_dir():
            caches[d] = _dir_size(p)[0]
    saved_parts = {}
    for d in ("Autosaves", "Backup", "Crashes", "Logs", "StagedBuilds", "ShaderDebugInfo"):
        p = root / "Saved" / d
        if p.is_dir():
            saved_parts[d] = _dir_size(p)[0]

    # ---- the newest editor log
    log_hits = {k: 0 for k in LOG_PATTERNS}
    shaders = 0
    logs = sorted((root / "Saved" / "Logs").glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True) \
        if (root / "Saved" / "Logs").is_dir() else []
    if logs:
        try:
            with open(logs[0], encoding="utf-8", errors="replace") as fh:
                for i, line in enumerate(fh):
                    if i > 400_000:
                        break
                    for k, rx in LOG_PATTERNS.items():
                        m = rx.search(line)
                        if m:
                            log_hits[k] += 1
                            if k == "shader_compile" and m.groups():
                                shaders = max(shaders, int(m.group(1)))
        except OSError:
            pass

    rs = {k: cvar(engine_cfg, k) for k in (
        "r.DynamicGlobalIlluminationMethod", "r.ReflectionMethod", "r.Shadow.Virtual.Enable", "r.RayTracing",
        "r.Lumen.HardwareRayTracing", "r.GenerateMeshDistanceFields", "r.Nanite.ProjectEnabled",
        "r.AntiAliasingMethod", "r.DefaultFeature.MotionBlur", "r.DefaultFeature.AutoExposure",
        "r.Streaming.PoolSize", "r.SkinCache.CompileShaders", "r.VirtualTextures", "r.Lumen.TraceMeshSDFs",
        "r.DefaultFeature.Bloom", "r.DefaultFeature.AmbientOcclusion", "r.Substrate", "r.MSAACount",
        "r.ScreenPercentage", "r.Tonemapper.Sharpen", "r.CustomDepth", "r.ForwardShading",
        "r.RayTracing.Shadows", "r.Lumen.Reflections.HardwareRayTracing", "r.PathTracing")}
    rhi = engine_cfg.get("/Script/WindowsTargetPlatform.WindowsTargetSettings", {}).get("DefaultGraphicsRHI", "")
    return {
        "file": str(up), "name": up.stem, "engine": str(desc.get("EngineAssociation", "")),
        "description": desc.get("Description", ""), "cpp": bool(desc.get("Modules")) or (root / "Source").is_dir(),
        "modules": [m.get("Name") for m in desc.get("Modules", [])],
        "plugins_enabled": plugins_enabled, "plugins_disabled": plugins_disabled, "project_plugins": project_plugins,
        "heavy_plugins": sorted(p for p in plugins_enabled if p in HEAVY_PLUGINS),
        "renderer": rs, "rhi": rhi.split("_")[-1] if rhi else "",
        "game": {"packaging": game_cfg.get("/Script/UnrealEd.ProjectPackagingSettings", {})},
        "content": {"assets": assets, "maps": maps, "bytes": content_size,
                    "folders": dict(sorted(by_folder.items(), key=lambda kv: -kv[1])[:12]),
                    "raw_files": sorted(raw, key=lambda r: -r["bytes"])[:40], "raw_count": len(raw),
                    "raw_bytes": sum(r["bytes"] for r in raw),
                    "big_assets": sorted(big, key=lambda r: -r["bytes"])[:25]},
        "maps": map_list, "sequences": sorted(set(sequences))[:100], "mrq_presets": sorted(set(mrq_presets))[:50],
        "caches": caches, "saved": saved_parts, "log": {"file": logs[0].name if logs else None, "hits": log_hits,
                                                         "max_shader_batch": shaders},
        "file_size": up.stat().st_size,
    }
