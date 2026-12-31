"""Blender model primitives. Dimensions in mm, Z up, front along X."""

import base64
import json
import struct
from math import cos, pi, sin, sqrt, tau
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from surfaces import instruments, patches

X = Matrix.Rotation(pi / 2, 3, "Y") @ Matrix.Rotation(pi / 2, 3, "Z")
Y = Matrix.Rotation(-pi / 2, 3, "X")
Z = Matrix.Identity(3)


def rot(a, axis="Z"):
    return Matrix.Rotation(a, 3, axis)


parts = {}
part = None


def select(name):
    global part
    part = parts.setdefault(name, [])


def mesh(mat, p, A, vs, fs, uv=None, smooth=True, custom_normals=None):
    """Use split normals at hard edges, and area weighted normals on bevelled parts."""
    m = bpy.data.meshes.new(mat)
    m.from_pydata(vs, [], fs)
    m.update()
    if smooth == "weight":
        normals = [Vector() for _ in vs]
        for f in m.polygons:
            for i in f.vertices:
                normals[i] += f.normal * f.area
        normals = [n.normalized() for n in normals]
    elif smooth:
        for f in m.polygons:
            f.use_smooth = True
    m.calc_loop_triangles()
    origin = Vector(p)
    points = [origin + A @ v.co for v in m.vertices]
    for tri in m.loop_triangles:
        verts = []
        for i in tri.vertices:
            n = (
                custom_normals[i]
                if custom_normals is not None
                else normals[i]
                if smooth == "weight"
                else m.vertices[i].normal
                if smooth
                else tri.normal
            )
            u, v = uv[i] if uv else (0.5, 0.5)
            x, y, w, h = patches[mat]
            tex = ((x + 10 + (w - 20) * u) / 1024, (y + 10 + (h - 20) * v) / 1024)
            verts.append((points[i], A @ n, tex, mat))
        part.append(verts)
    bpy.data.meshes.remove(m)


def box(mat, p, size, b=0, A=Z, steps=2):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1)
    for v in bm.verts:
        v.co = Vector([x * s for x, s in zip(v.co, size)])
    if b:
        bmesh.ops.bevel(
            bm,
            geom=list(bm.edges),
            offset=b,
            segments=steps,
            affect="EDGES",
            clamp_overlap=True,
        )
    bm.verts.index_update()
    vs = [tuple(v.co) for v in bm.verts]
    fs = [[v.index for v in f.verts] for f in bm.faces]
    bm.free()
    # Project grain on the two longest axes, at a consistent scale.
    u, v, _ = sorted(range(3), key=lambda i: -size[i])
    uv = [(0.5 + 0.94 * a[u] / size[u], 0.5 + 0.94 * a[v] / size[u]) for a in vs]
    mesh(mat, p, A, vs, fs, uv, "weight" if b else False)


def lathe(mat, p, profile, A=Z, n=48, flat=False, pitch=0):
    """Radial section, from the bottom up along the outer wall."""
    vs = []
    uv = []
    fs = []
    h = len(profile)
    lo = min(z for r, z in profile)
    hi = max(z for r, z in profile)
    for i in range(n + 1):
        a = tau * i / n
        for j, (r, z) in enumerate(profile):
            vs.append((r * cos(a), r * sin(a), z + pitch * i / n))
            uv.append((i / n, 1 - (z - lo) / max(0.01, hi - lo)))
            if i and j:
                k = i * h + j
                fs.append((k - h - 1, k - 1, k, k - h))
    mesh(mat, p, A, vs, fs, uv, not flat)


def face(mat, p, r, A=Z, n=48):
    vs = [(r * cos(tau * i / n), r * sin(tau * i / n), 0) for i in range(n)]
    mesh(
        mat,
        p,
        A,
        vs,
        [list(range(n))],
        [(0.5 + x / r * 0.5, 0.5 - y / r * 0.5) for x, y, z in vs],
    )


def cyl(mat, p, r, h, b=0, A=Z, n=32):
    z = h / 2
    section = (
        [(r - b, -z), (r, -z + b), (r, z - b), (r - b, z)] if b else [(r, -z), (r, z)]
    )
    lathe(mat, p, section, A, n, n <= 8)
    for s in [-1, 1]:
        face(
            mat,
            Vector(p) + A @ Vector((0, 0, s * z)),
            r - b,
            A if s > 0 else A @ rot(pi, "X"),
            n,
        )


def screw(p, r, A=Z, n=12):
    cyl("steel", p, r, r * 0.32, r * 0.12, A, n)
    face("void", Vector(p) + A @ Vector((0, 0, 0.18 * r)), r * 0.54, A, 6)


def export(folder, name):
    # Short-range hemispherical visibility on each rigid assembly. Keep moving
    # pieces out of one another's bakes so that a rotating shadow can't stick.
    vertices = {}
    indices = []
    ranges = {}
    precision = {"drone": 52, "state": 40}.get(name, 80)
    for key, tris in parts.items():
        start = len(indices)
        tree = BVHTree.FromPolygons(
            [v[0] for t in tris for v in t],
            [range(i, i + 3) for i in range(0, len(tris) * 3, 3)],
            all_triangles=True,
        )
        visibility = {}
        for tri in tris:
            for p, n, uv, mat in tri:
                pos = tuple(round(32768 + x * precision) for x in p)
                normal = tuple(round(127 * x) for x in n)
                keypoint = (pos, normal)
                if keypoint not in visibility:
                    blocked = 0
                    if (
                        mat
                        not in (
                            "print",
                            "satin",
                            "coat",
                            "guard",
                            "trim",
                            "boot",
                            "flange",
                            "objective",
                            "fresnel",
                            "lcd",
                            "grille",
                            "anodised",
                        )
                        and not (name == "phone" and mat == "label")
                        and n.length > 0
                        and key not in ("glass", "shadow")
                        and not key.startswith("far")
                    ):
                        t = n.orthogonal().normalized()
                        v = n.cross(t)
                        for i in range(16):
                            a = i * 2.399963
                            f = (i + 0.5) / 16
                            direction = n * sqrt(1 - f) + (
                                t * cos(a) + v * sin(a)
                            ) * sqrt(f)
                            d = tree.ray_cast(p + n * 0.12, direction, 26)[3]
                            if d is not None:
                                blocked += 1 - d / 26
                    visibility[keypoint] = round(255 - 205 * blocked / 16)
                kind = 127 if mat == "light" else 64 if mat in ("optic", "glass") else 0
                # Negative finish flags distinguish a thin film and curved water.
                if name == "leak" and mat in ("glass", "optic"):
                    kind = -64 if mat == "glass" else (-127 if key == "drop" else -96)
                if name == "weather" and mat in ("print", "white", "red"):
                    kind = 32
                att = (
                    pos + (visibility[keypoint] * 257,),
                    normal + (kind,),
                    tuple(round(x * 65535) for x in uv),
                )
                indices.append(vertices.setdefault(att, len(vertices)))
        ranges[key] = [start, len(indices) - start]
        print(key, (len(indices) - start) // 3, "triangles")
    raw = b"".join(
        struct.pack("<" + fmt, *v[i])
        for i, fmt in enumerate(("4H", "4b", "2H"))
        for v in vertices
    )
    raw += struct.pack(f"<{len(indices)}H", *indices)
    Path(folder, name + ".json").write_text(
        json.dumps(
            {
                "studio": 1,
                **({"finishMaps": "instruments"} if name in instruments else {}),
                "verts": len(vertices),
                "idx": len(indices),
                "parts": ranges,
                "lo": -32.768 / precision,
                "hi": 32.767 / precision,
                "bytes": base64.b64encode(raw).decode(),
            }
        )
    )


def shadow(p, width, depth):
    select("shadow")
    mesh(
        "print",
        p,
        Z,
        [
            (-width, -depth, 0),
            (width, -depth, 0),
            (width, depth, 0),
            (-width, depth, 0),
        ],
        [(0, 1, 2, 3)],
        [(0, 0), (1, 0), (1, 1), (0, 1)],
    )


def rod(mat, a, b, r, n=12, bevel=0):
    a, b = Vector(a), Vector(b)
    d = b - a
    cyl(
        mat, (a + b) * 0.5, r, d.length, bevel, d.to_track_quat("Z", "Y").to_matrix(), n
    )


def cable(mat, points, r, n=10):
    points = [Vector(p) for p in points]
    vs = []
    fs = []
    u = Vector((0, 1, 0))
    for j, p in enumerate(points):
        direction = (
            points[min(j + 1, len(points) - 1)] - points[max(j - 1, 0)]
        ).normalized()
        v = direction.cross(u).normalized()
        u = v.cross(direction)
        for i in range(n):
            a = tau * i / n
            vs.append(tuple(p + r * (u * cos(a) + v * sin(a))))
            if j:
                k = j * n + i
                l = j * n + (i + 1) % n
                fs.append((k - n, l - n, l, k))
    mesh(mat, (0, 0, 0), Z, vs, fs)


def decal(mat, p, width, height, A=Z):
    w, h = width / 2, height / 2
    mesh(
        mat,
        p,
        A,
        [(-w, -h, 0), (w, -h, 0), (w, h, 0), (-w, h, 0)],
        [(0, 1, 2, 3)],
        [(0, 1), (1, 1), (1, 0), (0, 0)],
    )


def panel(mat, p, width, height, depth, radius, bevel, A=X, n=8, steps=3):
    """Filleted rectangular moulding. Separate plan radius and tooling radius.

    Devote a whole edge to each straight. Arc normals are analytic so a thin
    face or an irregular triangulation cannot bend the highlight.
    """
    assert 0 < bevel < min(radius, depth / 2) and radius < min(width, height) / 2
    vs, fs, uv, normals = [], [], [], []
    count = (n + 1) * 4
    rings = [(-1, (i / steps - 1) * pi / 2) for i in range(steps + 1)]
    rings += [(1, i / steps * pi / 2) for i in range(steps + 1)]
    for row, (sign, b) in enumerate(rings):
        r = radius - bevel + bevel * cos(b)
        z = sign * (depth / 2 - bevel) + bevel * sin(b)
        for q, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
            for j in range(n + 1):
                a = (q + j / n) * pi / 2
                x = sx * (width / 2 - radius) + r * cos(a)
                y = sy * (height / 2 - radius) + r * sin(a)
                vs.append((x, y, z))
                normals.append(Vector((cos(a) * cos(b), sin(a) * cos(b), sin(b))))
                uv.append((0.5 + x / width, 0.5 - y / height))
                if row:
                    i = len(vs) - 1
                    k = row * count + (i + 1) % count
                    fs.append((i - count, k - count, k, i))
    fs.extend([tuple(reversed(range(count))), tuple(range(len(vs) - count, len(vs)))])
    mesh(mat, p, A, vs, fs, uv, custom_normals=normals)
