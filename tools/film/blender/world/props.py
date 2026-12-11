"""Ranch scale cues for the wide shots: fire road, barbed-wire fence and gate, trough, a white pickup.

From 60-150 m up, an open hillside with nothing man-made on it has no size: it reads as sand dunes
or a model. Real ranch land always carries a pale two-track road on the contour, fence lines with a
dotted row of post shadows, a trough with a trampled pad round it, and a work truck. These are
modest on purpose: cues, not clutter. proplayout.py decides where they go (relative to the swath,
on whatever terrain is built); this module models them and drapes them on the terrain mesh by
ray casts, so they sit on the rendered surface exactly.

The restoration flags stay the pink flagging tape broom.py already has; nothing here touches them.
"""

from __future__ import annotations

import math

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

from . import palette, proplayout
from .nodes import Tree, new_material

ROAD_COLUMNS = np.linspace(-1.45, 1.45, 15)  # across the road, in half-widths
POST_HEIGHT = 1.35
WIRE_HEIGHTS = (0.5, 0.75, 1.0, 1.22)


class Ground:
    """Ray casts onto the evaluated terrain mesh: height and normal at (x, y)."""

    def __init__(self, terrain: bpy.types.Object):
        dg = bpy.context.evaluated_depsgraph_get()
        self.ob = terrain.evaluated_get(dg)
        self.bvh = BVHTree.FromObject(self.ob, dg)
        self.mw = self.ob.matrix_world.copy()
        self.inv = self.mw.inverted()

    def hit(self, x: float, y: float) -> tuple[float, Vector]:
        o = self.inv @ Vector((x, y, 5000.0))
        d = (self.inv.to_3x3() @ Vector((0, 0, -1))).normalized()
        loc, nrm, _i, _d = self.bvh.ray_cast(o, d)
        if loc is None:
            return 0.0, Vector((0, 0, 1))
        w = self.mw @ loc
        n = (self.mw.to_3x3().inverted().transposed() @ nrm).normalized()
        return w.z, n

    def z(self, x: float, y: float) -> float:
        return self.hit(x, y)[0]


# ---------------------------------------------------------------- materials


def _alpha_material(name: str) -> tuple[bpy.types.Material, Tree]:
    mat, t = new_material(name)
    mat.blend_method = "HASHED"
    return mat, t


def road_material() -> bpy.types.Material:
    """Dusty two-track: pale warm tan, darker packed ruts, a dry-grass centre strip, ragged edges.

    UV x runs along the road in metres, UV y across it in half-widths (-1.45..1.45).
    """
    mat, t = _alpha_material("road")
    out = t.n("ShaderNodeOutputMaterial")
    uv = t.n("ShaderNodeUVMap").outputs[0]
    sep = t.n("ShaderNodeSeparateXYZ", {"Vector": uv})
    along, across = sep.outputs[0], sep.outputs[1]
    a = t.math("ABSOLUTE", across)
    pos = t.n("ShaderNodeNewGeometry").outputs["Position"]
    mott = t.n(
        "ShaderNodeTexNoise", {"Vector": pos, "Scale": 0.9, "Detail": 6.0}
    ).outputs[0]
    fine = t.n(
        "ShaderNodeTexNoise", {"Vector": pos, "Scale": 9.0, "Detail": 4.0}
    ).outputs[0]
    # Wheel tracks 1.7 m apart: |across| about 0.47 half-widths, 0.35 m wide each.
    rut = t.math(
        "SUBTRACT",
        1.0,
        t.map_range(t.math("ABSOLUTE", t.math("SUBTRACT", a, 0.47)), 0.06, 0.16),
    )
    centre = t.map_range(a, 0.22, 0.12)
    centre = t.math(
        "MULTIPLY", centre, t.map_range(fine, 0.4, 0.62)
    )  # tufts, not a solid strip
    verge = t.map_range(a, 0.82, 1.02)
    dust = t.mix(
        t.map_range(mott, 0.3, 0.7), palette.srgb("#cdb38f"), palette.srgb("#bfa27b")
    )
    col = t.mix(t.math("MULTIPLY", rut, 0.75), dust, palette.srgb("#a68c6c"))
    col = t.mix(centre, col, palette.srgb("#a48c55"))
    col = t.mix(t.math("MULTIPLY", verge, 0.8), col, palette.srgb("#b09656"))
    bump = t.n(
        "ShaderNodeBump",
        {
            "Height": t.math("ADD", t.math("MULTIPLY", rut, -0.6), fine),
            "Strength": 0.25,
            "Distance": 0.04,
        },
    )
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {"Base Color": col, "Roughness": 0.95, "Normal": bump.outputs[0]},
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    # Ragged grass edge: opaque to |across| about 1, frayed by noise, gone by 1.45.
    edge_noise = t.n(
        "ShaderNodeTexNoise",
        {
            "Vector": t.n("ShaderNodeCombineXYZ", {"X": along, "Y": across}).outputs[0],
            "Scale": 1.3,
            "Detail": 5.0,
        },
    ).outputs[0]
    ragged = t.math(
        "ADD", a, t.math("MULTIPLY", t.math("SUBTRACT", edge_noise, 0.5), 0.5)
    )
    alpha = t.map_range(ragged, 1.2, 0.95)
    mat["alpha_from"] = _keep_socket(t, alpha)
    return mat


def pad_material() -> bpy.types.Material:
    """The bare, hoof-trampled dirt round a trough (UV y = distance from it over the pad radius)."""
    mat, t = _alpha_material("trough_pad")
    out = t.n("ShaderNodeOutputMaterial")
    uv = t.n("ShaderNodeUVMap").outputs[0]
    r = t.n("ShaderNodeSeparateXYZ", {"Vector": uv}).outputs[1]
    pos = t.n("ShaderNodeNewGeometry").outputs["Position"]
    n1 = t.n(
        "ShaderNodeTexNoise", {"Vector": pos, "Scale": 0.7, "Detail": 6.0}
    ).outputs[0]
    n2 = t.n(
        "ShaderNodeTexNoise", {"Vector": pos, "Scale": 5.0, "Detail": 6.0}
    ).outputs[0]
    col = t.mix(
        t.map_range(n2, 0.35, 0.7), palette.srgb("#a08669"), palette.srgb("#c4ab88")
    )
    # Darker, damp ground right at the trough.
    col = t.mix(t.map_range(r, 0.35, 0.1), col, palette.srgb("#7a654e"))
    bsdf = t.n("ShaderNodeBsdfPrincipled", {"Base Color": col, "Roughness": 0.95})
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    ragged = t.math("ADD", r, t.math("MULTIPLY", t.math("SUBTRACT", n1, 0.5), 0.55))
    mat["alpha_from"] = _keep_socket(t, t.map_range(ragged, 0.95, 0.6))
    return mat


def _keep_socket(t: Tree, sock: bpy.types.NodeSocket) -> str:
    """Route `sock` through a named Reroute so finish_alpha can find it after apply_aerial."""
    rr = t.n("NodeReroute")
    t.link(sock, rr.inputs[0])
    rr.name = rr.label = "alpha_from"
    return rr.name


def finish_alpha(materials) -> None:
    """Cut the ragged edges *after* the aerial perspective: a haze emission on a half-transparent
    edge would otherwise be added on top of the already hazed ground behind it (a glowing rim)."""
    for mat in materials:
        if "alpha_from" not in mat or mat.get("alpha_done"):
            continue
        nt = mat.node_tree
        rr = nt.nodes[mat["alpha_from"]]
        out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
        link = out.inputs["Surface"].links[0]
        src = link.from_socket
        nt.links.remove(link)
        clear = nt.nodes.new("ShaderNodeBsdfTransparent")
        mix = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(rr.outputs[0], mix.inputs[0])
        nt.links.new(clear.outputs[0], mix.inputs[1])
        nt.links.new(src, mix.inputs[2])
        nt.links.new(mix.outputs[0], out.inputs["Surface"])
        mat["alpha_done"] = True


def plain(
    name: str, color, rough: float, metal: float = 0.0, coat: float = 0.0
) -> bpy.types.Material:
    mat, t = new_material(name)
    out = t.n("ShaderNodeOutputMaterial")
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": color,
            "Roughness": rough,
            "Metallic": metal,
            "Coat Weight": coat,
        },
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    return mat


def paint_material() -> bpy.types.Material:
    """Fleet-white paint with a coat, dusted tan toward the sills as a ranch truck always is."""
    mat, t = new_material("pickup_paint")
    out = t.n("ShaderNodeOutputMaterial")
    pos = t.n("ShaderNodeTexCoord").outputs["Object"]
    z = t.n("ShaderNodeSeparateXYZ", {"Vector": pos}).outputs[2]
    n = t.n("ShaderNodeTexNoise", {"Vector": pos, "Scale": 4.0, "Detail": 5.0}).outputs[
        0
    ]
    dust = t.math(
        "MULTIPLY", t.map_range(z, 1.0, 0.55), t.map_range(n, 0.35, 0.65, 0.5, 1.0)
    )
    col = t.mix(dust, palette.srgb("#eeeeea"), palette.srgb("#c9b496"))
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": col,
            "Roughness": t.map_range(dust, 0.0, 1.0, 0.32, 0.8),
            "Coat Weight": t.map_range(dust, 0.0, 1.0, 0.6, 0.0),
            "Coat Roughness": 0.08,
        },
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    return mat


def galvanised_material() -> bpy.types.Material:
    """Hot-dip galvanised steel: pale, spangled, half-matte (trough and gate)."""
    mat, t = new_material("galvanised")
    out = t.n("ShaderNodeOutputMaterial")
    pos = t.n("ShaderNodeTexCoord").outputs["Object"]
    sp = t.n("ShaderNodeTexVoronoi", {"Vector": pos, "Scale": 14.0}).outputs["Distance"]
    n = t.n("ShaderNodeTexNoise", {"Vector": pos, "Scale": 2.0, "Detail": 4.0}).outputs[
        0
    ]
    col = t.mix(
        t.map_range(n, 0.3, 0.7), palette.srgb("#9fa3a4"), palette.srgb("#c3c6c4")
    )
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": col,
            "Metallic": 0.9,
            "Roughness": t.map_range(sp, 0.0, 0.5, 0.28, 0.5),
        },
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    return mat


def wood_post_material() -> bpy.types.Material:
    mat, t = new_material("fence_post")
    out = t.n("ShaderNodeOutputMaterial")
    pos = t.n("ShaderNodeTexCoord").outputs["Object"]
    n = t.n(
        "ShaderNodeTexNoise",
        {"Vector": pos, "Scale": 6.0, "Detail": 6.0, "Distortion": 1.5},
    ).outputs[0]
    col = t.mix(
        t.map_range(n, 0.3, 0.7), palette.srgb("#6f675c"), palette.srgb("#9a9183")
    )
    bsdf = t.n("ShaderNodeBsdfPrincipled", {"Base Color": col, "Roughness": 0.9})
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    return mat


# ---------------------------------------------------------------- mesh helpers


class Parts:
    """Accumulates boxes and cylinders (each with a material slot) into one bmesh."""

    def __init__(self):
        self.bm = bmesh.new()

    def _tag(self, geom, slot: int) -> None:
        for f in {f for v in geom["verts"] for f in v.link_faces}:
            f.material_index = slot

    def box(self, centre, size, slot: int, rot: Matrix | None = None) -> None:
        m = Matrix.Translation(Vector(centre)) @ (rot or Matrix()).to_4x4()
        m = m @ Matrix.Diagonal((*size, 1.0))
        self._tag(bmesh.ops.create_cube(self.bm, size=1.0, matrix=m), slot)

    def cyl(self, a, b, r: float, slot: int, segs: int = 10) -> None:
        a, b = Vector(a), Vector(b)
        d = b - a
        rot = d.to_track_quat("Z", "Y").to_matrix().to_4x4()
        m = Matrix.Translation((a + b) / 2) @ rot
        g = bmesh.ops.create_cone(
            self.bm,
            cap_ends=True,
            segments=segs,
            radius1=r,
            radius2=r,
            depth=d.length,
            matrix=m,
        )
        self._tag(g, slot)

    def tapered(self, lo: tuple, hi: tuple, z0: float, z1: float, slot: int) -> None:
        """A box whose top rectangle differs from its bottom: (x0, x1, half-y) each."""
        vs = []
        for (x0, x1, hy), z in ((lo, z0), (hi, z1)):
            vs += [
                self.bm.verts.new((x0, -hy, z)),
                self.bm.verts.new((x1, -hy, z)),
                self.bm.verts.new((x1, hy, z)),
                self.bm.verts.new((x0, hy, z)),
            ]
        b, t = vs[:4], vs[4:]
        faces = [b[::-1], t]
        for i in range(4):
            j = (i + 1) % 4
            faces.append([b[i], b[j], t[j], t[i]])
        for f in faces:
            self.bm.faces.new(f).material_index = slot

    def object(self, name: str, mats, col) -> bpy.types.Object:
        me = bpy.data.meshes.new(name)
        self.bm.normal_update()
        self.bm.to_mesh(me)
        self.bm.free()
        for m in mats:
            me.materials.append(m)
        ob = bpy.data.objects.new(name, me)
        col.objects.link(ob)
        return ob


def _place(
    ob: bpy.types.Object, pos: Vector, yaw: float, up: Vector | None = None
) -> None:
    rz = Matrix.Rotation(yaw, 4, "Z")
    if up is not None:
        tilt = Vector((0, 0, 1)).rotation_difference(up).to_matrix().to_4x4()
        rz = tilt @ rz
    ob.matrix_world = Matrix.Translation(pos) @ rz


# ---------------------------------------------------------------- the props


def draped_strip(
    name: str,
    line: np.ndarray,
    half: float,
    cols: np.ndarray,
    ground: Ground,
    lift: float,
) -> bpy.types.Mesh:
    """A ribbon along `line`, `cols` (in half-widths) across, every vertex ray cast onto the ground."""
    tang = np.gradient(line, axis=0)
    tang /= np.linalg.norm(tang, axis=1, keepdims=True)
    nrm = np.stack([-tang[:, 1], tang[:, 0]], axis=1)
    s = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(line, axis=0).T))])
    verts, uvs = [], []
    for i, p in enumerate(line):
        for c in cols:
            q = p + nrm[i] * c * half
            verts.append((q[0], q[1], ground.z(q[0], q[1]) + lift))
            uvs.append((s[i], c))
    nc = len(cols)
    faces = [
        (i * nc + j, i * nc + j + 1, (i + 1) * nc + j + 1, (i + 1) * nc + j)
        for i in range(len(line) - 1)
        for j in range(nc - 1)
    ]
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    uv = me.uv_layers.new(name="UVMap")
    loop_uv = [uvs[v] for f in faces for v in f]
    uv.data.foreach_set("uv", np.asarray(loop_uv, dtype=np.float32).ravel())
    me.polygons.foreach_set("use_smooth", np.ones(len(faces), dtype=bool))
    me.update()
    return me


def pad_mesh(
    name: str, centre, radius: float, ground: Ground, lift: float
) -> bpy.types.Mesh:
    rings, segs = 10, 40
    verts, uvs = [], []
    for r in range(rings + 1):
        rr = radius * r / rings
        for k in range(segs):
            a = 2 * math.pi * k / segs
            # Elongated along x a little: cattle string out along the trough.
            x = centre[0] + rr * math.cos(a) * 1.25
            y = centre[1] + rr * math.sin(a)
            verts.append((x, y, ground.z(x, y) + lift))
            uvs.append((k / segs, r / rings))
    faces = [
        (
            r * segs + k,
            r * segs + (k + 1) % segs,
            (r + 1) * segs + (k + 1) % segs,
            (r + 1) * segs + k,
        )
        for r in range(rings)
        for k in range(segs)
    ]
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    uv = me.uv_layers.new(name="UVMap")
    uv.data.foreach_set(
        "uv", np.asarray([uvs[v] for f in faces for v in f], dtype=np.float32).ravel()
    )
    me.update()
    return me


def pickup(col, mats: dict, ground: Ground, pos, yaw: float) -> bpy.types.Object:
    """A white single-cab work pickup, 5.6 m long: body, cab and glass, bed, bumpers, wheels."""
    P, GLASS, TYRE, TRIM, RED, LAMP = range(6)
    p = Parts()
    p.box((0.05, 0, 0.84), (5.5, 1.98, 0.44), P)  # lower body, sills to belt line
    p.box((0.0, 0, 0.5), (4.4, 1.5, 0.26), TRIM)  # chassis and running gear shadow
    p.tapered((1.15, 2.78, 0.97), (1.2, 2.7, 0.93), 1.06, 1.18, P)  # hood
    p.tapered(
        (-0.55, 1.2, 0.99), (-0.5, 1.15, 0.97), 1.06, 1.3, P
    )  # cab below the glass
    p.tapered((-0.5, 1.15, 0.97), (-0.45, 0.62, 0.86), 1.3, 1.84, GLASS)  # greenhouse
    p.tapered((-0.47, 0.66, 0.88), (-0.43, 0.6, 0.84), 1.84, 1.92, P)  # roof
    for y in (-0.96, 0.96):  # bed sides
        p.box((-1.65, y, 1.26), (2.2, 0.06, 0.4), P)
    p.box((-2.72, 0, 1.26), (0.06, 1.98, 0.4), P)  # tailgate
    p.box((-0.58, 0, 1.26), (0.06, 1.98, 0.4), P)  # bed front
    p.box((-1.65, 0, 1.07), (2.2, 1.86, 0.03), TRIM)  # bed floor (liner)
    p.box((2.83, 0, 0.66), (0.14, 2.0, 0.22), TRIM)  # bumpers
    p.box((-2.8, 0, 0.66), (0.14, 2.0, 0.2), TRIM)
    p.box((2.79, 0, 0.94), (0.05, 1.4, 0.26), TRIM)  # grille
    for y in (-0.82, 0.82):
        p.box((2.79, y, 0.97), (0.05, 0.3, 0.16), LAMP)  # headlights
        p.box((-2.76, y * 1.15, 1.22), (0.04, 0.12, 0.3), RED)  # tail lights
        p.box((0.95, y * 1.2, 1.42), (0.12, 0.2, 0.12), TRIM)  # mirrors
    for x in (1.78, -1.62):
        for y in (-0.88, 0.88):
            p.cyl((x, y - 0.14, 0.4), (x, y + 0.14, 0.4), 0.4, TYRE, segs=18)
            s = 1 if y > 0 else -1
            p.cyl((x, y + s * 0.13, 0.4), (x, y + s * 0.15, 0.4), 0.23, TRIM, segs=14)
    ob = p.object(
        "pickup",
        [
            mats["paint"],
            mats["glass"],
            mats["tyre"],
            mats["trim"],
            mats["tail"],
            mats["lamp"],
        ],
        col,
    )
    bev = ob.modifiers.new("bevel", "BEVEL")
    bev.width = 0.03
    bev.segments = 2
    bev.limit_method = "ANGLE"
    # Sit on the four wheel contacts: the plane through them sets pitch and roll.
    c, s_ = math.cos(yaw), math.sin(yaw)
    pts = []
    for x, y in ((1.78, 0.88), (1.78, -0.88), (-1.62, 0.88), (-1.62, -0.88)):
        wx = pos[0] + c * x - s_ * y
        wy = pos[1] + s_ * x + c * y
        pts.append(Vector((wx, wy, ground.z(wx, wy))))
    up = (pts[0] - pts[3]).cross(pts[1] - pts[2]).normalized()
    if up.z < 0:
        up.negate()
    centre = sum(pts, Vector()) / 4
    _place(ob, centre - up * 0.03, yaw, up)
    return ob


def trough(col, mats: dict, ground: Ground, pos, yaw: float) -> bpy.types.Object:
    """An oval galvanised stock tank (2.4 x 0.75 x 0.6 m) with a float valve box and its pipe."""
    L, W, H, wall = 2.4, 0.75, 0.6, 0.025
    rad = W / 2
    half = L / 2 - rad

    def ring(r: float) -> list[tuple[float, float]]:
        out = []
        for k in range(13):
            a = -math.pi / 2 + math.pi * k / 12
            out.append((half + r * math.cos(a), r * math.sin(a)))
        for k in range(13):
            a = math.pi / 2 + math.pi * k / 12
            out.append((-half + r * math.cos(a), r * math.sin(a)))
        return out

    bm = bmesh.new()
    outer, inner = ring(rad), ring(rad - wall)
    n = len(outer)
    ob0 = [bm.verts.new((x, y, 0.0)) for x, y in outer]
    ot = [bm.verts.new((x, y, H)) for x, y in outer]
    it = [bm.verts.new((x, y, H)) for x, y in inner]
    ib = [bm.verts.new((x, y, 0.06)) for x, y in inner]
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new([ob0[i], ob0[j], ot[j], ot[i]])
        bm.faces.new([ot[i], ot[j], it[j], it[i]])
        bm.faces.new([it[i], it[j], ib[j], ib[i]])
    bm.faces.new(ib)
    bm.faces.new(ob0[::-1])
    water = [bm.verts.new((x, y, H - 0.09)) for x, y in inner]
    bm.faces.new(water).material_index = 1
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    me = bpy.data.meshes.new("trough")
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mats["galv"])
    me.materials.append(mats["water"])
    ob = bpy.data.objects.new("trough", me)
    col.objects.link(ob)
    gz = min(ground.z(pos[0] + dx, pos[1] + dy) for dx, dy in ((0, 0), (1, 0), (-1, 0)))
    _place(ob, Vector((pos[0], pos[1], gz - 0.03)), yaw)

    p = Parts()
    p.box((half + rad - 0.12, 0, H + 0.08), (0.24, 0.2, 0.16), 0)  # float valve cover
    p.cyl(
        (half + rad + 0.05, 0, H + 0.05), (half + rad + 0.05, 0, -0.05), 0.02, 1
    )  # riser
    p.cyl(
        (half + rad + 0.05, 0, 0.02), (half + rad + 6.0, 0.4, 0.02), 0.02, 1
    )  # supply line
    valve = p.object("trough_valve", [mats["galv"], mats["trim"]], col)
    valve.parent = ob
    return ob


def fence(
    col, mats: dict, ground: Ground, lay: proplayout.Layout
) -> list[bpy.types.Object]:
    """A working ranch fence: a weathered wood post every few, green steel T-posts between, all
    hand-set (uneven spacing, lean and height), four strands of thin wire.

    Identical evenly spaced posts and their long low-sun shadows read as a ladder from the drone;
    T-posts cast hairline shadows, so the rhythm breaks up the way a real fence's does."""
    rng = np.random.default_rng(31)
    p = Parts()
    tp = Parts()
    tops = {}
    since_wood = 0
    for k, (x, y) in enumerate(lay.posts):
        z = ground.z(x, y)
        x += rng.normal(0, 0.06)
        y += rng.normal(0, 0.06)
        wood = since_wood >= 2 and rng.random() < 0.55 or since_wood >= 4
        since_wood = 0 if wood else since_wood + 1
        if wood:
            lean = Vector((rng.normal(0, 0.05), rng.normal(0, 0.05), 1)).normalized()
            h = POST_HEIGHT + rng.uniform(-0.15, 0.08)
            r = rng.uniform(0.045, 0.065)
            p.cyl((x, y, z - 0.2), Vector((x, y, z)) + lean * h, r, 0, segs=6)
        else:
            lean = Vector((rng.normal(0, 0.035), rng.normal(0, 0.035), 1)).normalized()
            h = 1.25 + rng.uniform(-0.08, 0.05)
            tp.cyl((x, y, z - 0.1), Vector((x, y, z)) + lean * h, 0.014, 0, segs=4)
        tops[k] = (x, y, z)
    for x, y in lay.corner_posts:
        z = ground.z(x, y)
        p.cyl((x, y, z - 0.2), (x, y, z + 1.6), 0.1, 0, segs=8)
    tposts = tp.object("fence_tposts", [mats["tpost"]], col)
    posts = p.object("fence_posts", [mats["post"]], col)

    # Wires: each fence line, post to post, broken at the gate.
    curve = bpy.data.curves.new("fence_wire", "CURVE")
    curve.dimensions = "3D"
    curve.bevel_depth = 0.0013  # 12.5 gauge barbed wire, 2.5 mm
    curve.bevel_resolution = 0
    gate = lay.gate.get("pos")
    for f in lay.fences:
        d = f[1] - f[0]
        length = float(np.hypot(*d))
        u = d / length
        on = [
            (float(np.dot(q - f[0], u)), q)
            for q in np.concatenate([lay.posts, lay.corner_posts])
            if abs(float(np.cross(u, q - f[0]))) < 0.5
            and -0.5 < float(np.dot(q - f[0], u)) < length + 0.5
        ]
        on.sort(key=lambda t: t[0])
        runs: list[list] = [[]]
        for s, q in on:
            if runs[-1] and gate is not None:
                prev = runs[-1][-1]
                mid = (prev + q) / 2
                if (
                    np.hypot(*(mid - gate)) < proplayout.GATE_WIDTH / 2
                    and np.hypot(*(q - prev)) > 4.0
                ):
                    runs.append([])
            runs[-1].append(q)
        for run in runs:
            if len(run) < 2:
                continue
            for hgt in WIRE_HEIGHTS:
                sp = curve.splines.new("POLY")
                sp.points.add(len(run) - 1)
                for i, q in enumerate(run):
                    sp.points[i].co = (q[0], q[1], ground.z(q[0], q[1]) + hgt, 1.0)
    curve.materials.append(mats["wire"])
    wires = bpy.data.objects.new("fence_wire", curve)
    col.objects.link(wires)
    return [posts, tposts, wires]


def gate(
    col, mats: dict, ground: Ground, lay: proplayout.Layout
) -> bpy.types.Object | None:
    """A 16 ft galvanised tube gate, closed across the road between the gate posts."""
    if not lay.gate:
        return None
    gx, gy = lay.gate["pos"]
    w = proplayout.GATE_WIDTH
    z0 = min(ground.z(gx - w / 2, gy), ground.z(gx + w / 2, gy))
    p = Parts()
    r = 0.022
    x0, x1 = -w / 2 + 0.05, w / 2 - 0.05
    for h in (0.25, 0.5, 0.75, 1.0, 1.25):
        p.cyl((x0, 0, h), (x1, 0, h), r, 0, segs=6)
    for x in (x0, x1, 0.0):
        p.cyl((x, 0, 0.2), (x, 0, 1.3), r * 1.3, 0, segs=6)
    p.cyl((x0, 0, 0.25), (0.0, 0, 1.25), r, 0, segs=6)
    ob = p.object("ranch_gate", [mats["galv"]], col)
    _place(ob, Vector((gx, gy, z0)), lay.gate.get("yaw", 0.0))
    return ob


def clear_grass(terrain: bpy.types.Object, lay: proplayout.Layout) -> int:
    """No grass tufts on the road or the trough pad: zero the terrain's baked grass density there."""
    me = terrain.data
    attr = me.attributes.get("grass_base")
    if attr is None:
        return 0
    n = len(me.vertices)
    co = np.zeros(n * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    base = np.zeros(n, dtype=np.float32)
    attr.data.foreach_get("value", base)
    kd = KDTree(len(lay.road))
    for i, (x, y) in enumerate(lay.road):
        kd.insert((x, y, 0.0), i)
    kd.balance()
    x0, y0 = lay.road.min(axis=0) - 5
    x1, y1 = lay.road.max(axis=0) + 5
    idx = np.nonzero(
        (co[:, 0] > x0) & (co[:, 0] < x1) & (co[:, 1] > y0) & (co[:, 1] < y1)
    )[0]
    hits = 0
    for i in idx:
        _c, _j, d = kd.find((float(co[i, 0]), float(co[i, 1]), 0.0))
        if d < proplayout.ROAD_HALF * 1.05:
            base[i] = 0.0
            hits += 1
    if lay.trough:
        tx, ty = lay.trough["pos"]
        d = np.hypot((co[:, 0] - tx) / 1.25, co[:, 1] - ty)
        m = d < 4.0
        base[m] *= np.clip((d[m] - 2.5) / 1.5, 0, 1)
        hits += int(m.sum())
    attr.data.foreach_set("value", base)
    me.update()
    return hits


def build(
    world,
    terrain: bpy.types.Object,
    col: bpy.types.Collection,
    lay: proplayout.Layout | None = None,
) -> dict:
    if lay is None:
        oaks = np.array([o["pos"][:2] for o in world.oaks]) if world.oaks else None
        lay = proplayout.layout(world.terrain.sample, world.swath, oaks)
    ground = Ground(terrain)
    mats = {
        "road": road_material(),
        "pad": pad_material(),
        "paint": paint_material(),
        "glass": plain("pickup_glass", palette.srgb("#0b0d10"), 0.06, coat=0.0),
        "tyre": plain("tyre", palette.srgb("#1b1a19"), 0.85),
        "trim": plain("pickup_trim", palette.srgb("#2a2b2c"), 0.5),
        "tail": plain("tail_light", palette.srgb("#8a1410"), 0.25),
        "lamp": plain("head_lamp", palette.srgb("#d8dcdc"), 0.1),
        "galv": galvanised_material(),
        "water": plain("trough_water", palette.srgb("#1d2522"), 0.04),
        "post": wood_post_material(),
        "wire": plain("fence_wire", palette.srgb("#5d5b55"), 0.6, metal=0.6),
        "tpost": plain("fence_tpost", palette.srgb("#3f4a3a"), 0.55, metal=0.4),
    }
    road = bpy.data.objects.new(
        "ranch_road",
        draped_strip(
            "ranch_road", lay.road, proplayout.ROAD_HALF, ROAD_COLUMNS, ground, 0.03
        ),
    )
    road.data.materials.append(mats["road"])
    col.objects.link(road)
    out = {"road": road, "layout": lay, "materials": list(mats.values())}
    out["fence"] = fence(col, mats, ground, lay)
    out["gate"] = gate(col, mats, ground, lay)
    if lay.trough:
        pad = bpy.data.objects.new(
            "trough_pad", pad_mesh("trough_pad", lay.trough["pos"], 6.0, ground, 0.025)
        )
        pad.data.materials.append(mats["pad"])
        col.objects.link(pad)
        out["trough"] = trough(col, mats, ground, lay.trough["pos"], lay.trough["yaw"])
    if lay.pickup:
        out["pickup"] = pickup(col, mats, ground, lay.pickup["pos"], lay.pickup["yaw"])
    for ob in col.objects:
        ob.visible_shadow = True
    n = clear_grass(terrain, lay)
    print(
        f"[props] road {len(lay.road)} m, {len(lay.posts)} posts, gate {bool(lay.gate)}, "
        f"trough {bool(lay.trough)}, pickup at {np.round(lay.pickup.get('pos', []), 1)}, "
        f"grass cleared at {n} terrain verts"
    )
    return out
