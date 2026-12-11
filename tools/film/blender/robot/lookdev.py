"""Static look-dev of the model: turntable stills and a backlit hero still at chase distance.

    blender -b --python tools/film/blender/robot/lookdev.py -- OUT_DIR [samples]
"""

from __future__ import annotations

import math
import os
import sys

import bpy

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from robot import materials, model, motion, rig, spec, stage


def arm_poses(phase: float | None = None, plant=(0.72, 0.05, -0.24)):
    """Both arms for a still: folded (phase None) or at that pull phase on a plant whose root
    is at `plant` (body frame, level body)."""
    plumb = (0.0, 0.0, -1.0)
    stem = None
    if phase is not None:
        stem = ((plant[0], plant[1], plant[2] + spec.GRASP_HEIGHT),
                (plant[0], plant[1], plant[2] + spec.STEADY_HEIGHT))
    goals = motion.arm_goals(phase, stem)
    poses = [motion.with_tool(motion.goal_pose(k, g, plumb), plumb, g.tilt)
             for k, g in enumerate(goals)]
    return poses, [g.grip for g in goals], [motion.REST_ROLL * spec.SIDES[k] * g.rest for k, g in enumerate(goals)]


def standing(samples: int, stride: bool = False, dock: bool = True):
    """The robot at rest, or mid-stride (`stride`) with both arms on a stem: one clamping it
    high, the other gripping the base."""
    scene = stage.reset()
    stage.render_settings(scene, samples=samples)
    r = model.build_model(scene.collection, materials.make_all(), dock=dock)
    ankles = rig.nominal_ankles(0.0)
    arms, grips, rolls = arm_poses()
    pitch = 0.0
    if stride:
        for i in range(6):
            x, y, z = ankles[i]
            ankles[i] = ((x + 0.05, y, z + 0.075) if spec.TRIPOD[i] == 0 else (x - 0.04, y, z))
        plant = (0.72, 0.05, -(spec.CENTER_HEIGHT - 0.012))
        arms, grips, rolls = arm_poses(0.42, plant)
        pitch = 0.04
        _stem(scene, plant, pitch)
    body = rig.body_matrix((0.0, 0, spec.CENTER_HEIGHT - 0.012), 0.0, pitch, 0.0)
    rig.stand_static(r, body, ankles, 0.0, [(0, 0, 1)] * 6, arms, grips, rolls)
    stage.ground(scene)
    return scene, r


def _stem(scene, plant, pitch: float) -> None:
    """A stand-in broom stem under the hands (the film's broom comes from the world)."""
    x = plant[0] * math.cos(pitch)
    bpy.ops.mesh.primitive_cylinder_add(radius=0.008, depth=0.62, location=(x, plant[1], 0.31))
    stem = bpy.context.active_object
    stem.name = "lookdev_stem"
    mat = bpy.data.materials.new("lookdev_stem")
    mat.use_nodes = True
    mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.1, 0.16, 0.04, 1)
    stem.data.materials.append(mat)


def turntable(out: str, samples: int = 24, views: int = 6) -> str:
    """Six views round the robot in soft daylight, tiled into one sheet."""
    scene, _ = standing(samples)
    sun = stage.sky(scene, 38, 150, strength=0.9, sun_strength=3.5)
    paths = []
    for k in range(views):
        a = math.radians(30 + k * 360 / views)
        cam = stage.camera(scene, f"tt{k}", (2.7 * math.cos(a), 2.7 * math.sin(a), 1.0),
                           (0.0, 0.0, 0.3), 50)
        sun.rotation_euler.z = a + math.radians(40) + math.pi / 2
        paths.append(stage.render_still(scene, cam, os.path.join(out, f"turntable_{k}.png")))
    return stage.contact_sheet(paths, 3, os.path.join(out, "turntable_sheet.png"))


def hero(out: str, samples: int = 32) -> str:
    """3 m out, low, the golden sun behind the robot."""
    scene, _ = standing(samples, stride=True)
    stage.sky(scene, 7, 205, strength=0.22, sun_strength=7.0, warm=0.8)
    a = math.radians(25)
    cam = stage.camera(scene, "hero", (3.0 * math.cos(a), 3.0 * math.sin(a), 0.3),
                       (0.0, 0.0, 0.36), 42)
    return stage.render_still(scene, cam, os.path.join(out, "hero_3m.png"))


def top(out: str, samples: int = 32) -> list[str]:
    """Close-ups from above the front quarter: the solar top, the dock pad and both arms,
    folded and on a stem."""
    paths = []
    for tag, stride in (("top_folded", False), ("top_pull", True)):
        scene, _ = standing(samples, stride=stride)
        stage.sky(scene, 40, 130, strength=0.8, sun_strength=4.0, warm=0.2)
        a = math.radians(-35 if stride else 35)
        cam = stage.camera(scene, tag, (1.7 * math.cos(a), 1.7 * math.sin(a), 1.25),
                           (0.05 if stride else -0.02, 0.0, 0.22), 45)
        paths.append(stage.render_still(scene, cam, os.path.join(out, f"{tag}.png")))
    return paths


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    out = argv[0] if argv else os.path.expanduser("~/.cache/hex-film/robot-lookdev")
    samples = int(argv[1]) if len(argv) > 1 else 24
    turntable(out, samples)
    hero(out, samples)
    top(out, samples)


if __name__ == "__main__":
    main()
