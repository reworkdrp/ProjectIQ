"""DaVinci Resolve project analysis.

Two routes:
  1. Offline: a .drp export is a ZIP of XML documents. We read it without Resolve running.
  2. Live: if Resolve is running and its scripting module is importable, query the open project.
Nothing inside the project is ever executed.
"""
from __future__ import annotations

import os
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

VIDEO_EXT = {".mov", ".mp4", ".mxf", ".braw", ".r3d", ".ari", ".mkv", ".avi", ".m4v", ".dng", ".exr", ".dpx", ".crm", ".mts"}
AUDIO_EXT = {".wav", ".mp3", ".aif", ".aiff", ".flac", ".m4a", ".aac"}
HEAVY_CODECS = {"h.264": "Long-GOP H.264", "h264": "Long-GOP H.264", "avc": "Long-GOP H.264",
                "h.265": "Long-GOP H.265/HEVC", "hevc": "Long-GOP H.265/HEVC", "h265": "Long-GOP H.265/HEVC",
                "r3d": "RED RAW", "braw": "Blackmagic RAW", "arriraw": "ARRIRAW", "ari": "ARRIRAW",
                "av1": "AV1", "vp9": "VP9"}
EDIT_FRIENDLY = ("prores", "dnxhr", "dnxhd", "cineform")
PATH_RE = re.compile(r"((?:[A-Za-z]:[\\/]|\\\\[^\\/<>\"\n\r]+[\\/]|/[A-Za-z0-9_.-]+/)[^<>\"|?*\n\r]*?\.[A-Za-z0-9]{2,5})(?=$|[<\"\s,;])")
RES_RE = re.compile(r"\b(\d{3,5})\s*[x×]\s*(\d{3,5})\b")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def analyse_drp(path: str) -> dict:
    data = {"file": path, "file_size": os.path.getsize(path), "source": "drp"}
    tags: Counter = Counter()
    texts: list[str] = []
    timelines = set()
    if not zipfile.is_zipfile(path):
        raise ValueError("This .drp file is not a readable Resolve export (expected a ZIP archive).")
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        data["entries"] = len(names)
        for n in names:
            if not n.lower().endswith(".xml"):
                continue
            if "seqcontainer" in n.lower():
                timelines.add(n)
            try:
                raw = z.read(n)
                root = ET.fromstring(raw)
            except Exception:
                continue
            for el in root.iter():
                t = _local(el.tag)
                tags[t] += 1
                if el.text and len(el.text) < 600:
                    texts.append(el.text)
                for v in el.attrib.values():
                    if len(v) < 600:
                        texts.append(v)

    def count(*keys):
        return sum(c for t, c in tags.items() if any(k.lower() in t.lower() for k in keys))

    blob = "\n".join(texts)
    media = sorted(set(m.strip() for m in PATH_RE.findall(blob)))
    video = [m for m in media if Path(m).suffix.lower() in VIDEO_EXT]
    audio = [m for m in media if Path(m).suffix.lower() in AUDIO_EXT]
    missing = [m for m in media if (sys.platform == "win32" and re.match(r"^[A-Za-z]:", m) or m.startswith("/")) and not os.path.exists(m)]
    resolutions = Counter(f"{a}×{b}" for a, b in RES_RE.findall(blob) if 320 <= int(a) <= 16384)

    low = blob.lower()
    codecs = Counter()
    for k, label in HEAVY_CODECS.items():
        n = low.count(k)
        if n:
            codecs[label] += n
    for k in EDIT_FRIENDLY:
        n = low.count(k)
        if n:
            codecs[k.upper()] += n
    for v in video:
        ext = Path(v).suffix.lower()
        if ext in (".r3d",):
            codecs["RED RAW"] += 1
        elif ext == ".braw":
            codecs["Blackmagic RAW"] += 1

    data.update({
        "timelines": max(len(timelines), count("Sm2Timeline") // 2 or 0),
        "video_tracks": count("VideoTrack", "Sm2TiTrack") or 0,
        "video_clips": count("Sm2TiVideoClip", "VideoClip"),
        "audio_clips": count("Sm2TiAudioClip", "AudioClip"),
        "transitions": count("Transition"),
        "fusion_comps": count("Fusion", "FusionComp"),
        "ofx_effects": count("Ofx", "OFX", "Effect"),
        "color_nodes": count("CorrectorNode", "Sm2CcNode", "GradeNode", "ColorNode"),
        "compound_clips": count("Compound"),
        "nested_timelines": count("Nested"),
        "speed_changes": count("RetimeProcess", "Speed"),
        "noise_reduction": low.count("noisereduction") + low.count("temporalnr") + low.count("spatialnr")
        + count("NoiseReduction", "TemporalNR", "SpatialNR", "TemporalNoise", "SpatialNoise"),
        "optimized_media": low.count("optimizedmedia") + low.count("optimised") + count("OptimizedMedia"),
        "proxies": low.count("proxy") + count("Proxy"),
        "render_cache": low.count("rendercache") + low.count("smartcache") + count("RenderCache", "SmartCache"),
        "media_files": media[:5000], "video_files": len(video), "audio_files": len(audio),
        "missing_media": missing[:200],
        "resolutions": dict(resolutions.most_common(8)),
        "codecs": dict(codecs.most_common(10)),
        "xml_elements": sum(tags.values()),
    })
    return data


def _safe(fn):
    try:
        return fn()
    except Exception:
        return None


def _pool_files(proj) -> list[str]:
    """Every media file in the project's Media Pool, bins included (used by Pack & share)."""
    files: dict = {}
    try:
        stack = [proj.GetMediaPool().GetRootFolder()]
        while stack and len(files) < 20000:
            f = stack.pop()
            stack += list(f.GetSubFolderList() or [])
            for c in f.GetClipList() or []:
                p = _safe(lambda: c.GetClipProperty("File Path"))
                if p:
                    files[p] = True
    except Exception:
        pass
    return list(files)


def analyse_live() -> dict | None:
    """The project open in Resolve Studio (external scripting), or None. Asked through the helper process, so a
    crash in Resolve's library can't take ProjectIQ down."""
    from . import live
    try:
        return live.ask("analyse", timeout=600)
    except RuntimeError:
        return None


def analyse_live_here() -> dict | None:
    """Query a running Resolve via its scripting API (runs in the helper process)."""
    try:
        # Resolve's own DaVinciResolveScript.py uses the "imp" module, which Python 3.12+ no longer has, so the
        # scripting library is loaded directly (live.connect) on every Python version
        from .live import connect
        from .nodes import Reader
        resolve = connect(retry_after=0)
        if not resolve:
            return None
        proj = resolve.GetProjectManager().GetCurrentProject()
        if not proj:
            return None
        out = {"source": "live", "file": proj.GetName(), "timelines": proj.GetTimelineCount(),
               "video_clips": 0, "audio_clips": 0, "video_tracks": 0, "fusion_comps": 0,
               "media_files": [], "codecs": {}, "resolutions": {}, "missing_media": [],
               "timeline_detail": [], "clips": [], "fusion": [], "proxies_linked": 0}
        codecs, res = Counter(), Counter()
        seen_media = {}
        deep = Reader(resolve, proj)
        out["color_nodes"] = 0
        for i in range(1, proj.GetTimelineCount() + 1):
            tl = proj.GetTimelineByIndex(i)
            vt = tl.GetTrackCount("video")
            at = tl.GetTrackCount("audio")
            out["video_tracks"] += vt
            td = {"name": tl.GetName(), "video_tracks": vt, "audio_tracks": at, "video_clips": 0,
                  "audio_clips": 0, "fusion_comps": 0, "graded_clips": 0, "max_nodes": 0,
                  "fps": _safe(lambda: tl.GetSetting("timelineFrameRate")),
                  "resolution": _safe(lambda: f"{tl.GetSetting('timelineResolutionWidth')}x"
                                              f"{tl.GetSetting('timelineResolutionHeight')}"),
                  "duration_frames": _safe(lambda: tl.GetEndFrame() - tl.GetStartFrame())}
            for t in range(1, vt + 1):
                for item in tl.GetItemListInTrack("video", t) or []:
                    out["video_clips"] += 1
                    td["video_clips"] += 1
                    nf = item.GetFusionCompCount() or 0
                    out["fusion_comps"] += nf
                    td["fusion_comps"] += nf
                    mpi = _safe(lambda: item.GetMediaPoolItem())
                    props = (_safe(lambda: mpi.GetClipProperty()) if mpi else None) or {}
                    nodes = deep.clip(tl.GetName(), t, item, _safe(lambda: item.GetName()), props)
                    out["color_nodes"] += nodes
                    if deep.graded:
                        td["graded_clips"] += 1
                    td["max_nodes"] = max(td["max_nodes"], nodes)
                    clip = {"timeline": tl.GetName(), "track": t, "name": _safe(lambda: item.GetName()),
                            "frames": _safe(lambda: item.GetDuration()), "nodes": nodes, "fusion": nf}
                    for k in range(1, nf + 1):
                        comp = _safe(lambda: item.GetFusionCompByIndex(k))
                        tools = Counter()
                        try:
                            for tool in (comp.GetToolList(False) or {}).values():
                                tools[tool.GetAttrs().get("TOOLS_RegID", "?")] += 1
                        except Exception:
                            pass
                        out["fusion"].append({"timeline": tl.GetName(), "clip": clip["name"], "index": k,
                                              "tools": dict(tools), "tool_count": sum(tools.values())})
                    if mpi:
                        codecs[props.get("Video Codec", "?")] += 1
                        res[props.get("Resolution", "?")] += 1
                        fp = props.get("File Path")
                        clip.update(codec=props.get("Video Codec"), resolution=props.get("Resolution"),
                                    fps=props.get("FPS"), path=fp, proxy=props.get("Proxy"),
                                    proxy_path=props.get("Proxy Media Path"))
                        if props.get("Proxy Media Path"):
                            out["proxies_linked"] += 1
                        if fp:
                            out["media_files"].append(fp)
                            if fp not in seen_media:
                                seen_media[fp] = os.path.exists(fp)
                            if not seen_media[fp]:
                                out["missing_media"].append(fp)
                    if len(out["clips"]) < 3000:
                        out["clips"].append(clip)
            for t in range(1, at + 1):
                n = len(tl.GetItemListInTrack("audio", t) or [])
                out["audio_clips"] += n
                td["audio_clips"] += n
            td["transitions"] = deep.timeline(tl, tl.GetName())
            out["timeline_detail"].append(td)
        out["missing_media"] = list(dict.fromkeys(out["missing_media"]))
        out["codecs"], out["resolutions"] = dict(codecs), dict(res)
        out["video_files"] = len(set(out["media_files"]))
        out["pool_files"] = _pool_files(proj)
        if len(deep.no_export) < proj.GetTimelineCount():
            out["transitions"] = deep.transitions
        out["deep"] = deep.finish()
        return out
    except Exception:
        return None
