"""Pure kinematics and motion helpers (no bpy): leg and arm IK, easing, springs.

Angle conventions match the model's pivots (Blender, Z up):
- leg: coxa turns about body z; femur and tibia about their local y, written to the rig as
  femur.rot_y = -lift, tibia.rot_y = +bend (positive lift raises the knee, positive bend folds
  the tibia down);
- arm: the yaw pivot about body z; shoulder.rot_y = -elevation, elbow.rot_y = +bend,
  wrist.rot_y = -pitch (pitch relative to the forearm, positive lifts the tool).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import spec


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if x < lo else min(x, hi)


def smooth(a: float, b: float, x: float) -> float:
    """Smoothstep from a to b."""
    if b == a:
        return 1.0 if x >= b else 0.0
    t = clamp((x - a) / (b - a))
    return t * t * (3 - 2 * t)


def ease(t: float) -> float:
    t = clamp(t)
    return t * t * (3 - 2 * t)


def min_jerk(u: float) -> float:
    u = clamp(u)
    return u * u * u * (10 + u * (-15 + 6 * u))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def two_link(r: float, h: float, l1: float, l2: float) -> tuple[float, float, bool]:
    """Planar two-link IK, elbow (knee) up: (elevation of link 1, bend, reachable)."""
    raw = math.hypot(r, h)
    d = min(max(raw, abs(l1 - l2) + 1e-6), l1 + l2 - 1e-6)
    line = math.atan2(h, r) if raw > 1e-12 else 0.0
    a = math.acos(clamp((l1 * l1 + d * d - l2 * l2) / (2 * l1 * d), -1.0, 1.0))
    inner = math.acos(clamp((l1 * l1 + l2 * l2 - d * d) / (2 * l1 * l2), -1.0, 1.0))
    return line + a, math.pi - inner, abs(d - raw) < 1e-9


def leg_ik(i: int, p: tuple[float, float, float]) -> tuple[float, float, float, bool]:
    """Coxa yaw, femur lift and tibia bend that put leg i's ankle at p (body frame)."""
    hx, hy, hz = spec.HIPS[i]
    dx, dy, dz = p[0] - hx, p[1] - hy, p[2] - hz
    yaw = math.atan2(dy, dx)
    r = math.hypot(dx, dy) - spec.COXA
    lift, bend, ok = two_link(r, dz, spec.FEMUR, spec.TIBIA)
    return yaw, lift, bend, ok


def leg_fk(i: int, yaw: float, lift: float, bend: float) -> tuple[float, float, float]:
    """Ankle position (body frame) for leg i's joint angles."""
    hx, hy, hz = spec.HIPS[i]
    r = spec.COXA + spec.FEMUR * math.cos(lift) + spec.TIBIA * math.cos(lift - bend)
    h = spec.FEMUR * math.sin(lift) + spec.TIBIA * math.sin(lift - bend)
    return hx + r * math.cos(yaw), hy + r * math.sin(yaw), hz + h


@dataclass
class ArmPose:
    yaw: float = 0.0
    elevation: float = 0.0
    bend: float = 0.0
    pitch: float = 0.0


def arm_ik(p: tuple[float, float, float], down: tuple[float, float, float],
           yaw: float | None = None) -> ArmPose:
    """Joint angles that put the grasp point at p with the tool along `down`.

    p and down are in the yaw pivot's parent frame, relative to the pivot (body axes).
    """
    y = plane_yaw(p[0], p[1]) if yaw is None else yaw
    c, s = math.cos(y), math.sin(y)
    radial = p[0] * c + p[1] * s
    dr = down[0] * c + down[1] * s
    dz = down[2]
    n = math.hypot(dr, dz) or 1.0
    dr, dz = dr / n, dz / n
    wr = radial - spec.GRASP * dr
    wz = p[2] - spec.SHOULDER_UP - spec.GRASP * dz
    elev, bend, _ = two_link(wr, wz, spec.L1, spec.L2)
    fore = elev - bend
    pitch = math.atan2(dz, dr) - fore
    return ArmPose(y, elev, bend, pitch)


def plane_yaw(x: float, y: float) -> float:
    """Turret yaw whose arm plane (offset ARM_Y from the axis) passes through (x, y)."""
    rho = math.hypot(x, y)
    radial = math.sqrt(max(rho * rho - spec.ARM_Y**2, 1e-12))
    return math.atan2(y, x) - math.atan2(spec.ARM_Y, radial)


def plane_radial(x: float, y: float) -> float:
    return math.sqrt(max(x * x + y * y - spec.ARM_Y**2, 0.0))


def arm_fk(a: ArmPose) -> tuple[float, float, float]:
    """Grasp point (yaw pivot's parent frame, relative to the pivot) for a pose."""
    fore = a.elevation - a.bend
    tool = fore + a.pitch
    r = spec.L1 * math.cos(a.elevation) + spec.L2 * math.cos(fore) + spec.GRASP * math.cos(tool)
    z = (spec.SHOULDER_UP + spec.L1 * math.sin(a.elevation) + spec.L2 * math.sin(fore)
         + spec.GRASP * math.sin(tool))
    c, s = math.cos(a.yaw), math.sin(a.yaw)
    return r * c - spec.ARM_Y * s, r * s + spec.ARM_Y * c, z


class Spring:
    """A critically-damped-ish second-order follower, stepped at 240 Hz."""

    def __init__(self, w: float, zeta: float, x: float = 0.0) -> None:
        self.w, self.zeta, self.x, self.v, self.target = w, zeta, x, 0.0, x

    def step(self, dt: float) -> float:
        n = max(1, math.ceil(dt * 240))
        h = dt / n
        for _ in range(n):
            a = self.w * self.w * (self.target - self.x) - 2 * self.zeta * self.w * self.v
            self.v += a * h
            self.x += self.v * h
        return self.x

    def snap(self, x: float) -> None:
        self.x = self.target = x
        self.v = 0.0
