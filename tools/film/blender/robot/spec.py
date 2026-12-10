"""Rangehand RH-07 concept: every dimension the model, rig and motion share.

Proportions follow the reference host in hardware/arm/data/hexapod.yaml (body 0.56 x 0.30,
centre 0.24 m above the ground, coxa/femur/tibia 0.06/0.18/0.26) and the FA-2 arm's link
lengths (0.31/0.37). The shapes are a product concept, not the CAD (Harrison, 2026-12-10).

Body frame (Blender, Z up): x forward, y to the left, z up; the origin is the body centre.
"""

from __future__ import annotations

import math

# --- Body -----------------------------------------------------------------------------------
LENGTH = 0.56
WIDTH = 0.30
THICK = 0.10
DECK = THICK / 2  # top of the shell above the body centre
CENTER_HEIGHT = 0.24  # nominal body-centre height above the ground

# --- Legs: hips in the body frame, counter-clockwise from front-left (yaml order) ------------
# Mounted a little lower and wider than the yaml's (z -0.02, y 0.12/0.15) so the stance reads
# planted; the timeline's feet are world targets, so only the leg angles change.
HIPS = (
    (0.235, 0.13, -0.035),
    (0.0, 0.16, -0.035),
    (-0.235, 0.13, -0.035),
    (-0.235, -0.13, -0.035),
    (0.0, -0.16, -0.035),
    (0.235, -0.13, -0.035),
)
# Nominal stance: feet on the ground, same order (x, y).
FEET = (
    (0.40, 0.31),
    (0.0, 0.45),
    (-0.40, 0.31),
    (-0.40, -0.31),
    (0.0, -0.45),
    (0.40, -0.31),
)
COXA = 0.06
FEMUR = 0.18
TIBIA = 0.26
# Ankle centre above the ground when the rubber foot is planted (pad radius).
FOOT_R = 0.02
# Alternating tripods: front-left, rear-left, mid-right swing together; then the others.
TRIPOD = (0, 1, 0, 1, 0, 1)
# Longest coxa-end-to-ankle reach the body asks of a leg, a little short of straight.
REACH = FEMUR + TIBIA - 0.012
# Body motion over planted feet (yaml body_motion.lean_dx).
LEAN = 0.10


def leg_heading(i: int) -> float:
    """Heading of leg i's vertical plane at rest: from its hip to its nominal foot."""
    hx, hy, _ = HIPS[i]
    fx, fy = FEET[i]
    return math.atan2(fy - hy, fx - hx)


# --- Arm (two links and a wrist on a yaw turret at the front of the deck) --------------------
TURRET_X = 0.26  # turret axis, body frame (TURRET_AHEAD in the engine)
SHOULDER_H = 0.10  # shoulder pitch axis above the deck (lower than FA-2's 0.16: folds flat)
YAW_Z = DECK + 0.008  # the yaw pivot (turret ring) in the body frame
SHOULDER_UP = SHOULDER_H - 0.008  # shoulder axis above the yaw pivot
L1 = 0.31
ARM_Y = -0.05  # forearm offset beside the upper arm, so the arm folds flat
L2 = 0.37
GRASP = 0.125  # wrist pitch axis to the point between the finger pads
GRASP_HEIGHT = 0.06  # the gripper closes on the stem this far above the root

# --- Top bin and mast (as rover.ts places them) ----------------------------------------------
BIN_X = -0.075  # a hopper recessed into the deck
BIN_W = 0.23  # along x
BIN_D = 0.2  # along y
BIN_H = 0.004  # lip above the deck
BIN_FLOOR = DECK - 0.052  # hopper floor, body frame
MAST_X = -0.235
MAST_Y = -0.09  # rear right
MAST_HEAD = DECK + 0.27  # sensor pod centre above the body centre
