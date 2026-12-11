"""Writes joint values onto the model's pivots, and keys them.

The motion is solved in Python (motion.py) one frame at a time and baked as keyframes on
plain object pivots: deterministic, scrub-safe, and the feet stay exactly where the IK put
them (no runtime constraint solver to drift).
"""

from __future__ import annotations

import math

from mathutils import Matrix, Vector

from . import kinematics as K
from . import spec
from .model import Arm, Rig


def body_matrix(pos, heading: float, pitch: float, roll: float, yaw: float = 0.0) -> Matrix:
    """Body world matrix: heading (+yaw lean) about Z, then pitch about Y (nose down
    positive), then roll about X (left side up positive)."""
    rot = (Matrix.Rotation(heading + yaw, 4, "Z") @ Matrix.Rotation(pitch, 4, "Y")
           @ Matrix.Rotation(roll, 4, "X"))
    return Matrix.Translation(Vector(pos)) @ rot


def foot_world_rotation(heading: float, normal) -> Matrix:
    """A pad sitting flat on ground of this normal, facing the heading."""
    n = Vector(normal).normalized()
    fwd = Vector((math.cos(heading), math.sin(heading), 0.0))
    side = n.cross(fwd).normalized()
    fwd = side.cross(n).normalized()
    return Matrix((fwd, side, n)).transposed().to_4x4()


def set_leg(rig: Rig, i: int, yaw: float, lift: float, bend: float, body_rot: Matrix,
            pad_rot: Matrix) -> None:
    leg = rig.legs[i]
    leg.coxa.rotation_euler = (0.0, 0.0, yaw)
    leg.femur.rotation_euler = (0.0, -lift, 0.0)
    leg.tibia.rotation_euler = (0.0, bend, 0.0)
    # The pad's parent (tibia) world rotation, then the local rotation that levels it.
    parent = (body_rot @ Matrix.Rotation(yaw, 4, "Z") @ Matrix.Rotation(-lift, 4, "Y")
              @ Matrix.Rotation(bend, 4, "Y"))
    local = parent.to_3x3().inverted() @ pad_rot.to_3x3()
    prev = leg.foot.rotation_euler.copy()
    leg.foot.rotation_euler = local.to_euler("XYZ", prev)


def set_arm(arm: Arm, a: K.ArmPose, grip: float, roll: float = 0.0) -> None:
    """Pose one arm. grip 0 = open, 1 = closed on a stem."""
    arm.yaw.rotation_euler = (0.0, 0.0, _unwrap(arm.yaw.rotation_euler.z, a.yaw))
    arm.shoulder.rotation_euler = (0.0, -a.elevation, 0.0)
    arm.elbow.rotation_euler = (0.0, a.bend, 0.0)
    arm.wrist.rotation_euler = (0.0, -a.pitch, 0.0)
    arm.roll.rotation_euler = (roll, 0.0, 0.0)
    half = K.lerp(0.028, 0.0075, K.clamp(grip, -0.1, 1.05))
    for f, side in zip(arm.fingers, (1, -1), strict=True):
        f.location = (0.08, side * half, 0.0)


def key_arm(arm: Arm, frame: int) -> None:
    for o in (arm.yaw, arm.shoulder, arm.elbow, arm.wrist, arm.roll):
        o.keyframe_insert("rotation_euler", frame=frame)
    for f in arm.fingers:
        f.keyframe_insert("location", frame=frame)


def _unwrap(prev: float, a: float) -> float:
    while a - prev > math.pi:
        a -= 2 * math.pi
    while a - prev < -math.pi:
        a += 2 * math.pi
    return a


def ankle_body(i: int, ankle_world, body_mw: Matrix) -> Vector:
    return body_mw.inverted() @ Vector(ankle_world)


def stand_static(rig: Rig, body_mw: Matrix, ankles_world, heading: float, normals,
                 arms: list[K.ArmPose], grips: list[float], rolls=(0.0, 0.0)) -> None:
    """Pose everything for one moment. `body_mw` is the body's world matrix and the root
    sits at the world origin (the caller places root and body)."""
    rig.body.matrix_world = body_mw
    rot = body_mw.to_3x3().normalized().to_4x4()
    for i in range(6):
        p = ankle_body(i, ankles_world[i], body_mw)
        yaw, lift, bend, _ = K.leg_ik(i, tuple(p))
        set_leg(rig, i, yaw, lift, bend, rot, foot_world_rotation(heading, normals[i]))
    for arm, a, g, ro in zip(rig.arms, arms, grips, rolls, strict=True):
        set_arm(arm, a, g, ro)


def key_all(rig: Rig, frame: int) -> None:
    """Keyframe every pivot the motion touches at this frame."""
    rig.root.keyframe_insert("location", frame=frame)
    rig.root.keyframe_insert("rotation_euler", frame=frame)
    rig.body.keyframe_insert("location", frame=frame)
    rig.body.keyframe_insert("rotation_euler", frame=frame)
    for leg in rig.legs:
        for o in (leg.coxa, leg.femur, leg.tibia, leg.foot):
            o.keyframe_insert("rotation_euler", frame=frame)
    for arm in rig.arms:
        key_arm(arm, frame)
    if rig.bin_lid is not None:
        rig.bin_lid.keyframe_insert("rotation_euler", frame=frame)


def nominal_ankles(heading: float = 0.0, ground=lambda x, y: 0.0):
    """World ankle positions for the nominal stance of a robot at the origin."""
    c, s = math.cos(heading), math.sin(heading)
    out = []
    for fx, fy in spec.FEET:
        x, y = fx * c - fy * s, fx * s + fy * c
        out.append((x, y, ground(x, y) + spec.FOOT_R))
    return out
