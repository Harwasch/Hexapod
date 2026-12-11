"""The robot for the urban still, behind two calls so the model can be swapped.

    hero = build_hero(scene, col, stance)          # the model, standing on the set
    pose_arms(hero, frame, left_target, right_target, held=can)

The two-armed Rangehand (tools/film/blender/robot, offers-pages de1b7b943): plain solar top
(dock=False), the hopper cut into the shell's tail with its own `bin_mouth` Empty, and
`robot.build.pose_arms` for the grippers. The left arm reaches down to the wrapper in the
grass, the right holds the crushed can over the hopper.
"""

from __future__ import annotations

from dataclasses import dataclass

import bpy
from mathutils import Matrix, Vector
from robot import build as RB
from robot import kinematics as K
from robot import materials as RM
from robot import model, rig

from . import layout as L

# The crushed can's pinched waist is 25 mm across: the fingers' half-gap 12.5 mm
# (fingers open at 28 mm half-gap, closed at 7.5 mm, as robot/build.py reads them).
CAN_HALF_GRIP = 0.0125
CAN_GRIP = (0.028 - CAN_HALF_GRIP) / (0.028 - 0.0075)
# Grasp point above the bin mouth: the can (lying across the fingers, 39 mm deep) clears the lip
# by about 4 cm, the moment before it is let go.
ABOVE_BIN = 0.085
# The open gripper's pads stop this far above the wrapper's top: the moment before it closes.
ABOVE_WRAPPER = 0.03
# The reaching tool leans its fingertips away from the turret, toward the wrapper.
REACH_TILT = 0.35


@dataclass
class Hero:
    rig: model.Rig
    root: bpy.types.Object
    body_mw: Matrix
    bin_mouth: bpy.types.Object


def build_hero(scene, col, st: L.Stance) -> Hero:
    """Build the robot into `col` and stand it on the stance's footholds."""
    r = model.build_model(col, RM.make_all(), "Rangehand", dock=False)
    RB._store_names(r)  # the arm pivot names robot.build.pose_arms reads off the root
    r.root["rangehand_body"] = r.body.name
    r.root["rangehand_bin_mouth"] = r.bin_mouth.name
    body_mw = rig.body_matrix(st.body, st.heading, st.pitch, 0.0)
    rest = K.ArmPose(0.0, 0.0, 0.0, 0.0)  # replaced by pose_arms; only seeds the rig
    rig.stand_static(
        r, body_mw, st.feet, st.heading, st.normals, [rest, rest], [0.0, 0.0]
    )
    return Hero(rig=r, root=r.root, body_mw=body_mw, bin_mouth=r.bin_mouth)


def bin_target(hero: Hero) -> Vector:
    """World point for the gripper holding an item just above the hopper's mouth."""
    bpy.context.view_layer.update()
    return hero.bin_mouth.matrix_world.translation + Vector((0.0, 0.0, ABOVE_BIN))


def pose_arms(hero: Hero, frame: int, left_target, right_target, held=None) -> None:
    """Pose both arms at world targets and key them at `frame`.

    Left: open gripper reaching down to `left_target` (the wrapper). Right: closed on the can,
    tool straight down at `right_target` (over the hopper). `held` is parented to the right
    grasp point.
    """
    # Key the body and legs first: robot.build.pose_arms reads the body pose from its keys.
    rig.key_all(hero.rig, frame)
    lx, ly, lz = left_target
    left = {"pos": (lx, ly, lz + ABOVE_WRAPPER), "grip": 0.0, "tilt": REACH_TILT}
    right = {"pos": tuple(right_target), "grip": CAN_GRIP}
    RB.pose_arms(
        hero.root, [frame], left=lambda f: left, right=lambda f: right, blend=1
    )
    if held is not None:
        held.parent = hero.rig.arms[1].grasp
        held.matrix_parent_inverse = Matrix.Identity(4)
        # The can's axis across the fingers (grasp local z), its waist between the pads.
        held.location = (0.0, 0.0, -0.061)
        held.rotation_euler = (0.0, 0.0, 0.0)
