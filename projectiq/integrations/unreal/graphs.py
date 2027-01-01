"""Every node in an Unreal project's materials, Blueprints and Niagara assets. Only the engine can open .uasset files,
so ProjectIQ has it export them as text in the background (python/read_graphs_ue.py) and reads the nodes from that."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ...core.paths import integration_script
from ...core.runner import RunError

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
BUDGET = 2400               # seconds the engine may spend exporting
MAX_TEXT = 60 * 1024 ** 2   # a single asset's text
BEGIN = re.compile(r'^\s*Begin Object(?:\s+Class=(\S+))?\s+Name="([^"]+)"')
REF = re.compile(r"'\"?([^'\"]+)\"?'")
HIDE = {"NodePosX", "NodePosY", "NodeGuid", "MaterialExpressionEditorX", "MaterialExpressionEditorY", "Material",
        "MaterialExpressionGuid", "Function", "GraphNode", "NodeWidth", "NodeHeight", "ErrorType", "ErrorMsg",
        "AdvancedPinDisplay", "ExpressionGUID", "VarGuid", "bCommentBubblePinned", "bCommentBubbleVisible",
        "SubgraphExpression", "EditorOnlyData", "ChangeId", "bCommentBubbleVisible_InDetailsPanel"}
LISTS = ("Expressions", "ExpressionCollection", "EditorComments", "FunctionExpressions", "FunctionEditorComments",
         "Nodes", "SubGraphs")


class _Obj:
    __slots__ = ("name", "cls", "kids", "props", "pins", "parent")

    def __init__(self, name, cls, parent):
        self.name, self.cls, self.parent = name, cls, parent
        self.kids, self.props, self.pins = {}, [], []


def parse_t3d(text: str) -> _Obj:
    """The object tree of one exported asset. Objects are first declared, then opened again with their settings."""
    root = _Obj("", "", None)
    cur = root
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("Begin Object"):
            m = BEGIN.match(line)
            if not m:
                cur = cur.kids.setdefault(f"?{len(cur.kids)}", _Obj("?", "", cur))
                continue
            cls, name = (m.group(1) or "").strip("\"'").rsplit(".", 1)[-1], m.group(2)
            o = cur.kids.get(name)
            if o is None:
                o = cur.kids[name] = _Obj(name, cls, cur)
            elif cls and not o.cls:
                o.cls = cls
            cur = o
        elif s == "End Object":
            cur = cur.parent or root
        elif s.startswith("CustomProperties Pin"):
            cur.pins.append(s[s.index("(") + 1:].rstrip(")") if "(" in s else "")
        elif "=" in s and not s.startswith(("Begin ", "End ", "CustomProperties")):
            k, v = s.split("=", 1)
            cur.props.append((k, v))
    return root


def _fields(s: str) -> dict:
    """a=1,b="x,y",c=(d,e) → {…}, minding quotes and brackets."""
    out, depth, quoted, start, i = {}, 0, False, 0, 0
    parts = []
    while i < len(s):
        ch = s[i]
        if quoted:
            if ch == "\\":
                i += 1
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth <= 0:
            parts.append(s[start:i])
            start = i + 1
        i += 1
    parts.append(s[start:])
    for p in parts:
        if "=" in p:
            k, v = p.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _unquote(v: str) -> str:
    return v[1:-1].replace('\\"', '"').replace("\\\\", "\\") if len(v) > 1 and v[0] == v[-1] == '"' else v


def _words(s: str) -> str:
    s = re.sub(r"^(Receive|K2_)", "", s)
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", s).replace("_", " ")
    return re.sub(r"\s+", " ", s).strip()


def _clean(v: str):
    v = _unquote(v)
    if v in ("True", "False"):
        return v == "True"
    try:
        f = float(v)
        return float(f"{f:.5g}")
    except ValueError:
        pass
    v = re.sub(r"\"?/Script/\w+\.(\w+)'\"?([^'\"]+)\"?'\"?", lambda m: m.group(2).rsplit(".", 1)[-1], v)
    return v if len(v) <= 300 else v[:297] + "..."


def _refs(v: str) -> list[str]:
    return [re.split(r"[.:]", r)[-1] for r in REF.findall(v)]


def _member(props: dict, key: str) -> str:
    return _unquote(_fields(props.get(key, "").strip("()")).get("MemberName", ""))


def _title(o: _Obj, props: dict) -> tuple[str, str]:
    """(name, type) the way the editor shows a node."""
    kind = re.sub(r"^(MaterialExpression|K2Node_|AnimGraphNode_|NiagaraNode|EdGraphNode_)", "", o.cls or "")
    typ = _words(kind) or "Node"
    for key in ("ParameterName", "CustomFunctionName", "FunctionDisplayName", "NodeComment", "Text", "InputName",
                "OutputName", "Name"):
        v = _unquote(props.get(key, ""))
        if v and v != "None":
            return v[:120], typ
    for key, text in (("FunctionReference", "{}"), ("EventReference", "Event {}"), ("DelegateReference", "{}"),
                      ("VariableReference", "Set {}" if "VariableSet" in o.cls else "Get {}")):
        m = _member(props, key)
        if m:
            return text.format(_words(m)), typ
    for key in ("MaterialFunction", "FunctionScript", "Texture", "MacroGraphReference", "TargetType", "StructType"):
        r = _refs(props.get(key, ""))
        if r:
            return r[0], typ
    n = re.search(r"_(\d+)$", o.name)
    return typ + (f" {n.group(1)}" if n and n.group(1) != "0" else ""), typ


def _is_node(o: _Obj) -> bool:
    c = o.cls or ""
    return (c.startswith(("MaterialExpression", "K2Node", "AnimGraphNode", "AnimStateNode", "AnimStateTransitionNode",
                          "NiagaraNode", "EdGraphNode", "NiagaraOverviewNode")) or c.endswith("GraphNode")) \
        and not c.startswith("MaterialGraphNode")


def _walk(o: _Obj, graph: _Obj | None = None):
    """(node, the graph it's in) for the whole asset."""
    for k in o.kids.values():
        if k.cls.startswith("MaterialGraph"):
            continue
        if _is_node(k):
            yield k, graph
        yield from _walk(k, k if k.cls.endswith("Graph") else graph)


def _shown(props: list, limit: int = 80) -> list:
    return [[_words(k), _clean(v)] for k, v in props if re.split(r"[(\[]", k)[0] not in HIDE and v not in ("None", '""', "()")
            ][:limit]


def material_items(root: _Obj) -> list[dict]:
    nodes = {o.name: o for o, _g in _walk(root)}
    titles = {n: _title(o, dict(o.props))[0] for n, o in nodes.items()}
    items, feeds, ends = [], {}, set()

    def inputs(props, skip=""):
        for k, v in props:
            base = re.split(r"[(\[]", k)[0]
            if base in LISTS or base in HIDE:
                continue
            for r in _refs(v):
                if r in nodes and r != skip:
                    yield k, r
    out_links = []
    stack = [root]
    while stack:                                    # the material itself (and its editor-only data) holds the outputs
        o = stack.pop()
        if _is_node(o):
            continue
        for k, r in inputs(o.props):
            out_links.append(f"{_words(k)} ← {titles[r]}")
            ends.add(r)
        stack += [k for k in o.kids.values() if not k.cls.startswith("MaterialGraph")]
    if out_links:
        items.append({"name": "Material output", "type": "Output", "links": out_links})
    for n, o in nodes.items():
        feeds[n] = [r for _k, r in inputs(o.props, n)]
        if "Output" in o.cls:
            ends.add(n)
    seen, todo = set(), list(ends)
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo += feeds.get(n, [])
    for n, o in nodes.items():
        name, typ = _title(o, dict(o.props))
        d = {"name": name, "type": typ.replace("Texture Sample", "TextureSample")}
        linked = list(inputs(o.props, n))
        keys = {k for k, _r in linked}
        links = [f"{_words(k)} ← {titles[r]}" for k, r in linked]
        props = _shown([(k, v) for k, v in o.props if k not in keys])
        if links:
            d["links"] = links
        if props:
            d["props"] = props
        if ends and n not in seen and "Comment" not in o.cls:
            d["unused"] = True
        items.append(d)
    return items


def graph_items(root: _Obj) -> list[dict]:
    """Blueprint, animation and Niagara graphs: one item per graph, its nodes inside."""
    graphs: dict[int, tuple] = {}
    for o, g in _walk(root):
        graphs.setdefault(id(g), (g, []))[1].append(o)
    out = []
    for g, nodes in graphs.values():
        titles = {o.name: _title(o, dict(o.props))[0] for o in nodes}
        items = []
        for o in nodes:
            props = dict(o.props)
            name, typ = _title(o, props)
            d = {"name": name, "type": typ}
            links, vals, runs = [], [], False
            for raw in o.pins:
                f = _fields(raw)
                pin = _unquote(f.get("PinFriendlyName", "") if f.get("PinFriendlyName", "").startswith('"') else "") \
                    or _words(_unquote(f.get("PinName", ""))) or "Pin"
                is_out = "Output" in f.get("Direction", "")
                to = [t.split()[0] for t in f.get("LinkedTo", "").strip("()").split(",") if t.strip()]
                if to:
                    links.append(f"{pin} {'→' if is_out else '←'} " + ", ".join(titles.get(t, t) for t in to[:8]))
                    runs |= is_out and _unquote(f.get("PinType.PinCategory", "")) == "exec"
                elif not is_out and f.get("bHidden") != "True":
                    v = _unquote(f.get("DefaultValue", "")) or (_refs(f.get("DefaultObject", "")) or [""])[0]
                    if v:
                        vals.append([pin, _clean(v)])
            vals += _shown(o.props)
            if "Disabled" in props.get("EnabledState", ""):
                d["off"] = True
            comment = "Comment" in o.cls
            if o.pins and not links and not comment and not d.get("off") and "Event" not in o.cls \
                    and not any(k in o.cls for k in ("FunctionEntry", "FunctionResult", "Tunnel", "Root", "Output")):
                d["unused"] = True
            if runs and _member(props, "EventReference") in ("ReceiveTick", "Tick") and not d.get("off"):
                d["flags"] = ["runs every frame"]
            if links:
                d["links"] = links
            if vals:
                d["props"] = vals
            items.append(d)
        out.append({"name": _words(g.name) if g is not None else "Nodes", "type": "Graph", "items": items})
    return out


def _text(path: Path) -> str:
    raw = path.read_bytes()[:MAX_TEXT]
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def tree_of(asset: dict, text: str) -> dict:
    root = parse_t3d(text)
    t = {"group": asset["group"], "name": asset["name"], "sub": asset["path"]}
    top = next(iter(root.kids.values()), root)
    if asset["group"] == "Material instances":
        rows = []
        for k, v in top.props:
            base = re.split(r"[(\[]", k)[0]
            if base == "Parent":
                rows.append(["Parent", (_refs(v) or [_clean(v)])[0]])
            elif base.endswith("ParameterValues"):
                f = _fields(v[1:-1])
                info = _fields(f.get("ParameterInfo", "").strip("()"))
                rows.append([_unquote(info.get("Name", "") or f.get("ParameterName", "")) or _words(base),
                             (_refs(f.get("ParameterValue", "")) or [_clean(f.get("ParameterValue", ""))])[0]])
        t.update(items=[], props=rows)
    elif asset["group"].startswith("Material"):
        t["items"] = material_items(root)
        t["props"] = [p for p in _shown([(k, v) for k, v in top.props if not k.startswith(LISTS)
                                         and "Expression=" not in v and "StateId" not in k and "Guid" not in k], 30)]
    else:
        t["items"] = graph_items(root)
    return t


def read(uproject: str, progress=None, cancel=None) -> dict:
    """Runs the project's own Unreal version in the background. Takes minutes; never saves anything."""
    from ...core.apps import unreal_cmd
    exe = unreal_cmd(uproject)
    if not exe:
        raise RunError("The Unreal Editor wasn't found. Set its location in Settings › Connected apps.")
    out = Path(tempfile.mkdtemp(prefix="piq_graphs_"))
    try:
        env = dict(os.environ, PIQ_GRAPHS=json.dumps({"out": str(out), "seconds": BUDGET}))
        script = integration_script("unreal", "python/read_graphs_ue.py")
        proc = subprocess.Popen([exe, uproject, "-run=pythonscript", f"-script={script}", "-EnablePlugins=PythonScriptPlugin",
                                 "-unattended", "-nosplash", "-nullrhi", "-NoShaderCompile", "-nosound"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, creationflags=_NO_WINDOW)
        t0 = time.time()
        while proc.poll() is None:
            if cancel is not None and cancel.is_set() or time.time() - t0 > BUDGET + 1500:
                proc.kill()
                proc.wait()
                raise RunError("Cancelled." if cancel is not None and cancel.is_set() else
                               "The Unreal Editor took too long.")
            if progress:
                try:
                    pr = json.loads((out / "progress.json").read_text(encoding="utf-8"))
                    progress(25 + int(45 * pr["done"] / max(1, pr["total"])),
                             f"Reading nodes: {pr['name']} ({pr['done']} of {pr['total']})")
                except (OSError, ValueError, KeyError):
                    progress(20, "Opening the project in Unreal in the background (this can take a few minutes)")
            time.sleep(0.5)
        try:
            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise RunError("Unreal closed without reading the nodes. Close the project in the Unreal Editor and try "
                           "again. If it uses C++ code or plugins that aren't built yet, open it once in the editor "
                           "first.") from None
        if not res.get("ok"):
            raise RunError("Unreal couldn't read the nodes: " + str(res.get("error") or "unknown problem"))
        trees, notes = [], []
        for i, a in enumerate(res["assets"]):
            if cancel is not None and cancel.is_set():
                raise RunError("Cancelled.")
            if progress and i % 20 == 0:
                progress(70 + int(15 * i / max(1, len(res["assets"]))), "Sorting the nodes")
            try:
                trees.append(tree_of(a, _text(out / a["file"])))
            except Exception:
                res["failed"].append(a["path"])
        if res["failed"]:
            notes.append(f"Unreal couldn't export {len(res['failed'])} assets: " + ", ".join(res["failed"][:5])
                         + ("…" if len(res["failed"]) > 5 else "."))
        if res.get("left"):
            notes.append(f"This project is very large: {res['left']} assets weren't read in the time available.")
        notes.append("Level Blueprints aren't listed, because Unreal doesn't let scripts export them.")
        return {"trees": trees, "notes": notes}
    finally:
        shutil.rmtree(out, ignore_errors=True)
