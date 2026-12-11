"""Street furniture at people scale: bench, trash can, light pole, a sign, the fence, parked cars.

Generic on purpose: no names, logos or real designs. Sizes are the common US city ones (bench
seat 45 cm, a 32-gallon slatted can, a 7 m pole, a 30 x 45 cm sign, 1.8 m fence).
"""

from __future__ import annotations

import math

import bmesh
import bpy
from mathutils import Matrix
from world.palette import srgb

from . import layout as L
from . import materials as M
from .ground import box


def cyl(
    name,
    r,
    h,
    mat,
    col,
    loc=(0, 0, 0),
    rot=(0, 0, 0),
    segs=24,
    bevel=0.0,
    r2=None,
    parent=None,
):
    """A cylinder (or cone with r2) standing on its base at loc, along local z."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        segments=segs,
        radius1=r,
        radius2=r if r2 is None else r2,
        depth=h,
        matrix=Matrix.Translation((0, 0, h / 2)),
    )
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    ob.location, ob.rotation_euler = loc, rot
    if bevel:
        m = ob.modifiers.new("bevel", "BEVEL")
        m.width, m.segments, m.limit_method = bevel, 2, "ANGLE"
        me.set_sharp_from_angle(angle=math.radians(40))
    if parent is not None:
        ob.parent = parent
    col.objects.link(ob)
    return ob


def _local_box(name, centre, size, mat, col, parent, bevel=0.0):
    cx, cy, cz = centre
    sx, sy, sz = size
    ob = box(
        name,
        cx - sx / 2,
        cx + sx / 2,
        cy - sy / 2,
        cy + sy / 2,
        cz - sz / 2,
        cz + sz / 2,
        mat,
        col,
        bevel=bevel,
    )
    ob.parent = parent
    return ob


def _root(name, x, y, yaw, col, z=None):
    e = bpy.data.objects.new(name, None)
    e.location = (x, y, float(L.ground_z(x, y)) if z is None else z)
    e.rotation_euler = (0, 0, yaw)
    col.objects.link(e)
    return e


def bench(col, mats):
    """Steel-framed bench with timber slats on a small concrete pad, back to the street."""
    b = L.BENCH
    pad = box(
        "bench_pad",
        b["x"] - b["pad"][0] / 2,
        b["x"] + b["pad"][0] / 2,
        b["y"] - b["pad"][1] / 2,
        b["y"] + b["pad"][1] / 2,
        -0.1,
        0.005,
        mats["concrete"],
        col,
        bevel=0.006,
    )
    pad.rotation_euler.z = 0.0
    r = _root("bench", b["x"], b["y"], b["yaw"], col, z=0.005)
    for sx in (-0.75, 0.0, 0.75):
        for part, c, s in (
            ("leg", (sx, 0.0, 0.21), (0.05, 0.5, 0.42)),
            ("back", (sx, 0.25, 0.62), (0.05, 0.04, 0.42)),
        ):
            _local_box(f"bench_{part}_{sx}", c, s, mats["iron"], col, r, bevel=0.006)
    for k in range(4):
        _local_box(
            f"bench_seat_{k}",
            (0.0, -0.2 + k * 0.125, 0.45),
            (1.8, 0.1, 0.035),
            mats["wood"],
            col,
            r,
            bevel=0.006,
        )
    for k in range(2):
        _local_box(
            f"bench_back_{k}",
            (0.0, 0.27, 0.55 + k * 0.15),
            (1.8, 0.03, 0.1),
            mats["wood"],
            col,
            r,
            bevel=0.006,
        )
    return r


def trash_can(col, mats):
    """A 32-gallon slatted steel can with a black liner and a dome lid."""
    x, y = L.TRASH_CAN
    r = _root("trash_can", x, y, 0.3, col)
    cyl("can_base", 0.29, 0.04, mats["iron"], col, loc=(0, 0, 0.0), parent=r)
    n = 26
    for k in range(n):
        a = 2 * math.pi * k / n
        ob = _local_box(
            f"can_slat_{k}",
            (0.28 * math.cos(a), 0.28 * math.sin(a), 0.48),
            (0.028, 0.012, 0.86),
            mats["can_green"],
            col,
            r,
            bevel=0.003,
        )
        ob.rotation_euler.z = a + math.pi / 2
    for z in (0.1, 0.85):
        ring = cyl(
            f"can_hoop_{z}",
            0.3,
            0.035,
            mats["can_green"],
            col,
            loc=(0, 0, z),
            parent=r,
            segs=40,
        )
        ring.modifiers.new("hollow", "SOLIDIFY").thickness = 0.01
    cyl(
        "can_liner",
        0.265,
        0.84,
        mats["liner"],
        col,
        loc=(0, 0, 0.04),
        parent=r,
        segs=32,
    )
    cyl(
        "can_lid",
        0.31,
        0.06,
        mats["can_green"],
        col,
        loc=(0, 0, 0.9),
        parent=r,
        r2=0.27,
        segs=40,
        bevel=0.01,
    )
    _local_box(
        "can_mouth", (0.0, -0.2, 0.93), (0.24, 0.12, 0.03), mats["liner"], col, r
    )
    return r


def light_pole(col, mats):
    """A 7 m galvanised pole with a cobra-head arm reaching over the road."""
    x, y = L.LIGHT_POLE
    r = _root("light_pole", x, y, 0.0, col)
    cyl("pole_base", 0.16, 0.5, mats["galv"], col, parent=r, r2=0.11, segs=8)
    cyl("pole", 0.09, 7.0, mats["galv"], col, parent=r, r2=0.06, segs=24)
    arm = cyl(
        "pole_arm",
        0.045,
        2.0,
        mats["galv"],
        col,
        loc=(0, 0, 6.8),
        rot=(-math.radians(82), 0, 0),
        parent=r,
        segs=16,
    )
    arm.name = "pole_arm"
    head = _local_box(
        "pole_head",
        (0.0, 1.98, 7.08),
        (0.3, 0.7, 0.16),
        mats["galv"],
        col,
        r,
        bevel=0.04,
    )
    head.rotation_euler.x = math.radians(-4)
    _local_box("pole_lens", (0.0, 2.0, 6.995), (0.24, 0.5, 0.01), mats["lens"], col, r)
    return r


def sign(col, mats):
    """A green route sign with a white border and a bicycle pictogram (no words, no names)."""
    x, y = L.SIGN
    r = _root("sign", x, y, math.radians(-100), col)
    _local_box("sign_post", (0, 0, 1.25), (0.05, 0.05, 2.5), mats["galv"], col, r)
    plate = _local_box(
        "sign_plate",
        (0, -0.035, 2.2),
        (0.3, 0.008, 0.45),
        mats["sign_green"],
        col,
        r,
        bevel=0.01,
    )
    plate.name = "sign_plate"
    w = mats["sign_white"]
    for name, c, s in (
        ("t", (0, -0.04, 2.405), (0.27, 0.004, 0.012)),
        ("b", (0, -0.04, 1.995), (0.27, 0.004, 0.012)),
        ("l", (-0.13, -0.04, 2.2), (0.012, 0.004, 0.42)),
        ("r", (0.13, -0.04, 2.2), (0.012, 0.004, 0.42)),
    ):
        _local_box(f"sign_border_{name}", c, s, w, col, r)
    for sx in (-0.065, 0.065):  # the bike: two wheels and a frame
        wheel = bpy.data.objects.new(
            f"sign_wheel_{sx}", bpy.data.meshes.new(f"sign_wheel_{sx}")
        )
        bm = bmesh.new()
        bmesh.ops.create_circle(bm, segments=32, radius=0.045)
        bm.to_mesh(wheel.data)
        bm.free()
        wheel.data.materials.append(w)
        wheel.modifiers.new("wire", "WIREFRAME").thickness = 0.008
        wheel.parent = r
        wheel.location = (sx, -0.042, 2.15)
        wheel.rotation_euler.x = math.pi / 2
        col.objects.link(wheel)
    for c, s, rot in (
        ((0, -0.042, 2.19), (0.13, 0.003, 0.008), 0.0),
        ((-0.03, -0.042, 2.17), (0.09, 0.003, 0.008), 0.9),
        ((0.03, -0.042, 2.17), (0.09, 0.003, 0.008), -0.9),
    ):
        ob = _local_box("sign_frame", c, s, w, col, r)
        ob.rotation_euler.y = rot
    _local_box("sign_arrow", (0, -0.042, 2.32), (0.12, 0.003, 0.03), w, col, r)
    return r


def fence(col, mats):
    """Chain-link along the far side: galvanised posts every 3 m, a top rail, the mesh card."""
    y = L.FENCE_Y
    h = 1.8
    for k in range(-10, 11):
        cyl(
            f"fence_post_{k}",
            0.03,
            h + 0.05,
            mats["galv"],
            col,
            loc=(k * 3.0, y, 0.0),
            segs=12,
        )
    rail = cyl(
        "fence_rail",
        0.02,
        60.0,
        mats["galv"],
        col,
        loc=(-30.0, y, h),
        rot=(0, math.pi / 2, 0),
        segs=12,
    )
    rail.name = "fence_rail"
    me = bpy.data.meshes.new("fence_mesh")
    me.from_pydata(
        [(-30, 0, 0.03), (30, 0, 0.03), (30, 0, h), (-30, 0, h)], [], [(0, 1, 2, 3)]
    )
    me.materials.append(mats["chain"])
    ob = bpy.data.objects.new("fence_mesh", me)
    ob.location = (0, y + 0.03, 0)
    col.objects.link(ob)


def car(col, mats, x, y, yaw, colour):
    """A generic hatchback: lofted body from a side profile, glass house, wheels in arches."""
    r = _root(f"car_{colour}", x, y, yaw, col, z=L.ROAD_Z)
    paint = mats[f"car_{colour}"]
    # Side profile (x along the car, z up), extruded across 1.78 m and rounded off.
    prof = [
        (-2.05, 0.3),
        (-2.1, 0.62),
        (-1.95, 0.95),
        (-1.3, 1.0),
        (-0.9, 1.45),
        (0.55, 1.48),
        (1.35, 0.98),
        (2.05, 0.82),
        (2.12, 0.45),
        (2.0, 0.3),
    ]
    me = bpy.data.meshes.new(f"car_body_{colour}")
    bm = bmesh.new()
    vs = [bm.verts.new((px, -0.89, pz)) for px, pz in prof]
    face = bm.faces.new(vs)
    ext = bmesh.ops.extrude_face_region(bm, geom=[face])
    bmesh.ops.translate(
        bm,
        vec=(0, 1.78, 0),
        verts=[v for v in ext["geom"] if isinstance(v, bmesh.types.BMVert)],
    )
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(paint)
    body = bpy.data.objects.new(f"car_body_{colour}", me)
    body.parent = r
    bev = body.modifiers.new("bevel", "BEVEL")
    bev.width, bev.segments = 0.14, 5
    sub = body.modifiers.new("sub", "SUBSURF")
    sub.levels = sub.render_levels = 2
    col.objects.link(body)
    # Glass: an inset band round the cabin.
    gl = bpy.data.meshes.new(f"car_glass_{colour}")
    gp = [(-1.25, 1.02), (-0.88, 1.42), (0.52, 1.45), (1.28, 1.01)]
    gv = [(px, sy * 0.9, pz) for sy in (-1, 1) for px, pz in gp]
    gl.from_pydata(gv, [], [(0, 1, 2, 3), (7, 6, 5, 4), (0, 4, 5, 1), (2, 6, 7, 3)])
    gl.materials.append(mats["glass_car"])
    g = bpy.data.objects.new(f"car_glass_{colour}", gl)
    g.parent = r
    g.scale = (1.0, 1.0, 1.0)
    col.objects.link(g)
    for sx in (-1.35, 1.3):
        for side in (-1, 1):
            cyl(
                f"car_tyre_{colour}",
                0.32,
                0.21,
                mats["tyre"],
                col,
                loc=(sx, 0.89 if side > 0 else -0.68, 0.32),
                rot=(math.pi / 2, 0, 0),
                parent=r,
                bevel=0.04,
            )
            cyl(
                f"car_rim_{colour}",
                0.2,
                0.01,
                mats["galv"],
                col,
                loc=(sx, side * 0.895, 0.32),
                rot=(side * -math.pi / 2, 0, 0),
                parent=r,
            )
    return r


def build(col, ground_mats):
    mats = {
        "concrete": ground_mats["concrete"],
        "iron": M.plain(
            "urban_iron", srgb("#2f3330"), rough=0.45, metal=0.6, noise=0.4
        ),
        "wood": M.plain("urban_bench_wood", srgb("#7a5b3e"), rough=0.75, noise=0.6),
        "can_green": M.plain(
            "urban_can_green",
            srgb("#2f4a37"),
            rough=0.5,
            metal=0.3,
            coat=0.3,
            noise=0.5,
        ),
        "liner": M.plain("urban_liner", srgb("#141414"), rough=0.35, spec=0.6),
        "galv": M.plain(
            "urban_galv", srgb("#a3a6a3"), rough=0.4, metal=0.85, noise=0.3
        ),
        "lens": M.plain("urban_lens", srgb("#d8d4c8"), rough=0.2, transmission=0.6),
        "sign_green": M.plain(
            "urban_sign_green", srgb("#1f6b45"), rough=0.35, spec=0.6
        ),
        "sign_white": M.plain("urban_sign_white", srgb("#ecebe6"), rough=0.35),
        "chain": M.chain_link(),
        "tyre": M.plain("urban_tyre", srgb("#1d1d1d"), rough=0.75),
        "glass_car": M.plain("urban_car_glass", srgb("#0d1114"), rough=0.05, spec=0.8),
        "car_grey": M.plain(
            "urban_car_grey", srgb("#4b4e52"), rough=0.3, metal=0.5, coat=1.0
        ),
        "car_blue": M.plain(
            "urban_car_blue", srgb("#2c3f5c"), rough=0.3, metal=0.4, coat=1.0
        ),
        "car_white": M.plain("urban_car_white", srgb("#c8c8c4"), rough=0.3, coat=1.0),
        "car_red": M.plain(
            "urban_car_red", srgb("#7d1f1c"), rough=0.3, metal=0.3, coat=1.0
        ),
    }
    bench(col, mats)
    trash_can(col, mats)
    light_pole(col, mats)
    sign(col, mats)
    fence(col, mats)
    for x, y, yaw, colour in L.CARS:
        car(col, mats, x, y, yaw, colour)
    return mats
