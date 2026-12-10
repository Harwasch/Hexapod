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
    _bin(rig, coll, m)
    _mast(rig, coll, m)
    for i in range(6):
        rig.legs.append(_leg(rig, i, coll, m))
    _arm(rig, coll, m)
    return rig


def _body_shell(rig: Rig, coll, m) -> None:
    b = rig.body
    hl, hw = spec.LENGTH / 2, spec.WIDTH / 2
    top = spec.DECK
    shell = S.superellipse(hl, hw, n=96, p=5.0)
    # Graphite core and belly, inset under the shell lip; the legs come out from under it.
    S.slab("RH_core", S.superellipse(hl - 0.012, hw - 0.012, 96, 5.0), -0.02, top - 0.004,
           0.006, m["graphite"], b, coll)
    S.slab("RH_belly", S.superellipse(hl - 0.04, hw - 0.05, 96, 4.0), -0.058, -0.012, 0.014,
           m["graphite"], b, coll, inset_top=-0.01)
    # Warm-white shell in two pieces split by a seam ahead of the bin; a smoked visor at
    # the nose wraps the front sensors.
    seam, nose = 0.075, 0.236
    S.slab("RH_hood", clip(shell, seam + 0.0025, nose - 0.0025), -0.014, top, 0.016,
           m["paint"], b, coll, inset_top=0.01)
    S.slab("RH_shell_rear", clip(shell, -1.0, seam - 0.0025), -0.014, top, 0.016,
           m["paint"], b, coll, inset_top=0.01)
    S.slab("RH_visor", clip(S.superellipse(hl - 0.002, hw - 0.004, 96, 5.0), nose + 0.0025),
           -0.012, 0.034, 0.01, m["glass"], b, coll, inset_top=0.006)
    # Lamps and the stereo pair behind the visor glass.
    for y in (-0.07, 0.07):
        S.rbox(f"RH_lamp_{'l' if y > 0 else 'r'}", (0.004, 0.034, 0.008), 0.0015, m["lamp"], b,
               coll, loc=(hl - 0.01 + 0.0005 * 0, y, 0.008))
    for y in (-0.025, 0.025):
        S.rcyl(f"RH_eye_{'l' if y > 0 else 'r'}", 0.008, 0.004, 0.001, m["metal"], b, coll,
               loc=(hl - 0.006, y, 0.012), axis="x", n=32)
    # Fasteners on the deck: button heads in graphite at the panel corners.
    screws = [(0.205, 0.085), (0.205, -0.085), (0.1, 0.11), (0.1, -0.11),
              (0.05, 0.11), (0.05, -0.11), (-0.235, 0.075), (-0.235, -0.04)]
    for k, (x, y) in enumerate(screws):
        S.rcyl(f"RH_screw_{k}", 0.0042, 0.0022, 0.0008, m["anodised"], b, coll,
               loc=(x, y, top + 0.0009), n=20)
    # GNSS puck, rear left.
    S.rcyl("RH_gnss_base", 0.03, 0.01, 0.003, m["graphite"], b, coll, loc=(-0.225, 0.095, top + 0.005))
    S.ellipsoid("RH_gnss_dome", 0.026, 0.026, 0.01, m["paint"], b, coll,
                loc=(-0.225, 0.095, top + 0.009), cut_below=0.0)
    # Rear: status light (the accent) and a charge port.
    S.rbox("RH_status", (0.004, 0.05, 0.006), 0.002, m["accent"], b, coll, loc=(-hl + 0.0008, 0.0, 0.03))
    S.rbox("RH_port", (0.006, 0.04, 0.016), 0.004, m["graphite"], b, coll, loc=(-hl + 0.002, -0.08, 0.01))
    # Wordmark on both flanks, small.
    font = FONT if os.path.exists(FONT) else None
    for side in (1, -1):
        x = -0.115
        y = outline_half_width(shell, x) * 0.999 + 0.0002
        rot = (math.pi / 2, 0.0, math.pi) if side > 0 else (math.pi / 2, 0.0, 0.0)
        S.text_mesh(f"RH_wordmark_{'l' if side > 0 else 'r'}", "RANGEHAND", 0.0125, m["ink"], b,
                    coll, font, loc=(x, side * y, 0.02), rot=rot, spacing=1.35)


def _bin(rig: Rig, coll, m) -> None:
    b = rig.body
    x0, top = spec.BIN_X, spec.DECK
    outer = [(x + x0, y) for x, y in S.superellipse(spec.BIN_W / 2, spec.BIN_D / 2, 72, 6.0)]
    inner = [(x + x0, y) for x, y in S.superellipse(spec.BIN_W / 2 - 0.009, spec.BIN_D / 2 - 0.009, 72, 6.0)]
    S.finish("RH_bin_wall", ring_bm(outer, inner, top - 0.002, top + spec.BIN_H - 0.01), m["paint"],
             b, coll, bevel=0.003, segments=3, angle=30)
    rim_o = [(x + x0, y) for x, y in S.superellipse(spec.BIN_W / 2 + 0.003, spec.BIN_D / 2 + 0.003, 72, 6.0)]
    rim_i = [(x + x0, y) for x, y in S.superellipse(spec.BIN_W / 2 - 0.011, spec.BIN_D / 2 - 0.011, 72, 6.0)]
    S.finish("RH_bin_rim", ring_bm(rim_o, rim_i, top + spec.BIN_H - 0.012, top + spec.BIN_H), m["graphite"],
             b, coll, bevel=0.003, segments=3, angle=30)
    rig.bin_floor = S.slab("RH_bin_floor", inner, top - 0.001, top + 0.004, 0.002, m["graphite"], b, coll)


def _mast(rig: Rig, coll, m) -> None:
    b = rig.body
    x, y, top = spec.MAST_X, spec.MAST_Y, spec.DECK
    S.rcyl("RH_mast_foot", 0.022, 0.022, 0.006, m["graphite"], b, coll, loc=(x, y, top + 0.011))
    h = spec.MAST_HEAD - top - 0.03
    S.rcyl("RH_mast_post", 0.0105, h, 0.002, m["anodised"], b, coll, loc=(x, y, top + 0.02 + h / 2), n=32)
    pan = S.empty("RH_mast_pan", b, coll, loc=(x, y, spec.MAST_HEAD - 0.012))
    S.rcyl("RH_mast_collar", 0.016, 0.014, 0.003, m["graphite"], pan, coll, loc=(0, 0, -0.004))
    tilt = S.empty("RH_mast_tilt", pan, coll, loc=(0, 0, 0.022))
    S.rbox("RH_head", (0.062, 0.13, 0.046), 0.016, m["paint"], tilt, coll, loc=(0.0, 0, 0.0),
           top=(0.92, 0.96))
    S.rbox("RH_head_visor", (0.012, 0.112, 0.026), 0.008, m["glass"], tilt, coll, loc=(0.027, 0, 0.0))
    for k, yy in enumerate((-0.036, 0.036)):
        S.rcyl(f"RH_head_lens_{k}", 0.0075, 0.004, 0.001, m["metal"], tilt, coll,
               loc=(0.0335, yy, 0.0), axis="x", n=32)
    # Lidar puck on top.
    S.rcyl("RH_lidar_base", 0.022, 0.008, 0.002, m["graphite"], tilt, coll, loc=(-0.004, 0, 0.027))
    S.rcyl("RH_lidar_band", 0.02, 0.012, 0.001, m["glass"], tilt, coll, loc=(-0.004, 0, 0.037))
    S.rcyl("RH_lidar_cap", 0.021, 0.006, 0.0025, m["graphite"], tilt, coll, loc=(-0.004, 0, 0.046))
    rig.pan, rig.tilt = pan, tilt


def _cap(name, r, y, parent, coll, m, z=0.0) -> None:
    """A joint's end cap: a dark face with a small machined boss at the axis."""
    sgn = 1 if y >= 0 else -1
    S.rcyl(name, r, 0.004, 0.0012, m["graphite"], parent, coll, loc=(0, y, z), axis="y")
    S.rcyl(name + "_boss", r * 0.32, 0.003, 0.0008, m["metal"], parent, coll,
           loc=(0, y + sgn * 0.0025, z), axis="y", n=24)


def _leg(rig: Rig, i: int, coll, m) -> Leg:
    hx, hy, hz = spec.HIPS[i]
    n = f"RH_leg{i}"
    coxa = S.empty(f"{n}_coxa", rig.body, coll, loc=(hx, hy, hz))
    coxa.rotation_euler = (0, 0, spec.leg_heading(i))
    # Hip yaw actuator hanging under the shell lip, with a machined output ring.
    S.rcyl(f"{n}_hip_act", 0.036, 0.044, 0.007, m["anodised"], coxa, coll, loc=(0, 0, -0.008))
    S.rcyl(f"{n}_hip_ring", 0.033, 0.006, 0.0015, m["metal"], coxa, coll, loc=(0, 0, -0.033))
    # Coxa bracket out to the femur actuator.
    S.rbox(f"{n}_coxa_cover", (0.072, 0.054, 0.056), 0.016, m["graphite"], coxa, coll,
           loc=(0.03, 0, -0.008))
    femur = S.empty(f"{n}_femur", coxa, coll, loc=(spec.COXA, 0, 0))
    S.rcyl(f"{n}_femur_act", 0.04, 0.066, 0.009, m["anodised"], femur, coll, axis="y")
    for s in (1, -1):
        _cap(f"{n}_femur_cap{s}", 0.028, s * 0.0338, femur, coll, m)
    # Femur: a deep warm-white blade over the link, graphite spine underneath.
    S.prism(f"{n}_femur_cover", bone(0.037, 0.029, spec.FEMUR), 0.052, 0.013, m["paint"], femur,
            coll, angle=30)
    S.rbox(f"{n}_femur_spine", (spec.FEMUR - 0.07, 0.054, 0.014), 0.006, m["graphite"], femur,
           coll, loc=(spec.FEMUR / 2, 0, -0.022))
    tibia = S.empty(f"{n}_tibia", femur, coll, loc=(spec.FEMUR, 0, 0))
    S.rcyl(f"{n}_knee_act", 0.033, 0.06, 0.008, m["anodised"], tibia, coll, axis="y")
    for s in (1, -1):
        _cap(f"{n}_knee_cap{s}", 0.022, s * 0.0308, tibia, coll, m)
    S.prism(f"{n}_tibia_cover", bone(0.031, 0.019, 0.19), 0.044, 0.011, m["paint"], tibia,
            coll, angle=30)
    shank = spec.TIBIA - 0.17
    S.rcyl(f"{n}_shank", 0.016, shank, 0.002, m["graphite"], tibia, coll,
           loc=(0.17 + shank / 2 - 0.012, 0, 0), axis="x", r_top=0.0135, n=32)
    S.rcyl(f"{n}_ankle", 0.0165, 0.014, 0.003, m["anodised"], tibia, coll,
           loc=(spec.TIBIA - 0.016, 0, 0), axis="x", n=32)
    # Foot: a rubber pad kept level with the ground by the rig (child of the tibia).
    foot = S.empty(f"{n}_foot", tibia, coll, loc=(spec.TIBIA, 0, 0), size=0.02)
    S.ellipsoid(f"{n}_pad", 0.031, 0.031, spec.FOOT_R, m["rubber"], foot, coll)
    S.rcyl(f"{n}_pad_cup", 0.022, 0.012, 0.003, m["graphite"], foot, coll, loc=(0, 0, 0.017), n=32)
    return Leg(coxa=coxa, femur=femur, tibia=tibia, foot=foot)


def _arm(rig: Rig, coll, m) -> None:
    b = rig.body
    tx, top = spec.TURRET_X, spec.DECK
    # Fixed pedestal at the front of the deck, ringed in the accent colour.
    S.rcyl("RH_turret_base", 0.054, 0.04, 0.008, m["graphite"], b, coll, loc=(tx, 0, top - 0.012))
    S.rcyl("RH_turret_accent", 0.0545, 0.004, 0.001, m["accent"], b, coll, loc=(tx, 0, top + 0.006))
    yaw = S.empty("RH_arm_yaw", b, coll, loc=(tx, 0, spec.YAW_Z))
    S.rcyl("RH_turret_ring", 0.05, 0.012, 0.003, m["anodised"], yaw, coll, loc=(0, 0, 0.006))
    sh = spec.SHOULDER_UP
    S.rbox("RH_turret", (0.08, 0.066, sh - 0.01), 0.018, m["paint"], yaw, coll,
           loc=(-0.004, 0, 0.012 + (sh - 0.01) / 2), top=(0.82, 0.9))
    for s in (1, -1):
        S.rcyl(f"RH_shoulder_act{s}", 0.042, 0.034, 0.008, m["anodised"], yaw, coll,
               loc=(0, s * 0.048, sh), axis="y")
        _cap(f"RH_shoulder_cap{s}", 0.028, s * 0.0662, yaw, coll, m, z=sh)
    shoulder = S.empty("RH_arm_shoulder", yaw, coll, loc=(0, 0, sh))
    S.prism("RH_upper_arm", bone(0.034, 0.026, spec.L1), 0.05, 0.012, m["paint"], shoulder, coll,
            angle=30)
    S.rbox("RH_upper_inlay", (spec.L1 - 0.09, 0.052, 0.018), 0.008, m["graphite"], shoulder, coll,
           loc=(spec.L1 / 2, 0, 0))
    elbow = S.empty("RH_arm_elbow", shoulder, coll, loc=(spec.L1, 0, 0))
    S.rcyl("RH_elbow_act", 0.031, 0.064, 0.008, m["anodised"], elbow, coll, axis="y")
    for s in (1, -1):
        _cap(f"RH_elbow_cap{s}", 0.02, s * 0.0322, elbow, coll, m)
    S.prism("RH_forearm", bone(0.025, 0.019, spec.L2 - 0.03), 0.04, 0.01, m["paint"], elbow, coll,
            angle=30)
    wrist = S.empty("RH_arm_wrist", elbow, coll, loc=(spec.L2, 0, 0))
    S.rcyl("RH_wrist_act", 0.024, 0.05, 0.007, m["anodised"], wrist, coll, axis="y")
    roll = S.empty("RH_arm_roll", wrist, coll)
    S.rcyl("RH_roll_act", 0.021, 0.04, 0.005, m["graphite"], roll, coll, loc=(0.035, 0, 0), axis="x")
    S.rcyl("RH_roll_ring", 0.022, 0.005, 0.0012, m["metal"], roll, coll, loc=(0.056, 0, 0), axis="x")
    S.rbox("RH_palm", (0.046, 0.074, 0.04), 0.011, m["graphite"], roll, coll, loc=(0.08, 0, 0))
    S.rcyl("RH_palm_cam", 0.0065, 0.004, 0.001, m["glass"], roll, coll, loc=(0.08, 0, 0.0205), n=24)
    fingers = []
    for side in (1, -1):
        f = S.empty(f"RH_finger_{'l' if side > 0 else 'r'}", roll, coll, loc=(0.1, side * 0.02, 0))
        S.rbox(f"RH_finger_{side}_body", (0.08, 0.012, 0.03), 0.005, m["paint"], f, coll,
               loc=(0.038, side * 0.006, 0), top=(1.0, 1.0))
        S.rbox(f"RH_finger_{side}_pad", (0.055, 0.005, 0.024), 0.002, m["rubber"], f, coll,
               loc=(0.05, -side * 0.0005, 0))
        fingers.append(f)
    grasp = S.empty("RH_grasp", roll, coll, loc=(spec.GRASP, 0, 0), size=0.02)
    rig.yaw, rig.shoulder, rig.elbow, rig.wrist, rig.roll = yaw, shoulder, elbow, wrist, roll
    rig.fingers, rig.grasp = fingers, grasp
