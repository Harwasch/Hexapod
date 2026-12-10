"""Build a stand-in scene in an empty Blender: a cube (smoke) or a heavier proxy (GPU comparison).

    blender -b --factory-startup -P smoke_scene.py -P blender_job.py -- '<job json>'

The job's `scene` key picks it: "smoke" is one cube in a sky; "proxy" adds a few hundred glossy,
rough and glass spheres, a displaced ground and alpha-cut cards, so the GPUs are compared on
ray tracing and denoising rather than on start-up. Both carry cam_wide and cam_tall like hillside.blend.
"""

from __future__ import annotations

import json
import math
import random
import sys

import bpy


def material(
    name: str, color: tuple[float, float, float], rough: float, glass: bool = False
) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = rough
    if glass:
        bsdf.inputs["Transmission Weight"].default_value = 1.0
    return mat


def leaf_material() -> bpy.types.Material:
    """Alpha-cut card, like the film's grass: a checker drives the alpha."""
    mat = material("leaf", (0.15, 0.4, 0.08), 0.6)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    checker = nodes.new("ShaderNodeTexChecker")
    checker.inputs["Scale"].default_value = 8.0
    links.new(checker.outputs["Fac"], nodes["Principled BSDF"].inputs["Alpha"])
    return mat


def camera(name: str, location: tuple[float, float, float]) -> None:
    bpy.ops.object.camera_add(location=location)
    cam = bpy.context.object
    cam.name = name
    target = bpy.data.objects["target"]
    track = cam.constraints.new("TRACK_TO")
    track.target = target
    cam.data.lens = 35


def build(kind: str) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    world = bpy.data.worlds.new("sky")
    scene.world = world
    world.use_nodes = True
    sky = world.node_tree.nodes.new("ShaderNodeTexSky")
    world.node_tree.links.new(
        sky.outputs["Color"], world.node_tree.nodes["Background"].inputs["Color"]
    )
    bpy.ops.object.light_add(
        type="SUN", rotation=(math.radians(50), 0, math.radians(30))
    )
    bpy.context.object.data.energy = 3.0
    bpy.ops.mesh.primitive_plane_add(size=40)
    bpy.context.object.data.materials.append(material("ground", (0.35, 0.3, 0.2), 0.9))
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 1))
    cube = bpy.context.object
    cube.data.materials.append(material("cube", (0.8, 0.2, 0.1), 0.3))
    # The cube spins so motion blur is exercised.
    cube.rotation_euler = (0, 0, 0)
    cube.keyframe_insert("rotation_euler", frame=1)
    cube.rotation_euler = (0, 0, math.radians(90))
    cube.keyframe_insert("rotation_euler", frame=48)
    bpy.ops.object.empty_add(location=(0, 0, 1))
    bpy.context.object.name = "target"
    camera("cam_wide", (7, -7, 4))
    camera("cam_tall", (4, -9, 6))
    if kind != "proxy":
        return
    rng = random.Random(7)
    mats = [
        material("gloss", (0.9, 0.9, 0.9), 0.05),
        material("rough", (0.2, 0.5, 0.8), 0.5),
        material("glass", (1.0, 1.0, 1.0), 0.0, glass=True),
    ]
    for i in range(300):
        x, y = rng.uniform(-10, 10), rng.uniform(-10, 10)
        r = rng.uniform(0.15, 0.6)
        bpy.ops.mesh.primitive_uv_sphere_add(
            radius=r, location=(x, y, r), segments=48, ring_count=24
        )
        bpy.context.object.data.materials.append(mats[i % 3])
    leaf = leaf_material()
    for _ in range(400):
        bpy.ops.mesh.primitive_plane_add(
            size=0.6,
            location=(rng.uniform(-8, 8), rng.uniform(-8, 8), 0.3),
            rotation=(math.radians(90), 0, rng.uniform(0, math.pi)),
        )
        bpy.context.object.data.materials.append(leaf)


build(json.loads(sys.argv[sys.argv.index("--") + 1]).get("scene", "smoke"))
