"""The Rangehand RH-07 concept model: a sculpted shell with a solar top on six legs, two arms.

Built procedurally as a hierarchy of pivots (empties) with meshes under them, so the rig
only ever turns pivots. Pivot names are the rig's contract (see `Rig`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import bmesh
import bpy

from . import shapes as S
from . import spec


@dataclass
class Leg:
    coxa: bpy.types.Object
    femur: bpy.types.Object
    tibia: bpy.types.Object
    foot: bpy.types.Object


@dataclass
class Arm:
    side: int  # +1 left, -1 right
    yaw: bpy.types.Object
    shoulder: bpy.types.Object
    elbow: bpy.types.Object
    wrist: bpy.types.Object
    roll: bpy.types.Object
    fingers: list[bpy.types.Object]
    grasp: bpy.types.Object


@dataclass
class Rig:
    root: bpy.types.Object
    body: bpy.types.Object
    legs: list[Leg] = field(default_factory=list)
    arms: list[Arm] = field(default_factory=list)  # left, right
    shell: bpy.types.Object | None = None
    bin_lid: bpy.types.Object | None = None
    bin_mouth: bpy.types.Object | None = None
    dock: bpy.types.Object | None = None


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


def build_model(coll, mats, name: str = "Rangehand", dock: bool = True) -> Rig:
    """The whole robot under an empty `name`. `dock` gives the rear of the solar top to a
    recessed drone landing pad (and adds the `drone_dock` empty); without it the cell field
    covers the whole deck."""
    m = mats
    root = S.empty(name, None, coll, size=0.3)
    body = S.empty(f"{name}_body", root, coll, loc=(0, 0, spec.CENTER_HEIGHT), size=0.2)
    rig = Rig(root=root, body=body)
    _body_shell(rig, coll, m)
    _top(rig, coll, m, dock)
    _sensors(rig, coll, m)
    _hopper(rig, coll, m)
    for i in range(6):
        rig.legs.append(_leg(rig, i, coll, m))
    for k in range(2):
        rig.arms.append(_arm(rig, k, coll, m))
    return rig


# ---------------------------------------------------------------------------------------------
# Body: one sculpted shell with a nearly flat top, wrapping under the sides, the nose tapered
# into a smoked sensor band. The top is a glazed solar field set in a chamfered pocket.

HL, HW = spec.LENGTH / 2, spec.WIDTH / 2
# (inset from the plan outline, z): from the tucked-under belly line to the flat deck.
SHELL_RINGS = ((0.05, -0.056), (0.024, -0.052), (0.008, -0.042), (0.0015, -0.028),
               (0.0, -0.012), (0.0015, 0.008), (0.006, 0.026), (0.013, 0.0385),
               (0.022, 0.0462), (0.034, 0.0494), (0.05, 0.0502), (0.09, 0.0505))


def taper(x: float) -> float:
    """Width factor along the body: the nose narrows; the tail narrows a little, clear of
    the rear legs' hips."""
    u = x / HL
    return 1 - 0.2 * u * u if u > 0 else 1 - 0.1 * u * u


def plan(inset: float = 0.0, n: int = 112) -> list[tuple[float, float]]:
    """The body's plan outline, narrowed toward the nose, shrunk by `inset`."""
    a, b = HL - inset, HW - inset
    return [(x, y * taper(x)) for x, y in S.superellipse(a, b, n, 4.2)]


def deck_outline(x0: float, x1: float, inset: float, n: int = 96, p: float = 5.0):
    """A rounded-rectangle patch of the deck from x0 to x1, its sides following the plan
    outline `inset` in (narrowing with the nose)."""
    cx, a, b = (x0 + x1) / 2, (x1 - x0) / 2, HW - inset
    return [(cx + x, y * taper(cx + x)) for x, y in S.superellipse(a, b, n, p)]


def _nose_ring(inset: float, z: float, half_angle: float = 0.62, m: int = 40):
    """The nose part of the plan outline (|angle| < half_angle), closed by a chord."""
    a, b = HL - inset, HW - inset
    pts = []
    for k in range(m + 1):
        t = -half_angle + 2 * half_angle * k / m
        c, s = math.cos(t), math.sin(t)
        x = a * abs(c) ** (2 / 4.2)
        y = b * math.copysign(abs(s) ** (2 / 4.2), s) * taper(x)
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


def _cut(target, cutter, parent, name: str, mat=None) -> None:
    """Boolean `cutter` out of `target`; the cut faces take `mat` if given."""
    mod = target.modifiers.new(name, "BOOLEAN")
    mod.operation = "DIFFERENCE"
    mod.solver = "EXACT"
    mod.object = cutter
    if mat is not None:
        cutter.data.materials.append(mat)
        mod.material_mode = "TRANSFER"
    cutter.parent = parent


def _pocket(outline_fn, floor: float, chamfer: float, name: str, coll):
    """A cutter for a chamfered pocket in the deck: walls straight down to `floor`, the top
    edge broken by a 45-degree chamfer `chamfer` wide. `outline_fn(extra_inset)` gives the
    pocket outline grown (negative) or shrunk."""
    rings = []
    for grow, z in ((0.0, floor), (0.0, spec.DECK - chamfer), (-0.03, spec.DECK - chamfer + 0.03)):
        rings.append([(x, y, z) for x, y in outline_fn(grow)])
    return _cutter(name, S.loft_bm(rings), coll)


def _body_shell(rig: Rig, coll, m) -> None:
    b = rig.body
    rings = [[(x, y, z) for x, y in plan(d)] for d, z in SHELL_RINGS]
    rig.shell = S.finish("RH_shell", S.loft_bm(rings), m["paint"], b, coll)
    # Graphite belly, tucked well under the shell.
    S.slab("RH_belly", [(x, y * taper(x)) for x, y in S.superellipse(HL - 0.07, HW - 0.06, 96, 4.0)],
           -0.07, -0.05, 0.012, m["graphite"], b, coll)


# ---------------------------------------------------------------------------------------------
# Top: a field of mono cells under glass, and (on the drone carrier) a recessed landing pad.

CELL = 0.04  # cell pitch (small-format cut cells: a fine grid at this scale)
CELL_GAP = 0.0018
CELL_CHAMFER = 0.0045  # pseudo-square cell corners
BUSBARS = 3
BUSBAR_W = 0.0007


def _top(rig: Rig, coll, m, dock: bool) -> None:
    b = rig.body
    x_rear = -HL + spec.TOP_INSET
    x0 = spec.DOCK_X + spec.DOCK_SIZE / 2 + 0.024 if dock else x_rear
    x1 = spec.TOP_FRONT
    ins = spec.TOP_INSET

    def solar_outline(grow: float):
        return deck_outline(x0 + grow, x1 - grow, ins + grow)

    chamfer = 0.0045
    floor = spec.SOLAR_Z - 0.008
    _cut(rig.shell, _pocket(solar_outline, floor, chamfer, "RH_cut_solar", coll), b, "solar",
         m["graphite"])
    # The glass: a slab just inside the pocket, a hairline seam round it.
    glass = solar_outline(0.0012)
    S.slab("RH_solar_glass", glass, floor + 0.001, spec.SOLAR_Z, 0.0012, m["solar_back"], b,
           coll, segments=3)
    _cells(b, coll, m, solar_outline(0.006))
    if dock:
        _dock(rig, coll, m)


def _cells(parent, coll, m, outline) -> None:
    """The cell grid under the glass: octagonal pseudo-square cells, each with busbars,
    placed wherever a whole cell fits inside `outline`. Built as flat faces a hair above the
    glass's backsheet colour, so edges stay crisp at any distance."""
    xs = [p[0] for p in outline]
    xmin, xmax = min(xs), max(xs)
    z = spec.SOLAR_Z + 0.00012
    zb = z + 0.00008
    s = CELL - CELL_GAP
    c = CELL_CHAMFER

    def fits(cx0, cy0):
        corners = ((cx0, cy0), (cx0 + s, cy0), (cx0 + s, cy0 + s), (cx0, cy0 + s))
        return all(abs(y) <= outline_half_width(outline, x) - 0.002 for x, y in corners)

    # The grid, centred across; along x, the phase that fits the most whole cells.
    ny = int(2 * outline_half_width(outline, (xmin + xmax) / 2) / CELL)
    y_start = -ny * CELL / 2 + CELL_GAP / 2
    nx = int((xmax - xmin) / CELL) + 1
    best = []
    for ph in range(8):
        x_start = xmin + ph * CELL / 8
        got = [(x_start + i * CELL, y_start + j * CELL) for i in range(nx) for j in range(ny)
               if fits(x_start + i * CELL, y_start + j * CELL)]
        if len(got) > len(best):
            best = got
    cells = bmesh.new()
    bars = bmesh.new()
    for cx0, cy0 in best:
        oct_ = [(cx0 + c, cy0), (cx0 + s - c, cy0), (cx0 + s, cy0 + c), (cx0 + s, cy0 + s - c),
                (cx0 + s - c, cy0 + s), (cx0 + c, cy0 + s), (cx0, cy0 + s - c), (cx0, cy0 + c)]
        cells.faces.new([cells.verts.new((x, y, z)) for x, y in oct_])
        for k in range(BUSBARS):
            by = cy0 + s * (k + 1) / (BUSBARS + 1)
            q = [(cx0 + 0.0008, by - BUSBAR_W / 2), (cx0 + s - 0.0008, by - BUSBAR_W / 2),
                 (cx0 + s - 0.0008, by + BUSBAR_W / 2), (cx0 + 0.0008, by + BUSBAR_W / 2)]
            bars.faces.new([bars.verts.new((x, y, zb)) for x, y in q])
    S.finish("RH_solar_cells", cells, m["solar_cell"], parent, coll)
    S.finish("RH_solar_busbars", bars, m["metal"], parent, coll)


# Landing target: a square fiducial (a 7 x 7 grid: black border round 5 x 5 data cells) in a
# white quiet zone, four alignment ticks at the corners. Asymmetric, so it reads as a marker,
# and nothing in it is a logo.
TARGET = ("1111111",
          "1010011",
          "1101101",
          "1001001",
          "1110101",
          "1011001",
          "1111111")
TARGET_CELL = 0.021


def _dock(rig: Rig, coll, m) -> None:
    b = rig.body
    size, cx = spec.DOCK_SIZE, spec.DOCK_X
    floor = spec.SOLAR_Z - spec.DOCK_DEPTH

    def pad_outline(grow: float):
        h = size / 2 - grow
        return [(cx + x, y) for x, y in S.superellipse(h, h, 96, 7.0)]

    _cut(rig.shell, _pocket(pad_outline, floor - 0.004, 0.0045, "RH_cut_dock", coll), b, "dock",
         m["graphite"])
    S.slab("RH_dock_pad", pad_outline(0.0012), floor - 0.004, floor, 0.0015, m["pad"], b, coll,
           segments=3)
    z = floor + 0.0001
    quiet = (len(TARGET) + 2) * TARGET_CELL / 2
    S.finish("RH_dock_quiet", _quad_bm([(cx - quiet, -quiet, cx + quiet, quiet)], z),
             m["print_white"], b, coll)
    n = len(TARGET)
    o = n * TARGET_CELL / 2
    quads = []
    for r, row in enumerate(TARGET):
        for c_, bit in enumerate(row):
            if bit == "1":
                x = cx + o - (r + 1) * TARGET_CELL
                y = -o + c_ * TARGET_CELL
                quads.append((x, y, x + TARGET_CELL, y + TARGET_CELL))
    # Corner ticks: L-shapes just inside the pad's corners.
    t, w, e = 0.032, 0.006, size / 2 - 0.022
    for sx in (1, -1):
        for sy in (1, -1):
            ax, ay = cx + sx * e, sy * e
            quads.append(_rect(ax, ay, ax - sx * t, ay - sy * w))
            quads.append(_rect(ax, ay, ax - sx * w, ay - sy * t))
    S.finish("RH_dock_mark", _quad_bm(quads, z + 0.0001), m["print_black"], b, coll)
    # Two charging rails the drone's legs land on, either side of the target.
    for sy in (1, -1):
        S.rbox(f"RH_dock_rail_{'l' if sy > 0 else 'r'}", (0.15, 0.008, 0.0016), 0.0006, m["metal"],
               b, coll, loc=(cx, sy * (quiet + 0.012), floor + 0.0008))
    rig.dock = S.empty("drone_dock", b, coll, loc=(cx, 0.0, floor), size=0.08)
    rig.dock.empty_display_type = "SINGLE_ARROW"


def _rect(x0, y0, x1, y1):
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _quad_bm(quads, z):
    bm = bmesh.new()
    for x0, y0, x1, y1 in quads:
        bm.faces.new([bm.verts.new(p) for p in ((x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z))])
    return bm


# ---------------------------------------------------------------------------------------------
# Sensors, all in the shell: a smoked band round the nose with the stereo pair and a lidar
# window, side cameras, a flush GNSS cap between the turrets.


def _sensors(rig: Rig, coll, m) -> None:
    b = rig.body
    vis_rings = [_nose_ring(d, z) for d, z in
                 ((0.004, -0.011), (-0.0012, -0.008), (-0.0012, 0.019), (0.006, 0.024))]
    S.finish("RH_visor", S.loft_bm(vis_rings), m["glass"], b, coll)
    # Lidar window: a wide, slightly darker-red slot in the middle of the band.
    lid = [_nose_ring(d, z, 0.2, 24) for d, z in
           ((0.0008, -0.0045), (-0.0022, -0.003), (-0.0022, 0.0125), (0.0008, 0.014))]
    S.finish("RH_lidar_window", S.loft_bm(lid), m["lidar"], b, coll)
    for y in (-0.048, 0.048):
        x = _nose_x(y) - 0.0012
        S.rcyl(f"RH_stereo_ring_{'l' if y > 0 else 'r'}", 0.0085, 0.003, 0.0008, m["metal"], b,
               coll, loc=(x, y, 0.004), axis="x", n=32)
        S.rcyl(f"RH_stereo_lens_{'l' if y > 0 else 'r'}", 0.0062, 0.003, 0.0008, m["glass"], b,
               coll, loc=(x + 0.0012, y, 0.004), axis="x", n=32)
    for y in (-0.092, 0.092):
        x = _nose_x(y) - 0.006
        S.rbox(f"RH_lamp_{'l' if y > 0 else 'r'}", (0.004, 0.024, 0.0045), 0.0012, m["lamp"], b,
               coll, loc=(x, y, 0.005), rot=(0, 0, -math.copysign(0.5, y)))
    for side in (1, -1):
        x = 0.16
        y = outline_half_width(plan(0.0, 112), x) - 0.0006
        S.rcyl(f"RH_sidecam_{'l' if side > 0 else 'r'}", 0.008, 0.004, 0.001, m["glass"], b,
               coll, loc=(x, side * y, 0.012), axis="y", n=32)
    S.ellipsoid("RH_gnss", 0.02, 0.02, 0.006, m["paint_edge"], b, coll,
                loc=(spec.TURRET_X - 0.005, 0.0, shell_z(spec.TURRET_X, 0.0) - 0.001), cut_below=0.0)


def _nose_x(y: float) -> float:
    """Front face of the shell at lateral position y (sensor band height)."""
    lo, hi = 0.0, HL
    for _ in range(40):
        x = (lo + hi) / 2
        if outline_half_width(plan(0.0, 224), x) > abs(y):
            lo = x
        else:
            hi = x
    return lo


# ---------------------------------------------------------------------------------------------
# Rear hopper: an open-topped bin behind the shell, between the rear legs, with a lid flap
# hinged at its back edge that the arm's drop opens.


def _hopper(rig: Rig, coll, m) -> None:
    b = rig.body
    bx, w, d = spec.BIN_X, spec.BIN_W / 2, spec.BIN_D / 2
    wall = 0.007
    top, floor = spec.BIN_TOP, spec.BIN_FLOOR
    front = -HL + 0.045  # tucked under the shell's tail

    def box(x0, x1, hw, r):
        cx, a = (x0 + x1) / 2, (x1 - x0) / 2
        return [(cx + x, y) for x, y in S.superellipse(a, hw, 64, r)]

    rear = bx - d - wall
    rings = [[(x, y, floor - wall) for x, y in box(rear + 0.02, front, w + wall - 0.02, 5.0)],
             [(x, y, top) for x, y in box(rear, front, w + wall, 5.0)]]
    shell = S.finish("RH_hopper", S.loft_bm(rings), m["graphite"], b, coll)
    bev = shell.modifiers.new("bevel", "BEVEL")
    bev.width, bev.segments, bev.limit_method = 0.003, 3, "ANGLE"
    bev.angle_limit = math.radians(30)
    bev.harden_normals = True
    cav = [[(x, y, floor) for x, y in box(bx - d + 0.022, bx + d, w - 0.022, 6.0)]]
    cav.append([(x, y, top + 0.05) for x, y in box(bx - d, bx + d, w, 6.0)])
    _cut(shell, _cutter("RH_cut_hopper", S.loft_bm(cav), coll), b, "cavity", m["graphite"])
    shell.modifiers.move(shell.modifiers.find("cavity"), 0)
    # A graphite rim round the mouth.
    rim_o = box(bx - d - 0.004, bx + d + 0.004, w + 0.004, 6.0)
    rim_i = box(bx - d + 0.0005, bx + d - 0.0005, w - 0.0005, 6.0)
    S.finish("RH_hopper_rim", ring_bm(rim_o, rim_i, top - 0.002, top + 0.003), m["anodised"], b,
             coll)
    # The lid: hinged along the back edge; closed it lies over the mouth.
    hinge = S.empty("RH_bin_lid", b, coll, loc=(bx - d - 0.004, 0.0, top + 0.003))
    lid = box(0.0, 2 * d + 0.008, w + 0.004, 6.0)
    S.slab("RH_bin_lid_plate", lid, 0.0, 0.005, 0.002, m["paint"], hinge, coll)
    S.rcyl("RH_bin_hinge", 0.0045, 2 * w - 0.02, 0.001, m["graphite"], hinge, coll,
           loc=(0.0, 0.0, 0.0015), axis="y")
    rig.bin_lid = hinge
    rig.bin_mouth = S.empty("bin_mouth", b, coll, loc=(bx, 0.0, top), size=0.05)
    rig.bin_mouth.empty_display_type = "SINGLE_ARROW"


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




def _arm(rig: Rig, k: int, coll, m) -> Arm:
    """Arm k (0 left, 1 right): a low turret on the nose shoulder, upper arm, forearm offset
    outboard beside it (so it folds flat), wrist and a two-finger gripper."""
    b = rig.body
    side = spec.SIDES[k]
    sn = "l" if side > 0 else "r"
    n = f"RH_arm_{sn}"
    tx, ty, tz = spec.turret(k)
    z0 = shell_z(tx, ty)
    off = spec.arm_off(k)
    # Low graphite pedestal on the nose shoulder, a hairline of the accent where it turns.
    S.rcyl(f"{n}_turret_base", 0.04, tz - z0 + 0.014, 0.006, m["graphite"], b, coll,
           loc=(tx, ty, (tz + z0 - 0.014) / 2))
    S.rcyl(f"{n}_turret_accent", 0.0405, 0.002, 0.0006, m["accent"], b, coll,
           loc=(tx, ty, tz - 0.001))
    yaw = S.empty(f"{n}_yaw", b, coll, loc=(tx, ty, tz))
    sh = spec.SHOULDER_UP
    S.rbox(f"{n}_turret", (0.062, 0.05, sh + 0.012), 0.02, m["paint"], yaw, coll,
           loc=(0.0, 0, (sh + 0.012) / 2 - 0.002), top=(0.86, 0.9))
    S.rcyl(f"{n}_shoulder_act", 0.026, 0.07, 0.006, m["anodised"], yaw, coll, loc=(0, 0, sh),
           axis="y")
    for s in (1, -1):
        _cap(f"{n}_shoulder_cap{s}", 0.014, s * 0.037, yaw, coll, m, z=sh)
    shoulder = S.empty(f"{n}_shoulder", yaw, coll, loc=(0, 0, sh))
    S.limb(f"{n}_upper", [(-0.03, 0.012, 0.012, 0), (-0.022, 0.024, 0.026, 0),
                          (0.0, 0.028, 0.029, 0), (0.06, 0.022, 0.024, 0.002),
                          (spec.L1 - 0.05, 0.016, 0.018, 0.001), (spec.L1 - 0.012, 0.019, 0.02, 0),
                          (spec.L1 + 0.004, 0.01, 0.011, 0)], m["paint"], shoulder, coll)
    # The elbow drive bridges the upper arm and the forearm, which runs beside it.
    elbow = S.empty(f"{n}_elbow", shoulder, coll, loc=(spec.L1, off, 0))
    ey = -off / 2
    S.rcyl(f"{n}_elbow_act", 0.019, abs(off) + 0.03, 0.005, m["anodised"], elbow, coll,
           loc=(0, ey, 0), axis="y")
    for s in (1, -1):
        _cap(f"{n}_elbow_cap{s}", 0.012, ey + s * (abs(off) / 2 + 0.0155), elbow, coll, m)
    S.limb(f"{n}_forearm", [(-0.026, 0.01, 0.01, 0), (-0.018, 0.021, 0.021, 0),
                            (0.0, 0.024, 0.023, 0), (0.06, 0.018, 0.019, 0),
                            (spec.L2 - 0.06, 0.013, 0.014, 0), (spec.L2 - 0.02, 0.015, 0.016, 0),
                            (spec.L2 - 0.006, 0.009, 0.01, 0)], m["paint"], elbow, coll)
    wrist = S.empty(f"{n}_wrist", elbow, coll, loc=(spec.L2, 0, 0))
    S.rcyl(f"{n}_wrist_act", 0.017, 0.04, 0.005, m["anodised"], wrist, coll, axis="y")
    roll = S.empty(f"{n}_roll", wrist, coll)
    # Compact gripper: a graphite wrist pod, a small camera looking down the fingers, a palm
    # and two slim parallel fingers with rubber pads.
    S.limb(f"{n}_pod", [(0.012, 0.012, 0.012, 0), (0.02, 0.017, 0.017, 0),
                        (0.05, 0.017, 0.017, 0), (0.058, 0.012, 0.012, 0)], m["graphite"],
           roll, coll, crease=0.0)
    S.rbox(f"{n}_cam_body", (0.018, 0.016, 0.012), 0.005, m["graphite"], roll, coll,
           loc=(0.042, 0, 0.018))
    S.rcyl(f"{n}_cam_ring", 0.0062, 0.004, 0.001, m["metal"], roll, coll,
           loc=(0.05, 0, 0.0205), axis="x", n=24)
    S.rcyl(f"{n}_cam", 0.0048, 0.003, 0.0008, m["glass"], roll, coll,
           loc=(0.0522, 0, 0.0205), axis="x", n=24)
    S.rbox(f"{n}_palm", (0.03, 0.05, 0.026), 0.009, m["graphite"], roll, coll, loc=(0.068, 0, 0))
    S.rbox(f"{n}_rail", (0.008, 0.058, 0.01), 0.003, m["anodised"], roll, coll, loc=(0.083, 0, 0))
    fingers = []
    for s in (1, -1):
        f = S.empty(f"{n}_finger_{'a' if s > 0 else 'b'}", roll, coll, loc=(0.08, s * 0.02, 0))
        S.rbox(f"{n}_finger_{'a' if s > 0 else 'b'}_body", (0.056, 0.007, 0.016), 0.0032,
               m["paint"], f, coll, loc=(0.028, s * 0.004, 0), top=(1.0, 1.0))
        S.rbox(f"{n}_finger_{'a' if s > 0 else 'b'}_pad", (0.03, 0.003, 0.013), 0.0012,
               m["rubber"], f, coll, loc=(0.04, -s * 0.0002, 0))
        fingers.append(f)
    grasp = S.empty(f"RH_grasp_{sn}", roll, coll, loc=(spec.GRASP, 0, 0), size=0.02)
    return Arm(side=side, yaw=yaw, shoulder=shoulder, elbow=elbow, wrist=wrist, roll=roll,
               fingers=fingers, grasp=grasp)
