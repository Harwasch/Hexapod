"""Blender 4.2 script. Import a self-contained GLB and render sensor-axis views."""

import json
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector

# ARKit and glTF are both Y-up, with cameras looking down -Z.
WORLD = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))


def camera_for(scene, frame):
    width, height = frame["imageWidth"], frame["imageHeight"]
    fx, _, cx, _, fy, cy, *_ = frame["intrinsics"]
    render = scene.render
    render.resolution_x, render.resolution_y = width, height
    render.resolution_percentage = 100
    render.pixel_aspect_x, render.pixel_aspect_y = max(1, fy / fx), max(1, fx / fy)
    camera = scene.camera
    camera.data.sensor_fit = "HORIZONTAL"
    camera.data.lens = fx * camera.data.sensor_width / width
    camera.data.shift_x = (width / 2 - cx) / width
    camera.data.shift_y = (cy - height / 2) * fx / (fy * width)
    camera.data.clip_start = 0.01
    pose = frame["transform"]
    camera.matrix_world = WORLD @ Matrix([pose[i : i + 4] for i in range(0, 16, 4)])


def repair(objects, step):
    for obj in objects:
        edit = bmesh.new()
        edit.from_mesh(obj.data)
        # Never cap doorways or an incomplete scan's open perimeter.
        boundary = [e for e in edit.edges if e.is_boundary]
        if boundary:
            bmesh.ops.holes_fill(edit, edges=boundary, sides=min(16, 4 * step))
        edit.normal_update()
        edit.to_mesh(obj.data)
        edit.free()
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.separate(type="LOOSE")
    bpy.ops.object.mode_set(mode="OBJECT")
    for mat in bpy.data.materials:
        if not mat.use_nodes:
            continue
        tree = mat.node_tree
        for shader in [n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"]:
            rough = shader.inputs["Roughness"]
            floor = min(0.6, 0.12 * step)
            if rough.is_linked:
                link = rough.links[0].from_socket
                clamp = tree.nodes.new("ShaderNodeMath")
                clamp.operation = "MAXIMUM"
                clamp.inputs[1].default_value = floor
                tree.links.new(link, clamp.inputs[0])
                tree.links.new(clamp.outputs[0], rough)
            else:
                rough.default_value = max(floor, rough.default_value)


def light(scene, objects, step):
    # Illuminate the area-weighted visible side. Vary the direct/fill ratio
    # between candidates without learning any texture from a held-out photograph.
    direction = Vector((0, 0, 0))
    for obj in objects:
        local = Vector((0, 0, 0))
        for face in obj.data.polygons:
            local += face.normal * face.area
        direction += obj.matrix_world.to_3x3().inverted_safe().transposed() @ local
    if direction.length < 1e-6:
        direction = Vector((1, -1, 2))
    scene.world = bpy.data.worlds.new("Fill")
    scene.world.color = (0.55,) * 3
    sun = bpy.data.lights.new("Key", "SUN")
    sun.energy = 1.0 + step * 0.35
    sun.angle = 0.35
    key = bpy.data.objects.new("Key", sun)
    scene.collection.objects.link(key)
    key.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()


def render(source, cameras, output, step):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(source))
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 4
    scene.cycles.use_denoising = False
    scene.cycles.seed = 42
    scene.view_settings.view_transform = "Standard"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    objects = [o for o in scene.objects if o.type == "MESH"]
    if not objects:
        raise ValueError("no geometry")
    light(scene, objects, step)
    if step:
        repair(objects, step)
    cam = bpy.data.objects.new("Sensor", bpy.data.cameras.new("Sensor"))
    scene.collection.objects.link(cam)
    scene.camera = cam
    for i, frame in enumerate(json.loads(cameras.read_text())):
        camera_for(scene, frame)
        scene.render.filepath = str(output / f"{i:05d}.png")
        bpy.ops.render.render(write_still=True)
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(output / "scene.blend"))
    bpy.ops.export_scene.gltf(
        filepath=str(output / "scene.glb"),
        export_format="GLB",
        export_lights=True,
        export_cameras=False,
    )


if __name__ == "__main__":
    source, cameras, output, step = sys.argv[sys.argv.index("--") + 1 :]
    render(Path(source), Path(cameras), Path(output), int(step))
