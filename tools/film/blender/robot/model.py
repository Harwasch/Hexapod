"""The Rangehand RH-07 concept model: a sculpted shell on six legs, an arm and a sensor mast.

Built procedurally as a hierarchy of pivots (empties) with meshes under them, so the rig
only ever turns pivots. Pivot names are the rig's contract (see `Rig`).
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field

import bmesh
import bpy

from . import shapes as S
from . import spec

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


@dataclass
class Leg:
    coxa: bpy.types.Object
    femur: bpy.types.Object
    tibia: bpy.types.Object
    foot: bpy.types.Object


@dataclass
class Rig:
    root: bpy.types.Object
    body: bpy.types.Object
    legs: list[Leg] = field(default_factory=list)
    yaw: bpy.types.Object | None = None
    shoulder: bpy.types.Object | None = None
    elbow: bpy.types.Object | None = None
    wrist: bpy.types.Object | None = None
    roll: bpy.types.Object | None = None
    fingers: list[bpy.types.Object] = field(default_factory=list)
    grasp: bpy.types.Object | None = None
    pan: bpy.types.Object | None = None
    tilt: bpy.types.Object | None = None
    bin_floor: bpy.types.Object | None = None


# ---------------------------------------------------------------------------------------------
# Outline helpers


def clip(outline, xmin=-1e9, xmax=1e9):
    """Clip a closed (x, y) outline to xmin <= x <= xmax (Sutherland-Hodgman, two planes)."""

    def cut(pts, inside, inter):
        out = []
        n = len(pts)
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            ia, ib = inside(a), inside(b)
            if ia:
                out.append(a)
            if ia != ib:
                out.append(inter(a, b))
        return out

    def at(xc):
        def f(a, b):
            t = (xc - a[0]) / (b[0] - a[0])
            return (xc, a[1] + t * (b[1] - a[1]))

        return f

    pts = cut(list(outline), lambda p: p[0] >= xmin, at(xmin))
    return cut(pts, lambda p: p[0] <= xmax, at(xmax))


def bone(r0: float, r1: float, length: float, n: int = 20):
    """Side profile (x, z) of a tapered link: the hull of a circle r0 at 0 and r1 at length."""
    th = math.acos(max(-1.0, min(1.0, (r0 - r1) / length)))
    pts = []
    for k in range(n + 1):
        a = -th + 2 * th * k / n
        pts.append((length + r1 * math.cos(a), r1 * math.sin(a)))
    for k in range(n + 1):
        a = th + (2 * math.pi - 2 * th) * k / n
        pts.append((r0 * math.cos(a), r0 * math.sin(a)))
    return pts


def ring_bm(outer, inner, z0, z1):
    """A wall between two closed outlines of equal point count, from z0 to z1."""
    bm = bmesh.new()
    n = len(outer)
    lo_o = [bm.verts.new((x, y, z0)) for x, y in outer]
    hi_o = [bm.verts.new((x, y, z1)) for x, y in outer]
    lo_i = [bm.verts.new((x, y, z0)) for x, y in inner]
    hi_i = [bm.verts.new((x, y, z1)) for x, y in inner]
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((lo_o[i], lo_o[j], hi_o[j], hi_o[i]))
        bm.faces.new((hi_i[i], hi_i[j], lo_i[j], lo_i[i]))
        bm.faces.new((hi_o[i], hi_o[j], hi_i[j], hi_i[i]))
        bm.faces.new((lo_i[i], lo_i[j], lo_o[j], lo_o[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return bm


def outline_half_width(outline, x: float) -> float:
    """Largest |y| of the outline at x (linear between samples)."""
    best = 0.0
    n = len(outline)
    for i in range(n):
        a, b = outline[i], outline[(i + 1) % n]
        if (a[0] - x) * (b[0] - x) <= 0 and a[0] != b[0]:
            t = (x - a[0]) / (b[0] - a[0])
            best = max(best, abs(a[1] + t * (b[1] - a[1])))
    return best


# ---------------------------------------------------------------------------------------------


def build_model(coll, mats, name: str = "Rangehand") -> Rig:
    m = mats
    root = S.empty(name, None, coll, size=0.3)
    body = S.empty(f"{name}_body", root, coll, loc=(0, 0, spec.CENTER_HEIGHT), size=0.2)
    rig = Rig(root=root, body=body)
    _body_shell(rig, coll, m)
    _mast(rig, coll, m)
    for i in range(6):
        rig.legs.append(_leg(rig, i, coll, m))
    _arm(rig, coll, m)
    return rig


# ---------------------------------------------------------------------------------------------
# Body: one sculpted shell, domed on top, wrapping under the sides, the nose tapered into a
# smoked visor and a hopper recessed into the deck behind the arm.

HL, HW = spec.LENGTH / 2, spec.WIDTH / 2
# (inset from the plan outline, z): from the tucked-under belly line to the domed crown.
SHELL_RINGS = ((0.05, -0.056), (0.024, -0.052), (0.008, -0.042), (0.0015, -0.028),
               (0.0, -0.012), (0.0015, 0.008), (0.006, 0.026), (0.015, 0.039),
               (0.028, 0.047), (0.05, 0.0515), (0.08, 0.053))


def plan(inset: float = 0.0, n: int = 112) -> list[tuple[float, float]]:
    """The body's plan outline, narrowed toward the nose, shrunk by `inset`."""
    a, b = HL - inset, HW - inset
    out = []
    for x, y in S.superellipse(a, b, n, 4.2):
        u = max(0.0, x / HL)
        out.append((x, y * (1 - 0.2 * u * u)))
    return out


def _nose_ring(inset: float, z: float, half_angle: float = 0.62, m: int = 40):
    """The nose part of the plan outline (|angle| < half_angle), closed by a chord."""
    a, b = HL - inset, HW - inset
    pts = []
    for k in range(m + 1):
        t = -half_angle + 2 * half_angle * k / m
        c, s = math.cos(t), math.sin(t)
        x = a * abs(c) ** (2 / 4.2)
        y = b * math.copysign(abs(s) ** (2 / 4.2), s) * (1 - 0.2 * (x / HL) ** 2)
        pts.append((x, y, z))
    return pts


def shell_z(x: float, y: float) -> float:
    """Approximate top-surface height of the shell at (x, y), for parts that sit on it."""
    best = SHELL_RINGS[4][1]
    for inset, z in SHELL_RINGS[4:]:
        if abs(y) <= outline_half_width(plan(inset, 64), x) and abs(x) <= HL - inset:
            best = z
    return best


def _cutter(name, bm, coll):
    obj = S.finish(name, bm, None, None, coll)
    obj.hide_render = obj.hide_viewport = True
    obj.display_type = "WIRE"
    return obj


def _body_shell(rig: Rig, coll, m) -> None:
    b = rig.body
    rings = [[(x, y, z) for x, y in plan(d)] for d, z in SHELL_RINGS]
    shell = S.finish("RH_shell", S.loft_bm(rings), m["paint"], b, coll)
    # The hopper: cut into the deck, lined in graphite, ringed by a dark lid seam.
    hx, hw, hd = spec.BIN_X, spec.BIN_W / 2, spec.BIN_D / 2
    hole = [(x + hx, y) for x, y in S.superellipse(hw, hd, 64, 6.0)]
    cut = _cutter("RH_cut_hopper", S.slab_bm(hole, spec.BIN_FLOOR, 0.09), coll)
    seam_o = [(x + hx, y) for x, y in S.superellipse(hw + 0.006, hd + 0.006, 64, 6.0)]
    seam = _cutter("RH_cut_lidseam", ring_bm(seam_o, hole, 0.049, 0.09), coll)
    for k, c in enumerate((cut, seam)):
        mod = shell.modifiers.new(f"cut{k}", "BOOLEAN")
        mod.operation = "DIFFERENCE"
        mod.solver = "EXACT"
        mod.object = c
        c.parent = b
    liner_o = [(x + hx, y) for x, y in S.superellipse(hw - 0.0005, hd - 0.0005, 64, 6.0)]
    liner_i = [(x + hx, y) for x, y in S.superellipse(hw - 0.006, hd - 0.006, 64, 6.0)]
    S.finish("RH_hopper_liner", ring_bm(liner_o, liner_i, spec.BIN_FLOOR, 0.047), m["graphite"], b,
             coll, bevel=0.002, segments=2, angle=30)
    rig.bin_floor = S.slab("RH_hopper_floor", liner_i, spec.BIN_FLOOR, spec.BIN_FLOOR + 0.004,
                           0.0015, m["graphite"], b, coll)
    S.finish("RH_lidseam", ring_bm(seam_o, liner_o, 0.036, 0.0485), m["graphite"], b, coll)
    # Smoked visor wrapping the nose, a touch proud of the shell.
    vis_rings = [_nose_ring(d, z) for d, z in
                 ((0.004, -0.009), (-0.0012, -0.006), (-0.0012, 0.017), (0.006, 0.022))]
    S.finish("RH_visor", S.loft_bm(vis_rings), m["glass"], b, coll)
    for y in (-0.055, 0.055):
        S.rbox(f"RH_lamp_{'l' if y > 0 else 'r'}", (0.003, 0.026, 0.005), 0.0012, m["lamp"], b,
               coll, loc=(HL - 0.004, y, 0.004))
    for y in (-0.018, 0.018):
        S.rcyl(f"RH_eye_{'l' if y > 0 else 'r'}", 0.0065, 0.003, 0.0008, m["metal"], b, coll,
               loc=(HL - 0.003, y, 0.006), axis="x", n=32)
    # Graphite belly, tucked well under the shell.
    S.slab("RH_belly", S.superellipse(HL - 0.07, HW - 0.06, 96, 4.0), -0.07, -0.05, 0.012,
           m["graphite"], b, coll)
    # Deck details: a few fasteners, the GNSS puck, rear status light (the accent) and port.
    for k, (x, y) in enumerate([(0.12, 0.07), (0.12, -0.07), (-0.235, 0.06)]):
        S.rcyl(f"RH_screw_{k}", 0.0035, 0.002, 0.0007, m["graphite"], b, coll,
               loc=(x, y, shell_z(x, y) + 0.0005), n=20)
    S.ellipsoid("RH_gnss", 0.022, 0.022, 0.008, m["paint_edge"], b, coll,
                loc=(-0.225, 0.085, shell_z(-0.225, 0.085) - 0.001), cut_below=0.0)
    S.rbox("RH_status", (0.004, 0.036, 0.004), 0.0018, m["accent"], b, coll,
           loc=(-HL + 0.0015, 0.0, 0.018))
    font = FONT if os.path.exists(FONT) else None
    for side in (1, -1):
        x = -0.12
        y = outline_half_width(plan(0.0015, 112), x) + 0.0004
        rot = (math.pi / 2, 0.0, math.pi) if side > 0 else (math.pi / 2, 0.0, 0.0)
        S.text_mesh(f"RH_wordmark_{'l' if side > 0 else 'r'}", "RANGEHAND", 0.0105, m["ink"], b,
                    coll, font, loc=(x, side * y, 0.006), rot=rot, spacing=1.4)


def _mast(rig: Rig, coll, m) -> None:
    b = rig.body
    x, y = spec.MAST_X, spec.MAST_Y
    z0 = shell_z(x, y)
    S.rcyl("RH_mast_foot", 0.014, 0.014, 0.004, m["graphite"], b, coll, loc=(x, y, z0 + 0.004))
    h = spec.MAST_HEAD - z0 - 0.03
    S.rcyl("RH_mast_post", 0.0065, h, 0.0015, m["graphite"], b, coll,
           loc=(x, y, z0 + 0.008 + h / 2), n=32)
    pan = S.empty("RH_mast_pan", b, coll, loc=(x, y, spec.MAST_HEAD - 0.018))
    S.rcyl("RH_mast_collar", 0.0095, 0.01, 0.0025, m["graphite"], pan, coll, loc=(0, 0, -0.002))
    tilt = S.empty("RH_mast_tilt", pan, coll, loc=(0, 0, 0.018))
    # A small rounded pod: stereo window forward, a tiny lidar cap on top.
    S.rbox("RH_head", (0.05, 0.066, 0.038), 0.017, m["paint"], tilt, coll, top=(0.9, 0.94))
    S.rbox("RH_head_window", (0.008, 0.05, 0.017), 0.0075, m["glass"], tilt, coll,
           loc=(0.0225, 0, 0.001))
    for k, yy in enumerate((-0.016, 0.016)):
        S.rcyl(f"RH_head_lens_{k}", 0.0045, 0.003, 0.0008, m["metal"], tilt, coll,
               loc=(0.0265, yy, 0.001), axis="x", n=24)
    S.rcyl("RH_lidar", 0.011, 0.008, 0.002, m["graphite"], tilt, coll, loc=(-0.004, 0, 0.022))
    rig.pan, rig.tilt = pan, tilt


def _cap(name, r, y, parent, coll, m, z=0.0) -> None:
    """A joint's end cap: a dark disc nearly flush with the shroud round it."""
    S.rcyl(name, r, 0.004, 0.0013, m["graphite"], parent, coll, loc=(0, y, z), axis="y")


def _leg(rig: Rig, i: int, coll, m) -> Leg:
    hx, hy, hz = spec.HIPS[i]
    n = f"RH_leg{i}"
    coxa = S.empty(f"{n}_coxa", rig.body, coll, loc=(hx, hy, hz))
    coxa.rotation_euler = (0, 0, spec.leg_heading(i))
    # Hip yaw drive hidden under the shell; a short graphite knuckle out to the femur drive.
    S.rcyl(f"{n}_hip_act", 0.03, 0.04, 0.007, m["anodised"], coxa, coll, loc=(0, 0, 0.006))
    S.limb(f"{n}_coxa_cover", [(-0.02, 0.012, 0.014, 0), (-0.012, 0.024, 0.027, 0),
                               (0.02, 0.027, 0.03, 0), (spec.COXA - 0.006, 0.03, 0.03, 0),
                               (spec.COXA + 0.004, 0.018, 0.02, 0)], m["graphite"], coxa, coll)
    femur = S.empty(f"{n}_femur", coxa, coll, loc=(spec.COXA, 0, 0))
    S.rcyl(f"{n}_femur_act", 0.027, 0.06, 0.007, m["anodised"], femur, coll, axis="y")
    for s in (1, -1):
        _cap(f"{n}_femur_cap{s}", 0.021, s * 0.0335, femur, coll, m)
    # Femur: a tapered, slightly flattened cover with a crease along each side, its hub
    # wrapping the drive, a soft arch over the top.
    L = spec.FEMUR
    S.limb(f"{n}_femur_cover", [(-0.04, 0.015, 0.015, 0), (-0.032, 0.028, 0.029, 0),
                                (-0.012, 0.0325, 0.034, 0), (0.03, 0.033, 0.034, 0.003),
                                (0.09, 0.026, 0.029, 0.006), (L - 0.04, 0.022, 0.024, 0.004),
                                (L - 0.012, 0.02, 0.021, 0.0), (L + 0.002, 0.012, 0.013, 0)],
           m["paint"], femur, coll)
    tibia = S.empty(f"{n}_tibia", femur, coll, loc=(spec.FEMUR, 0, 0))
    S.rcyl(f"{n}_knee_act", 0.022, 0.05, 0.006, m["anodised"], tibia, coll, axis="y")
    for s in (1, -1):
        _cap(f"{n}_knee_cap{s}", 0.017, s * 0.0285, tibia, coll, m)
    T = spec.TIBIA
    S.limb(f"{n}_tibia_cover", [(-0.032, 0.013, 0.013, 0), (-0.025, 0.024, 0.025, 0),
                                (-0.006, 0.0275, 0.028, 0), (0.05, 0.024, 0.025, -0.002),
                                (0.11, 0.017, 0.018, -0.002), (0.15, 0.0135, 0.014, 0),
                                (0.162, 0.009, 0.009, 0)], m["paint_dusty"], tibia, coll)
    S.limb(f"{n}_tibia_tip", [(0.13, 0.013, 0.013, 0), (0.19, 0.0105, 0.0105, 0),
                              (T - 0.02, 0.0085, 0.0085, 0), (T - 0.008, 0.0095, 0.0095, 0),
                              (T - 0.002, 0.006, 0.006, 0)], m["graphite_dusty"], tibia, coll,
           crease=0.0)
    # Foot: a compact rubber pad kept level with the ground by the rig.
    foot = S.empty(f"{n}_foot", tibia, coll, loc=(T, 0, 0), size=0.02)
    S.ellipsoid(f"{n}_pad", 0.021, 0.021, spec.FOOT_R, m["rubber_dusty"], foot, coll)
    S.rcyl(f"{n}_pad_cup", 0.012, 0.01, 0.0025, m["graphite_dusty"], foot, coll,
           loc=(0, 0, 0.016), n=32)
    return Leg(coxa=coxa, femur=femur, tibia=tibia, foot=foot)


def _arm(rig: Rig, coll, m) -> None:
    b = rig.body
    tx = spec.TURRET_X
    z0 = shell_z(tx, 0.0)
    # Low graphite pedestal on the nose, a hairline of the accent where the turret turns.
    S.rcyl("RH_turret_base", 0.042, spec.YAW_Z - z0 + 0.012, 0.006, m["graphite"], b, coll,
           loc=(tx, 0, (spec.YAW_Z + z0 - 0.012) / 2))
    S.rcyl("RH_turret_accent", 0.0425, 0.002, 0.0006, m["accent"], b, coll,
           loc=(tx, 0, spec.YAW_Z - 0.001))
    yaw = S.empty("RH_arm_yaw", b, coll, loc=(tx, 0, spec.YAW_Z))
    sh = spec.SHOULDER_UP
    S.rbox("RH_turret", (0.066, 0.05, sh + 0.012), 0.02, m["paint"], yaw, coll,
           loc=(0.0, 0, (sh + 0.012) / 2 - 0.002), top=(0.86, 0.9))
    S.rcyl("RH_shoulder_act", 0.026, 0.07, 0.006, m["anodised"], yaw, coll, loc=(0, 0, sh),
           axis="y")
    for s in (1, -1):
        _cap(f"RH_shoulder_cap{s}", 0.014, s * 0.037, yaw, coll, m, z=sh)
    shoulder = S.empty("RH_arm_shoulder", yaw, coll, loc=(0, 0, sh))
    S.limb("RH_upper_arm", [(-0.03, 0.012, 0.012, 0), (-0.022, 0.024, 0.026, 0),
                            (0.0, 0.028, 0.029, 0), (0.06, 0.022, 0.024, 0.002),
                            (spec.L1 - 0.05, 0.016, 0.018, 0.001), (spec.L1 - 0.012, 0.019, 0.02, 0),
                            (spec.L1 + 0.004, 0.01, 0.011, 0)], m["paint"], shoulder, coll)
    # The elbow drive bridges the upper arm and the forearm, which runs beside it.
    elbow = S.empty("RH_arm_elbow", shoulder, coll, loc=(spec.L1, spec.ARM_Y, 0))
    ey = -spec.ARM_Y / 2
    S.rcyl("RH_elbow_act", 0.019, abs(spec.ARM_Y) + 0.03, 0.005, m["anodised"], elbow, coll,
           loc=(0, ey, 0), axis="y")
    for s in (1, -1):
        _cap(f"RH_elbow_cap{s}", 0.012, ey + s * (abs(spec.ARM_Y) / 2 + 0.0155), elbow, coll, m)
    S.limb("RH_forearm", [(-0.026, 0.01, 0.01, 0), (-0.018, 0.021, 0.021, 0),
                          (0.0, 0.024, 0.023, 0), (0.06, 0.018, 0.019, 0),
                          (spec.L2 - 0.06, 0.013, 0.014, 0), (spec.L2 - 0.02, 0.015, 0.016, 0),
                          (spec.L2 - 0.006, 0.009, 0.01, 0)], m["paint"], elbow, coll)
    wrist = S.empty("RH_arm_wrist", elbow, coll, loc=(spec.L2, 0, 0))
    S.rcyl("RH_wrist_act", 0.017, 0.04, 0.005, m["anodised"], wrist, coll, axis="y")
    roll = S.empty("RH_arm_roll", wrist, coll)
    # Compact gripper: a graphite wrist pod with a camera looking down the fingers.
    S.limb("RH_roll_pod", [(0.012, 0.012, 0.012, 0), (0.02, 0.017, 0.017, 0),
                           (0.05, 0.017, 0.017, 0), (0.058, 0.012, 0.012, 0)], m["graphite"],
           roll, coll, crease=0.0)
    S.rcyl("RH_wrist_cam_ring", 0.0062, 0.004, 0.001, m["metal"], roll, coll,
           loc=(0.05, 0, 0.0205), axis="x", n=24)
    S.rcyl("RH_wrist_cam", 0.0048, 0.003, 0.0008, m["glass"], roll, coll,
           loc=(0.0522, 0, 0.0205), axis="x", n=24)
    S.rbox("RH_wrist_cam_body", (0.018, 0.016, 0.012), 0.005, m["graphite"], roll, coll,
           loc=(0.042, 0, 0.018))
    S.rbox("RH_palm", (0.03, 0.046, 0.026), 0.009, m["graphite"], roll, coll, loc=(0.068, 0, 0))
    fingers = []
    for side in (1, -1):
        f = S.empty(f"RH_finger_{'l' if side > 0 else 'r'}", roll, coll, loc=(0.08, side * 0.02, 0))
        S.rbox(f"RH_finger_{side}_body", (0.056, 0.007, 0.016), 0.0032, m["paint"], f, coll,
               loc=(0.028, side * 0.004, 0), top=(1.0, 1.0))
        S.rbox(f"RH_finger_{side}_pad", (0.03, 0.003, 0.013), 0.0012, m["rubber"], f, coll,
               loc=(0.04, -side * 0.0002, 0))
        fingers.append(f)
    grasp = S.empty("RH_grasp", roll, coll, loc=(spec.GRASP, 0, 0), size=0.02)
    rig.yaw, rig.shoulder, rig.elbow, rig.wrist, rig.roll = yaw, shoulder, elbow, wrist, roll
    rig.fingers, rig.grasp = fingers, grasp
