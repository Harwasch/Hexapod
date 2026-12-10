"""Mesh primitives for a product-design look: soft bevels, clean silhouettes.

Every shape is a low cage with a live Bevel modifier (round profile) and smooth shading
with hardened normals, so flat faces stay flat and every edge catches a highlight.
"""

from __future__ import annotations

import itertools
import math

import bmesh
import bpy
from mathutils import Vector


def _link(obj: bpy.types.Object, parent: bpy.types.Object | None, coll) -> bpy.types.Object:
    coll.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    return obj


def finish(
    name: str,
    bm: bmesh.types.BMesh,
    mat: bpy.types.Material | None,
    parent: bpy.types.Object | None,
    coll,
    loc=(0.0, 0.0, 0.0),
    rot=(0.0, 0.0, 0.0),
    bevel: float = 0.0,
    segments: int = 4,
    angle: float | None = None,
) -> bpy.types.Object:
    """Turn a bmesh into a smooth-shaded object with an optional round bevel."""
    me = bpy.data.meshes.new(name)
    bm.normal_update()
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    if mat is not None:
        me.materials.append(mat)
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    obj.rotation_euler = rot
    if bevel > 0:
        mod = obj.modifiers.new("bevel", "BEVEL")
        mod.width = bevel
        mod.segments = segments
        mod.profile = 0.5
        mod.limit_method = "ANGLE" if angle is not None else "NONE"
        if angle is not None:
            mod.angle_limit = math.radians(angle)
        mod.harden_normals = True
        mod.miter_outer = "MITER_ARC"
    return _link(obj, parent, coll)


def box_bm(sx: float, sy: float, sz: float, top: tuple[float, float] = (1.0, 1.0),
           shift: tuple[float, float] = (0.0, 0.0)) -> bmesh.types.BMesh:
    """A box centred on the origin; `top` scales the top face (x, y) for draft, `shift`
    slides it (x, y) to lean the form."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        x, y, z = v.co
        if z > 0:
            x = x * top[0] + shift[0] / sx
            y = y * top[1] + shift[1] / sy
        v.co = Vector((x * sx, y * sy, z * sz))
    return bm


def rbox(name, size, r, mat, parent, coll, loc=(0, 0, 0), rot=(0, 0, 0), top=(1.0, 1.0),
         shift=(0.0, 0.0), segments=4) -> bpy.types.Object:
    """A rounded box of `size` with edge radius r."""
    r = min(r, *(s * 0.49 for s in size))
    return finish(name, box_bm(*size, top=top, shift=shift), mat, parent, coll, loc, rot,
                  bevel=r, segments=segments)


def cyl_bm(r: float, h: float, n: int = 48, r_top: float | None = None) -> bmesh.types.BMesh:
    """A cylinder along z, centred on the origin."""
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=n, radius1=r,
                          radius2=r if r_top is None else r_top, depth=h)
    return bm


AXIS_ROT = {"x": (0.0, math.pi / 2, 0.0), "y": (math.pi / 2, 0.0, 0.0), "z": (0.0, 0.0, 0.0)}


def rcyl(name, r, h, bevel, mat, parent, coll, loc=(0, 0, 0), axis="z", n=48,
         r_top=None, segments=4) -> bpy.types.Object:
    """A cylinder with rounded rims, its axis along body x, y or z."""
    bm = cyl_bm(r, h, n, r_top)
    bevel = min(bevel, h * 0.45, r * 0.45)
    return finish(name, bm, mat, parent, coll, loc, AXIS_ROT[axis], bevel=bevel,
                  segments=segments, angle=40)


def prism_bm(points: list[tuple[float, float]], width: float) -> bmesh.types.BMesh:
    """A side profile in the (x, z) plane extruded across y, centred on y = 0."""
    bm = bmesh.new()
    front = [bm.verts.new((x, -width / 2, z)) for x, z in points]
    back = [bm.verts.new((x, width / 2, z)) for x, z in points]
    n = len(points)
    bm.faces.new(front[::-1])
    bm.faces.new(back)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((front[i], front[j], back[j], back[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return bm


def prism(name, points, width, bevel, mat, parent, coll, loc=(0, 0, 0), rot=(0, 0, 0),
          segments=4, angle=25) -> bpy.types.Object:
    return finish(name, prism_bm(points, width), mat, parent, coll, loc, rot, bevel=bevel,
                  segments=segments, angle=angle)


def superellipse(a: float, b: float, n: int = 64, p: float = 4.0) -> list[tuple[float, float]]:
    """A rounded-rectangle outline (half-axes a, b): soft but not oval."""
    out = []
    for k in range(n):
        t = 2 * math.pi * k / n
        c, s = math.cos(t), math.sin(t)
        out.append((a * math.copysign(abs(c) ** (2 / p), c), b * math.copysign(abs(s) ** (2 / p), s)))
    return out


def slab_bm(outline: list[tuple[float, float]], z0: float, z1: float,
            inset_top: float = 0.0) -> bmesh.types.BMesh:
    """An outline (x, y) extruded from z0 to z1; the top ring shrunk by `inset_top`."""
    bm = bmesh.new()
    lo = [bm.verts.new((x, y, z0)) for x, y in outline]
    hi = []
    for x, y in outline:
        r = math.hypot(x, y) or 1.0
        k = max(0.0, 1 - inset_top / r)
        hi.append(bm.verts.new((x * k, y * k, z1)))
    n = len(outline)
    bm.faces.new(lo[::-1])
    bm.faces.new(hi)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((lo[i], lo[j], hi[j], hi[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return bm


def slab(name, outline, z0, z1, bevel, mat, parent, coll, loc=(0, 0, 0), inset_top=0.0,
         segments=5, angle=30) -> bpy.types.Object:
    return finish(name, slab_bm(outline, z0, z1, inset_top), mat, parent, coll, loc,
                  bevel=bevel, segments=segments, angle=angle)


def ellipsoid(name, rx, ry, rz, mat, parent, coll, loc=(0, 0, 0), rot=(0, 0, 0),
              cut_below: float | None = None) -> bpy.types.Object:
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=40, v_segments=20, radius=1.0)
    if cut_below is not None:
        gone = [v for v in bm.verts if v.co.z < cut_below - 1e-6]
        bmesh.ops.delete(bm, geom=gone, context="VERTS")
        edges = [e for e in bm.edges if e.is_boundary]
        if edges:
            bmesh.ops.holes_fill(bm, edges=edges)
    for v in bm.verts:
        v.co = Vector((v.co.x * rx, v.co.y * ry, v.co.z * rz))
    return finish(name, bm, mat, parent, coll, loc, rot)


def empty(name, parent, coll, loc=(0, 0, 0), size=0.03) -> bpy.types.Object:
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_size = size
    obj.empty_display_type = "PLAIN_AXES"
    obj.location = loc
    return _link(obj, parent, coll)


def text_mesh(name, text, size, mat, parent, coll, font_path=None, loc=(0, 0, 0),
              rot=(0, 0, 0), extrude=0.0002, spacing=1.25) -> bpy.types.Object:
    """Text converted to a mesh at build time, so the .blend never needs the font."""
    cu = bpy.data.curves.new(name, "FONT")
    cu.body = text
    cu.size = size
    cu.extrude = extrude
    cu.align_x = "CENTER"
    cu.align_y = "CENTER"
    cu.space_character = spacing
    if font_path:
        try:
            cu.font = bpy.data.fonts.load(font_path, check_existing=True)
        except RuntimeError:
            pass
    tmp = bpy.data.objects.new(name + "_curve", cu)
    coll.objects.link(tmp)
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(tmp.evaluated_get(dg))
    coll.objects.unlink(tmp)
    bpy.data.objects.remove(tmp)
    bpy.data.curves.remove(cu)
    if mat is not None:
        me.materials.append(mat)
    obj = bpy.data.objects.new(name, me)
    obj.location = loc
    obj.rotation_euler = rot
    return _link(obj, parent, coll)


def loft_bm(rings: list[list[tuple[float, float, float]]], fan_ends: bool = True) -> bmesh.types.BMesh:
    """A skin through closed rings of equal point count, capped at both ends (fans round a
    centre point, so smooth shading stays clean)."""
    bm = bmesh.new()
    vs = [[bm.verts.new(p) for p in ring] for ring in rings]
    n = len(rings[0])
    for a, b in itertools.pairwise(vs):
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((a[i], a[j], b[j], b[i]))
    for ring, flip in ((vs[0], True), (vs[-1], False)):
        if fan_ends:
            c = Vector((0.0, 0.0, 0.0))
            for v in ring:
                c += v.co
            cv = bm.verts.new(c / n)
            for i in range(n):
                j = (i + 1) % n
                tri = (ring[i], ring[j], cv)
                bm.faces.new(tri[::-1] if flip else tri)
        else:
            bm.faces.new(ring[::-1] if flip else ring)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return bm


def crease_section(w: float, h: float, n: int = 24, crease: float = 0.07,
                   p: float = 2.4) -> list[tuple[float, float]]:
    """A limb cross-section (y, z): a rounded lozenge with a sharp character line along
    each side (the side points pushed out by `crease`)."""
    out = []
    for k in range(n):
        t = 2 * math.pi * k / n
        c, s = math.cos(t), math.sin(t)
        y = w * math.copysign(abs(c) ** (2 / p), c)
        z = h * math.copysign(abs(s) ** (2 / p), s)
        if k % (n // 2) == 0:
            y *= 1 + crease
        out.append((y, z))
    return out


def limb(name, sections, mat, parent, coll, n: int = 24, crease: float = 0.07,
         loc=(0, 0, 0)) -> bpy.types.Object:
    """A tapered limb cover along +x: sections are (x, half-width, half-height, z offset)."""
    rings = []
    for x, w, h, dz in sections:
        rings.append([(x, y, z + dz) for y, z in crease_section(w, h, n, crease)])
    return finish(name, loft_bm(rings), mat, parent, coll, loc)
