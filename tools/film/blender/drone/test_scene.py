"""Drone look-dev: the model in a sunlit studio, bare blades vs blades under the blur disc.

    blender -b --python tools/film/blender/drone/test_scene.py -- OUT_DIR [SAMPLES]

Renders OUT_DIR/drone_{blades,disc}_{side,top}.jpg (960x540, 180-degree shutter, 24 fps).
"""

from __future__ import annotations

import math
import os
import sys

import bpy
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from drone import model, spec


def studio(scene) -> None:
    world = bpy.data.worlds.new("sky")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    sky = nt.nodes.new("ShaderNodeTexSky")
    sky.sky_type = "NISHITA"
    sky.sun_elevation = math.radians(28)
    sky.sun_rotation = math.radians(140)
    nt.links.new(sky.outputs[0], nt.nodes["Background"].inputs[0])
    nt.nodes["Background"].inputs[1].default_value = 0.2
    bpy.ops.mesh.primitive_plane_add(size=30)
    ground = bpy.context.active_object
    mat = bpy.data.materials.new("ground")
    mat.use_nodes = True
    mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (
        0.32,
        0.24,
        0.12,
        1,
    )
    ground.data.materials.append(mat)
    sun = bpy.data.lights.new("sun", "SUN")
    sun.energy = 3.0
    sun.angle = math.radians(0.6)
    so = bpy.data.objects.new("sun", sun)
    scene.collection.objects.link(so)
    so.rotation_euler = (math.radians(62), 0, math.radians(140 + 90))


def key_props(d: model.Drone, rpm: float, frames) -> None:
    for f in frames:
        a = rpm / 60 * 2 * math.pi * f / 24
        for k, p in enumerate(d.props):
            p.rotation_euler = (0, 0, p["spin"] * (a + 0.7 * k))
            p.keyframe_insert("rotation_euler", index=2, frame=f)
        for p in d.props:
            for fc in p.animation_data.action.fcurves:
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"


def show(d: model.Drone, disc: bool) -> None:
    for p, dd in zip(d.props, d.discs):
        for o in p.children:
            o.hide_render = False
        dd.hide_render = False
        dd["blur"] = 1.0 if disc else 0.0


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    out = argv[0] if argv else "/tmp/drone-lookdev"
    samples = int(argv[1]) if len(argv) > 1 else 64
    os.makedirs(out, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    studio(scene)
    coll = bpy.data.collections.new("drone")
    scene.collection.children.link(coll)
    d = model.build_model(coll)
    d.root.location = (0, 0, 0.9)
    d.root.rotation_euler = (0, math.radians(-4), math.radians(20))
    key_props(d, spec.RPM_HOVER, range(30))
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    scene.collection.objects.link(cam)
    scene.camera = cam
    cam.data.lens = 70
    r = scene.render
    r.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    r.resolution_x, r.resolution_y = 960, 540
    r.use_motion_blur = True
    r.motion_blur_shutter = 0.5
    r.fps = 24
    r.threads_mode = "FIXED"
    r.threads = 6
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.view_settings.exposure = -1.0
    r.image_settings.file_format = "JPEG"
    scene.frame_set(12)
    views = {
        "side": (Vector((1.3, -1.25, 1.25)), 0.08),
        "top": (Vector((0.5, -0.9, 2.0)), 0.06),
    }
    for disc in (False, True):
        show(d, disc)
        for vname, (pos, dz) in views.items():
            cam.location = pos
            look = Vector((0, 0, 0.9 + dz))
            cam.rotation_mode = "QUATERNION"
            cam.rotation_quaternion = (look - pos).to_track_quat("-Z", "Y")
            r.filepath = os.path.join(
                out, f"drone_{'disc' if disc else 'blades'}_{vname}.jpg"
            )
            bpy.ops.render.render(write_still=True)
            print("[lookdev]", r.filepath, flush=True)


if __name__ == "__main__":
    main()
