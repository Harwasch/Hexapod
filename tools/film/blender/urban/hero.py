"""The robot for the urban still, behind two calls so the model can be swapped.

    hero = build_hero(scene, col, stance)          # the model, standing on the set
    pose_arms(hero, frame, left_target, right_target, held=can)

Today this is the one-armed Rangehand (tools/film/blender/robot as of offers-pages 1cdc5a09b):
its arm takes `right_target` (the can over the bin) and `left_target` (the wrapper in the grass)
is only looked at by the sensor mast. The two-armed redesign (claude/film-robot4: two front arms,
solar top, a bin with an Empty `bin_mouth`, `pose_arms(robot, frames, left_fn, right_fn)`) slots
in here; NOTES.md in the QA folder lists the exact swap.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import bpy
from mathutils import Matrix, Vector
from robot import kinematics as K
from robot import materials as RM
from robot import model, rig, spec

from . import layout as L

# The crushed can's pinched waist is 25 mm across: the fingers' half-gap 12.5 mm.
CAN_HALF_GRIP = 0.0125
# Grasp point above the bin mouth: the can (lying across the fingers, 39 mm deep) clears the lip
# by about 4 cm, the moment before it is let go.
ABOVE_BIN = 0.085


@dataclass
class Hero:
    rig: model.Rig
    root: bpy.types.Object
    body_mw: Matrix
    # An Empty at the hopper's opening (the two-armed model has its own).
    bin_mouth: bpy.types.Object


def build_hero(scene, col, st: L.Stance) -> Hero:
    """Build the robot into `col` and stand it on the stance's footholds."""
    r = model.build_model(col, RM.make_all())
    body_mw = rig.body_matrix(st.body, st.heading, st.pitch, 0.0)
    rig.stand_static(r, body_mw, st.feet, st.heading, st.normals, _rest(), 0.15)
    mouth = bpy.data.objects.new("bin_mouth", None)
    mouth.empty_display_size = 0.05
    mouth.parent = r.body
    mouth.location = (spec.BIN_X, 0.0, spec.DECK + spec.BIN_H)
    col.objects.link(mouth)
    return Hero(rig=r, root=r.root, body_mw=body_mw, bin_mouth=mouth)


def _rest() -> K.ArmPose:
    y, rad, h = 0.0, spec.L2 - spec.L1, spec.SHOULDER_UP - spec.GRASP
    return K.arm_ik((rad * math.cos(y), rad * math.sin(y), h), (0.0, 0.0, -1.0), y)


def bin_target(hero: Hero) -> Vector:
    """World point for the gripper holding an item just above the bin's mouth."""
    return hero.body_mw @ (Vector(hero.bin_mouth.location) + Vector((0, 0, ABOVE_BIN)))


def pose_arms(hero: Hero, frame: int, left_target, right_target, held=None) -> None:
    """Pose the arm(s) at world targets and key them at `frame`.

    One-arm robot: the arm goes to `right_target` with the tool pointing straight down and the
    fingers closed on the crushed can's waist; the mast turns to look at `left_target`.
    `held` (an object) is parented between the finger pads.
    """
    r = hero.rig
    inv = hero.body_mw.inverted()
    rot = hero.body_mw.to_3x3().normalized()
    down = tuple(rot.inverted() @ Vector((0, 0, -1)))
    local = inv @ Vector(right_target) - Vector((spec.TURRET_X, 0.0, spec.YAW_Z))
    arm = K.arm_ik(tuple(local), down)
    grip = (0.028 - CAN_HALF_GRIP) / (0.028 - 0.0075)
    rig.set_arm(r, arm, grip)
    # The sensor head looks at the next pick (the mast pans as motion.py does it).
    if left_target is not None and r.pan is not None:
        d = inv @ Vector(left_target) - Vector(
            (spec.MAST_X, spec.MAST_Y, spec.MAST_HEAD)
        )
        r.pan.rotation_euler = (0.0, 0.0, K.clamp(math.atan2(d.y, d.x), -1.2, 1.2))
        r.tilt.rotation_euler = (
            0.0,
            K.clamp(math.atan2(-d.z, math.hypot(d.x, d.y)), -0.2, 0.6),
            0.0,
        )
    rig.key_all(r, frame)
    if held is not None:
        held.parent = r.grasp
        held.matrix_parent_inverse = Matrix.Identity(4)
        # The can's axis across the fingers (grasp local z), its waist between the pads.
        held.location = (0.0, 0.0, -0.061)
        held.rotation_euler = (0.0, 0.0, 0.0)
