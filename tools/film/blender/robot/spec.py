"""Rangehand RH-07 concept: every dimension the model, rig and motion share.

Proportions follow the reference host in hardware/arm/data/hexapod.yaml (body 0.56 x 0.30,
centre 0.24 m above the ground, coxa/femur/tibia 0.06/0.18/0.26) and the FA-2 arm's link
lengths (0.31/0.37). The shapes are a product concept, not the CAD (Harrison, 2026-12-10).

Body frame (Blender, Z up): x forward, y to the left, z up; the origin is the body centre.
"""

from __future__ import annotations

import math

# --- Body -----------------------------------------------------------------------------------
# Round 4 (Harrison, 2026-12-10): a solar top, two arms and a drone dock need deck area, so
# the shell grew from 0.56 x 0.30 to 0.68 x 0.34 over the same legs (hips and feet unchanged).
LENGTH = 0.68  # nose to the rear hips' line, symmetric about the centre
WIDTH = 0.34
TAIL = 0.42  # the shell runs on behind into a narrowing tail that holds the hopper (round 5)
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


# --- Arms: two FA-2-style arms (two links and a wrist on a yaw turret), front-left and
# front-right. Each folds flat back over the deck: upper arm aft, forearm beside it outboard.
# Outboard forearms keep the two arms' links >= 6 cm apart when both hold one stem (centre
# lines; inboard offsets let the forearms converge to 3 cm).
TURRET_X = 0.29  # turret axes, body frame: at the shoulders of the nose
TURRET_Y = 0.07  # inboard enough that folded wrists clear a rising front knee
SIDES = (1, -1)  # arm 0 is the left (+y), arm 1 the right
SHOULDER_H = 0.055  # shoulder pitch axis above the deck: folded, the arm lies just over the glass
YAW_Z = DECK + 0.008  # the yaw pivot (turret ring) in the body frame
SHOULDER_UP = SHOULDER_H - 0.008  # shoulder axis above the yaw pivot
L1 = 0.31
ARM_Y = 0.05  # left arm's forearm offset beside its upper arm (outboard); the right mirrors it
L2 = 0.37
GRASP = 0.125  # wrist pitch axis to the point between the finger pads
GRASP_HEIGHT = 0.06  # the pulling gripper closes on the stem this far above the root
STEADY_HEIGHT = 0.2  # the steadying gripper clamps a stem this far above the root (low: the
# film's broom is only 0.2-0.4 m tall)
STEADY_SPREAD = 0.045  # ... on the steadying arm's side of the crown (broom grows many stems
# from one root). Whichever arm pulls, the two arms' centre lines then stay >= 7.5 cm apart
# for plants 0.6-0.8 m ahead and up to 0.15 m off the centre line.
PULL_TILT = 0.7  # pulling tool, radians off plumb toward the plant (wrist back, out of the way)
STEADY_TILT = 0.4  # steadying tool, likewise


def turret(k: int) -> tuple[float, float, float]:
    """Arm k's yaw pivot in the body frame."""
    return (TURRET_X, SIDES[k] * TURRET_Y, YAW_Z)


def arm_off(k: int) -> float:
    """Arm k's forearm offset from its upper-arm plane (along the arm's local y)."""
    return SIDES[k] * ARM_Y


# --- Top: solar field and drone dock -----------------------------------------------------------
# The whole deck between the turrets and the hopper lid is one glazed cell field. The drone
# lands on the glass itself: four small locating cones and two thin charging rails round a
# thin printed ring, the `drone_dock` empty at its centre.
TOP_FRONT = 0.236  # front edge of the solar pocket (just behind the turrets)
TOP_REAR = -0.282  # rear edge (just ahead of the hopper lid)
TOP_INSET = 0.03  # pocket edge in from the plan outline
SOLAR_Z = DECK - 0.0015  # top of the solar glass
DOCK_X = -0.168  # landing spot centre, body frame (behind the folded elbows at x = -0.02)
DOCK_SPAN = 0.16  # locating cones on a square this wide (the drone's feet)

# --- Hopper: a cavity in the shell's tail under a flush lid -------------------------------------
BIN_X0, BIN_X1 = -0.366, -0.298  # mouth, fore-aft, on the flat of the tail (sides follow its taper)
BIN_INSET = 0.04  # mouth edge in from the plan outline
BIN_X = (BIN_X0 + BIN_X1) / 2  # mouth centre
BIN_TOP = DECK - 0.002  # mouth rim (the lid closes flush with the deck)
BIN_FLOOR = -0.045  # hopper floor
