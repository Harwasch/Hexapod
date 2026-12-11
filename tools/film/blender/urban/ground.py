"""The street section as geometry: sidewalk slabs, verge soil, kerbs, gutter, road and far ground."""

from __future__ import annotations

import itertools
import math

import bmesh
import bpy
import numpy as np
from world.palette import srgb

from . import layout as L
from . import materials as M


def box(name, x0, x1, y0, y1, z0, z1, mat, col, bevel=0.0, segs=2, rot=None):
    """An axis-aligned box (optionally bevelled), origin at its centre."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(x1 - x0, y1 - y0, z1 - z0), verts=bm.verts)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    ob.location = ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)
    if rot is not None:
        ob.rotation_euler = rot
    me.materials.append(mat)
    if bevel:
        m = ob.modifiers.new("bevel", "BEVEL")
        m.width = bevel
        m.segments = segs
        m.limit_method = "ANGLE"
    for p in me.polygons:
        p.use_smooth = True
    col.objects.link(ob)
    return ob


def grid(name, xs, ys, zfn, mat, col):
    """A height-field mesh over the xs x ys grid, z from zfn(X, Y)."""
    X, Y = np.meshgrid(xs, ys, indexing="xy")
    Z = zfn(X, Y)
    nx, ny = len(xs), len(ys)
    verts = np.stack([X, Y, Z], -1).reshape(-1, 3)
    idx = np.arange(nx * ny).reshape(ny, nx)
    a, b = idx[:-1, :-1].ravel(), idx[:-1, 1:].ravel()
    c, d = idx[1:, 1:].ravel(), idx[1:, :-1].ravel()
    faces = np.stack([a, b, c, d], -1)
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(verts))
    me.vertices.foreach_set("co", verts.astype(np.float32).ravel())
    me.loops.add(faces.size)
    me.loops.foreach_set("vertex_index", faces.astype(np.int32).ravel())
    me.polygons.add(len(faces))
    me.polygons.foreach_set("loop_start", (np.arange(len(faces)) * 4).astype(np.int32))
    me.polygons.foreach_set("loop_total", np.full(len(faces), 4, np.int32))
    me.update()
    me.validate()
    me.polygons.foreach_set("use_smooth", np.ones(len(me.polygons), bool))
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    col.objects.link(ob)
    return ob


def sidewalk(col, mat):
    """1.5 m slabs with tooled, bevelled edges and a 6 mm joint; each sits a hair off level,
    and the one over the tree's roots is lifted and tilted (the classic city trip hazard)."""
    rng = np.random.default_rng(11)
    y0, y1 = L.SIDEWALK
    out = []
    for i in range(int(L.X_RANGE[0] / L.SLAB), int(L.X_RANGE[1] / L.SLAB)):
        x0 = i * L.SLAB + 0.003
        x1 = (i + 1) * L.SLAB - 0.003
        ob = box(
            f"slab_{i:+03d}",
            x0,
            x1,
            y0,
            y1,
            -L.SLAB_T,
            0.0,
            mat,
            col,
            bevel=0.009,
            segs=3,
        )
        # Off level by a fraction of a millimetre (decals sit 1.5 mm up, so they stay on top).
        tilt = rng.normal(0, 0.0003, 2)
        dz = rng.normal(0, 0.0003)
        if i == L.HEAVE["slab"]:
            # Pivot about the slab's low (-x) end, exactly as slab_top() describes.
            t = math.radians(L.HEAVE["tilt_deg"])
            dz = L.HEAVE["rise"] * 0.4 + math.tan(t) * (L.SLAB / 2)
            tilt = (0.0, -t)
        ob.location.z += dz
        ob.rotation_euler = (tilt[0] if i != L.HEAVE["slab"] else 0.0, tilt[1], 0.0)
        out.append(ob)
    return out


DECAL_LIFT = 0.0015


def _crack(name, line, mat, col, rng, width):
    pts = []
    for (x0, y0), (x1, y1) in itertools.pairwise(line):
        for s in np.linspace(0, 1, 13)[:-1]:
            pts.append(
                (
                    x0 + (x1 - x0) * s + rng.normal(0, 0.004),
                    y0 + (y1 - y0) * s + rng.normal(0, 0.004),
                )
            )
    pts.append(line[-1])
    verts = []
    for i, (x, y) in enumerate(pts):
        w = width * (0.5 + rng.random())
        a, b = pts[min(i + 1, len(pts) - 1)], pts[max(i - 1, 0)]
        nx, ny = a[1] - b[1], -(a[0] - b[0])
        n = math.hypot(nx, ny) or 1.0
        z = float(L.slab_top(x)) + DECAL_LIFT
        verts += [
            (x + w * nx / n, y + w * ny / n, z),
            (x - w * nx / n, y - w * ny / n, z),
        ]
    faces = [(2 * i, 2 * i + 1, 2 * i + 3, 2 * i + 2) for i in range(len(pts) - 1)]
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.materials.append(mat)
    col.objects.link(bpy.data.objects.new(name, me))
    return pts


def _disc(name, x, y, rx, ry, mat, col, rng, segs=20):
    bm = bmesh.new()
    bmesh.ops.create_circle(bm, cap_ends=True, segments=segs, radius=1.0)
    for v in bm.verts:
        v.co.x *= rx * (1 + 0.15 * rng.normal())
        v.co.y *= ry * (1 + 0.15 * rng.normal())
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    ob.location = (x, y, float(L.slab_top(x)) + DECAL_LIFT)
    ob.rotation_euler.z = rng.uniform(0, 3.1)
    col.objects.link(ob)
    return ob


def stain_material():
    """A soaked-in stain: darker, a touch warmer, fading out ragged toward its edge."""
    from world.nodes import new_material

    mat, t = new_material("urban_stain")
    out = t.n("ShaderNodeOutputMaterial")
    tc = t.n("ShaderNodeTexCoord")
    gen = tc.outputs["Generated"]
    d = t.vmath("DISTANCE", gen, (0.5, 0.5, 0.5), out=1)
    n = t.n(
        "ShaderNodeTexNoise",
        {"Vector": tc.outputs["Object"], "Scale": 9.0, "Detail": 6.0},
    ).outputs[0]
    edge = t.map_range(
        t.math("ADD", d, t.math("MULTIPLY", n, 0.35)),
        0.25,
        0.62,
        1.0,
        0.0,
        interp="SMOOTHSTEP",
    )
    dark = t.n(
        "ShaderNodeAttribute", attribute_name="darkness", attribute_type="OBJECT"
    ).outputs["Fac"]
    bsdf = t.n(
        "ShaderNodeBsdfPrincipled",
        {
            "Base Color": srgb("#3e352b"),
            "Roughness": 0.7,
            "Alpha": t.math("MULTIPLY", edge, dark),
        },
    )
    t.link(bsdf.outputs[0], out.inputs["Surface"])
    return mat


def wear(col):
    """What a city sidewalk collects: dirt packed in every joint, hairline cracks with a branch
    or two, flattened gum, and old soaked-in stains. Decals 1.5 mm above the slab tops."""
    crack = M.plain("urban_crack", srgb("#1d1a17"), rough=0.95)
    gum = M.plain("urban_gum", srgb("#2c2a28"), rough=0.55, noise=0.6)
    grit = M.plain("urban_joint_grit", srgb("#4a4035"), rough=1.0, noise=0.6)
    rng = np.random.default_rng(17)
    y0, y1 = L.SIDEWALK
    for i in range(int(L.X_RANGE[0] / L.SLAB) + 1, int(L.X_RANGE[1] / L.SLAB)):
        x = i * L.SLAB
        box(f"joint_{i:+03d}", x - 0.004, x + 0.004, y0, y1, -0.03, -0.006, grit, col)
    for k, line in enumerate(L.CRACKS):
        pts = _crack(f"crack_{k}", line, crack, col, rng, 0.0022)
        # A short branch off the middle.
        mx, my = pts[len(pts) // 2]
        br = (
            (mx, my),
            (mx + rng.normal(0.1, 0.05), my + rng.normal(0, 0.08)),
            (mx + rng.normal(0.2, 0.05), my + rng.normal(0, 0.12)),
        )
        _crack(f"crack_{k}_branch", br, crack, col, rng, 0.0013)
    for k, (x, y) in enumerate(L.GUM):
        r = 0.009 + 0.008 * rng.random()
        _disc(f"gum_{k}", x, y, r, r * rng.uniform(0.8, 1.0), gum, col, rng, segs=14)
    smat = stain_material()
    for k, ((x, y), (rx, ry), dark) in enumerate(L.STAINS):
        ob = _disc(f"stain_{k}", x, y, rx, ry, smat, col, rng, segs=32)
        ob["darkness"] = dark
        ob.location.z -= 0.0005


def build(col, assets):
    mats = {
        "concrete": M.concrete(assets),
        "kerb": M.concrete(
            assets, "urban_kerb", tint=(0.93, 0.92, 0.9), edge_dirt=False
        ),
        "asphalt": M.asphalt(assets),
        "soil": M.soil(assets),
        "far_soil": M.plain("urban_far_ground", srgb("#8f7d58"), rough=0.95, noise=0.5),
        "line": M.paint_line(),
        # Bark mulch under the hedge: dark, so the shrubs' raised skirts show shade, not a
        # pale sunlit strip that repeats between their stems.
        "mulch": M.plain("urban_mulch", srgb("#3b2a1c"), rough=0.97, noise=0.6),
    }
    parts = {"slabs": sidewalk(col, mats["concrete"])}
    xs = np.arange(L.X_RANGE[0], L.X_RANGE[1] + 1e-6, 0.04)
    ys = np.linspace(L.VERGE[0] - 0.02, L.VERGE[1] + 0.02, 48)
    parts["verge"] = grid("verge", xs, ys, L.verge_z, mats["soil"], col)
    x0, x1 = L.X_RANGE
    k0, k1 = L.KERB
    parts["kerb"] = box(
        "kerb", x0, x1, k0, k1, -0.32, 0.0, mats["kerb"], col, bevel=0.02, segs=4
    )
    box(
        "gutter",
        x0,
        x1,
        L.GUTTER[0],
        L.GUTTER[1],
        -0.3,
        L.ROAD_Z + 0.008,
        mats["kerb"],
        col,
        bevel=0.004,
    )
    road = grid(
        "road",
        np.linspace(x0, x1, 121),
        np.linspace(L.ROAD[0], L.ROAD[1], 18),
        lambda X, Y: (
            L.ROAD_Z
            + 0.012 * np.sin(math.pi * (Y - L.ROAD[0]) / (L.ROAD[1] - L.ROAD[0]))
        ),
        mats["asphalt"],
        col,
    )
    parts["road"] = road
    box(
        "far_kerb",
        x0,
        x1,
        *L.FAR_KERB,
        -0.32,
        0.0,
        mats["kerb"],
        col,
        bevel=0.02,
        segs=4,
    )
    box("far_walk", x0, x1, *L.FAR_WALK, -0.1, 0.0, mats["concrete"], col, bevel=0.006)
    box(
        "hedge_bed",
        x0,
        x1,
        L.FAR_WALK[1],
        L.HEDGE_Y + 1.2,
        -0.03,
        -0.012,
        mats["mulch"],
        col,
    )
    grid(
        "far_ground",
        np.linspace(-120, 120, 49),
        np.linspace(L.FAR_WALK[1], 160, 30),
        lambda X, Y: -0.02 + 0.0 * X,
        mats["far_soil"],
        col,
    )
    grid(
        "behind_ground",
        np.linspace(-60, 60, 13),
        np.linspace(-40, L.SIDEWALK[0], 6),
        lambda X, Y: -0.02 + 0.0 * X,
        mats["soil"],
        col,
    )
    wear(col)
    # A bike-lane line 1.6 m out from the gutter and a parking edge line on the far side.
    for name, y in (("line_bike", L.ROAD[0] + 1.6), ("line_park", L.ROAD[1] - 2.3)):
        box(
            name,
            x0,
            x1,
            y - 0.075,
            y + 0.075,
            L.ROAD_Z + 0.008,
            L.ROAD_Z + 0.0115,
            mats["line"],
            col,
        )
    return parts, mats
