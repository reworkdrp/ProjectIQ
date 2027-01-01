"""Every colour node, Fusion node, transition and cache setting of the project open in DaVinci Resolve (runs in the
helper process, see live.py). Only reads. "Send to ProjectIQ.lua" does the same from inside Resolve: keep them alike.

What the scripting API gives per colour node (Resolve 19 and later): its label, LUT, cache mode and the tools used in
it, OpenFX included. It has no call for a node's on/off switch or for the values of its wheels and curves."""
from __future__ import annotations

import os
import tempfile
import time
from xml.etree import ElementTree as ET

CACHE = {-1: "Auto", 0: "Off", 1: "On"}
NODE_BUDGET = 150.0         # seconds for colour nodes, then for Fusion settings: huge projects still finish
FUSION_BUDGET = 90.0
SKIP_PROPS = {"File Path", "File Name", "Clip Name", "Thumbnail"}


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def _short(v):
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, float):
        return float(f"{v:.5g}")
    if isinstance(v, int):
        return v
    if isinstance(v, dict):
        vals = [x for x in v.values() if isinstance(x, (int, float)) and not isinstance(x, bool)]
        return ", ".join(f"{x:.4g}" for x in vals[:4]) or None
    if isinstance(v, str):
        return v if len(v) <= 300 else v[:297] + "..."
    return None


def graph_of(item, layer: int = 1):
    """The node graph of a clip: GetNodeGraph since Resolve 19, the clip itself before that."""
    g = _safe(lambda: item.GetNodeGraph(layer))
    if g is None and layer == 1:
        g = _safe(lambda: item.GetNodeGraph())
    if g is None and layer == 1 and _safe(lambda: item.GetNumNodes()) is not None:
        g = item
    return g


def node_count(item) -> int:
    g = graph_of(item)
    n = _safe(lambda: g.GetNumNodes()) if g is not None else None
    return int(n) if isinstance(n, (int, float)) else 0


def colour_nodes(graph) -> list[dict]:
    out = []
    for i in range(1, int(_safe(lambda: graph.GetNumNodes(), 0) or 0) + 1):
        label = _safe(lambda: graph.GetNodeLabel(i)) or ""
        props = []
        lut = _safe(lambda: graph.GetLUT(i))
        if lut:
            props.append(["LUT", str(lut)])
        tools = _safe(lambda: graph.GetToolsInNode(i))
        if tools:
            tools = list(tools.values()) if isinstance(tools, dict) else list(tools)
            props.append(["Tools", ", ".join(str(t) for t in tools)])
        mode = _safe(lambda: graph.GetNodeCacheMode(i))
        if mode in CACHE:
            props.append(["Node cache", CACHE[mode]])
        d = {"name": f"{i}. {label}" if label else f"Node {i}", "type": "Colour node"}
        if props:
            d["props"] = props
        out.append(d)
    return out


def fusion_nodes(comp, deadline: float) -> tuple[list[dict], bool]:
    """(nodes, complete). After the deadline only names and types are read."""
    out, complete = [], True
    tools = _safe(lambda: comp.GetToolList(False), {}) or {}
    for tool in (tools.values() if isinstance(tools, dict) else tools):
        a = _safe(lambda: tool.GetAttrs(), {}) or {}
        d = {"name": a.get("TOOLS_Name") or a.get("TOOLS_RegID") or "?", "type": a.get("TOOLS_RegID") or "Fusion node"}
        if a.get("TOOLB_PassThrough"):
            d["off"] = True
        props, links = [], []
        if time.time() < deadline:
            inputs = _safe(lambda: tool.GetInputList(), {}) or {}
            for inp in list(inputs.values() if isinstance(inputs, dict) else inputs)[:160]:
                ia = _safe(lambda: inp.GetAttrs(), {}) or {}
                name = ia.get("INPS_Name") or ia.get("INPS_ID")
                if not name:
                    continue
                if ia.get("INPB_Connected"):
                    src = _safe(lambda: inp.GetConnectedOutput().GetTool().GetAttrs().get("TOOLS_Name"))
                    links.append(f"{name} ← {src}" if src else f"{name} ← animated or linked")
                elif ia.get("INPS_DataType") in ("Number", "Text", "Point", "FuID"):
                    v = _short(_safe(lambda: tool.GetInput(ia.get("INPS_ID"))))
                    if v not in (None, ""):
                        props.append([name, v])
        else:
            complete = False
        if props:
            d["props"] = props
        if links:
            d["links"] = links
        out.append(d)
    return out, complete


def parse_transitions(xml_path: str) -> list[dict]:
    """The transitions in a timeline exported as Final Cut Pro 7 XML."""
    out = []
    root = ET.parse(xml_path).getroot()
    for kind in ("video", "audio"):
        for media in root.iter(kind):
            for n, track in enumerate(media.findall("track"), 1):
                for tr in track.findall("transitionitem"):
                    start, end = tr.findtext("start"), tr.findtext("end")
                    eff = tr.find("effect")
                    props = [["Track", f"{kind.capitalize()} {n}"]]
                    if start and end and start.lstrip("-").isdigit() and end.lstrip("-").isdigit():
                        props += [["Starts at frame", int(start)], ["Length in frames", int(end) - int(start)]]
                    if tr.findtext("alignment"):
                        props.append(["Alignment", tr.findtext("alignment")])
                    for par in eff.findall("parameter") if eff is not None else []:
                        if par.findtext("name") and par.findtext("value"):
                            props.append([par.findtext("name"), par.findtext("value")[:200]])
                    out.append({"name": (eff.findtext("name") if eff is not None else None) or "Transition",
                                "type": f"{kind.capitalize()} transition", "props": props})
    return out


def transitions(resolve, tl) -> list[dict] | None:
    """Through Resolve's own timeline export (the API has no call that lists transitions). None: it didn't export."""
    kind = _safe(lambda: resolve.EXPORT_FCP_7_XML)
    if kind is None:
        return None
    with tempfile.TemporaryDirectory(prefix="piq_tl_") as td:
        f = os.path.join(td, "timeline.xml")
        none = _safe(lambda: resolve.EXPORT_NONE)
        ok = _safe(lambda: tl.Export(f, kind, none) if none is not None else tl.Export(f, kind))
        if not ok or not os.path.exists(f):
            return None
        return _safe(lambda: parse_transitions(f))


def clip_settings(item, media_props: dict) -> list[list]:
    props = []
    on = _safe(lambda: item.GetClipEnabled())
    if on is not None:
        props.append(["Clip enabled", bool(on)])
    for name, fn in (("Colour output cache", "GetIsColorOutputCacheEnabled"),
                     ("Fusion output cache", "GetIsFusionOutputCacheEnabled")):
        v = _safe(lambda: getattr(item, fn)())
        if v is not None:
            props.append([name, CACHE.get(v, v) if not isinstance(v, bool) else ("On" if v else "Off")])
    ver = _safe(lambda: item.GetCurrentVersion())
    if isinstance(ver, dict) and ver.get("versionName"):
        props.append(["Grade version", ver["versionName"]])
    grp = _safe(lambda: item.GetColorGroup().GetName())
    if grp:
        props.append(["Colour group", grp])
    for k, v in (_safe(lambda: item.GetProperty(), {}) or {}).items():
        v = _short(v)
        if v not in (None, ""):
            props.append([k, v])
    for k in media_props:
        if k not in SKIP_PROPS and ("proxy" in k.lower() or "optimi" in k.lower() or "cache" in k.lower()
                                    or k in ("Video Codec", "Resolution", "FPS")) and media_props[k] not in (None, ""):
            props.append([k, _short(media_props[k])])
    return props


class Reader:
    """Fed one clip at a time by analyse_live_here."""

    def __init__(self, resolve, proj):
        self.resolve, self.proj = resolve, proj
        self.trees, self.notes = [], []
        self.nodes_until = time.time() + NODE_BUDGET
        self.fusion_until = None
        self.skipped = 0
        self.graded = False             # the last clip: more than one node, or a node with a tool or LUT
        self.fusion_short = False
        self.transitions = 0
        self.no_export = []
        self.layers = max(1, min(8, int(_safe(lambda: int(proj.GetSetting("nodeStackLayers")), 1) or 1)))

    def clip(self, timeline: str, track: int, item, name, media_props: dict) -> int:
        """Adds the clip; returns how many colour nodes it has (0 when it couldn't be read in time)."""
        if time.time() > self.nodes_until:
            self.skipped += 1
            n = node_count(item)
            self.graded = n > 1
            return n
        items, n = [], 0
        self.graded = False
        for layer in range(1, self.layers + 1):
            g = graph_of(item, layer)
            found = colour_nodes(g) if g is not None else []
            n += len(found)
            self.graded |= len(found) > 1 or any(k in ("LUT", "Tools") for d in found for k, _v in d.get("props") or [])
            if self.layers > 1 and found:
                found = [{"name": f"Node stack layer {layer}", "type": "Layer", "items": found}]
            items += found
        for k in range(1, int(_safe(lambda: item.GetFusionCompCount(), 0) or 0) + 1):
            comp = _safe(lambda: item.GetFusionCompByIndex(k))
            if comp is None:
                continue
            if self.fusion_until is None:
                self.fusion_until = time.time() + FUSION_BUDGET
            nodes, ok = fusion_nodes(comp, self.fusion_until)
            self.nodes_until = max(self.nodes_until, time.time() + 20)
            self.fusion_short |= not ok
            items.append({"name": f"Fusion composition {k}", "type": "Fusion", "items": nodes})
        self.trees.append({"group": "Clips", "name": name or "Clip", "sub": f"{timeline} · V{track}",
                           "props": clip_settings(item, media_props), "items": items})
        return n

    def timeline(self, tl, name: str) -> int | None:
        g = _safe(lambda: tl.GetNodeGraph())
        nodes = colour_nodes(g) if g is not None else []
        if nodes:
            self.trees.append({"group": "Timeline grades", "name": name, "items": nodes})
        tr = transitions(self.resolve, tl)
        if tr is None:
            self.no_export.append(name)
            return None
        self.transitions += len(tr)
        if tr:
            self.trees.append({"group": "Transitions", "name": name, "items": tr})
        return len(tr)

    def finish(self) -> dict:
        for grp in _safe(lambda: self.proj.GetColorGroupsList(), []) or []:
            items = []
            for title, fn in (("Before the clip's nodes", "GetPreClipNodeGraph"),
                              ("After the clip's nodes", "GetPostClipNodeGraph")):
                g = _safe(lambda: getattr(grp, fn)())
                found = colour_nodes(g) if g is not None else []
                if found:
                    items.append({"name": title, "type": "Group grade", "items": found})
            self.trees.append({"group": "Colour groups", "name": _safe(lambda: grp.GetName()) or "Group",
                               "items": items})
        st = _safe(lambda: self.proj.GetSetting(), {}) or {}
        perf = [[k, _short(v)] for k, v in sorted(st.items()) if isinstance(k, str) and v not in (None, "") and
                any(w in k.lower() for w in ("cache", "proxy", "optimi", "perf"))] if isinstance(st, dict) else []
        if perf:
            self.trees.append({"group": "Proxies and cache", "name": "Project settings", "props": perf, "items": []})
        if self.skipped:
            self.notes.append(f"This project is very large: the nodes of the last {self.skipped} clips weren't read.")
        if self.fusion_short:
            self.notes.append("Some Fusion nodes are listed by name only, because reading every setting took too "
                              "long.")
        if self.no_export:
            self.notes.append("Resolve didn't export these timelines, so their transitions aren't listed: "
                              + ", ".join(self.no_export[:6]) + ".")
        return {"trees": self.trees, "notes": self.notes}
