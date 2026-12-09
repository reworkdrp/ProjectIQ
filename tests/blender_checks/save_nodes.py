import os, sys, json, tempfile, importlib.util
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp()
import bpy
bpy.ops.wm.read_factory_settings(use_empty=False)
spec = importlib.util.spec_from_file_location("h", os.environ["PIQ_HELPER"])
h = importlib.util.module_from_spec(spec); spec.loader.exec_module(h); h.register()
win = bpy.context.window_manager.windows[0]
area = max(win.screen.areas, key=lambda a: a.width * a.height)
area.type = "NODE_EDITOR"; area.ui_type = "GeometryNodeTree"
region = next(r for r in area.regions if r.type == "WINDOW")
cube = bpy.data.objects["Cube"]; bpy.context.view_layer.objects.active = cube
tree = bpy.data.node_groups.new("GN", "GeometryNodeTree")
tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
gi, go = tree.nodes.new("NodeGroupInput"), tree.nodes.new("NodeGroupOutput")
tr = tree.nodes.new("GeometryNodeTransform"); tr.inputs["Scale"].default_value = (1, 1, 3)
sub = tree.nodes.new("GeometryNodeSubdivideMesh"); sub.inputs["Level"].default_value = 2
tree.links.new(gi.outputs[0], tr.inputs["Geometry"]); tree.links.new(tr.outputs["Geometry"], sub.inputs["Mesh"])
tree.links.new(sub.outputs["Mesh"], go.inputs[0])
cube.modifiers.new("GN", "NODES").node_group = tree
area.spaces.active.node_tree = tree
for n in tree.nodes: n.select = n in (tr, sub)
before = sorted((l.from_node.name, l.to_node.name) for l in tree.links)
nodes_before = len(tree.nodes)
with bpy.context.temp_override(window=win, area=area, region=region, space_data=area.spaces.active):
    r = bpy.ops.projectiq.save_selected("EXEC_DEFAULT", name="Stretch and smooth")
unchanged = before == sorted((l.from_node.name, l.to_node.name) for l in tree.links) and nodes_before == len(tree.nodes)
inbox = os.path.join(os.environ["LOCALAPPDATA"], "ProjectIQ", "Node Library", "inbox")
job = json.load(open(os.path.join(inbox, os.listdir(inbox)[0])))
with bpy.data.libraries.load(job["file"]) as (src, dst):
    dst.node_groups = ["Stretch and smooth"]
g = dst.node_groups[0]
io = [(i.in_out, i.socket_type) for i in g.interface.items_tree if i.item_type == "SOCKET"]
# use the saved group on a second cube and compare the evaluated result with the original nodes
bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0)); c2 = bpy.context.active_object
t2 = bpy.data.node_groups.new("Use", "GeometryNodeTree")
t2.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
t2.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
a, b = t2.nodes.new("NodeGroupInput"), t2.nodes.new("NodeGroupOutput")
gn = t2.nodes.new("GeometryNodeGroup"); gn.node_tree = g
t2.links.new(a.outputs[0], gn.inputs[0]); t2.links.new(gn.outputs[0], b.inputs[0])
c2.modifiers.new("GN", "NODES").node_group = t2
dg = bpy.context.evaluated_depsgraph_get()
def stats(o):
    e = o.evaluated_get(dg); m = e.to_mesh()
    zs = [v.co.z for v in m.vertices]; out = (len(m.vertices), round(min(zs), 4), round(max(zs), 4)); e.to_mesh_clear(); return out
s1, s2 = stats(cube), stats(c2)
print("SAVE", sorted(r), io, "same_result", s1 == s2, s1, "tree_unchanged", unchanged)
# a material: Principled colour driven by a Noise texture → save the two selected nodes
mat = bpy.data.materials.new("M"); mat.use_nodes = True; nt = mat.node_tree
noise = nt.nodes.new("ShaderNodeTexNoise"); noise.inputs["Scale"].default_value = 9.0
ramp = nt.nodes.new("ShaderNodeValToRGB")
bsdf = nt.nodes["Principled BSDF"]
nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"]); nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
for n in nt.nodes: n.select = n in (noise, ramp)
area.ui_type = "ShaderNodeTree"
cube.active_material = mat
ramp.color_ramp.elements[0].color = (1, 0, 0, 1)
e = ramp.color_ramp.elements.new(0.6); e.color = (0, 0.5, 1, 1)
ramp.color_ramp.interpolation = "CONSTANT"
curv = nt.nodes.new("ShaderNodeRGBCurve"); curv.mapping.curves[3].points.new(0.3, 0.7); curv.mapping.update()
curv.select = True
nt.links.new(ramp.outputs["Color"], curv.inputs["Color"]); nt.links.new(curv.outputs["Color"], bsdf.inputs["Base Color"])
g2 = h.make_group_from_selection(nt, "Noise colour")
r2 = next(n for n in g2.nodes if n.bl_idname == "ShaderNodeValToRGB").color_ramp
c2 = next(n for n in g2.nodes if n.bl_idname == "ShaderNodeRGBCurve").mapping.curves[3]
print("RAMP", r2.interpolation, [(round(e.position, 2), tuple(round(x, 2) for x in e.color)) for e in r2.elements],
      [tuple(round(x, 2) for x in p.location) for p in c2.points])
print("MAT", sorted(n.bl_idname for n in g2.nodes), [(i.in_out, i.socket_type) for i in g2.interface.items_tree if i.item_type == "SOCKET"],
      round(next(n for n in g2.nodes if n.bl_idname == "ShaderNodeTexNoise").inputs["Scale"].default_value, 2), len(g2.links))
# Ctrl+C in a node editor: Blender's own copy still works, and ProjectIQ gets a .blend + a clipboard note
area.ui_type = "GeometryNodeTree"; area.spaces.active.node_tree = tree
for n in tree.nodes: n.select = n in (tr, sub)
nb = len(tree.nodes)
links_b = sorted((l.from_node.name, l.to_node.name) for l in tree.links)
groups_before = {g.name for g in bpy.data.node_groups}
with bpy.context.temp_override(window=win, area=area, region=region, space_data=area.spaces.active):
    rc = bpy.ops.projectiq.copy_nodes("EXEC_DEFAULT")
    same = nb == len(tree.nodes) and links_b == sorted((l.from_node.name, l.to_node.name) for l in tree.links)
    native = bpy.ops.node.clipboard_paste()
txt = h.LAST_COPY["text"]
info = json.loads(txt[txt.index("{"):])
with bpy.data.libraries.load(info["file"]) as (src, dst):
    names = list(src.node_groups)
leftover = [g.name for g in bpy.data.node_groups if g.name not in groups_before]
print("COPY", sorted(rc), sorted(native), "pasted", len(tree.nodes) - nb, info["kind"], info["nodes"],
      "in_file", info["block"] in names, "exists", os.path.exists(info["file"]), "tree_unchanged", same,
      "leftover", leftover, "mark", txt.startswith("ProjectIQ Blender nodes"))
import base64; print("CLIPTEXT " + base64.b64encode(txt.encode("utf-8")).decode())
kc = bpy.context.window_manager.keyconfigs.addon
km = kc.keymaps.get("Node Editor") if kc else None
print("COPYKEY", [(k.type, k.ctrl, k.oskey) for k in km.keymap_items if k.idname == "projectiq.copy_nodes"] if km
      else None)
sys.stdout.flush(); os._exit(0)
