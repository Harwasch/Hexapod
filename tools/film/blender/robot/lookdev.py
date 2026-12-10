"""Static look-dev of the model: turntable stills and a backlit hero still at chase distance.

    blender -b --python tools/film/blender/robot/lookdev.py -- OUT_DIR [samples]
"""

from __future__ import annotations

import math
import os
import sys

import bpy

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from robot import kinematics as K
from robot import materials, model, motion, rig, spec, stage


def rest_arm() -> K.ArmPose:
    """Ready pose: cocked forward and low, gripper hanging ahead of the nose."""
    y, r, h = motion.REST
    return K.arm_ik((r * math.cos(y), r * math.sin(y), h), (0.0, 0.0, -1.0))


def standing(samples: int) -> tuple[bpy.types.Scene, model.Rig]:
    scene = stage.reset()
    stage.render_settings(scene, samples=samples)
    r = model.build_model(scene.collection, materials.make_all())
    body = rig.body_matrix((0, 0, spec.CENTER_HEIGHT), 0.0, 0.0, 0.0)
    rig.stand_static(r, body, rig.nominal_ankles(0.0), 0.0, [(0, 0, 1)] * 6, rest_arm(), 0.15,
                     tilt=0.1)
    stage.ground(scene)
    return scene, r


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
    scene, _ = standing(samples)
    stage.sky(scene, 7, 205, strength=0.22, sun_strength=7.0, warm=0.8)
    a = math.radians(25)
    cam = stage.camera(scene, "hero", (3.0 * math.cos(a), 3.0 * math.sin(a), 0.3),
                       (0.0, 0.0, 0.36), 42)
    return stage.render_still(scene, cam, os.path.join(out, "hero_3m.png"))


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    out = argv[0] if argv else os.path.expanduser("~/.cache/hex-film/robot-lookdev")
    samples = int(argv[1]) if len(argv) > 1 else 24
    turntable(out, samples)
    hero(out, samples)


if __name__ == "__main__":
    main()
