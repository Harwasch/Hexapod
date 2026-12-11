"""The overwatch drone's model: carbon frame, warm-white canopy, props, skids, gimbal, nav lights.

Procedural, in the robot's product-design idiom (low cages, live round bevels, hardened
normals). Every part hangs under one root empty whose origin is between the skid soles.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

import bmesh
import bpy
import numpy as np
from mathutils import Vector

from . import spec

# (base colour sRGB hex, roughness, metallic, coat) -- paint is the robot's warm white.
FINISH = {
    "paint": ("#e4ddd0", 0.45, 0.0, 0.12),
    "graphite": ("#26292d", 0.42, 0.3, 0.0),
    "anodised": ("#1b1e22", 0.36, 0.75, 0.0),
    "metal": ("#a9adb2", 0.3, 1.0, 0.0),
    "rubber": ("#151516", 0.82, 0.0, 0.0),
    "prop": ("#1c1e21", 0.38, 0.0, 0.0),
    "glass": ("#040506", 0.04, 0.0, 1.0),
}
LEDS = {
    "red": (1.0, 0.04, 0.02),
    "green": (0.05, 1.0, 0.12),
    "white": (1.0, 0.92, 0.82),
}


@dataclass
class Drone:
    root: bpy.types.Object
    props: list[bpy.types.Object] = field(default_factory=list)
    discs: list[bpy.types.Object] = field(default_factory=list)
    gimbal: bpy.types.Object | None = None
    strobe: bpy.types.Material | None = None


# ---------------------------------------------------------------------------------------------
# Materials


def _rgb(hex_: str) -> tuple[float, float, float, float]:
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    h = hex_.lstrip("#")
    return (*(lin(int(h[i : i + 2], 16) / 255) for i in (0, 2, 4)), 1.0)


def _finish(name: str) -> bpy.types.Material:
    col, rough, metal, coat = FINISH[name]
    mat = bpy.data.materials.new(f"DR_{name}")
    mat.use_nodes = True
    nt = mat.node_tree
    b = nt.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = _rgb(col)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    b.inputs["Coat Weight"].default_value = coat
    b.inputs["Coat Roughness"].default_value = 0.02 if name == "glass" else 0.2
    # Faint roughness breakup so panels do not read as CG plastic.
    tex = nt.nodes.new("ShaderNodeTexNoise")
    tex.inputs["Scale"].default_value = 220.0
    tex.inputs["Detail"].default_value = 5.0
    rng = nt.nodes.new("ShaderNodeMapRange")
    rng.inputs["To Min"].default_value = rough * 0.88
    rng.inputs["To Max"].default_value = min(1.0, rough * 1.12)
    nt.links.new(tex.outputs["Fac"], rng.inputs["Value"])
    nt.links.new(rng.outputs["Result"], b.inputs["Roughness"])
    return mat


def _carbon() -> bpy.types.Material:
    """Twill carbon under a clear coat: 3 mm checker cells, alternate cells a touch glossier
    and lighter (the weave catching the light), a fine bump at the cell edges."""
    mat = bpy.data.materials.new("DR_carbon")
    mat.use_nodes = True
    nt = mat.node_tree
    b = nt.nodes["Principled BSDF"]
    co = nt.nodes.new("ShaderNodeTexCoord")
    chk = nt.nodes.new("ShaderNodeTexChecker")
    chk.inputs["Scale"].default_value = 1.0 / 0.006  # object space: 3 mm cells
    chk.inputs["Color1"].default_value = _rgb("#1f2226")
    chk.inputs["Color2"].default_value = _rgb("#121417")
    nt.links.new(co.outputs["Object"], chk.inputs["Vector"])
    nt.links.new(chk.outputs["Color"], b.inputs["Base Color"])
    rough = nt.nodes.new("ShaderNodeMapRange")
    rough.inputs["To Min"].default_value = 0.42
    rough.inputs["To Max"].default_value = 0.3
    nt.links.new(chk.outputs["Fac"], rough.inputs["Value"])
    nt.links.new(rough.outputs["Result"], b.inputs["Roughness"])
    b.inputs["Coat Weight"].default_value = 0.6
    b.inputs["Coat Roughness"].default_value = 0.12
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.05
    bump.inputs["Distance"].default_value = 0.0002
    nt.links.new(chk.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], b.inputs["Normal"])
    return mat


def _led(name: str, rgb, strength: float) -> bpy.types.Material:
    mat = bpy.data.materials.new(f"DR_led_{name}")
    mat.use_nodes = True
    b = mat.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*rgb, 1.0)
    b.inputs["Emission Color"].default_value = (*rgb, 1.0)
    b.inputs["Emission Strength"].default_value = strength
    b.inputs["Roughness"].default_value = 0.2
    b.inputs["Coat Weight"].default_value = 1.0
    return mat


def _blur_disc() -> bpy.types.Material:
    """The prop disc's look when it stands in for the blades: what a 180-degree shutter
    sees of a two-blade prop turning two revolutions -- a faint dark veil, denser toward the
    hub where the blades are wide, with soft rings where the twist catches the light."""
    mat = bpy.data.materials.new("DR_prop_disc")
    mat.use_nodes = True
    mat.blend_method = "BLEND"
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    b = nt.nodes.new("ShaderNodeBsdfPrincipled")
    b.inputs["Base Color"].default_value = _rgb(FINISH["prop"][0])
    b.inputs["Roughness"].default_value = 0.45
    co = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(co.outputs["Object"], sep.inputs["Vector"])
    vlen = nt.nodes.new("ShaderNodeVectorMath")
    vlen.operation = "LENGTH"
    nt.links.new(co.outputs["Object"], vlen.inputs[0])
    # Coverage of the disc by the blades at radius r: chord * 2 / (2 pi r).
    cov = nt.nodes.new("ShaderNodeFloatCurve")
    curve = cov.mapping.curves[0]
    pts = [
        (0.0, 0.0),
        (0.08, 0.0),
        (0.11, 0.55),
        (0.3, 0.24),
        (0.55, 0.14),
        (0.8, 0.1),
        (0.95, 0.07),
        (1.0, 0.0),
    ]
    curve.points[0].location = pts[0]
    curve.points[1].location = pts[-1]
    for p in pts[1:-1]:
        curve.points.new(*p)
    cov.mapping.update()
    norm = nt.nodes.new("ShaderNodeMath")
    norm.operation = "DIVIDE"
    norm.inputs[1].default_value = spec.PROP_R
    nt.links.new(vlen.outputs["Value"], norm.inputs[0])
    nt.links.new(norm.outputs[0], cov.inputs["Value"])
    ring = nt.nodes.new("ShaderNodeTexWave")
    ring.wave_type = "RINGS"
    ring.inputs["Scale"].default_value = 40.0
    ring.inputs["Distortion"].default_value = 2.0
    ring.inputs["Detail"].default_value = 1.0
    nt.links.new(co.outputs["Object"], ring.inputs["Vector"])
    rmix = nt.nodes.new("ShaderNodeMapRange")
    rmix.inputs["To Min"].default_value = 0.94
    rmix.inputs["To Max"].default_value = 1.06
    nt.links.new(ring.outputs["Fac"], rmix.inputs["Value"])
    alpha = nt.nodes.new("ShaderNodeMath")
    alpha.operation = "MULTIPLY"
    nt.links.new(cov.outputs["Value"], alpha.inputs[0])
    nt.links.new(rmix.outputs["Result"], alpha.inputs[1])
    nt.links.new(alpha.outputs[0], b.inputs["Alpha"])
    nt.links.new(b.outputs[0], out.inputs["Surface"])
    return mat


def materials() -> dict[str, bpy.types.Material]:
    out = {k: bpy.data.materials.get(f"DR_{k}") or _finish(k) for k in FINISH}
    out["carbon"] = bpy.data.materials.get("DR_carbon") or _carbon()
    for k, rgb in LEDS.items():
        out[f"led_{k}"] = bpy.data.materials.get(f"DR_led_{k}") or _led(k, rgb, 9.0)
    out["strobe"] = bpy.data.materials.get("DR_led_strobe") or _led(
        "strobe", LEDS["white"], 0.0
    )
    out["disc"] = bpy.data.materials.get("DR_prop_disc") or _blur_disc()
    return out


# ---------------------------------------------------------------------------------------------
# Shapes


def _obj(
    name,
    bm,
    mat,
    parent,
    coll,
    loc=(0, 0, 0),
    rot=None,
    bevel=0.0,
    segments=3,
    angle=None,
):
    me = bpy.data.meshes.new(name)
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    if mat is not None:
        me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    ob.location = loc
    if rot is not None:
        ob.rotation_euler = rot
    if bevel > 0:
        mod = ob.modifiers.new("bevel", "BEVEL")
        mod.width = bevel
        mod.segments = segments
        mod.limit_method = "ANGLE" if angle is not None else "NONE"
        if angle is not None:
            mod.angle_limit = math.radians(angle)
        mod.harden_normals = True
    coll.objects.link(ob)
    ob.parent = parent
    return ob


def rbox(name, size, r, mat, parent, coll, loc=(0, 0, 0), rot=None):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=size, verts=bm.verts)
    return _obj(name, bm, mat, parent, coll, loc, rot, bevel=r, segments=4)


def cyl(
    name, r, h, mat, parent, coll, loc=(0, 0, 0), rot=None, bevel=0.0, n=40, r_top=None
):
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        segments=n,
        radius1=r,
        radius2=r if r_top is None else r_top,
        depth=h,
    )
    return _obj(
        name, bm, mat, parent, coll, loc, rot, bevel=bevel, segments=2, angle=40
    )


def rod(name, a, b, r, mat, parent, coll, n=16):
    """A round tube from point a to point b (parent space)."""
    a, b = Vector(a), Vector(b)
    d = b - a
    q = d.to_track_quat("Z", "Y")
    ob = cyl(name, r, d.length, mat, parent, coll, loc=(a + b) / 2, n=n)
    ob.rotation_mode = "QUATERNION"
    ob.rotation_quaternion = q
    return ob


def blade_bm(
    spin: int, r0: float = 0.011, r1: float = spec.PROP_R, n: int = 14
) -> bmesh.types.BMesh:
    """Two twisted blades. Chord peaks a third of the way out and narrows to a rounded tip;
    pitch angle atan(p / 2 pi r) for a 4.5-inch pitch. `spin` +1 is counter-clockwise from
    above: the leading edge is then on the +tangent side and rises."""
    pitch = 0.114
    bm = bmesh.new()
    for blade in (0, 1):
        ang = blade * math.pi
        rows = []
        for k in range(n + 1):
            u = k / n
            r = r0 + (r1 - r0) * u
            chord = 0.012 + 0.016 * math.sin(math.pi * min(1.0, u * 1.35) ** 0.8)
            chord *= 1.0 - 0.6 * max(0.0, u - 0.82) / 0.18
            thick = 0.0028 * (1 - 0.7 * u)
            beta = math.atan(pitch / (2 * math.pi * max(r, 0.02)))
            row = []
            for s, zt in ((-0.5, 0.0), (0.5, 0.0), (0.5, 1.0), (-0.5, 1.0)):
                c = s * chord
                # Chord line tilted by the pitch angle; thickness on the upper (suction) side.
                t = c * math.cos(beta) * spin
                z = c * math.sin(beta) + zt * thick * (1 - abs(2 * s) * 0.6)
                # Swept back a little toward the tip.
                t -= spin * 0.006 * u * u
                x, y = (
                    r * math.cos(ang) - t * math.sin(ang),
                    r * math.sin(ang) + t * math.cos(ang),
                )
                row.append(bm.verts.new((x, y, z)))
            rows.append(row)
        for a, b in itertools.pairwise(rows):
            for i in range(4):
                j = (i + 1) % 4
                bm.faces.new((a[i], a[j], b[j], b[i]))
        bm.faces.new(rows[0][::-1])
        bm.faces.new(rows[-1])
    return bm


def disc_bm(
    r0: float = 0.01, r1: float = spec.PROP_R, n: int = 64
) -> bmesh.types.BMesh:
    bm = bmesh.new()
    inner, outer = [], []
    for k in range(n):
        a = 2 * math.pi * k / n
        inner.append(bm.verts.new((r0 * math.cos(a), r0 * math.sin(a), 0.0)))
        outer.append(bm.verts.new((r1 * math.cos(a), r1 * math.sin(a), 0.0)))
    for k in range(n):
        j = (k + 1) % n
        bm.faces.new((inner[k], inner[j], outer[j], outer[k]))
    return bm


# Fuselage stations: (x, half width, bottom z, top z), nose at +x.
STATIONS = (
    (-0.108, 0.022, 0.092, 0.112),
    (-0.1, 0.034, 0.083, 0.124),
    (-0.075, 0.044, 0.078, 0.132),
    (-0.02, 0.049, 0.076, 0.137),
    (0.04, 0.047, 0.076, 0.134),
    (0.08, 0.04, 0.079, 0.126),
    (0.1, 0.03, 0.085, 0.117),
    (0.109, 0.016, 0.093, 0.108),
)
WAIST = 0.097  # below it the shell is graphite


def fuselage_bm(n: int = 28, scale: float = 1.0, x_range=None) -> bmesh.types.BMesh:
    """A superellipse section (exponent 2.6) lofted through STATIONS, capped at both ends.
    With x_range, only that slice (a band, open ends), scaled about the section centre."""
    st = np.array(STATIONS)
    xs = st[:, 0] if x_range is None else np.linspace(*x_range, 3)
    bm = bmesh.new()
    rings = []
    for x in xs:
        hw = float(np.interp(x, st[:, 0], st[:, 1])) * scale
        z0 = float(np.interp(x, st[:, 0], st[:, 2]))
        z1 = float(np.interp(x, st[:, 0], st[:, 3]))
        zc, hh = (z0 + z1) / 2, (z1 - z0) / 2 * scale
        ring = []
        for k in range(n):
            a = 2 * math.pi * k / n
            c, s_ = math.cos(a), math.sin(a)
            y = hw * math.copysign(abs(c) ** (2 / 2.6), c)
            z = zc + hh * math.copysign(abs(s_) ** (2 / 2.6), s_)
            ring.append(bm.verts.new((float(x), y, z)))
        rings.append(ring)
    for r0, r1 in itertools.pairwise(rings):
        for k in range(n):
            j = (k + 1) % n
            bm.faces.new((r0[k], r0[j], r1[j], r1[k]))
    if x_range is None:
        bm.faces.new(rings[0][::-1])
        bm.faces.new(rings[-1])
    return bm


# ---------------------------------------------------------------------------------------------
# The drone


def build_model(coll, name: str = "drone") -> Drone:
    m = materials()
    root = bpy.data.objects.new(name, None)
    root.empty_display_type = "ARROWS"
    root.empty_display_size = 0.15
    coll.objects.link(root)
    d = Drone(root, strobe=m["strobe"])
    z0 = spec.BODY_Z

    # Fuselage: one lofted shell, warm-white above the waist and graphite below, a battery
    # seam ring two thirds back with its latch on top, and the obstacle-sensor windows.
    body = _obj(f"{name}_body", fuselage_bm(), m["paint"], root, coll)
    body.data.materials.append(m["graphite"])
    for poly in body.data.polygons:
        poly.material_index = 1 if poly.center.z < WAIST else 0
    sub = body.modifiers.new("smooth", "SUBSURF")
    sub.levels = sub.render_levels = 2
    seam = _obj(
        f"{name}_seam",
        fuselage_bm(scale=1.012, x_range=(-0.046, -0.041)),
        m["graphite"],
        root,
        coll,
    )
    seam.modifiers.new("smooth", "SUBSURF").render_levels = 2
    rbox(
        f"{name}_latch",
        (0.014, 0.05, 0.006),
        0.0025,
        m["anodised"],
        root,
        coll,
        loc=(-0.07, 0, 0.133),
    )
    for k, y in enumerate((-0.017, 0.017)):
        rbox(
            f"{name}_eye_{k}",
            (0.004, 0.013, 0.009),
            0.002,
            m["glass"],
            root,
            coll,
            loc=(0.1045, y, 0.106),
            rot=(0, math.radians(-35), 0),
        )

    # Arms, motor pods, motors, nav lights and props.
    for i in range(4):
        mx, my = spec.motor_xy(i)
        az = math.atan2(my, mx)
        r_in = 0.045
        length = spec.ARM_R - r_in
        mid = r_in + length / 2
        rbox(
            f"{name}_arm_{i}",
            (length, 0.02, 0.013),
            0.005,
            m["carbon"],
            root,
            coll,
            loc=(mid * math.cos(az), mid * math.sin(az), spec.ARM_Z),
            rot=(0, 0, az),
        )
        cyl(
            f"{name}_pod_{i}",
            0.017,
            spec.MOTOR_Z - spec.ARM_Z + 0.01,
            m["graphite"],
            root,
            coll,
            loc=(mx, my, (spec.MOTOR_Z + spec.ARM_Z - 0.01) / 2),
            bevel=0.003,
        )
        cyl(
            f"{name}_motor_{i}",
            0.0165,
            0.017,
            m["anodised"],
            root,
            coll,
            loc=(mx, my, spec.MOTOR_Z + 0.0085),
            bevel=0.002,
        )
        cyl(
            f"{name}_cap_{i}",
            0.009,
            0.004,
            m["metal"],
            root,
            coll,
            loc=(mx, my, spec.MOTOR_Z + 0.019),
            bevel=0.001,
        )
        front = mx > 0
        left = my > 0
        led = (
            m["led_white"] if not front else (m["led_red"] if left else m["led_green"])
        )
        cyl(
            f"{name}_led_{i}",
            0.0045,
            0.004,
            led,
            root,
            coll,
            loc=(mx, my, spec.ARM_Z - 0.014),
            n=20,
        )
        pivot = bpy.data.objects.new(f"{name}_prop_{i}", None)
        pivot.empty_display_size = 0.05
        coll.objects.link(pivot)
        pivot.parent = root
        pivot.location = (mx, my, spec.PROP_Z)
        pivot["spin"] = spec.SPIN[i]
        blades = _obj(
            f"{name}_blades_{i}", blade_bm(spec.SPIN[i]), m["prop"], pivot, coll
        )
        hub = cyl(
            f"{name}_hub_{i}",
            0.0095,
            0.008,
            m["prop"],
            pivot,
            coll,
            loc=(0, 0, 0.001),
            bevel=0.002,
        )
        # Two revolutions per exposure: Cycles needs many transform steps to sweep them round.
        for o in (blades, hub):
            o.cycles.motion_steps = 7
        disc = _obj(
            f"{name}_disc_{i}",
            disc_bm(),
            m["disc"],
            root,
            coll,
            loc=(mx, my, spec.PROP_Z + 0.001),
        )
        disc.visible_shadow = False
        disc.hide_render = disc.hide_viewport = True
        d.props.append(pivot)
        d.discs.append(disc)

    # Skids: two rails on four struts, rubber soles at the ends.
    for side in (1, -1):
        y = side * spec.SKID_Y
        rod(
            f"{name}_skid_{'l' if side > 0 else 'r'}",
            (-spec.SKID_L / 2, y, 0.005),
            (spec.SKID_L / 2, y, 0.005),
            0.005,
            m["graphite"],
            root,
            coll,
        )
        for x in (-0.05, 0.05):
            rod(
                f"{name}_strut_{side}_{x:+.2f}",
                (x, y, 0.006),
                (x * 0.8, side * 0.035, z0 + 0.004),
                0.004,
                m["graphite"],
                root,
                coll,
            )
        for x in (-spec.SKID_L / 2, spec.SKID_L / 2):
            cyl(
                f"{name}_sole_{side}_{x:+.2f}",
                0.0062,
                0.016,
                m["rubber"],
                root,
                coll,
                loc=(x, y, 0.005),
                rot=(0, math.pi / 2, 0),
                bevel=0.002,
            )

    # Gimbal under the nose: yoke, roll arm, camera head with its lens looking forward-down.
    rbox(
        f"{name}_yoke",
        (0.02, 0.022, 0.012),
        0.004,
        m["graphite"],
        root,
        coll,
        loc=(0.072, 0, z0 - 0.002),
    )
    g = bpy.data.objects.new(f"{name}_gimbal", None)
    g.empty_display_size = 0.03
    coll.objects.link(g)
    g.parent = root
    g.location = (0.08, 0, z0 - 0.028)
    g.rotation_euler = (0, math.radians(25), 0)
    rbox(f"{name}_cam_head", (0.036, 0.04, 0.032), 0.009, m["graphite"], g, coll)
    cyl(
        f"{name}_lens_ring",
        0.012,
        0.006,
        m["anodised"],
        g,
        coll,
        loc=(0.019, 0, 0),
        rot=(0, math.pi / 2, 0),
        bevel=0.0015,
    )
    cyl(
        f"{name}_lens",
        0.0085,
        0.002,
        m["glass"],
        g,
        coll,
        loc=(0.0225, 0, 0),
        rot=(0, math.pi / 2, 0),
    )
    d.gimbal = g

    # Anti-collision strobe on the battery's tail.
    cyl(
        f"{name}_strobe",
        0.0035,
        0.004,
        m["strobe"],
        root,
        coll,
        loc=(-0.098, 0, 0.123),
        n=16,
    )
    return d
