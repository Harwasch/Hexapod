"""The overwatch drone: every dimension and rate the model, flight and downwash share.

A ~1 kg quadcopter, 0.35 m motor to motor (a Mavic-3-class airframe): X layout, 8.7-inch
two-blade props. Body frame (Blender, Z up): x forward, y left, z up; the origin is the
centre between the skid soles, so a docked drone's origin is the dock's.
"""

from __future__ import annotations

import math

# --- Airframe ---------------------------------------------------------------------------------
DIAGONAL = 0.35  # motor axis to motor axis, across the body
ARM_R = DIAGONAL / 2  # motor axis from the centre (plan view)
MOTOR_AZ = (
    45.0,
    135.0,
    -135.0,
    -45.0,
)  # degrees: front-left, rear-left, rear-right, front-right
SPIN = (1, -1, 1, -1)  # +1 counter-clockwise seen from above (front-left CCW, as DJI)
PROP_R = 0.11  # 8.7 in
PROP_Z = 0.148  # prop plane above the skid soles (clear of the canopy top, 0.137)
MOTOR_Z = 0.124  # motor base (top of the pod) above the soles
ARM_Z = 0.1  # arm centreline
BODY_L, BODY_W, BODY_H = 0.2, 0.095, 0.07
BODY_Z = 0.075  # bottom of the fuselage above the soles
SKID_Y = 0.08  # skid rails either side of the centreline: the soles sit on the dock's cones
SKID_L = 0.16  # sole to sole: robot/spec.py DOCK_SPAN, the locating cones' square
MASS = 1.0  # kg

# --- Props --------------------------------------------------------------------------------------
RPM_HOVER = 6200.0  # ~103 rev/s: an 8.7-inch prop holding 250 g
RPM_IDLE = 2400.0  # armed, on the ground
SPOOL_S = 0.6  # idle -> hover before lift-off
SPIN_DOWN_S = 1.2

# --- Flight -------------------------------------------------------------------------------------
G = 9.81
LIFT_HEIGHT = 1.0  # first hover above the dock (m)
LIFT_S = 1.4  # dock -> first hover
HOLD_S = 0.4  # the first hover
APPROACH_HEIGHT = 1.4  # last hover above the dock before the final descent
DESCENT_S = 2.0
TRACK_S = 2.5  # how long before the final hover the drone starts following the dock
CRUISE = 14.0  # m/s along the path (a Mavic-class drone's normal mode tops out at 15)
MAX_TILT = math.radians(30)
MAX_ACCEL = 6.0  # m/s^2: what the tests hold the planned flight to

# --- Downwash ---------------------------------------------------------------------------------
WASH_FULL = 1.0  # local height above the grass base under which the wash is full (m)
WASH_NONE = 2.8  # and over which there is none
WASH_RADIUS = 0.5  # footprint radius on the ground at zero height; grows with height
WASH_SPREAD = 0.7  # footprint radius growth per metre of height


def motor_xy(i: int) -> tuple[float, float]:
    a = math.radians(MOTOR_AZ[i])
    return (ARM_R * math.cos(a), ARM_R * math.sin(a))
