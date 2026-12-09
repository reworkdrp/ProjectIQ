import json, os, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from projectiq.core.openin import BLENDER_OPEN
blender = sys.argv[1]
d = tempfile.mkdtemp()
lib = os.path.join(d, "lib.blend")
make = f"""
import bpy
m = bpy.data.materials.new('PIQ Mat'); m.use_nodes = True
g = bpy.data.node_groups.new('PIQ Geo', 'GeometryNodeTree')
s = bpy.data.node_groups.new('PIQ Shade', 'ShaderNodeTree')
c = bpy.data.node_groups.new('PIQ Comp', 'CompositorNodeTree')
c.interface.new_socket('Image', in_out='INPUT', socket_type='NodeSocketColor')
c.interface.new_socket('Image', in_out='OUTPUT', socket_type='NodeSocketColor')
bpy.data.libraries.write(r'{lib}', {{m, g, s, c}}, fake_user=True)
"""
subprocess.run([blender, "-b", "--factory-startup", "--python-expr", make], capture_output=True)
checks = {
 "Material": "print('CHK', any(s.material and s.material.name.startswith('PIQ Mat') for o in bpy.data.objects for s in o.material_slots))",
 "GeometryNodeTree": "print('CHK', any(m.type=='NODES' and m.node_group and m.node_group.name.startswith('PIQ Geo') for o in bpy.data.objects for m in o.modifiers))",
 "ShaderNodeTree": "print('CHK', any(n.type=='GROUP' and n.node_tree.name.startswith('PIQ Shade') for m in bpy.data.materials if m.node_tree for n in m.node_tree.nodes))",
 "CompositorNodeTree": "t = getattr(bpy.context.scene,'compositing_node_group',None) or bpy.context.scene.node_tree\nprint('CHK', any(n.type=='GROUP' and n.node_tree.name.startswith('PIQ Comp') for n in t.nodes))",
}
names = {"Material": "PIQ Mat", "GeometryNodeTree": "PIQ Geo", "ShaderNodeTree": "PIQ Shade", "CompositorNodeTree": "PIQ Comp"}
ok = True
for kind, chk in checks.items():
    job = json.dumps({"file": lib, "kind": kind, "name": names[kind]})
    code = BLENDER_OPEN + "\nimport bpy\n" + chk
    r = subprocess.run([blender, "-b", "--factory-startup", "--python-expr", code, "--", job], capture_output=True, text=True)
    good = "CHK True" in r.stdout
    ok &= good
    print(kind, "OK" if good else "FAIL\n" + (r.stdout + r.stderr)[-800:])
print("ALL", "OK" if ok else "FAIL")
