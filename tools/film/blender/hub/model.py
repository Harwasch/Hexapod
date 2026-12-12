"""The Hub, procedurally: an ISO 20 ft box (or a 16 ft trailer box) fitted out as the fleet's base.

    root = build_hub(scene, location, heading, variant="container", deployed=1.0)

Every object is parented under one Empty `root` in the hub frame (spec.py): x toward the doors,
y left, z up, origin on the ground under the box. `deployed` 0..1 runs the setup sequence
(spec.STAGES): doors, ramp, wings, mast, dish. `cut` takes off the roof, the -y wall above
0.6 m and the -y wing for a look into the bays. `fleet` docks robots in the bays, parks the
the carrier outside under the -y wing on charge and the drone on its pad (layout.py); `site` adds the perimeter,
the e-stop post, the operator shelf, the outdoor charge mat and the swap cabinet.
"""

from __future__ import annotations

import math

import bmesh
import bpy
from mathutils import Vector

from . import layout
from . import materials as HM
from . import spec as S

# ---------------------------------------------------------------------------------------------
# Shapes


class Kit:
    """Builds meshes under one parent into one collection."""

    def __init__(self, coll, root, mats):
        self.coll, self.root, self.m = coll, root, mats
        self.n = 0

    def _name(self, name):
        self.n += 1
        return f"hub_{name}_{self.n:03d}"

    def obj(self, name, bm, mat, parent=None, loc=(0, 0, 0), rot=None, bevel=0.0, smooth=False):
        me = bpy.data.meshes.new(self._name(name))
        bm.normal_update()
        bm.to_mesh(me)
        bm.free()
        if smooth:
            for p in me.polygons:
                p.use_smooth = True
        if isinstance(mat, list):
            for x in mat:
                me.materials.append(self.m[x])
        elif mat is not None:
            me.materials.append(self.m[mat])
        ob = bpy.data.objects.new(me.name, me)
        ob.location = loc
        if rot is not None:
            ob.rotation_euler = rot
        if bevel > 0:
            mod = ob.modifiers.new("bevel", "BEVEL")
            mod.width = bevel
            mod.segments = 2
            mod.limit_method = "ANGLE"
            mod.harden_normals = True
            for p in me.polygons:
                p.use_smooth = True
        self.coll.objects.link(ob)
        ob.parent = parent or self.root
        return ob

    def box(self, name, size, loc, mat, parent=None, rot=None, bevel=0.0):
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=size, verts=bm.verts)
        _box_uv(bm)
        return self.obj(name, bm, mat, parent, loc, rot, bevel)

    def cyl(self, name, r, h, loc, mat, parent=None, rot=None, n=24, r_top=None):
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, segments=n, radius1=r,
                              radius2=r if r_top is None else r_top, depth=h)
        return self.obj(name, bm, mat, parent, loc, rot, smooth=True)

    def rod(self, name, a, b, r, mat, parent=None, n=12):
        a, b = Vector(a), Vector(b)
        d = b - a
        ob = self.cyl(name, r, d.length, (a + b) / 2, mat, parent, n=n)
        ob.rotation_mode = "QUATERNION"
        ob.rotation_quaternion = d.to_track_quat("Z", "Y")
        return ob

    def empty(self, name, loc=(0, 0, 0), parent=None, rot=None):
        e = bpy.data.objects.new(self._name(name), None)
        e.empty_display_size = 0.2
        e.location = loc
        if rot is not None:
            e.rotation_euler = rot
        self.coll.objects.link(e)
        e.parent = parent or self.root
        return e


def _box_uv(bm):
    """0..1 UVs per face (the panel's cell grid reads them)."""
    uv = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for lp, (u, v) in zip(f.loops, ((0, 0), (1, 0), (1, 1), (0, 1)), strict=False):
            lp[uv].uv = (u, v)


def corrugated(name, kit, length, height, axis, at, normal_sign, mat, parent=None):
    """A trapezoid-corrugated wall panel: `length` along `axis` ("x" or "y"), `height` in z,
    corrugations proud of the plane by CORRUGATION_DEPTH toward `normal_sign`."""
    p, d = S.CORRUGATION_PITCH, S.CORRUGATION_DEPTH
    n = max(1, int(length // p))
    us, ws = [], []
    for k in range(n):
        u0 = -length / 2 + k * p
        for f, w in ((0.0, 0), (0.18, 0), (0.32, 1), (0.68, 1), (0.82, 0)):
            us.append(u0 + f * p)
            ws.append(w * d)
    us.append(length / 2)
    ws.append(0.0)
    bm = bmesh.new()
    rows = []
    for z in (-height / 2, height / 2):
        row = []
        for u, w in zip(us, ws, strict=True):
            off = normal_sign * w
            co = (u, off, z) if axis == "x" else (off, u, z)
            row.append(bm.verts.new(co))
        rows.append(row)
    for i in range(len(us) - 1):
        f = bm.faces.new((rows[0][i], rows[0][i + 1], rows[1][i + 1], rows[1][i]))
        f.smooth = False
    sol = bmesh.ops.extrude_face_region(bm, geom=bm.faces[:])
    vs = [g for g in sol["geom"] if isinstance(g, bmesh.types.BMVert)]
    t = -normal_sign * 0.008
    bmesh.ops.translate(bm, vec=(0, t, 0) if axis == "x" else (t, 0, 0), verts=vs)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return kit.obj(name, bm, mat, parent, at)


# ---------------------------------------------------------------------------------------------
# The box


def _box_shell(kit: Kit, v: S.Variant, cut: bool) -> None:
    L, W, H, z0 = v.L, v.W, v.H, v.base
    zc = z0 + H / 2
    rail = 0.11  # top and bottom side rails
    # Floor and its bottom cross members; the roof.
    kit.box("floor_deck", (L - 0.02, W - 0.02, v.floor - z0), (0, 0, (z0 + v.floor) / 2), "graphite")
    if not cut:
        kit.box("roof", (L - 0.02, W - 0.02, 0.05), (0, 0, v.top - 0.025), "box", bevel=0.006)
        # Weathering: the roof is welded from pressed panels; their seams and shallow bows show.
        for k in range(1, int(L / S.ROOF_PANEL)):
            x = -L / 2 + k * S.ROOF_PANEL
            kit.box("roof_seam", (0.03, W - 0.12, 0.008), (x, 0, v.top + 0.003), "box_edge")
    # Side walls (corrugated), rails, corner posts.
    hw = H - 2 * rail
    for s in (1, -1):
        if cut and s < 0:
            kit.box("cut_wall", (L - 0.3, 0.04, 0.6), (0, -W / 2 + 0.02, v.floor + 0.3), "box")
            continue
        corrugated("side_wall", kit, L - 0.3, hw, "x", (0, s * (W / 2 - 0.03), zc), s, "box")
        kit.box("top_rail", (L, 0.07, rail), (0, s * (W / 2 - 0.035), v.top - rail / 2), "box", bevel=0.005)
    for s in (1, -1):
        kit.box("bottom_rail", (L, 0.08, rail + 0.04), (0, s * (W / 2 - 0.04), z0 + rail / 2), "box_edge", bevel=0.005)
    corrugated("front_wall", kit, W - 0.3, hw, "y", (-L / 2 + 0.03, 0, zc), -1, "box")
    kit.box("front_top", (0.07, W, rail), (-L / 2 + 0.035, 0, v.top - rail / 2), "box", bevel=0.005)
    kit.box("front_bottom", (0.08, W, rail), (-L / 2 + 0.04, 0, z0 + rail / 2), "box_edge", bevel=0.005)
    # Door-end frame: header, sill, posts.
    kit.box("door_header", (0.1, W, 0.2), (L / 2 - 0.05, 0, v.top - 0.1), "box", bevel=0.005)
    kit.box("door_sill", (0.1, W, v.floor - z0 + 0.02), (L / 2 - 0.05, 0, (z0 + v.floor) / 2), "box_edge")
    for x in (L / 2 - 0.08, -L / 2 + 0.08):
        for s in (1, -1):
            if cut and s < 0 and x > 0:
                continue
            kit.box("corner_post", (0.16, 0.16, H - 0.1), (x, s * (W / 2 - 0.08), zc), "box_edge", bevel=0.01)
    cx, cy, cz = S.CORNER
    for x in (L / 2 - cx / 2, -L / 2 + cx / 2):
        for y in (W / 2 - cy / 2, -W / 2 + cy / 2):
            for z in (z0 + cz / 2, v.top - cz / 2):
                if cut and z > zc:
                    continue
                kit.box("corner_casting", (cx + 0.004, cy + 0.004, cz), (x, y, z), "graphite", bevel=0.008)
    # Interior lining: the box is lined and insulated, so the walls inside read flat.
    if not cut:
        kit.box("lining_ceiling", (v.inner_L, v.inner_W, 0.02), (0, 0, v.top - 0.07), "paint_edge")


def _footing(kit: Kit, v: S.Variant, name: str) -> None:
    if name == "trailer":
        _chassis(kit, v)
        return
    # Timber cribs under the four bottom corner castings: two crossed layers of 75 mm sleepers.
    cw, _ = S.CRIB
    for x in (v.L / 2 - 0.12, -v.L / 2 + 0.12):
        for y in (v.W / 2 - 0.12, -v.W / 2 + 0.12):
            for k in range(2):
                for j in (-1, 1):
                    off = j * cw * 0.25
                    loc = (x + (off if k else 0), y + (0 if k else off), 0.0375 + k * 0.075)
                    kit.box("crib", (cw, cw * 0.45, 0.075), loc, "timber", rot=(0, 0, math.pi / 2 * k),
                            bevel=0.004)


def _chassis(kit: Kit, v: S.Variant) -> None:
    z = v.base
    for y in (-0.5, 0.5):
        kit.box("frame_rail", (v.L - 0.1, 0.1, 0.18), (0, y, z - 0.09), "graphite")
    for x in (0.4, 1.3):
        for s in (1, -1):
            kit.cyl("tyre", 0.36, 0.22, (x - 0.85, s * 0.95, 0.36), "rubber", rot=(math.pi / 2, 0, 0), n=28)
            kit.cyl("rim", 0.2, 0.23, (x - 0.85, s * 0.95, 0.36), "metal", rot=(math.pi / 2, 0, 0), n=20)
    for s in (1, -1):
        kit.box("fender", (1.75, 0.3, 0.02), (-0, s * 0.95, 0.78), "graphite")
    hitch = (-v.L / 2 - 1.4, 0, 0.5)
    for y in (-0.5, 0.5):
        kit.rod("tongue", (-v.L / 2 + 0.1, y, z - 0.1), hitch, 0.05, "graphite")
    for x in (-v.L / 2 + 0.3, v.L / 2 - 0.3):
        for s in (1, -1):
            kit.rod("jack", (x, s * (v.W / 2 - 0.1), z - 0.05), (x, s * (v.W / 2 - 0.1), 0.04), 0.04, "graphite")
            kit.cyl("jack_foot", 0.12, 0.03, (x, s * (v.W / 2 - 0.1), 0.015), "graphite")


def _doors(kit: Kit, v: S.Variant, u: float, cut: bool) -> None:
    th = math.radians(S.DOOR_OPEN_DEG * u)
    for s in (1, -1):
        if cut and s < 0:
            continue
        hinge = kit.empty("door_hinge", (v.L / 2 + 0.03, s * (v.W / 2 + 0.03), 0), rot=(0, 0, s * th))
        leaf = S.DOOR_LEAF
        h = v.H - 0.06
        corrugated("door_leaf", kit, leaf - 0.06, h - 0.2, "y", (0.0, -s * leaf / 2, v.base + v.H / 2), 1, "box", hinge)
        kit.box("door_frame", (0.05, leaf, 0.1), (0, -s * leaf / 2, v.base + 0.08), "box_edge", hinge)
        kit.box("door_frame", (0.05, leaf, 0.1), (0, -s * leaf / 2, v.top - 0.08), "box_edge", hinge)
        for z in (0.35, 0.95, 1.6, 2.2):  # four hinge knuckles per leaf, on the outer edge
            kit.cyl("door_knuckle", 0.028, 0.14, (0.03, -s * 0.02, v.base + z * v.H / 2.59), "graphite", hinge, n=12)
            kit.box("hinge_strap", (0.012, 0.22, 0.06), (0.035, -s * 0.13, v.base + z * v.H / 2.59), "graphite", hinge)
        for f in (0.3, 0.75):
            y = -s * leaf * f
            kit.rod("lock_rod", (0.05, y, v.base + 0.05), (0.05, y, v.top - 0.05), 0.013, "galv", hinge, n=8)
            kit.box("lock_handle", (0.03, 0.04, 0.3), (0.06, y + s * 0.05, v.base + 1.1), "galv", hinge)


def _ramp(kit: Kit, v: S.Variant, u: float) -> None:
    deployed = math.radians(S.ramp_angle(v))
    pitch = -math.pi / 2 + (math.pi / 2 + deployed) * u
    piv = kit.empty("ramp_hinge", (v.L / 2 - 0.12, S.lane_centre(v), v.floor), rot=(0, pitch, 0))
    n = v.ramp
    kit.box("ramp_deck", (n, S.RAMP_W, S.RAMP_T), (n / 2, 0, -S.RAMP_T / 2), "galv", piv, bevel=0.004)
    for s in (1, -1):
        kit.box("ramp_side", (n, 0.04, 0.09), (n / 2, s * (S.RAMP_W / 2 - 0.02), 0.0), "graphite", piv)
        # The hub's one orange accent: the ramp's edge lips, so the edge reads at dusk.
        kit.box("ramp_lip", (n - 0.1, 0.03, 0.012), (n / 2, s * (S.RAMP_W / 2 - 0.06), 0.006), "accent", piv)
    for k in range(int(n / 0.25)):
        kit.box("ramp_cleat", (0.025, S.RAMP_W - 0.16, 0.012), (0.15 + k * 0.25, 0, 0.006), "graphite", piv)


# ---------------------------------------------------------------------------------------------
# Solar wings, mast, dish, roof pad


def _wings(kit: Kit, v: S.Variant, u: float, cut: bool) -> None:
    length, depth = S.wing_size(v)
    x0, x1 = S.wing_x(v)
    xc = (x0 + x1) / 2
    a = S.wing_angle(u)
    for s in (1, -1):
        if cut and s < 0:
            continue
        hy, hz = S.wing_hinge(v, s)
        piv = kit.empty("wing_hinge", (xc, hy, hz), rot=(-s * a, 0, 0))
        # Pivot-local: the wing reaches -s*y (inward when stowed); the glass faces local -z.
        kit.box("wing_frame", (length, depth, S.WING_T - S.PANEL_T), (0, -s * depth / 2, (S.PANEL_T) / 2),
                "graphite", piv, bevel=0.004)
        for r in range(S.WING_ROWS):
            for c in range(v.cols):
                px = -length / 2 + 0.04 + S.PANEL[0] * (c + 0.5)
                py = -s * (0.03 + S.PANEL[1] * (r + 0.5))
                # Module: anodised frame rim on the wing frame, the glass just proud of it.
                kit.box("panel_frame", (S.PANEL[0] - 0.01, S.PANEL[1] - 0.01, S.PANEL_T),
                        (px, py, -S.WING_T / 2 + S.PANEL_T / 2 + 0.003), "anodised", piv)
                kit.box("panel", (S.PANEL[0] - 0.045, S.PANEL[1] - 0.045, 0.004),
                        (px, py, -S.WING_T / 2 + 0.0), "panel", piv)
        # Hinge knuckles; a work-light bar under the outer edge (on the frame's back).
        for f in (-0.4, 0.0, 0.4):
            kit.cyl("wing_knuckle", 0.025, 0.18, (f * length, 0, 0), "galv", piv, rot=(0, math.pi / 2, 0), n=10)
        kit.box("wing_led", (length * 0.6, 0.04, 0.012), (0, -s * (depth - 0.08), S.WING_T / 2 + 0.006), "led_dim", piv)
        if u > 0.97:
            # Two telescoping struts from the side wall up to the frame, clear of the folded doors.
            # Two telescoping struts from the side wall up to the frame: at the wing's front end and
            # just ahead of the parked carrier's nose, so neither crosses the carrier (spec.strut_xs).
            (wy, wz), (ty, tz) = S.strut_line(v, s)
            for xs in S.strut_xs(v):
                wall = (xs, wy, wz)
                kit.rod("wing_strut", wall, (xs, ty, tz), 0.022, "metal")
                kit.box("strut_foot", (0.08, 0.03, 0.08), wall, "graphite")


def _mast(kit: Kit, v: S.Variant, u: float) -> None:
    mx, my = S.mast_at(v)
    z0 = v.base + 0.4
    top = v.top + S.MAST_STOWED + (S.MAST_DEPLOYED - S.MAST_STOWED) * u
    for z in (v.base + 0.5, v.top - 0.4):
        kit.box("mast_clamp", (0.14, 0.12, 0.08), (mx + 0.04, my, z), "graphite")
    span = top - z0
    seg = span / 3 + 0.15 * u
    for k, r in enumerate(S.MAST_SECTIONS):
        a = z0 + k * (span - seg) / 2
        kit.cyl("mast", r, seg, (mx, my, a + seg / 2), "metal", n=16)
        kit.cyl("mast_collar", r + 0.008, 0.05, (mx, my, a + seg - 0.02), "graphite", n=16)
    # Head: a cross-arm with two whips, a sector panel and two flood heads; the weather sensors.
    kit.box("mast_arm", (0.04, 0.7, 0.04), (mx, my, top - 0.08), "graphite")
    for dy in (-0.32, 0.32):
        kit.rod("whip", (mx, my + dy, top - 0.06), (mx, my + dy, top + 0.55), 0.008, "graphite", n=6)
    kit.box("sector_panel", (0.06, 0.16, 0.4), (mx + 0.08, my, top - 0.4), "dish", bevel=0.01)
    for dy in (-0.12, 0.12):
        kit.box("flood", (0.1, 0.16, 0.08), (mx + 0.1, my + dy, top - 0.75), "graphite", rot=(0, 0.5, 0), bevel=0.01)
        kit.box("flood_lens", (0.01, 0.14, 0.06), (mx + 0.15, my + dy, top - 0.78), "led_dim", rot=(0, 0.5, 0))
    kit.cyl("wx_post", 0.015, 0.3, (mx, my, top + 0.15), "graphite", n=8)
    kit.cyl("anemometer", 0.05, 0.08, (mx, my, top + 0.34), "dish", n=16)
    kit.cyl("anemometer_cap", 0.055, 0.015, (mx, my, top + 0.39), "dish", n=16)
    for k in range(5):  # louvred radiation shield on a side arm
        kit.cyl("rad_shield", 0.06, 0.012, (mx, my - 0.42, top - 0.35 + k * 0.025), "dish", n=16)
    kit.box("wx_arm", (0.02, 0.4, 0.02), (mx, my - 0.22, top - 0.3), "graphite")


def _dish(kit: Kit, v: S.Variant, u: float) -> None:
    dx, dy = S.dish_at(v)
    kit.cyl("dish_post", 0.025, 0.28, (dx, dy, v.top + 0.14), "dish", n=12)
    tilt = math.radians(S.DISH_TILT_DEG * u)
    piv = kit.empty("dish_tilt", (dx, dy, v.top + 0.3), rot=(0, tilt, 0))
    kit.box("dish", (S.DISH[1], S.DISH[0], 0.035), (0, 0, 0.02), "dish", piv, bevel=0.012)


def _roof_pad(kit: Kit, v: S.Variant) -> None:
    """The drone's pad: a grey rubber square with the robot dock's printed ring and two
    charge strips the skids sit on (drone/spec.py SKID_Y)."""
    px, py = S.pad_centre(v)
    z = v.top
    kit.box("pad", (S.PAD, S.PAD, 0.012), (px, py, z + 0.006), "pad", bevel=0.003)
    bm = bmesh.new()
    for r0, r1, mat in ((0.36, 0.40, 0), (0.2, 0.235, 1)):
        ring = bmesh.ops.create_circle(bm, segments=48, radius=r1)["verts"]
        inner = bmesh.ops.create_circle(bm, segments=48, radius=r0)["verts"]
        for i in range(48):
            f = bm.faces.new((inner[i], inner[(i + 1) % 48], ring[(i + 1) % 48], ring[i]))
            f.material_index = mat
    kit.obj("pad_print", bm, ["print_white", "print_black"], loc=(px, py, z + 0.0125))
    for s in (1, -1):
        kit.box("pad_rail", (0.3, 0.025, 0.004), (px, py + s * S.DRONE.SKID_Y, z + 0.014), "metal")


def _ladder(kit: Kit, v: S.Variant) -> None:
    x = -v.L / 2 - 0.06
    for y in (v.W / 2 - 0.75, v.W / 2 - 0.35):
        kit.rod("ladder_rail", (x, y, 0.05), (x, y, v.top + 0.9), 0.018, "galv", n=8)
    for z in [0.35 + 0.3 * k for k in range(int((v.top - 0.2) / 0.3))]:
        kit.rod("ladder_rung", (x, v.W / 2 - 0.75, z), (x, v.W / 2 - 0.35, z), 0.014, "galv", n=8)


# ---------------------------------------------------------------------------------------------
# Inside


def _interior(kit: Kit, v: S.Variant, cut: bool) -> None:
    i = S.interior(v)
    x0, x1, yi = i["x0"], i["x1"], i["yi"]
    f = v.floor
    ceil = v.top - 0.08
    la, lb = S.lane(v)
    kit.box("lane_floor", (x1 - x0, lb - la, 0.006), ((x0 + x1) / 2, (la + lb) / 2, f + 0.003), "floor")
    kit.box("kerb", (x1 - x0 - S.POWER_RACK_D, 0.06, 0.03),
            ((x0 + S.POWER_RACK_D + x1) / 2, lb + 0.03, f + 0.015), "graphite")
    # Power rack: battery cabinet (six LFP modules), inverter/charger and compute, across the end.
    rx = x0 + S.POWER_RACK_D / 2
    for k, (y0, y1, name) in enumerate(((-yi, -yi + 0.95, "battery"), (-yi + 0.97, 0.3, "inverter"),
                                         (0.32, yi, "compute"))):
        kit.box(f"cab_{name}", (S.POWER_RACK_D - 0.04, y1 - y0 - 0.02, ceil - f - 0.05),
                (rx, (y0 + y1) / 2, (f + ceil) / 2 - 0.02), "graphite", bevel=0.006)
        face = x0 + S.POWER_RACK_D - 0.01
        for j in range(6 if name == "battery" else 3):
            z = f + 0.25 + j * 0.3
            if z > ceil - 0.2:
                break
            kit.box("cab_seam", (0.004, y1 - y0 - 0.1, 0.006), (face + 0.002, (y0 + y1) / 2, z), "anodised")
            kit.box("cab_led", (0.004, 0.012, 0.012), (face + 0.003, y0 + 0.08, z + 0.05), "status")
        kit.box("cab_vent", (0.004, (y1 - y0) * 0.6, 0.12), (face + 0.002, (y0 + y1) / 2, ceil - 0.2), "anodised")
    # Parts wall on the -y side of the aisle, above a walking robot's height: spare packs charging,
    # bins of spare feet, legs and grippers.
    # It hangs on the -y wall, so the cutaway takes it off with the wall.
    wy = -yi + S.PARTS_WALL_D / 2
    px0, px1 = x0 + S.POWER_RACK_D + 0.1, x1 - 0.3
    for xe in () if cut else (px0, (px0 + px1) / 2, px1):
        kit.box("wall_upright", (0.04, 0.03, ceil - f - S.AISLE_CLEAR_H + 0.1),
                (xe, -yi + 0.03, f + (S.AISLE_CLEAR_H - 0.1 + ceil - f) / 2), "graphite")
    for k, zl in enumerate(() if cut else S.WALL_SHELF_Z):
        kit.box("wall_shelf", (px1 - px0, S.PARTS_WALL_D, 0.025), ((px0 + px1) / 2, wy, f + zl), "anodised")
        n = int((px1 - px0) // 0.3)
        for j in range(n):
            bx = px0 + 0.15 + j * 0.3
            if k == 0:
                kit.box("wall_pack", S.PACK, (bx, wy + 0.02, f + zl + 0.0125 + S.PACK[2] / 2), "graphite",
                        bevel=0.008)
            elif (j + k) % 3:
                kit.box("wall_bin", (0.26, S.PARTS_WALL_D - 0.04, 0.2), (bx, wy, f + zl + 0.11), "tote", bevel=0.01)
    # Robot bays along +y: belly plates, uprights between bays, shelves above with swap packs.
    bays = S.bays(v)
    ys0, ys1 = lb + 0.04, yi - 0.02
    yc, d = (ys0 + ys1) / 2, ys1 - ys0
    edges = [b[0] - S.BAY_PITCH / 2 for b in bays] + [bays[-1][0] + S.BAY_PITCH / 2]
    for xe in edges:
        for y in (ys0 + 0.02, ys1 - 0.02):
            kit.box("upright", (0.04, 0.04, ceil - f), (xe, y, (f + ceil) / 2), "graphite")
    span = edges[-1] - edges[0]
    xm = (edges[0] + edges[-1]) / 2
    for zl in S.SHELF_LEVELS:
        kit.box("shelf", (span, d, 0.025), (xm, yc, f + zl), "anodised")
        kit.box("shelf_lip", (span, 0.03, 0.05), (xm, ys0 + 0.015, f + zl + 0.02), "graphite")
    for k, (bx, by) in enumerate(bays):
        kit.box("bay_plate", (S.CHARGE_PAD[1], S.CHARGE_PAD[0], 0.03), (bx, by - 0.02, f + 0.015), "anodised",
                bevel=0.005)
        kit.box("bay_contacts", (0.06, 0.2, 0.004), (bx, by - 0.02, f + 0.032), "metal")
        kit.box("bay_led", (0.08, 0.004, 0.012), (bx, ys0 + 0.003, f + S.SHELF_LEVELS[0] - 0.04), "status")
        for j in range(S.PACKS_PER_BAY):
            px = bx + (j - 0.5) * 0.42
            kit.box("swap_pack", S.PACK, (px, yc + 0.1, f + S.SHELF_LEVELS[0] + 0.0125 + S.PACK[2] / 2),
                    "graphite", bevel=0.01)
            kit.box("pack_handle", (0.16, 0.03, 0.015), (px, yc + 0.1, f + S.SHELF_LEVELS[0] + S.PACK[2] + 0.02),
                    "rubber")
        for j in range(2):  # totes: tools, seed, flagging
            kit.box("tote", (0.4, d - 0.25, 0.3), (bx + (j - 0.5) * 0.46, yc + 0.05, f + S.SHELF_LEVELS[1] + 0.165),
                    "tote", bevel=0.01)
            if S.SHELF_LEVELS[2] + 0.35 < ceil - f:
                kit.box("tote", (0.4, d - 0.25, 0.25),
                        (bx + (j - 0.5) * 0.46, yc + 0.05, f + S.SHELF_LEVELS[2] + 0.14), "tote", bevel=0.01)
    # Ceiling light strips over the lane and the bays.
    for y in ((la + lb) / 2, yc - 0.2):
        kit.box("ceiling_led", (x1 - x0 - 1.2, 0.05, 0.015), ((x0 + x1) / 2 + 0.3, y, ceil - 0.01), "led")
    if not cut:
        light = bpy.data.lights.new("hub_interior", "AREA")
        light.shape = "RECTANGLE"
        light.size, light.size_y = x1 - x0 - 1.0, 1.4
        light.energy = 160.0
        light.color = (1.0, 0.92, 0.82)
        ob = bpy.data.objects.new("hub_interior_light", light)
        kit.coll.objects.link(ob)
        ob.parent = kit.root
        ob.location = ((x0 + x1) / 2, 0, ceil - 0.05)


# ---------------------------------------------------------------------------------------------
# Outside, deployed


def _site(kit: Kit, v: S.Variant) -> None:
    # Perimeter: white stakes with a grey rope, open in front of the ramp.
    pw, ph = S.PERIMETER
    cx, cy = S.PERIMETER_OFFSET
    corners = [(cx - pw / 2, cy - ph / 2), (cx + pw / 2, cy - ph / 2), (cx + pw / 2, cy + ph / 2),
               (cx - pw / 2, cy + ph / 2)]
    gate_y = (S.lane_centre(v) - 2.0, S.lane_centre(v) + 2.0)
    pts = []
    for k in range(4):
        a, b = Vector((*corners[k], 0)), Vector((*corners[(k + 1) % 4], 0))
        n = max(1, round((b - a).length / S.STAKE_SPACING))
        for j in range(n):
            pts.append((a.lerp(b, j / n), k))
    prev = None
    for p, side in pts:
        gap = side == 1 and gate_y[0] < p.y < gate_y[1]
        if not gap:
            kit.rod("stake", (p.x, p.y, -0.15), (p.x, p.y, 1.05), 0.012, "stake", n=6)
            kit.cyl("stake_band", 0.0135, 0.08, (p.x, p.y, 0.95), "graphite", n=6)
        if prev is not None and not gap and not prev[1]:
            kit.rod("rope", (prev[0].x, prev[0].y, 0.85), (p.x, p.y, 0.85), 0.004, "rope", n=4)
        prev = (p, gap)
    if prev is not None and not prev[1]:
        a = pts[0][0]
        kit.rod("rope", (prev[0].x, prev[0].y, 0.85), (a.x, a.y, 0.85), 0.004, "rope", n=4)
    # E-stop post at the ramp foot: graphite post, yellow housing, red mushroom (ISO 13850).
    ex, ey = S.estop_at(v)
    kit.box("estop_post", (0.08, 0.08, S.ESTOP_H), (ex, ey, S.ESTOP_H / 2 - 0.1), "graphite", bevel=0.006)
    kit.box("estop_box", (0.14, 0.14, 0.14), (ex, ey, S.ESTOP_H - 0.05), "estop_yellow", bevel=0.01)
    kit.cyl("estop_head", 0.04, 0.035, (ex + 0.0, ey, S.ESTOP_H + 0.04), "estop_red", n=20)
    kit.box("estop_base", (0.3, 0.3, 0.06), (ex, ey, 0.03), "graphite")
    # Outside charge coupler for the carrier parked under the -y wing: a pedestal on the wall with a
    # cable reel, its lead looped to the carrier's front module.
    cx_, cy_ = S.coupler_at(v)
    kit.box("coupler_box", (0.42, 0.22, 0.6), (cx_, cy_, 0.75), "graphite", bevel=0.01)
    kit.box("coupler_post", (0.1, 0.1, 0.45), (cx_, cy_, 0.225), "graphite")
    kit.cyl("cable_reel", 0.17, 0.1, (cx_, cy_ - 0.16, 0.72), "anodised", rot=(math.pi / 2, 0, 0), n=24)
    kit.box("coupler_led", (0.06, 0.004, 0.012), (cx_ + 0.1, cy_ - 0.112, 0.95), "status")
    px, py, _ = S.carrier_park(v)
    end = (px - 0.55, py + S.CARRIER.OVERALL_W / 2 - 0.25, 0.62)
    mid = ((cx_ + end[0]) / 2, (cy_ + end[1]) / 2, 0.06)
    kit.rod("carrier_lead", (cx_, cy_ - 0.2, 0.62), mid, 0.012, "rubber", n=6)
    kit.rod("carrier_lead", mid, end, 0.012, "rubber", n=6)
    # Operator shelf on the +y wall, under the wing: fold-down shelf, rugged laptop, stool.
    dx, dy = S.desk_at(v)
    ln, dp, h = S.DESK
    kit.box("desk", (ln, dp, 0.03), (dx, dy, h), "anodised", bevel=0.004)
    for sx in (-1, 1):
        kit.rod("desk_brace", (dx + sx * ln * 0.4, v.W / 2 + 0.02, h - 0.35), (dx + sx * ln * 0.4, dy + dp * 0.35, h),
                0.012, "graphite", n=6)
    lap = kit.empty("laptop", (dx - 0.1, dy + 0.02, h + 0.015), rot=(0, 0, math.pi))
    kit.box("laptop_base", (0.34, 0.25, 0.028), (0, 0, 0.014), "graphite", lap, bevel=0.006)
    for qx in (-1, 1):
        for qy in (-1, 1):
            kit.box("laptop_bumper", (0.04, 0.04, 0.034), (qx * 0.16, qy * 0.115, 0.017), "rubber", lap)
    lid = kit.empty("laptop_hinge", (0, 0.125, 0.028), lap, rot=(math.radians(-20), 0, 0))
    kit.box("laptop_lid", (0.34, 0.018, 0.24), (0, 0.0, 0.12), "graphite", lid, bevel=0.006)
    kit.box("laptop_screen", (0.29, 0.002, 0.19), (0, -0.0095, 0.125), "screen", lid)
    kit.box("case", (0.45, 0.32, 0.18), (dx + 0.38, dy, h + 0.105), "graphite", bevel=0.02)
    kit.cyl("stool", 0.17, 0.03, (dx - 0.1, dy + 0.65, 0.62), "graphite", n=20)
    for k in range(3):
        a = k * 2 * math.pi / 3
        kit.rod("stool_leg", (dx - 0.1, dy + 0.65, 0.6), (dx - 0.1 + 0.24 * math.cos(a), dy + 0.65 + 0.24 * math.sin(a), 0),
                0.012, "metal", n=6)
    # Outdoor charge mat for one robot, its cable in a ground conduit to the box.
    ox, oy = S.out_pad_centre(v)
    kit.box("out_pad", (S.OUT_PAD, S.OUT_PAD, 0.025), (ox, oy, 0.0125), "pad", bevel=0.006)
    kit.box("out_pad_plate", (S.CHARGE_PAD[0], S.CHARGE_PAD[1], 0.03), (ox, oy, 0.03), "anodised", bevel=0.005)
    kit.box("out_pad_contacts", (0.2, 0.06, 0.004), (ox, oy, 0.046), "metal")
    kit.box("conduit", (0.1, oy - S.OUT_PAD / 2 - v.W / 2, 0.04), (ox, (oy - S.OUT_PAD / 2 + v.W / 2) / 2, 0.02),
            "rubber")
    # Swap cabinet beside the mat: four packs charging behind a lid.
    sx, sy = ox + 1.15, oy - 0.1
    kit.box("swap_cabinet", (0.7, 0.5, 0.85), (sx, sy, 0.425), "graphite", bevel=0.012)
    kit.box("swap_lid", (0.72, 0.52, 0.03), (sx, sy, 0.865), "anodised", bevel=0.006)
    for k in range(4):
        kit.box("swap_slot_led", (0.06, 0.004, 0.012), (sx - 0.24 + k * 0.16, sy - 0.252, 0.7), "status")


# ---------------------------------------------------------------------------------------------


def build_hub(scene, location=(0.0, 0.0, 0.0), heading: float = 0.0, variant: str = S.HERO,
              deployed: float = 1.0, cut: bool = False, fleet: bool = True, site: bool = True,
              docked: int | None = None, coll=None, name: str = "Hub") -> bpy.types.Object:
    """Build the Hub into `coll` (a new collection `name` by default) and return its root Empty.

    `docked`: robots parked in the bays (all of them by default, when `fleet`)."""
    v = S.VARIANTS[variant]
    if coll is None:
        coll = bpy.data.collections.new(name)
        scene.collection.children.link(coll)
    root = bpy.data.objects.new(name, None)
    root.empty_display_size = 1.0
    root.location = location
    root.rotation_euler = (0, 0, heading)
    coll.objects.link(root)
    root["hub_variant"] = variant
    root["hub_deployed"] = deployed
    kit = Kit(coll, root, HM.make_all())
    st = S.stages(deployed)
    _footing(kit, v, variant)
    _box_shell(kit, v, cut)
    _doors(kit, v, 1.0 if cut else st["doors"], cut)
    if st["doors"] > 0.6:
        _ramp(kit, v, st["ramp"])
    else:
        _ramp(kit, v, 0.0)
    _interior(kit, v, cut)
    if not cut:
        _roof_pad(kit, v)
        _dish(kit, v, st["dish"])
    _wings(kit, v, st["wings"], cut)
    _mast(kit, v, st["mast"])
    _ladder(kit, v)
    if site and deployed >= 0.99:
        _site(kit, v)
    if fleet:
        n = len(S.bays(v)) if docked is None else docked
        layout.dock_robots(coll, root, v, n)
        if deployed >= 0.99 and not cut:  # the cutaway looks in from the carrier's side
            layout.carrier(scene, root, v)
            layout.drone_on_pad(coll, root, v)
    return root
