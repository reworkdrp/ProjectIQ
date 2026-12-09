"""Exact duplicate detection for Blender data, shared by analyze_blend.py and optimise_blend.py (runs inside Blender).

Two data-blocks are only treated as duplicates when EVERYTHING that can affect the render is bit-for-bit the same:
  images      same file / packed bytes, colour space, alpha, source, frame settings
  node groups every node, every setting, every socket value, every link (nested groups compared recursively)
  materials   every material setting + its whole node tree
  meshes      raw float positions (no rounding), topology, every attribute's values (UVs, colours, creases,
              sharp edges/faces…), custom normals, vertex-group weights, material slots, texture space
Merging them (user_remap) makes every user share ONE copy — instancing — so nothing about the look changes.
Anything that can't be compared confidently is treated as different (never merged).
"""
import array
import hashlib

import bpy  # type: ignore

SKIP_PROPS = {"rna_type", "name", "name_full", "users", "use_fake_user", "use_extra_user", "is_evaluated",
              "original", "session_uid", "is_runtime_data", "is_missing", "is_embedded_data", "is_library_indirect",
              "library", "library_weak_reference", "asset_data", "override_library", "preview", "tag",
              "is_editmode", "location", "location_absolute", "width", "height", "dimensions", "select", "show_options",
              "show_preview", "show_texture", "hide", "mute_ui", "label", "color", "use_custom_color",
              "is_active_output_ui", "bl_width_default", "bl_width_min", "bl_width_max", "bl_height_default",
              "bl_height_min", "bl_height_max", "bl_description", "bl_icon", "bl_static_type", "warning_propagation",
              "internal_links", "inputs", "outputs", "interface", "nodes", "links", "node_tree", "id_data",
              "filepath_raw", "bindcode", "has_data", "is_dirty", "is_float", "pixels", "is_multiview",
              "update_tag", "frame_duration", "display_aspect", "size", "resolution", "depth", "channels",
              "type_info", "animation_data", "grease_pencil", "cycles", "eevee", "lightgroup"}
MAX_DEPTH = 5


def _val(v, canon, depth):
    if isinstance(v, bpy.types.ID):
        return canon.get(v.as_pointer(), "ID:" + type(v).__name__ + ":" + v.name_full)
    if isinstance(v, (bool, int, float, str)) or v is None:
        return repr(v)
    if isinstance(v, bpy.types.bpy_struct):
        return _struct(v, canon, depth + 1)
    if isinstance(v, bpy.types.bpy_prop_collection):
        return "[" + ",".join(_val(x, canon, depth) for x in v) + "]"
    try:                                         # vectors, colours, matrices, arrays
        return repr(tuple(_val(x, canon, depth) if not isinstance(x, (int, float, bool)) else repr(x) for x in v))
    except TypeError:
        return repr(v)


def _struct(s, canon, depth=0) -> str:
    if depth > MAX_DEPTH:
        raise ValueError("too deep")             # can't be sure → caller treats it as unique
    out = [s.bl_rna.identifier]
    for p in s.bl_rna.properties:
        k = p.identifier
        if k in SKIP_PROPS:
            continue
        try:
            v = getattr(s, k)
        except Exception:
            continue
        if p.type == "POINTER" and v is not None and not isinstance(v, bpy.types.ID) and depth >= MAX_DEPTH:
            raise ValueError("too deep")
        out.append(k + "=" + _val(v, canon, depth))
    return "{" + ";".join(out) + "}"


def tree_signature(nt, canon) -> str:
    h = hashlib.sha1()
    h.update(nt.bl_idname.encode())
    for node in sorted(nt.nodes, key=lambda n: n.name):
        h.update(("N" + node.name + node.bl_idname + _struct(node, canon)).encode())
        if getattr(node, "node_tree", None) is not None:
            h.update(_val(node.node_tree, canon, 0).encode())
        for kind, socks in (("i", node.inputs), ("o", node.outputs)):
            for s in socks:
                dv = _val(s.default_value, canon, 0) if hasattr(s, "default_value") else "-"
                h.update(f"{kind}{s.identifier}:{s.bl_idname}:{s.enabled}:{dv}".encode())
    for l in sorted(nt.links, key=lambda l: (l.from_node.name, l.from_socket.identifier, l.to_node.name,
                                            l.to_socket.identifier)):
        h.update(f"L{l.from_node.name}.{l.from_socket.identifier}>{l.to_node.name}.{l.to_socket.identifier}"
                 f":{l.is_muted}:{l.is_valid}".encode())
    iface = getattr(nt, "interface", None)       # group inputs/outputs + their defaults (4.0+)
    if iface is not None:
        for item in iface.items_tree:
            h.update(_struct(item, canon).encode())
    else:
        for s in list(getattr(nt, "inputs", [])) + list(getattr(nt, "outputs", [])):
            h.update(_struct(s, canon).encode())
    return h.hexdigest()


def image_signature(img, canon):
    if img.source not in ("FILE", "SEQUENCE", "MOVIE", "TILED") and not img.packed_file:
        return None                              # generated / render result / viewer: never merged
    h = hashlib.sha1()
    if img.packed_file:
        h.update(b"packed")
        h.update(hashlib.sha1(bytes(img.packed_file.data)).digest())
    else:
        h.update(bpy.path.abspath(img.filepath, library=img.library).replace("\\", "/").lower().encode())
    h.update(_struct(img, canon).encode())
    h.update(_struct(img.colorspace_settings, canon).encode())
    return h.hexdigest()


def material_signature(mat, canon):
    if mat.library is not None or mat.is_grease_pencil:
        return None
    h = hashlib.sha1()
    h.update(_struct(mat, canon).encode())
    if mat.use_nodes and mat.node_tree:
        h.update(tree_signature(mat.node_tree, canon).encode())
    return h.hexdigest()


def _floats(coll, attr, n, width):
    a = array.array("f", [0.0]) * (n * width)
    coll.foreach_get(attr, a)
    return a.tobytes()                           # raw bits: no rounding at all


def mesh_signature(me, canon=None):
    """Exact fingerprint of everything in a mesh that can reach the render."""
    canon = canon or {}
    try:
        h = hashlib.sha1()
        h.update(f"{len(me.vertices)}/{len(me.edges)}/{len(me.polygons)}/{len(me.loops)}".encode())
        h.update(_floats(me.vertices, "co", len(me.vertices), 3))
        for coll, attr, n in ((me.loops, "vertex_index", len(me.loops)), (me.polygons, "loop_start", len(me.polygons)),
                              (me.polygons, "material_index", len(me.polygons))):
            a = array.array("i", [0]) * n
            coll.foreach_get(attr, a)
            h.update(a.tobytes())
        ev = array.array("i", [0]) * (len(me.edges) * 2)
        me.edges.foreach_get("vertices", ev)
        h.update(ev.tobytes())
        for attr in sorted(me.attributes, key=lambda a: a.name):
            h.update(f"A{attr.name}:{attr.data_type}:{attr.domain}".encode())
            field = {"FLOAT": ("value", 1), "INT": ("value", 1), "FLOAT_VECTOR": ("vector", 3),
                     "FLOAT_COLOR": ("color", 4), "BYTE_COLOR": ("color", 4), "FLOAT2": ("vector", 2),
                     "BOOLEAN": ("value", 1), "INT8": ("value", 1), "INT32_2D": ("value", 2),
                     "QUATERNION": ("value", 4), "FLOAT4X4": ("value", 16)}.get(attr.data_type)
            if field is None:
                return None
            n = len(attr.data)
            if attr.data_type in ("INT", "BOOLEAN", "INT8", "INT32_2D"):
                a = array.array("i", [0]) * (n * field[1])
                attr.data.foreach_get(field[0], a)
                h.update(a.tobytes())
            else:
                h.update(_floats(attr.data, field[0], n, field[1]))
        for k in ("use_smooth", "use_edge_sharp", "crease", "use_seam"):     # pre-4.0 storage
            coll = me.polygons if k == "use_smooth" else me.edges
            if coll and hasattr(coll[0], k):
                n = len(coll)
                a = (array.array("f", [0.0]) if k == "crease" else array.array("i", [0])) * n
                coll.foreach_get(k, a)
                h.update(k.encode() + a.tobytes())
        if getattr(me, "has_custom_normals", False):
            cn = getattr(me, "corner_normals", None)
            if cn is not None:
                h.update(_floats(cn, "vector", len(cn), 3))
            else:
                me.calc_normals_split()
                h.update(_floats(me.loops, "normal", len(me.loops), 3))
        for k in ("use_auto_smooth", "auto_smooth_angle", "use_auto_texspace", "texspace_location", "texspace_size",
                  "use_mirror_x", "use_mirror_y", "use_mirror_z"):
            if hasattr(me, k):
                h.update(f"{k}={_val(getattr(me, k), canon, 0)}".encode())
        for uv in me.uv_layers:                  # 3.x keeps UVs outside attributes
            h.update(uv.name.encode() + _floats(uv.data, "uv", len(me.loops), 2))
        h.update(f"uv:{me.uv_layers.active_index}:{[u.active_render for u in me.uv_layers]}".encode())
        ca = getattr(me, "color_attributes", None)
        if ca is not None:
            h.update(f"col:{ca.active_color_index}:{ca.render_color_index}".encode())
        h.update("|".join(_val(m, canon, 0) if m else "-" for m in me.materials).encode())
        weights = []
        for v in me.vertices:
            for g in v.groups:
                weights.append(f"{v.index}:{g.group}:{g.weight!r}")
        h.update(";".join(weights).encode())
        h.update(repr(sorted((k, repr(me[k])) for k in me.keys())).encode())   # custom props (drivers/attributes)
        return h.hexdigest()
    except Exception:
        return None


def _groups(items, sig_fn, canon):
    by = {}
    for idb in items:
        if idb.library is not None or idb.users == 0:
            continue
        try:
            s = sig_fn(idb, canon)
        except Exception:
            s = None
        if s:
            by.setdefault(s, []).append(idb)
    for s, lst in by.items():
        for idb in lst:
            canon[idb.as_pointer()] = "SIG:" + s
    return [sorted(lst, key=lambda i: (len(i.name), i.name)) for lst in by.values() if len(lst) > 1]


def find_all():
    """Duplicate groups per type, each group's first entry being the one to keep (shortest / original name).
    Node groups are compared innermost-first so nested duplicates are recognised."""
    canon = {}
    out = {"images": _groups(bpy.data.images, image_signature, canon)}
    ng = []
    for _ in range(6):                           # nesting depth: re-evaluate with canonical inner groups
        canon_before = dict(canon)
        ng = _groups(bpy.data.node_groups, lambda g, c: tree_signature(g, c), canon)
        if canon == canon_before:
            break
    out["node_groups"] = ng
    out["materials"] = _groups(bpy.data.materials, material_signature, canon)
    meshes = [m for m in bpy.data.meshes if m.polygons and m.shape_keys is None]
    out["meshes"] = _groups(meshes, mesh_signature, canon)
    return out


def summary(groups) -> dict:
    return {k: [[i.name for i in g] for g in v][:50] for k, v in groups.items()}


def merge_all(log) -> dict:
    """Make every duplicate share one copy. Returns how many copies were folded in, per type."""
    counts = {}
    for kind in ("images", "node_groups", "materials", "meshes"):
        groups = find_all()[kind]                # recompute: earlier merges make more things identical
        n = 0
        for g in groups:
            keep = g[0]
            for dup in g[1:]:
                name = dup.name
                dup.user_remap(keep)
                n += 1
                what = {"images": "image", "node_groups": "node group", "materials": "material",
                        "meshes": "mesh"}[kind]
                log.append({"action": "instance_duplicate", "target": name,
                            "before": f"separate identical {what}", "after": f"shares {keep.name}"})
        counts[kind] = n
    return counts
