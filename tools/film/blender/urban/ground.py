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
        tilt = rng.normal(0, 0.0012, 2)
        dz = rng.normal(0, 0.0012)
        if i == L.HEAVE["slab"]:
            # Pivot about the slab's low (-x) end, as slab_top() describes.
            t = math.radians(L.HEAVE["tilt_deg"])
            dz = L.HEAVE["rise"] * 0.4 + math.tan(t) * (L.SLAB / 2)
            tilt = (0.0, -t)
        ob.location.z += dz
        ob.rotation_euler = (
            tilt[1] * 0.3,
            -tilt[1] if i == L.HEAVE["slab"] else tilt[0],
            0.0,
        )
        out.append(ob)
    return out


def wear(col):
    """Hairline cracks and flattened gum on the slabs: thin dark decals a hair above the top."""
    crack = M.plain("urban_crack", srgb("#2b2824"), rough=0.9)
    gum = M.plain("urban_gum", srgb("#3a3733"), rough=0.6, noise=0.5)
    rng = np.random.default_rng(17)
    for k, line in enumerate(L.CRACKS):
        verts, faces = [], []
        pts = []
        for (x0, y0), (x1, y1) in itertools.pairwise(line):
            for s in np.linspace(0, 1, 9)[:-1]:
                pts.append(
                    (
                        x0 + (x1 - x0) * s + rng.normal(0, 0.006),
                        y0 + (y1 - y0) * s + rng.normal(0, 0.006),
                    )
                )
        pts.append(line[-1])
        for i, (x, y) in enumerate(pts):
            w = 0.0022 + 0.0015 * rng.random()
            nx, ny = (
                pts[min(i + 1, len(pts) - 1)][1] - pts[max(i - 1, 0)][1],
                -(pts[min(i + 1, len(pts) - 1)][0] - pts[max(i - 1, 0)][0]),
            )
            n = math.hypot(nx, ny) or 1.0
            z = float(L.slab_top(x)) + 0.0006
            verts += [
                (x + w * nx / n, y + w * ny / n, z),
                (x - w * nx / n, y - w * ny / n, z),
            ]
        faces = [(2 * i, 2 * i + 1, 2 * i + 3, 2 * i + 2) for i in range(len(pts) - 1)]
        me = bpy.data.meshes.new(f"crack_{k}")
        me.from_pydata(verts, [], faces)
        me.materials.append(crack)
        col.objects.link(bpy.data.objects.new(f"crack_{k}", me))
    for k, (x, y) in enumerate(L.GUM):
        r = 0.008 + 0.006 * rng.random()
        bm = bmesh.new()
        bmesh.ops.create_circle(bm, cap_ends=True, segments=12, radius=r)
        for v in bm.verts:
            v.co.x *= 1 + 0.25 * rng.random()
        me = bpy.data.meshes.new(f"gum_{k}")
        bm.to_mesh(me)
        bm.free()
        me.materials.append(gum)
        ob = bpy.data.objects.new(f"gum_{k}", me)
        ob.location = (x, y, float(L.slab_top(x)) + 0.0007)
        ob.rotation_euler.z = rng.uniform(0, 3)
        col.objects.link(ob)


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
