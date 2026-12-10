"""Static look-dev of the model: turntable stills and a backlit hero still at chase distance.

    blender -b --python tools/film/blender/robot/lookdev.py -- OUT_DIR [samples]
"""

from __future__ import annotations

import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from robot import kinematics as K
from robot import materials, model, rig, spec, stage


def pose_standing(r: model.Rig, heading: float = 0.0, arm: K.ArmPose | None = None) -> None:
    body = rig.body_matrix((0, 0, spec.CENTER_HEIGHT), heading, 0.0, 0.0)
    r.root.location = (0, 0, 0)
    feet = rig.nominal_ankles(heading)
    a = arm or rest_arm()
    rig.stand_static(r, body, feet, heading, [(0, 0, 1)] * 6, a, 0.0, tilt=0.12)


def rest_arm() -> K.ArmPose:
    """Ready pose: cocked forward and low, gripper hanging ahead of the nose."""
    return K.arm_ik((0.52, 0.0, -0.1), (0.0, 0.0, -1.0))


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    out = argv[0] if argv else os.path.expanduser("~/.cache/hex-film/robot-lookdev")
    samples = int(argv[1]) if len(argv) > 1 else 24
    scene = stage.reset()
    stage.render_settings(scene, samples=samples)
    mats = materials.make_all()
    r = model.build_model(scene.collection, mats)
    pose_standing(r)
    stage.ground(scene)
    target = (0.0, 0.0, 0.3)
    paths = []
    # Turntable: soft daylight, sun high over the left shoulder of the camera.
    sun = stage.sky(scene, 38, 150, strength=0.9, sun_strength=3.5)
    for k in range(6):
        a = math.radians(30 + k * 60)
        cam = stage.camera(scene, f"tt{k}", (2.7 * math.cos(a), 2.7 * math.sin(a), 1.0), target, 50)
        sun.rotation_euler.z = a + math.radians(40) + math.pi / 2
        paths.append(stage.render_still(scene, cam, os.path.join(out, f"turntable_{k}.png")))
    stage.contact_sheet(paths, 3, os.path.join(out, "turntable_sheet.png"))
    # Hero: 3 m out, low, the golden sun behind the robot.
    bpy_world_remove(scene)
    stage.sky(scene, 7, 205, strength=0.22, sun_strength=7.0, warm=0.8)
    a = math.radians(25)
    cam = stage.camera(scene, "hero", (3.0 * math.cos(a), 3.0 * math.sin(a), 0.3), (0.0, 0.0, 0.36), 42)
    stage.render_still(scene, cam, os.path.join(out, "hero_3m.png"))


def bpy_world_remove(scene) -> None:
    import bpy

    for o in [o for o in scene.collection.objects if o.name.startswith("RH_sun")]:
        bpy.data.objects.remove(o)


if __name__ == "__main__":
    main()
