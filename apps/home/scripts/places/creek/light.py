"""Cycles irradiance. Render the catchment from above and bake the other surfaces per vertex."""
import sys
from pathlib import Path

import bpy
from mathutils import Vector
import numpy as np


def make(name, p, f, mat):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(p.tolist(), [], f.tolist())
    mesh.update()
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    mesh.polygons.foreach_set("use_smooth",np.ones(len(mesh.polygons),bool))
    return obj


args = sys.argv[sys.argv.index("--")+1:]
folder = Path(args[0])
eve = args[1]=="eve"
preview = args[2]=="quick"
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.render.threads_mode = "FIXED"
scene.render.threads = 4
scene.cycles.seed = 2024
scene.cycles.samples = 4 if preview else 24
scene.cycles.max_bounces = 2
scene.cycles.diffuse_bounces = 1
scene.cycles.use_adaptive_sampling = False
scene.cycles.use_denoising = True
scene.cycles.denoiser = "OPENIMAGEDENOISE"
scene.world = bpy.data.worlds.new("Skylight")
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes.get("Background")
bg.inputs[0].default_value = (.22,.31,.51,1) if eve else (.54,.68,.91,1)
bg.inputs[1].default_value = .44 if eve else .59
data = bpy.data.lights.new("Sun","SUN")
data.energy = 4.4 if eve else 4.1
data.angle = .079 if eve else .126
data.color = (1,.39,.13) if eve else (1,.83,.62)
sun = bpy.data.objects.new("Sun",data)
sun.rotation_euler = Vector((1.12,.38,-.32 if eve else -1)).to_track_quat('-Z','Y').to_euler()
scene.collection.objects.link(sun)
mat = bpy.data.materials.new("Grey card")
mat.use_nodes = True
tree = mat.node_tree
shader = tree.nodes.new("ShaderNodeBsdfDiffuse")
shader.inputs[0].default_value = (.46,.46,.46,1)
tree.links.new(shader.outputs[0],tree.nodes["Material Output"].inputs[0])

a = np.load(folder/"geometry.npz")
ground = make("Valley",a["land"],a["bed"],mat)
props = make("Planting",a["v"],a["f"],mat)
props.visible_camera = False
cam = bpy.data.cameras.new("Survey")
cam.type = 'ORTHO'
cam.ortho_scale = 13
scene.camera = bpy.data.objects.new("Survey",cam)
scene.camera.location = (6.5,5.98,18)
scene.collection.objects.link(scene.camera)
scene.render.resolution_x = 480 if preview else 1440
scene.render.resolution_y = 442 if preview else 1324
scene.render.resolution_percentage = 100
scene.view_settings.view_transform = "Raw"
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGB"
scene.render.filepath = str(folder/"ground.png")
bpy.ops.render.render(write_still=True)
props.visible_camera = True
attr = props.data.color_attributes.new(name="light",type='FLOAT_COLOR',domain='POINT')
props.data.color_attributes.active_color = attr
props.select_set(True)
bpy.context.view_layer.objects.active = props
scene.render.bake.target = 'VERTEX_COLORS'
scene.cycles.samples = 6 if preview else 44
bpy.ops.object.bake(type="DIFFUSE", pass_filter={'DIRECT','INDIRECT'})
values = np.empty(len(attr.data)*4,np.float32)
attr.data.foreach_get("color", values)
np.save(folder/"light", values.reshape(-1,4)[:,:3])
