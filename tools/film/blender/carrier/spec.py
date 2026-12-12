"""The Rangehand field carrier: every dimension, mass and energy figure the model and DESIGN.md
share (pure Python: no bpy, so the tests import it on their own).

A centre-articulated electric 4x4: a front power module (battery, drives, perception, mast)
and a rear rack module that carries six stowed hexapods to the work site and recharges them.
They board over a rear tail-lift that also tilts down into a ramp.

Carrier frame (Blender, Z up): x forward, y to the left, z up; the origin is on the ground
under the articulation joint with the carrier straight. All lengths in metres, masses in kg.
"""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path

# The hexapod's own spec (robot/spec.py), loaded by path so this module stays importable
# without bpy or the robot package's bpy-importing __init__.
_rs = importlib.util.spec_from_file_location(
    "_carrier_robot_spec", Path(__file__).resolve().parents[1] / "robot" / "spec.py")
assert _rs and _rs.loader
robot = importlib.util.module_from_spec(_rs)
_rs.loader.exec_module(robot)

# --- Running gear ----------------------------------------------------------------------------
WHEELBASE = 1.90  # front axle to rear axle, straight; the joint is midway
AXLE_X = (WHEELBASE / 2, -WHEELBASE / 2)  # front, rear
TRACK = 1.30  # tyre centre to tyre centre
# 25x11-10 low-pressure flotation tyre (ATV/turf class), run at 35 kPa.
TYRE_R = 0.32
TYRE_W = 0.28
TYRE_KPA = 35.0
RIM_R = 0.13  # 10-inch rim bead
LUGS = 22  # chevron lug pairs round the tread (shallow turf-friendly lugs)
LUG_H = 0.018
OVERALL_W = TRACK + TYRE_W  # 1.58
GROUND_CLEARANCE = 0.30  # under both belly pans
ARTIC_MAX = math.radians(42)  # articulation, either way
OSC_MAX = math.radians(12)  # rear module roll relative to the front about the joint's x axis
JOINT_Z = 0.42  # articulation / oscillation joint height

# --- Front (power) module --------------------------------------------------------------------
FRONT_X0, FRONT_X1 = 0.10, 1.45  # hull, rear face to nose
FRONT_W = 1.0  # hull width (between the tyres: inner tyre faces are at +-0.51)
HOOD_Z = 0.94  # top of the hood glass
MAST_X = 0.24  # sensor mast on the hood's rear edge
MAST_TOP = 1.98  # top of the scan head
ANTENNA_Z = 1.72  # teleop antenna cross-arm

# --- Rear (rack) module ----------------------------------------------------------------------
RACK_X0, RACK_X1 = -1.88, -0.08  # rack posts, rear to front
RACK_W = 1.0  # outside the posts
LANE_W = 0.90  # clear width between the posts
BAY_L = 0.90  # two bays per tier, nose forward, one lane
TIERS = 3
SHELF_T = 0.035
DECK_Z = 0.50  # top of the lowest shelf (the rear tub's lid)
TIER_PITCH = 0.33
ROOF_Z = DECK_Z + TIERS * TIER_PITCH  # underside of the roof frame, 1.49
ROOF_T = 0.05
CRADLE_H = 0.03  # two rails per bay the robot's belly rests on (charge contacts in them)
BAYS = tuple((RACK_X1 - BAY_L * (j + 0.5), t) for t in range(TIERS) for j in range(2))


def shelf_z(tier: int) -> float:
    """Top of tier `tier`'s shelf."""
    return DECK_Z + tier * TIER_PITCH


# --- Tail-lift / ramp ----------------------------------------------------------------------------
LIFT_X = -1.95  # the lift's columns and hinge line
LIFT_L = 0.90  # platform length (out from the hinge)
LIFT_W = 1.10  # wider than the lane: a hexapod walks the ramp in its full stance
FLAP_L = 0.50  # fold-out ramp flap at the platform's outer edge
LIFT_TOP = shelf_z(TIERS - 1)  # highest stop: the top tier


def ramp_angle() -> float:
    """Platform plus flap, hinged at the deck lip, resting on level ground."""
    return math.asin(DECK_Z / (LIFT_L + FLAP_L))


# --- The stowed hexapod (body frame of robot/spec.py) -----------------------------------------
# It rests its belly on the cradle rails, feet on the shelf, knees drawn up, both arms folded.
BELLY_Z = -0.056  # lowest point of the shell (robot/model.py SHELL_RINGS)
STOW_BODY_Z = CRADLE_H - BELLY_Z  # body centre above the shelf, 0.086
STOW_FEET = ((0.40, 0.28), (0.06, 0.37), (-0.40, 0.28), (-0.40, -0.28), (0.06, -0.37),
             (0.40, -0.28))
KNEE_COVER = 0.03  # knee drive and cover above the knee axis
ARM_TOP = robot.DECK + robot.SHOULDER_H + 0.03  # folded arms' top over the body centre
NOSE_X, TAIL_X = robot.LENGTH / 2, -robot.TAIL


def _two_link(r: float, h: float, l1: float, l2: float) -> tuple[float, float]:
    """Knee-up planar IK (robot/kinematics.py two_link): (femur lift, tibia bend)."""
    d = min(max(math.hypot(r, h), abs(l1 - l2) + 1e-6), l1 + l2 - 1e-6)
    a = math.acos(max(-1.0, min(1.0, (l1 * l1 + d * d - l2 * l2) / (2 * l1 * d))))
    inner = math.acos(max(-1.0, min(1.0, (l1 * l1 + l2 * l2 - d * d) / (2 * l1 * l2))))
    return math.atan2(h, r) + a, math.pi - inner


def stow_leg(i: int) -> tuple[float, float, float, tuple[float, float, float]]:
    """Leg i stowed: (coxa yaw, femur lift, tibia bend, knee position in the body frame)."""
    hx, hy, hz = robot.HIPS[i]
    fx, fy = STOW_FEET[i]
    az = -STOW_BODY_Z + robot.FOOT_R  # ankle centre: the pad on the shelf
    yaw = math.atan2(fy - hy, fx - hx)
    r = math.hypot(fx - hx, fy - hy) - robot.COXA
    lift, bend = _two_link(r, az - hz, robot.FEMUR, robot.TIBIA)
    kr = robot.COXA + robot.FEMUR * math.cos(lift)
    knee = (hx + kr * math.cos(yaw), hy + kr * math.sin(yaw), hz + robot.FEMUR * math.sin(lift))
    return yaw, lift, bend, knee


def stow_envelope() -> dict[str, float]:
    """The stowed hexapod's box, measured from the shelf (z) and its body centre (x, y)."""
    knees = [stow_leg(i)[3] for i in range(6)]
    pad = 0.022
    top = max(max(k[2] for k in knees) + KNEE_COVER, ARM_TOP, robot.DECK) + STOW_BODY_Z
    return {
        "x_front": max(NOSE_X, max(f[0] for f in STOW_FEET) + pad),
        "x_rear": min(TAIL_X, min(f[0] for f in STOW_FEET) - pad),
        "half_w": max(max(abs(f[1]) for f in STOW_FEET) + pad, robot.WIDTH / 2,
                      max(abs(k[1]) for k in knees) + 0.03),
        "top": top,
    }


ROBOT_MASS = 16.0  # 12 kg host (hardware/arm/data/hexapod.yaml) + two arms, top and hopper
ROBOTS = TIERS * 2  # six

# --- Mass budget: (item, kg, module, x, z) at the item's centre of mass --------------------------
CURB = (
    ("front frame, hull and skid plate", 55.0, "front", 0.72, 0.50),
    ("front wheels and tyres (2 x 18)", 36.0, "front", AXLE_X[0], TYRE_R),
    ("front hub drives (2 x 14)", 28.0, "front", AXLE_X[0], TYRE_R),
    ("battery, 12 kWh LFP", 100.0, "front", 0.78, 0.46),
    ("power electronics, chargers, DC-DC", 22.0, "front", 0.55, 0.62),
    ("perception, compute, radio, mast, lights", 18.0, "front", 0.45, 1.05),
    ("hood solar (0.7 m2)", 9.0, "front", 0.62, 0.93),
    ("articulation joint and two steering actuators", 24.0, "front", 0.05, JOINT_Z),
    ("rear frame and tub", 60.0, "rear", -0.98, 0.40),
    ("rear wheels and tyres (2 x 18)", 36.0, "rear", AXLE_X[1], TYRE_R),
    ("rear hub drives (2 x 14)", 28.0, "rear", AXLE_X[1], TYRE_R),
    ("rack: posts, shelves, cradles, contacts", 45.0, "rear", -0.98, 1.0),
    ("robot charge electronics (6 bays)", 8.0, "rear", -0.98, 0.40),
    ("tail-lift and ramp flap", 40.0, "rear", -2.05, 0.75),
    ("roof solar (1.8 m2)", 20.0, "rear", -0.98, ROOF_Z + 0.04),
    ("fenders and panels", 15.0, "rear", -0.9, 0.70),
    ("wiring, hitch, tie-downs, misc", 20.0, "rear", -1.2, 0.45),
)
PAYLOAD_SPARES = 40.0  # seed bins, tools, spare robot packs in the under-deck locker


def payload_items() -> list[tuple[str, float, str, float, float]]:
    out = [(f"hexapod, bay {k}", ROBOT_MASS, "rear", x, shelf_z(t) + STOW_BODY_Z)
           for k, (x, t) in enumerate(BAYS)]
    out.append(("spares locker", PAYLOAD_SPARES, "rear", -1.0, 0.40))
    return out


def mass(items) -> float:
    return sum(it[1] for it in items)


def cg(items) -> tuple[float, float]:
    """(x, z) centre of mass of a list of budget items."""
    m = mass(items)
    return (sum(it[1] * it[3] for it in items) / m, sum(it[1] * it[4] for it in items) / m)


def items(loaded: bool, module: str | None = None):
    out = list(CURB) + (payload_items() if loaded else [])
    return [it for it in out if module is None or it[2] == module]


# --- Static stability on a slope ----------------------------------------------------------------


def contacts(artic: float = 0.0) -> list[tuple[float, float, float]]:
    """Tyre contact points, counter-clockwise from front-left, with the rear module swung
    `artic` about the joint (positive: turning left)."""
    hx, ht = WHEELBASE / 2, TRACK / 2
    # Hold the front still and swing the rear module by -artic about the joint.
    rl, rr = (_rot_cg(-hx, 0.0, artic, y) for y in (ht, -ht))
    return [(hx, ht, 0.0), rl, rr, (hx, -ht, 0.0)]


def _rot_cg(x: float, z: float, artic: float, y: float = 0.0) -> tuple[float, float, float]:
    """A rear-module point (x, y, z) after the rear swings by -artic about the joint."""
    c, s = math.cos(-artic), math.sin(-artic)
    return (x * c - y * s, x * s + y * c, z)


def combined_cg(loaded: bool, artic: float = 0.0) -> tuple[float, float, float]:
    tot = 0.0
    acc = [0.0, 0.0, 0.0]
    for it in items(loaded):
        p = (it[3], 0.0, it[4]) if it[2] == "front" else _rot_cg(it[3], it[4], artic)
        tot += it[1]
        for k in range(3):
            acc[k] += it[1] * p[k]
    return (acc[0] / tot, acc[1] / tot, acc[2] / tot)


def tip_angle(support, cgp, axis: str) -> float:
    """Steepest slope (radians) the body stands on before its centre of mass passes over an
    edge of the support polygon, the fall line across the vehicle (`axis` "x": side slope,
    either side) or along it ("y": nose up or down). Gravity is tilted, not the vehicle."""

    def stable(phi: float) -> bool:
        for sgn in (1, -1):
            a = sgn * phi
            g = (0.0, math.sin(a), -math.cos(a)) if axis == "x" else (math.sin(a), 0.0, -math.cos(a))
            # Where the gravity line through the CG meets the ground plane.
            t = -cgp[2] / g[2]
            px, py = cgp[0] + t * g[0], cgp[1] + t * g[1]
            if not _inside(support, (px, py)):
                return False
        return True

    lo, hi = 0.0, math.radians(89)
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if stable(mid) else (lo, mid)
    return lo


def _inside(poly, p) -> bool:
    n = len(poly)
    sign = 0
    for i in range(n):
        ax, ay = poly[i][0], poly[i][1]
        bx, by = poly[(i + 1) % n][0], poly[(i + 1) % n][1]
        cr = (bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax)
        if abs(cr) < 1e-12:
            continue
        s = 1 if cr > 0 else -1
        if sign == 0:
            sign = s
        elif s != sign:
            return False
    return True


def module_tip_angle(module: str, loaded: bool) -> float:
    """Side-slope tip angle of one module alone, the oscillating joint's worst case: the rear
    rolls freely about the joint's x axis, so in roll each module stands only on its own two
    tyres and the joint pivot, and tips about the line from its downhill tyre's contact to
    that pivot (at JOINT_Z). The angle at which gravity's moment about that line changes sign."""
    x, z = cg(items(loaded, module))
    ax = AXLE_X[0] if module == "front" else AXLE_X[1]
    pivot = (0.0, 0.0, JOINT_Z)

    def moment(phi: float) -> float:
        g = (0.0, -math.sin(phi), -math.cos(phi))  # fall line toward -y
        a = (ax, -TRACK / 2, 0.0)  # downhill (right) tyre contact
        e = [pivot[k] - a[k] for k in range(3)]
        n = math.sqrt(sum(v * v for v in e))
        e = [v / n for v in e]
        r = (x - a[0], -a[1], z - a[2])
        cr = (r[1] * g[2] - r[2] * g[1], r[2] * g[0] - r[0] * g[2], r[0] * g[1] - r[1] * g[0])
        return sum(cr[k] * e[k] for k in range(3))

    s0 = math.copysign(1.0, moment(0.0))
    lo, hi = 0.0, math.radians(89)
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if math.copysign(1.0, moment(mid)) == s0 else (lo, mid)
    return lo


STABILITY_SLOPE = math.atan(0.30)  # 30 % grade, 16.7 degrees


# --- Energy ------------------------------------------------------------------------------------
BATTERY_KWH = 12.0  # LFP, 51.2 V nominal (16S), 235 Ah
USABLE = 0.90
DRIVE_EFF = 0.75  # battery to tread: inverters, hub planetaries, tyre slip on soft ground
CRR_SOFT = 0.10  # rolling resistance, flotation tyres on dry grass over soft soil
HOTEL_W = 250.0  # perception, compute, teleop radio, lights at idle
G = 9.81
SITE_KM = 6.0  # a site day: hub to site and back plus moves between work zones
SITE_CLIMB_M = 300.0  # cumulative climb that day (no regen credited)
DAY_H = 10.0
ROBOT_PACK_KWH = 0.5  # each hexapod's pack, one full recharge per robot per day
CHARGE_EFF = 0.92
SOLAR_M2 = 0.7 + 1.8
SOLAR_EFF = 0.21
SUN_H = 5.0  # Bay Area peak-sun hours, annual mean
SOLAR_DERATE = 0.75  # flat mount, heat, shading by brush
CRUISE = 1.5  # m/s, soft ground, teleoperated


def gross_mass() -> float:
    return mass(items(True))


def day_energy_kwh() -> dict[str, float]:
    m = gross_mass()
    roll = CRR_SOFT * m * G * SITE_KM * 1000 / 3.6e6
    climb = m * G * SITE_CLIMB_M / 3.6e6
    drive = (roll + climb) / DRIVE_EFF
    hotel = HOTEL_W * DAY_H / 1000
    robots = ROBOTS * ROBOT_PACK_KWH / CHARGE_EFF
    solar = SOLAR_M2 * SOLAR_EFF * SUN_H * SOLAR_DERATE
    return {"rolling": roll, "climb": climb, "drive": drive, "hotel": hotel, "robots": robots,
            "solar": solar, "net": drive + hotel + robots - solar}


def drive_hours() -> float:
    """Continuous driving at CRUISE on soft level ground, loaded, from a full pack."""
    p = CRR_SOFT * gross_mass() * G * CRUISE / DRIVE_EFF + HOTEL_W
    return BATTERY_KWH * USABLE * 1000 / p


def ground_pressure_kpa() -> float:
    """Mean tyre contact pressure, loaded: carcass stiffness ignored, so it equals inflation
    once the contact patch has grown to carry the load. Reported for the patch size."""
    return TYRE_KPA


def contact_patch_cm2() -> float:
    return gross_mass() * G / 4 / (TYRE_KPA * 1000) * 1e4


def turning_radius() -> float:
    """Outer tyre track radius at full articulation (centre joint: R = a cot(theta/2))."""
    return (WHEELBASE / 2) / math.tan(ARTIC_MAX / 2) + TRACK / 2 + TYRE_W / 2
