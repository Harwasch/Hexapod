"""Blender background script for the unlit photo mesh benchmark."""

import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).parent))
from render import camera_for  # noqa: E402


def render(source, held, output):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(source))
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.view_settings.view_transform = "Standard"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    for mat in bpy.data.materials:
        if not mat.use_nodes:
            continue
        tree = mat.node_tree
        for node in list(tree.nodes):
            if node.type != "BSDF_PRINCIPLED":
                continue
            color = node.inputs["Base Color"]
            if not color.is_linked:
                continue
            output_node = next(n for n in tree.nodes if n.type == "OUTPUT_MATERIAL")
            emission = tree.nodes.new("ShaderNodeEmission")
            tree.links.new(color.links[0].from_socket, emission.inputs["Color"])
            tree.links.new(emission.outputs[0], output_node.inputs["Surface"])
    camera = bpy.data.objects.new("Sensor", bpy.data.cameras.new("Sensor"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    for i, row in enumerate(json.loads((held / "cameras.json").read_text())):
        camera_for(scene, row)
        scene.render.resolution_percentage = 50
        scene.render.filepath = str(output / f"{i}.png")
        bpy.ops.render.render(write_still=True)
        # Raw phone depths are axial metres. Cast through depth-pixel centres,
        # then convert the hit to optical Z instead of measuring slant range.
        width, height = row["depth"]["width"], row["depth"]["height"]
        fx, _, cx, _, fy, cy, *_ = row["intrinsics"]
        depth = np.zeros((height, width), np.float32)
        graph = bpy.context.evaluated_depsgraph_get()
        origin = camera.matrix_world.translation
        rotation = camera.matrix_world.to_3x3()
        inverse = camera.matrix_world.inverted()
        for y in range(height):
            for x in range(width):
                u = ((x + 0.5) * row["imageWidth"] / width - cx) / fx
                v = ((y + 0.5) * row["imageHeight"] / height - cy) / fy
                ray = rotation @ Vector((u, -v, -1))
                hit, point, *_ = scene.ray_cast(graph, origin, ray.normalized())
                if hit:
                    depth[y, x] = -(inverse @ point).z
        np.save(output / f"{i}.npy", depth)


render(*(Path(a) for a in sys.argv[sys.argv.index("--") + 1 :]))
