import bpy
import os
from pathlib import Path

out = Path(os.environ["REFMESH_EXPORT_ROOT"])
out.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"
scene.unit_settings.scale_length = 1
parent = bpy.data.objects.new("Offset", None)
scene.collection.objects.link(parent)
parent.location = (2, 3, 4)
mesh = bpy.data.meshes.new("RefPanel")
mesh.from_pydata([(0,0,0), (2,0,0), (2,1,0), (0,1,0)], [], [(0,1,2), (0,2,3)])
for name in ("Brick", "Lime"):
    mesh.materials.append(bpy.data.materials.new(name))
mesh.polygons[1].material_index = 1
panel = bpy.data.objects.new("Panel", mesh)
scene.collection.objects.link(panel)
panel.parent = parent
panel.location = (1, 0, 0)
panel.scale = (1, 2, 1)
clone = bpy.data.objects.new("Mirrored", mesh)
scene.collection.objects.link(clone)
clone.location = (-1, 0, 1)
clone.scale = (-1, 1, 1)
bpy.context.view_layer.update()
bpy.ops.wm.obj_export(filepath=str(out / "panel.obj"), export_materials=True)
bpy.ops.wm.stl_export(filepath=str(out / "panel.stl"))
bpy.ops.wm.stl_export(filepath=str(out / "panel-ascii.stl"), ascii_format=True)
bpy.ops.export_scene.gltf(filepath=str(out / "panel.glb"), export_format="GLB")
bpy.ops.export_scene.gltf(filepath=str(out / "panel.gltf"), export_format="GLTF_SEPARATE")
bpy.ops.export_scene.fbx(filepath=str(out / "panel.fbx"), bake_anim=False)
bpy.ops.export_scene.fbx(filepath=str(out / "panel-zup.fbx"), bake_anim=False,
                         axis_forward="-Y", axis_up="Z")
