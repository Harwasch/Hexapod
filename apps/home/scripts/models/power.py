"""Split-core current transformer closed around a stranded feeder."""

from math import cos, pi, sin, tau

import bmesh
from geometry import (
    X,
    Y,
    Z,
    box,
    cable,
    cyl,
    face,
    mesh,
    panel,
    parts,
    rot,
    screw,
    select,
    shadow,
)


def jaw(mat, sign):
    # A continuous wall around a clear opening, with a narrow mating gap.
    outline = [
        (27, 0.25),
        (27, 21),
        (20, 28),
        (-20, 28),
        (-27, 21),
        (-27, 0.25),
        (-14, 0.25),
        (-14, 10),
        (-10, 14),
        (10, 14),
        (14, 10),
        (14, 0.25),
    ]
    bm = bmesh.new()
    layers = [[bm.verts.new((y, z, d)) for y, z in outline] for d in (-14, 14)]
    for layer in layers:
        bm.faces.new(layer)
    for i in range(len(outline)):
        bm.faces.new([layers[0][i - 1], layers[1][i - 1], layers[1][i], layers[0][i]])
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bmesh.ops.bevel(
        bm,
        geom=list(bm.edges),
        offset=1.55,
        segments=5,
        affect="EDGES",
        clamp_overlap=True,
    )
    bm.verts.index_update()
    bm.normal_update()
    # Keep the tool faces planar. Interpolate only inside the bevels.
    normals = []
    for v in bm.verts:
        plane = max(v.link_faces, key=lambda f: f.calc_area())
        normals.append((plane.normal if plane.calc_area() > 70 else v.normal).copy())
    mesh(
        mat,
        (0, 0, 9),
        X if sign > 0 else X @ rot(pi),
        [tuple(v.co) for v in bm.verts],
        [[v.index for v in f.verts] for f in bm.faces],
        custom_normals=normals,
    )
    bm.free()


def model():
    select("clamp")
    # Cable is continuous through the jaws. Short stripped end at the front.
    cyl("boot", (0, 0, 7), 10.8, 166, 0.6, X, 72)
    cyl("trim", (83.15, 0, 7), 8.9, 1, 0.18, X, 64)
    cyl("anodised", (84.75, 0, 7), 6.3, 3, 0.25, X, 56)
    for count, r in [(1, 0), (6, 2.65), (12, 5.23)]:
        for j in range(count):
            a = j * tau / count
            cyl("anodised", (87.6, r * cos(a), 7 + r * sin(a)), 1.26, 4.7, 0.16, X, 12)
    face("anodised", (-83.06, 0, 7), 6.38, rot(pi) @ X)
    jaw("satin", 1)
    jaw("trim", -1)
    for s in [-1, 1]:
        box("boot", (0, 20 * s, 9), (27.6, 12, 1.3), 0.36)
        for z in [-9, 27]:
            y = 19 * s
            face("boot", (14.11, y, z), 2.85, X, 32)
            screw((14.3, y, z), 2, X, 24)
    # Pin and over-centre catch.
    for x in [-10, 0, 10]:
        cyl("guard" if x == 0 else "trim", (x, 27, 9), 4.9, 9.6, 0.6, X, 32)
    cyl("steel", (0, 27, 9), 2.6, 30.4, 0.32, X, 32)
    panel("boot", (0, -27, 8), 25, 22, 4, 2.7, 1, rot(pi / 2, "X"))
    panel("satin", (0, -30, 8), 24, 18, 4, 2.6, 1, rot(pi / 2, "X"))
    for i in range(4):
        box("satin", (0, -32.2, 4 + i * 2.55), (19, 1.5, 1.2), 0.49, steps=2)
    panel("boot", (0, 0, -18.7), 27, 40, 2.8, 4, 0.72, Z)
    panel("guard", (0, 0, -21.9), 27, 40, 5, 4, 1.15, Z)
    panel("trim", (0, 0, -24.1), 25, 38, 2, 3.6, 0.8, Z)
    for i in [-1, 1]:
        screw((0, 14 * i, -25.14), 1.85, rot(pi, "X"), 16)
    cyl("alloy", (0, 0, -25.6), 8, 3, 0.53, n=6)
    # Moulded directional arrow on the cap.
    box("trim", (-2, 0, 37.13), (10, 2, 0.28))
    mesh("trim", (3, 0, 37.14), Z, [(0, -4, 0), (6, 0, 0), (0, 4, 0)], [(0, 1, 2)])
    panel("trim", (14.09, 0, 30), 19, 3.8, 0.38, 1.8, 0.17, n=5, steps=1)
    panel("boot", (14.33, 0, 30), 16, 2.1, 0.22, 0.94, 0.09, n=4, steps=1)
    panel("light", (14.5, -5, 30), 3.9, 1.34, 0.2, 0.65, 0.08, n=4, steps=1)

    cyl("boot", (0, 0, -27), 6.3, 5, 0.67, n=32)
    for i in range(4):
        cyl("boot", (0, 0, -30 - i * 2), 5.2 - i * 0.54, 1.62, 0.25, n=24)
    cyl("trim", (0, 0, -32), 3.65, 9, 0.35, n=24)
    path = (
        [(0, 0, -36), (0, 0, -39)]
        + [
            (0, 11 - 11 * cos(t * pi / 40), -39 - 11 * sin(t * pi / 40))
            for t in range(1, 21)
        ]
        + [(0, 31, -50)]
    )
    cable("boot", path, 2.55, 16)
    cyl("trim", (0, 32, -50), 3.15, 5, 0.47, Y)
    for s in [-1, 1]:
        cyl("white" if s > 0 else "boot", (0, 40, -50 + s * 1.35), 1.22, 12, 0.2, Y)
        cyl("steel", (0, 48, -50 + s * 1.35), 0.9, 4.5, 0.18, Y, n=20)
    shadow((0, 0, -53), 46, 62)
    A = rot(-0.38)
    for tris in parts.values():
        for tri in tris:
            tri[:] = [(A @ p, A @ n, uv, mat) for p, n, uv, mat in tri]
