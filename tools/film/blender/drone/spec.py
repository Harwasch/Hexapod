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
MOTOR_AZ = (45.0, 135.0, -135.0, -45.0)  # degrees: front-left, rear-left, rear-right, front-right
SPIN = (1, -1, 1, -1)  # +1 counter-clockwise seen from above (front-left CCW, as DJI)
PROP_R = 0.11  # 8.7 in
PROP_Z = 0.135  # prop plane above the skid soles
MOTOR_Z = 0.112  # motor base (top of the arm) above the soles
ARM_Z = 0.1  # arm centreline
BODY_L, BODY_W, BODY_H = 0.2, 0.095, 0.07
BODY_Z = 0.075  # bottom of the fuselage above the soles
SKID_Y = 0.075  # skid rails either side of the centreline
SKID_L = 0.17
MASS = 1.0  # kg

# --- Props --------------------------------------------------------------------------------------
RPM_HOVER = 6200.0  # ~103 rev/s: an 8.7-inch prop holding 250 g
RPM_IDLE = 2400.0  # armed, on the ground
SPOOL_S = 0.6  # idle -> hover before lift-off
SPIN_DOWN_S = 1.2

# --- Flight -------------------------------------------------------------------------------------
G = 9.81
LIFT_HEIGHT = 1.0  # first hover above the dock (m)
LIFT_S = 1.6  # dock -> first hover
HOLD_S = 0.6  # the first hover
APPROACH_HEIGHT = 1.4  # last hover above the dock before the final descent
DESCENT_S = 2.4
TRACK_S = 2.0  # how long before the final hover the drone starts following the dock
CRUISE = 7.0  # m/s along the path
MAX_TILT = math.radians(30)
MAX_ACCEL = 6.0  # m/s^2: what the tests hold the planned flight to

# --- Downwash ---------------------------------------------------------------------------------
WASH_FULL = 0.7  # local height above the grass base under which the wash is full (m)
WASH_NONE = 2.2  # and over which there is none
WASH_RADIUS = 0.45  # footprint radius on the ground at zero height; grows with height
WASH_SPREAD = 0.85  # footprint radius growth per metre of height


def motor_xy(i: int) -> tuple[float, float]:
    a = math.radians(MOTOR_AZ[i])
    return (ARM_R * math.cos(a), ARM_R * math.sin(a))
