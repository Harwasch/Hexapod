"""Cycles irradiance. Render the catchment from above and bake the other surfaces per vertex."""

import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector


def make(name, p, f, mat):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(p.tolist(), [], f.tolist())
    mesh.update()
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    mesh.polygons.foreach_set("use_smooth", np.ones(len(mesh.polygons), bool))
    return obj


args = sys.argv[sys.argv.index("--") + 1 :]
folder = Path(args[0])
eve = args[1] == "eve"
preview = args[2] == "quick"
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.render.threads_mode = "FIXED"
scene.render.threads = 4
scene.cycles.seed = 2024
scene.cycles.samples = 4 if preview else 16
scene.cycles.max_bounces = 2
scene.cycles.diffuse_bounces = 1
scene.cycles.use_adaptive_sampling = False
scene.cycles.use_denoising = True
scene.cycles.denoiser = "OPENIMAGEDENOISE"
scene.world = bpy.data.worlds.new("Skylight")
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes.get("Background")
bg.inputs[0].default_value = (0.31, 0.42, 0.68, 1) if eve else (0.54, 0.68, 0.91, 1)
bg.inputs[1].default_value = 0.86 if eve else 0.53
data = bpy.data.lights.new("Sun", "SUN")
data.energy = 6.4 if eve else 5.1
data.angle = 0.084 if eve else 0.097
data.color = (1, 0.39, 0.13) if eve else (1, 0.83, 0.62)
sun = bpy.data.objects.new("Sun", data)
sun_x, sun_y = map(float, args[3:5]) if len(args) >= 5 else (1.34, -1.24)
sun.rotation_euler = (
    Vector((sun_x, sun_y, -0.45 if eve else -1)).to_track_quat("-Z", "Y").to_euler()
)
scene.collection.objects.link(sun)
mat = bpy.data.materials.new("Grey card")
mat.use_nodes = True
tree = mat.node_tree
shader = tree.nodes.new("ShaderNodeBsdfDiffuse")
shader.inputs[0].default_value = (0.46, 0.46, 0.46, 1)
tree.links.new(shader.outputs[0], tree.nodes["Material Output"].inputs[0])

a = np.load(folder / "geometry.npz")
ground = make("Valley", a["land"], a["bed"], mat)
props = make("Planting", a["v"], a["f"], mat)
# Trace shadows through the same openwork as the depth and colour shaders.
if a["mask"].any():
    leaves = mat.copy()
    nodes, links = leaves.node_tree.nodes, leaves.node_tree.links
    img = nodes.new("ShaderNodeTexImage")
    img.image = bpy.data.images.load(str(folder / "mask.png"))
    img.image.colorspace_settings.name = "Non-Color"
    clip = nodes.new("ShaderNodeMath")
    clip.operation = "GREATER_THAN"
    clip.inputs[1].default_value = 0.285
    links.new(img.outputs[0], clip.inputs[0])
    mix = nodes.new("ShaderNodeMixShader")
    links.new(clip.outputs[0], mix.inputs[0])
    links.new(nodes.new("ShaderNodeBsdfTransparent").outputs[0], mix.inputs[1])
    links.new(nodes[shader.name].outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], nodes["Material Output"].inputs[0])
    mesh = props.data
    mesh.materials.append(leaves)
    mesh.polygons.foreach_set(
        "material_index", a["mask"][a["f"][:, 0]].astype(np.int32)
    )
    uv = mesh.uv_layers.new()
    tex = a["coords"][a["f"].ravel()]
    tex[:, 1] = 1 - tex[:, 1]
    uv.data.foreach_set("uv", tex.astype(np.float32).ravel())
props.visible_camera = False
cam = bpy.data.cameras.new("Survey")
cam.type = "ORTHO"
cam.ortho_scale = 13
scene.camera = bpy.data.objects.new("Survey", cam)
scene.camera.location = (6.5, 5.98, 18)
scene.collection.objects.link(scene.camera)
scene.render.resolution_x = 480 if preview else 1440
scene.render.resolution_y = 442 if preview else 1324
scene.render.resolution_percentage = 100
scene.view_settings.view_transform = "Raw"
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGB"
scene.render.filepath = str(folder / "ground.png")
bpy.ops.render.render(write_still=True)
props.visible_camera = True
attr = props.data.color_attributes.new(name="light", type="FLOAT_COLOR", domain="POINT")
props.data.color_attributes.active_color = attr
props.select_set(True)
bpy.context.view_layer.objects.active = props
scene.render.bake.target = "VERTEX_COLORS"
scene.cycles.samples = 6 if preview else 24
bpy.ops.object.bake(type="DIFFUSE", pass_filter={"DIRECT", "INDIRECT"})
values = np.empty(len(attr.data) * 4, np.float32)
attr.data.foreach_get("color", values)
np.save(folder / "light", values.reshape(-1, 4)[:, :3])
