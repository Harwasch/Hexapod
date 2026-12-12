"""The Rangehand field carrier model (bpy): a centre-articulated electric 4x4 with a front power
module and a rear rack that carries six stowed hexapods and recharges them.

    from carrier import build_carrier
    root = build_carrier(scene, location=(x, y, z), heading=0.0, payload="hexapods")

Hierarchy: the root empty (on the ground under the joint) holds the front module; the `joint`
empty turns the rear module by the articulation angle; the `lift_hinge` empty and its
`lift_platform` and `lift_flap` children carry the tail-lift. Wheels are empties that spin
about their local y. All shapes come from robot/shapes.py and all finishes from the robot's
palette, so the two read as one maker's.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import bmesh
import bpy
from mathutils import Matrix, Vector
from robot import model as robot_model
from robot import motion as robot_motion
from robot import rig as robot_rig
from robot import shapes as S

from . import materials, spec

PAYLOADS = ("hexapods", "rack", "chipper", "cargo", "sensor")


@dataclass
class Carrier:
    root: bpy.types.Object
    front: bpy.types.Object
    joint: bpy.types.Object
    rear: bpy.types.Object
    wheels: list[bpy.types.Object] = field(default_factory=list)  # FL, FR, RL, RR
    lift_hinge: bpy.types.Object | None = None
    lift_platform: bpy.types.Object | None = None
    lift_flap: bpy.types.Object | None = None
    robots: list = field(default_factory=list)  # robot.model.Rig per loaded bay
    collection: bpy.types.Collection | None = None


def build_carrier(scene, location=(0.0, 0.0, 0.0), heading: float = 0.0,
                  payload: str = "hexapods", **kw) -> bpy.types.Object:
    """The carrier under one root empty, placed and turned; see `build` for the options."""
    return build(scene, location, heading, payload, **kw).root


def build(scene, location=(0.0, 0.0, 0.0), heading: float = 0.0, payload: str = "hexapods",
          *, name: str = "Carrier", load: int = spec.ROBOTS, skip=(), artic: float = 0.0,
          lift="stowed", lit: bool = True, real_robots: bool = True, mats=None) -> Carrier:
    """Build the carrier.

    payload: hexapods (rack loaded with `load` robots, bays in `skip` empty), rack (empty
    rack), chipper, cargo or sensor. artic: articulation in radians, positive turning left.
    lift: "stowed" (folded up, closing the rear), "ramp" (tilted to the ground with its flap
    out) or a platform height in metres. real_robots: the real hexapod model in each bay
    (robot.model.build_model, stowed); False puts a clean stand-in box there instead.
    """
    if payload not in PAYLOADS:
        raise ValueError(f"payload {payload!r}: expected one of {PAYLOADS}")
    m = mats or materials.make_all()
    coll = bpy.data.collections.new(name)
    scene.collection.children.link(coll)
    root = S.empty(name, None, coll, loc=location, size=0.5)
    root.rotation_euler = (0.0, 0.0, heading)
    root["rangehand_carrier"] = payload
    joint = S.empty(f"{name}_joint", root, coll, loc=(0.0, 0.0, spec.JOINT_Z), size=0.2)
    joint.rotation_euler = (0.0, 0.0, -artic)
    rear = S.empty(f"{name}_rear", joint, coll, loc=(0.0, 0.0, -spec.JOINT_Z), size=0.2)
    c = Carrier(root=root, front=root, joint=joint, rear=rear, collection=coll)
    lamp = m["lamp"] if lit else m["lamp_off"]

    _front(c, coll, m, lamp, name)
    _articulation(c, coll, m, artic, name)
    _rear_chassis(c, coll, m, lamp, name)
    for k, (x, side) in enumerate(((spec.AXLE_X[0], 1), (spec.AXLE_X[0], -1),
                                   (spec.AXLE_X[1], 1), (spec.AXLE_X[1], -1))):
        parent = root if k < 2 else rear
        c.wheels.append(_wheel(f"{name}_wheel_{'FR'[k >= 2]}{'LR'[side < 0]}", parent, coll, m,
                               (x, side * spec.TRACK / 2, spec.TYRE_R), side))
        _fender(f"{name}_fender_{k}", parent, coll, m, x, side)
    if payload in ("hexapods", "rack"):
        _rack(c, coll, m, lamp, name)
        if payload == "hexapods":
            for k in range(spec.ROBOTS):
                if k < load and k not in skip:
                    c.robots.append(_stowed_robot(c, coll, m, k, name, real_robots))
    else:
        {"chipper": _chipper, "cargo": _cargo, "sensor": _sensor_pod}[payload](c, coll, m, name)
    _tail_lift(c, coll, m, lamp, name, lift, payload in ("hexapods", "rack"))
    return c


# ---------------------------------------------------------------------------------------------
# Helpers


def rod(name, p0, p1, r, mat, parent, coll, bevel=0.004, n=24) -> bpy.types.Object:
    """A cylinder from p0 to p1 (parent frame)."""
    a, b = Vector(p0), Vector(p1)
    d = b - a
    ob = S.rcyl(name, r, d.length, bevel, mat, parent, coll, loc=tuple((a + b) / 2), n=n)
    ob.rotation_euler = d.to_track_quat("Z", "Y").to_euler()
    return ob


def ring(name, r, t, mat, parent, coll, loc, rot=(0.0, 0.0, 0.0)) -> bpy.types.Object:
    """A torus (tie-down rings, the lift's grab handle)."""
    bm = bmesh.new()
    n, k = 24, 10
    vs = [[bm.verts.new(((r + t * math.cos(b)) * math.cos(a), (r + t * math.cos(b)) * math.sin(a),
                         t * math.sin(b)))
           for b in (2 * math.pi * j / k for j in range(k))]
          for a in (2 * math.pi * i / n for i in range(n))]
    for i in range(n):
        for j in range(k):
            bm.faces.new((vs[i][j], vs[(i + 1) % n][j], vs[(i + 1) % n][(j + 1) % k],
                          vs[i][(j + 1) % k]))
    return S.finish(name, bm, mat, parent, coll, loc, rot)


def estop(name, parent, coll, m, loc, axis="z") -> None:
    """A mushroom e-stop: the orange-accent collar, a red head."""
    off = {"z": (0, 0, 1), "x": (1, 0, 0), "-x": (-1, 0, 0), "y": (0, 1, 0), "-y": (0, -1, 0)}[axis]
    ax = axis.lstrip("-")
    p = Vector(loc)
    S.rcyl(f"{name}_collar", 0.036, 0.022, 0.006, m["accent"], parent, coll,
           loc=tuple(p + Vector(off) * 0.011), axis=ax)
    S.rcyl(f"{name}_head", 0.029, 0.026, 0.01, m["estop"], parent, coll,
           loc=tuple(p + Vector(off) * 0.034), axis=ax)


def solar(name, parent, coll, m, cx, cy, lx, ly, z, cell=0.105, gap=0.004) -> None:
    """A glass-glass panel: backsheet slab with its top at z, a grid of cells just above it,
    a thin painted frame round it."""
    S.rbox(f"{name}_glass", (lx, ly, 0.012), 0.003, m["solar_back"], parent, coll,
           loc=(cx, cy, z - 0.006))
    nx, ny = int((lx - 0.03) / cell), int((ly - 0.03) / cell)
    x0, y0 = cx - nx * cell / 2, cy - ny * cell / 2
    s, ch = cell - gap, cell * 0.11
    bm = bmesh.new()
    bars = bmesh.new()
    zc = z + 0.0003
    for i in range(nx):
        for j in range(ny):
            a, b = x0 + i * cell + gap / 2, y0 + j * cell + gap / 2
            oct_ = [(a + ch, b), (a + s - ch, b), (a + s, b + ch), (a + s, b + s - ch),
                    (a + s - ch, b + s), (a + ch, b + s), (a, b + s - ch), (a, b + ch)]
            bm.faces.new([bm.verts.new((x, y, zc)) for x, y in oct_])
            for k in range(4):
                by = b + s * (k + 1) / 5
                q = [(a + 0.003, by - 0.0008), (a + s - 0.003, by - 0.0008),
                     (a + s - 0.003, by + 0.0008), (a + 0.003, by + 0.0008)]
                bars.faces.new([bars.verts.new((x, y, zc + 0.0002)) for x, y in q])
    S.finish(f"{name}_cells", bm, m["solar_cell"], parent, coll)
    S.finish(f"{name}_bars", bars, m["solar_bar"], parent, coll)
    w = 0.025
    for k, (px, py, sx, sy) in enumerate(((cx, cy + ly / 2 + w / 2, lx + 2 * w, w),
                                          (cx, cy - ly / 2 - w / 2, lx + 2 * w, w),
                                          (cx + lx / 2 + w / 2, cy, w, ly),
                                          (cx - lx / 2 - w / 2, cy, w, ly))):
        S.rbox(f"{name}_frame{k}", (sx, sy, 0.02), 0.006, m["paint_edge"], parent, coll,
               loc=(px, py, z - 0.004))


# ---------------------------------------------------------------------------------------------
# Running gear


def _tyre_bm() -> bmesh.types.BMesh:
    """A flotation tyre about the y axis: a revolved carcass with soft shoulders and a shallow
    chevron lug pattern (turf-friendly: wide, low lugs that do not dig)."""
    R, W = spec.TYRE_R - spec.LUG_H, spec.TYRE_W
    hw = W / 2
    prof = [(spec.RIM_R + 0.012, -hw * 0.80), (R - 0.07, -hw * 0.98), (R - 0.03, -hw),
            (R - 0.01, -hw * 0.92), (R - 0.001, -hw * 0.7), (R, -hw * 0.3), (R, 0.0)]
    prof = prof + [(r, -a) for r, a in reversed(prof[:-1])]
    n = 72
    bm = bmesh.new()
    rings = []
    for i in range(n):
        t = 2 * math.pi * i / n
        rings.append([bm.verts.new((r * math.cos(t), a, r * math.sin(t))) for r, a in prof])
    for i in range(n):
        a, b = rings[i], rings[(i + 1) % n]
        for j in range(len(prof) - 1):
            bm.faces.new((a[j], b[j], b[j + 1], a[j + 1]))
    lug = bmesh.new()
    for i in range(spec.LUGS):
        t = 2 * math.pi * i / spec.LUGS
        u = Vector((math.cos(t), 0, math.sin(t)))
        v = Vector((-math.sin(t), 0, math.cos(t)))
        w = Vector((0, 1, 0))
        for side in (1, -1):
            ang = math.radians(28)
            long_ = w * math.cos(ang) + v * math.sin(ang) * side
            cross = v * math.cos(ang) - w * math.sin(ang) * side
            ctr = u * (R + spec.LUG_H / 2 - 0.003) + w * side * hw * 0.45
            mtx = Matrix.Identity(4)
            for k, col in enumerate((cross * 0.04, long_ * hw * 0.85, u * (spec.LUG_H + 0.006))):
                for r_ in range(3):
                    mtx[r_][k] = col[r_]
            for r_ in range(3):
                mtx[r_][3] = ctr[r_]
            bmesh.ops.create_cube(lug, size=1.0, matrix=mtx)
    me = bpy.data.meshes.new("_lugs")
    lug.to_mesh(me)
    lug.free()
    bm.from_mesh(me)
    bpy.data.meshes.remove(me)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return bm


def _wheel(name, parent, coll, m, loc, side) -> bpy.types.Object:
    w = S.empty(name, parent, coll, loc=loc, size=0.2)
    S.finish(f"{name}_tyre", _tyre_bm(), m["tyre"], w, coll, bevel=0.004, segments=2, angle=50)
    o = side * 1.0
    S.rcyl(f"{name}_rim", spec.RIM_R + 0.012, spec.TYRE_W * 0.82, 0.01, m["graphite"], w, coll,
           axis="y", loc=(0, o * 0.0, 0))
    # Hub drive: the motor and planetary inside the rim, its cover just proud of the face.
    S.rcyl(f"{name}_hub", 0.095, 0.05, 0.012, m["anodised"], w, coll, axis="y",
           loc=(0, o * (spec.TYRE_W * 0.41 + 0.01), 0))
    S.rcyl(f"{name}_cap", 0.042, 0.03, 0.008, m["metal"], w, coll, axis="y",
           loc=(0, o * (spec.TYRE_W * 0.41 + 0.04), 0))
    for k in range(6):
        a = 2 * math.pi * k / 6
        S.rcyl(f"{name}_nut{k}", 0.008, 0.016, 0.002, m["metal"], w, coll, axis="y", n=12,
               loc=(0.066 * math.cos(a), o * (spec.TYRE_W * 0.41 + 0.038), 0.066 * math.sin(a)))
    return w


def _fender(name, parent, coll, m, x, side) -> None:
    """A painted arc over the tyre, braced to the hull."""
    r0, r1 = spec.TYRE_R + 0.045, spec.TYRE_R + 0.07
    a0, a1 = math.radians(12), math.radians(168)
    n = 24
    outer = [(r1 * math.cos(a0 + (a1 - a0) * k / n), r1 * math.sin(a0 + (a1 - a0) * k / n))
             for k in range(n + 1)]
    inner = [(r0 * math.cos(a), r0 * math.sin(a)) for a in
             (a1 - (a1 - a0) * k / n for k in range(n + 1))]
    S.prism(name, outer + inner, spec.TYRE_W + 0.07, 0.008, m["paint"], parent, coll,
            loc=(x, side * spec.TRACK / 2, spec.TYRE_R), angle=40)
    for dx in (-0.2, 0.2):
        S.rbox(f"{name}_strut{'ab'[dx > 0]}", (0.05, 0.16, 0.025), 0.008, m["graphite"], parent,
               coll, loc=(x + dx, side * 0.54, spec.TYRE_R + 0.28))


# ---------------------------------------------------------------------------------------------
# Front (power) module: battery low in the belly, drives in the hubs, perception in the nose.


def _front(c: Carrier, coll, m, lamp, name) -> None:
    p = c.front
    x0, x1, hz = spec.FRONT_X0, spec.FRONT_X1, spec.HOOD_Z
    prof = [(x0, 0.40), (x0, hz - 0.05), (x0 + 0.05, hz), (1.04, hz), (1.30, 0.82),
            (x1, 0.62), (x1, 0.46), (x1 - 0.06, 0.40)]
    S.prism(f"{name}_hull", prof, spec.FRONT_W, 0.04, m["paint"], p, coll, angle=20)
    # Graphite belly: the battery tray and skid plate, tucked in under the paint.
    S.prism(f"{name}_belly", [(x0 + 0.03, spec.GROUND_CLEARANCE), (x0 + 0.03, 0.46),
                             (x1 - 0.06, 0.46), (x1 - 0.02, 0.40), (x1 - 0.16, spec.GROUND_CLEARANCE)],
            spec.FRONT_W - 0.06, 0.02, m["graphite"], p, coll)
    solar(f"{name}_hood_solar", p, coll, m, 0.59, 0.0, 0.84, 0.86, hz + 0.012)
    # Nose: one smoked sensor band across the slope, a lidar slot in the middle, stereo pair.
    ang = math.atan2(1.30 - x1, 0.82 - 0.62)  # slope face tilt, about y
    mid = Vector(((1.30 + x1) / 2, 0.0, (0.82 + 0.62) / 2))
    nrm = Vector((0.82 - 0.62, 0.0, x1 - 1.30)).normalized()
    S.rbox(f"{name}_visor", (0.012, spec.FRONT_W - 0.14, 0.11), 0.005, m["glass"], p, coll,
           loc=tuple(mid + nrm * 0.004), rot=(0, ang, 0))
    S.rbox(f"{name}_lidar_window", (0.012, 0.3, 0.05), 0.004, m["lidar"], p, coll,
           loc=tuple(mid + nrm * 0.008), rot=(0, ang, 0))
    for y in (-0.26, 0.26):
        S.rcyl(f"{name}_stereo_{'l' if y > 0 else 'r'}", 0.022, 0.012, 0.003, m["metal"], p, coll,
               loc=tuple(mid + nrm * 0.01 + Vector((0, y, 0))), axis="x")
    for y in (-0.34, 0.34):
        S.rbox(f"{name}_headlamp_{'l' if y > 0 else 'r'}", (0.012, 0.2, 0.035), 0.008, lamp, p,
               coll, loc=(x1 + 0.004, y, 0.54))
    # Corner lidars, low on the nose, and side cameras.
    for s in (1, -1):
        S.rcyl(f"{name}_corner_lidar_{s}", 0.04, 0.05, 0.008, m["lidar"], p, coll,
               loc=(x1 - 0.05, s * (spec.FRONT_W / 2 - 0.02), 0.52), n=32)
        S.rcyl(f"{name}_sidecam_{s}", 0.018, 0.01, 0.003, m["glass"], p, coll, axis="y",
               loc=(0.8, s * (spec.FRONT_W / 2 + 0.002), 0.78))
        estop(f"{name}_estop_front_{s}", p, coll, m, (x0 + 0.09, s * 0.40, hz))
        ring(f"{name}_tiedown_front_{s}", 0.022, 0.006, m["metal"], p, coll,
             (x1 - 0.12, s * (spec.FRONT_W / 2 + 0.008), 0.44), rot=(math.pi / 2, 0, 0))
    # Tow hook under the nose.
    S.rbox(f"{name}_tow_front", (0.1, 0.08, 0.05), 0.01, m["graphite"], p, coll,
           loc=(x1 + 0.02, 0.0, 0.36))
    ring(f"{name}_tow_front_eye", 0.03, 0.009, m["metal"], p, coll, (x1 + 0.08, 0.0, 0.36),
         rot=(0, 0, 0))
    _mast(c, coll, m, name)


def _mast(c: Carrier, coll, m, name) -> None:
    """The short sensor mast of the landing's carrier: a scan head with a lidar band and a GNSS
    dome on top, the teleop antennas on a cross-arm below it, and the orange status ring."""
    p = c.front
    x, z0 = spec.MAST_X, spec.HOOD_Z
    S.rcyl(f"{name}_mast_boot", 0.07, 0.06, 0.015, m["anodised"], p, coll, loc=(x, 0, z0 + 0.03))
    rod(f"{name}_mast", (x, 0, z0), (x, 0, spec.MAST_TOP - 0.14), 0.032, m["graphite"], p, coll)
    S.rcyl(f"{name}_status_ring", 0.036, 0.03, 0.006, m["accent"], p, coll,
           loc=(x, 0, spec.ANTENNA_Z - 0.18))
    S.rbox(f"{name}_antenna_arm", (0.04, 0.40, 0.025), 0.008, m["graphite"], p, coll,
           loc=(x, 0, spec.ANTENNA_Z))
    for y in (-0.18, 0.18):
        S.rcyl(f"{name}_antenna_base_{y > 0}", 0.016, 0.03, 0.004, m["anodised"], p, coll,
               loc=(x, y, spec.ANTENNA_Z + 0.025))
        rod(f"{name}_antenna_{y > 0}", (x, y, spec.ANTENNA_Z + 0.04),
            (x, y, spec.ANTENNA_Z + 0.36), 0.006, m["graphite"], p, coll, bevel=0.002, n=12)
    zt = spec.MAST_TOP
    S.rcyl(f"{name}_scan_body", 0.075, 0.09, 0.012, m["anodised"], p, coll, loc=(x, 0, zt - 0.11))
    S.rcyl(f"{name}_scan_window", 0.072, 0.05, 0.004, m["lidar"], p, coll, loc=(x, 0, zt - 0.045))
    S.rcyl(f"{name}_scan_cap", 0.075, 0.025, 0.01, m["paint"], p, coll, loc=(x, 0, zt - 0.008))
    S.ellipsoid(f"{name}_gnss", 0.04, 0.04, 0.014, m["paint_edge"], p, coll, loc=(x, 0, zt + 0.004),
                cut_below=0.0)


def _articulation(c: Carrier, coll, m, artic, name) -> None:
    """Centre joint: a vertical steering pin and an oscillation bearing in one yoke, two
    electric steering actuators either side."""
    j = c.joint
    S.rcyl(f"{name}_joint_pin", 0.075, 0.26, 0.012, m["graphite"], j, coll, loc=(0, 0, 0))
    S.rcyl(f"{name}_joint_cap", 0.05, 0.28, 0.008, m["metal"], j, coll, loc=(0, 0, 0))
    S.rbox(f"{name}_joint_front_yoke", (0.2, 0.34, 0.14), 0.02, m["graphite"], c.front, coll,
           loc=(0.10, 0, spec.JOINT_Z))
    S.rbox(f"{name}_joint_rear_yoke", (0.18, 0.3, 0.2), 0.02, m["anodised"], c.rear, coll,
           loc=(-0.09, 0, spec.JOINT_Z))
    cr, sr = math.cos(-artic), math.sin(-artic)
    for s in (1, -1):
        f = (0.16, s * 0.3, spec.JOINT_Z)
        rx, ry = -0.2, s * 0.3
        r = (rx * cr - ry * sr, rx * sr + ry * cr, spec.JOINT_Z)
        mid = tuple(a + (b - a) * 0.55 for a, b in zip(f, r, strict=True))
        rod(f"{name}_steer_body_{s}", f, mid, 0.03, m["anodised"], c.front, coll)
        rod(f"{name}_steer_rod_{s}", mid, r, 0.014, m["metal"], c.front, coll)


# ---------------------------------------------------------------------------------------------
# Rear (rack) module


def _rear_chassis(c: Carrier, coll, m, lamp, name) -> None:
    p = c.rear
    x0, x1 = spec.LIFT_X + 0.04, -0.03
    zc = spec.GROUND_CLEARANCE
    S.rbox(f"{name}_tub", (x1 - x0, 0.98, spec.DECK_Z - zc), 0.03, m["graphite"], p, coll,
           loc=((x0 + x1) / 2, 0, (zc + spec.DECK_Z) / 2))
    # Painted side skirts over the tub (the locker doors), a seam between them.
    for s in (1, -1):
        for k, (a, b) in enumerate(((x0 + 0.04, -1.30), (-1.26, -0.66), (-0.62, x1 - 0.04))):
            if a < spec.AXLE_X[1] < b:
                continue
            S.rbox(f"{name}_skirt_{s}_{k}", (b - a, 0.02, 0.15), 0.008, m["paint"], p, coll,
                   loc=((a + b) / 2, s * 0.495, spec.DECK_Z - 0.09))
        ring(f"{name}_tiedown_rear_{s}", 0.022, 0.006, m["metal"], p, coll,
             (x0 + 0.08, s * 0.505, spec.DECK_Z - 0.03), rot=(math.pi / 2, 0, 0))
    # Hitch: a pin receiver under the lift.
    S.rbox(f"{name}_hitch", (0.22, 0.08, 0.08), 0.01, m["graphite"], p, coll,
           loc=(spec.LIFT_X - 0.06, 0, 0.36))
    S.rcyl(f"{name}_hitch_pin", 0.012, 0.13, 0.003, m["metal"], p, coll,
           loc=(spec.LIFT_X - 0.13, 0, 0.36))


def _rack(c: Carrier, coll, m, lamp, name) -> None:
    """Three tiers, two bays each, one lane: posts, shelves with rubber mats, a pair of cradle
    rails per bay with the charge contacts on top, a retention bar along each side per tier,
    a solar roof and the rear sensor band."""
    p = c.rear
    x0, x1, hw = spec.RACK_X0, spec.RACK_X1, spec.RACK_W / 2
    h = spec.ROOF_Z - spec.DECK_Z
    for x in (x0, (x0 + x1) / 2, x1):
        for s in (1, -1):
            w = 0.05 if x != (x0 + x1) / 2 else 0.035
            S.rbox(f"{name}_post_{x:.2f}_{s}", (w, 0.05, h), 0.01, m["graphite"], p, coll,
                   loc=(x, s * (hw - 0.025), spec.DECK_Z + h / 2))
    # Front bulkhead behind the mast: a painted panel closing the rack's front.
    S.rbox(f"{name}_bulkhead", (0.02, spec.RACK_W - 0.1, h), 0.008, m["paint_edge"], p, coll,
           loc=(x1 + 0.01, 0, spec.DECK_Z + h / 2))
    L = x1 - x0
    for t in range(spec.TIERS):
        z = spec.shelf_z(t)
        if t > 0:
            S.rbox(f"{name}_shelf_{t}", (L, spec.RACK_W - 0.02, spec.SHELF_T), 0.008,
                   m["graphite"], p, coll, loc=((x0 + x1) / 2, 0, z - spec.SHELF_T / 2))
            S.rbox(f"{name}_shelf_lip_{t}", (L - 0.06, 0.018, 0.012), 0.004, m["paint_edge"], p,
                   coll, loc=((x0 + x1) / 2, 0, z - spec.SHELF_T - 0.004))
        S.rbox(f"{name}_mat_{t}", (L - 0.06, spec.LANE_W - 0.04, 0.005), 0.002, m["rubber"], p,
               coll, loc=((x0 + x1) / 2, 0, z + 0.0025))
        for s in (1, -1):
            rod(f"{name}_bar_{t}_{s}", (x0, s * (hw - 0.02), z + 0.2), (x1, s * (hw - 0.02), z + 0.2),
                0.012, m["metal"], p, coll, bevel=0.003, n=16)
    for k, (bx, t) in enumerate(spec.BAYS):
        z = spec.shelf_z(t)
        for s in (1, -1):
            S.rbox(f"{name}_cradle_{k}_{s}", (0.5, 0.045, spec.CRADLE_H), 0.008, m["graphite"], p,
                   coll, loc=(bx, s * 0.075, z + spec.CRADLE_H / 2))
            S.rbox(f"{name}_contact_{k}_{s}", (0.3, 0.014, 0.003), 0.001, m["metal"], p, coll,
                   loc=(bx, s * 0.075, z + spec.CRADLE_H + 0.001))
    # Roof: a painted frame and a glass-glass solar panel.
    zr = spec.ROOF_Z
    S.rbox(f"{name}_roof", (L + 0.08, spec.RACK_W + 0.06, spec.ROOF_T), 0.02, m["paint"], p, coll,
           loc=((x0 + x1) / 2, 0, zr + spec.ROOF_T / 2))
    solar(f"{name}_roof_solar", p, coll, m, (x0 + x1) / 2, 0, L - 0.06, spec.RACK_W - 0.06,
          zr + spec.ROOF_T + 0.012)
    # Rear perception: a smoked band under the roof's rear edge and two corner lidars.
    S.rbox(f"{name}_rear_band", (0.014, 0.7, 0.04), 0.006, m["glass"], p, coll,
           loc=(x0 - 0.045, 0, zr + spec.ROOF_T / 2))
    for s in (1, -1):
        S.rcyl(f"{name}_rear_lidar_{s}", 0.04, 0.05, 0.008, m["lidar"], p, coll,
               loc=(x0 - 0.01, s * (hw + 0.0), zr + spec.ROOF_T + 0.03), n=32)
        S.rbox(f"{name}_worklamp_{s}", (0.04, 0.12, 0.025), 0.006, lamp, p, coll,
               loc=(x1 + 0.03, s * 0.3, zr + spec.ROOF_T / 2))


def _stowed_robot(c: Carrier, coll, m, k: int, name: str, real: bool):
    """Bay k's hexapod: belly on the cradle rails, feet on the shelf, knees drawn up, both arms
    folded flat over the deck."""
    bx, t = spec.BAYS[k]
    z = spec.shelf_z(t)
    if not real:
        env = spec.stow_envelope()
        return S.rbox(f"{name}_hex{k}_standin", (env["x_front"] - env["x_rear"], 2 * env["half_w"],
                      env["top"]), 0.04, m["paint"], c.rear, coll,
                      loc=(bx, 0, z + env["top"] / 2))
    r = robot_model.build_model(coll, m, name=f"{name}_hex{k}", dock=False)
    r.root.parent = c.rear
    r.root.location = (bx, 0.0, z)
    r.body.location = (0.0, 0.0, spec.STOW_BODY_Z)
    ident = Matrix.Identity(4)
    for i in range(6):
        yaw, lift, bend, _ = spec.stow_leg(i)
        robot_rig.set_leg(r, i, yaw, lift, bend, ident, ident)
    plumb = (0.0, 0.0, -1.0)
    for kk, g in enumerate(robot_motion.arm_goals(None, None)):
        pose = robot_motion.with_tool(robot_motion.goal_pose(kk, g, plumb), plumb, g.tilt)
        robot_rig.set_arm(r.arms[kk], pose, g.grip, 0.0)
    return r


def stand_on(r, body_world: Matrix, normal) -> None:
    """Pose a hexapod standing in its nominal stance on a plane through its feet: the body
    frame `body_world`, feet planted on the plane `CENTER_HEIGHT` below the body along its z."""
    ankles = []
    for fx, fy in robot_model.spec.FEET:
        ankles.append(tuple(body_world @ Vector((fx, fy, -(robot_model.spec.CENTER_HEIGHT
                                                           - robot_model.spec.FOOT_R)))))
    plumb = (0.0, 0.0, -1.0)
    arms, grips = [], []
    for kk, g in enumerate(robot_motion.arm_goals(None, None)):
        arms.append(robot_motion.with_tool(robot_motion.goal_pose(kk, g, plumb), plumb, g.tilt))
        grips.append(g.grip)
    heading = math.atan2(body_world[1][0], body_world[0][0])
    robot_rig.stand_static(r, body_world, ankles, heading, [normal] * 6, arms, grips)


def _tail_lift(c: Carrier, coll, m, lamp, name, mode, columns_tall: bool) -> None:
    """Two lead-screw columns at the rear corners; a platform on a hinge that rides them. It
    folds up to close the rear, holds level at any tier, or tilts to the ground as a ramp with
    its flap out."""
    p = c.rear
    top = spec.ROOF_Z if columns_tall else spec.DECK_Z + 0.5
    zc = spec.GROUND_CLEARANCE - 0.02
    for s in (1, -1):
        S.rbox(f"{name}_lift_column_{s}", (0.07, 0.06, top - zc), 0.012, m["graphite"], p, coll,
               loc=(spec.LIFT_X, s * 0.47, (top + zc) / 2))
        S.rbox(f"{name}_tail_lamp_{s}", (0.012, 0.045, 0.12), 0.005, m["tail_lamp"], p, coll,
               loc=(spec.LIFT_X - 0.037, s * 0.47, spec.DECK_Z + 0.12))
        estop(f"{name}_estop_rear_{s}", p, coll, m, (spec.LIFT_X - 0.035, s * 0.47,
                                                    min(1.05, top - 0.1)), axis="-x")
    if mode == "stowed":
        hz, rot, flap = spec.DECK_Z, math.pi / 2, math.pi
    elif mode == "ramp":
        hz, rot, flap = spec.DECK_Z, -spec.ramp_angle(), 0.0
    else:
        hz, rot, flap = float(mode), 0.0, math.pi
    hinge = S.empty(f"{name}_lift_hinge", p, coll, loc=(spec.LIFT_X - 0.05, 0, hz), size=0.15)
    hinge.rotation_euler = (0, rot, 0)
    S.rcyl(f"{name}_lift_carriage", 0.03, 0.86, 0.006, m["anodised"], hinge, coll, axis="y")
    L, W = spec.LIFT_L, spec.LIFT_W
    plat = S.empty(f"{name}_lift_platform", hinge, coll)
    S.rbox(f"{name}_lift_deck", (L, W, 0.045), 0.01, m["graphite"], plat, coll,
           loc=(-L / 2, 0, -0.0225))
    S.rbox(f"{name}_lift_mat", (L - 0.04, W - 0.1, 0.005), 0.002, m["rubber"], plat, coll,
           loc=(-L / 2, 0, 0.0025))
    for s in (1, -1):
        S.rbox(f"{name}_lift_curb_{s}", (L, 0.03, 0.05), 0.008, m["paint_edge"], plat, coll,
               loc=(-L / 2, s * (W / 2 - 0.015), 0.025))
    # The orange accent marks the platform's outer edge (seen from behind and from the cab).
    S.rbox(f"{name}_lift_edge", (0.03, W - 0.06, 0.012), 0.004, m["accent"], plat, coll,
           loc=(-L + 0.02, 0, 0.004))
    fl = S.empty(f"{name}_lift_flap_hinge", plat, coll, loc=(-L, 0, 0.0))
    fl.rotation_euler = (0, flap, 0)
    S.rbox(f"{name}_lift_flap", (spec.FLAP_L, W - 0.12, 0.022), 0.006, m["graphite"], fl, coll,
           loc=(-spec.FLAP_L / 2, 0, -0.011 if flap == 0 else 0.011))
    for k in range(5):
        S.rbox(f"{name}_lift_flap_rib{k}", (0.012, W - 0.16, 0.006), 0.002, m["rubber"], fl, coll,
               loc=(-0.06 - k * 0.09, 0, 0.003 if flap == 0 else -0.003))
    c.lift_hinge, c.lift_platform, c.lift_flap = hinge, plat, fl


# ---------------------------------------------------------------------------------------------
# Alternate payloads (each sits on the rear tub's deck)


def _chipper(c: Carrier, coll, m, name) -> None:
    p, z = c.rear, spec.DECK_Z
    S.rbox(f"{name}_chipper_housing", (0.95, 0.9, 0.62), 0.05, m["paint"], p, coll,
           loc=(-0.6, 0, z + 0.31))
    S.prism(f"{name}_chipper_hopper", [(-1.08, z + 0.1), (-1.08, z + 0.62), (-1.62, z + 0.82),
                                       (-1.66, z + 0.58), (-1.32, z + 0.1)], 0.7, 0.02,
            m["graphite"], p, coll)
    S.rbox(f"{name}_chipper_mouth", (0.01, 0.56, 0.18), 0.005, m["anodised"], p, coll,
           loc=(-1.64, 0, z + 0.7), rot=(0, -0.5, 0))
    rod(f"{name}_chute_a", (-0.4, 0.1, z + 0.62), (-0.4, 0.2, z + 1.05), 0.07, m["graphite"], p, coll)
    rod(f"{name}_chute_b", (-0.4, 0.2, z + 1.05), (-0.4, 0.72, z + 1.12), 0.055, m["graphite"], p,
        coll)


def _cargo(c: Carrier, coll, m, name) -> None:
    p, z = c.rear, spec.DECK_Z
    x0, x1 = spec.RACK_X0, spec.RACK_X1
    for s in (1, -1):
        S.rbox(f"{name}_bed_side_{s}", (x1 - x0, 0.03, 0.4), 0.01, m["paint"], p, coll,
               loc=((x0 + x1) / 2, s * 0.485, z + 0.2))
    for x in (x0, x1):
        S.rbox(f"{name}_bed_end_{x:.1f}", (0.03, 0.94, 0.4), 0.01, m["paint_edge"], p, coll,
               loc=(x, 0, z + 0.2))
    S.rbox(f"{name}_bed_mat", (x1 - x0 - 0.04, 0.92, 0.006), 0.002, m["rubber"], p, coll,
           loc=((x0 + x1) / 2, 0, z + 0.003))


def _sensor_pod(c: Carrier, coll, m, name) -> None:
    p, z = c.rear, spec.DECK_Z
    S.rbox(f"{name}_sensor_box", (0.6, 0.6, 0.22), 0.04, m["paint"], p, coll, loc=(-0.9, 0, z + 0.11))
    rod(f"{name}_sensor_mast", (-0.9, 0, z + 0.2), (-0.9, 0, z + 1.4), 0.04, m["graphite"], p, coll)
    S.rcyl(f"{name}_sensor_head", 0.09, 0.14, 0.015, m["anodised"], p, coll, loc=(-0.9, 0, z + 1.47))
    S.rcyl(f"{name}_sensor_window", 0.092, 0.06, 0.005, m["lidar"], p, coll, loc=(-0.9, 0, z + 1.47))
    S.ellipsoid(f"{name}_sensor_dome", 0.09, 0.09, 0.05, m["paint"], p, coll, loc=(-0.9, 0, z + 1.54),
                cut_below=0.0)


__all__ = ["PAYLOADS", "Carrier", "build", "build_carrier", "stand_on"]
