"""Survey quad and field case. Origins match Drone.body and Scan.map."""

from math import atan2, cos, pi, sin, sqrt, tau

from geometry import (
    X,
    Y,
    Z,
    box,
    cyl,
    decal,
    face,
    lathe,
    mesh,
    rod,
    rot,
    screw,
    select,
    shadow,
)
from mathutils import Vector


def fuselage(mat, sections):
    # Stations along X. A chamfered shoulder and narrow keel under the battery.
    vs = []
    fs = []
    uv = []
    for i, (x, w, b, t) in enumerate(sections):
        for j, (a, f) in enumerate(
            [
                (1, 0.3),
                (1, 0.65),
                (0.93, 0.85),
                (0.72, 0.98),
                (0.5, 1),
                (-0.5, 1),
                (-0.72, 0.98),
                (-0.93, 0.85),
                (-1, 0.65),
                (-1, 0.3),
                (-0.8, 0.08),
                (-0.55, 0),
                (0.55, 0),
                (0.8, 0.08),
            ]
        ):
            vs.append((x, a * w, b + (t - b) * f))
            uv.append(((x + 130) / 260, j / 14))
            if i:
                k = i * 14 + j
                l = i * 14 + (j + 1) % 14
                fs.append((k - 14, l - 14, l, k))
    fs.extend([tuple(reversed(range(14))), tuple(range(len(vs) - 14, len(vs)))])
    mesh(mat, (0, 0, 0), Z, vs, fs, uv)


def canopy(far):
    # One continuous swept section across the removable cover and nose.
    # Offsetting the end sections by quarter circles rounds the front and
    # back without averaging the cap normals into the shoulders.
    steps = 2 if far else 7
    profile = []
    for sy, sz, start, radius in [
        (1, 1, 0, 10),
        (-1, 1, 1, 10),
        (-1, -1, 2, 2),
        (1, -1, 3, 2),
    ]:
        for j in range(steps + 1):
            angle = (start + j / steps) * pi / 2
            profile.append((sy, sz, cos(angle), sin(angle), radius))

    def sweep(mat, stations):
        vs, normals, fs = [], [], []
        count = len(profile)
        for i, (x, inset, bend) in enumerate(stations):
            # The deck is flat over the battery. Both the height and width
            # of the nose meet it with a continuous first derivative.
            f = max(0, x - 14) / 107
            back = max(0, -76 - x) / 44
            width = 48 - 8 * f * f - 6 * back * back
            height = 40 - 19 * f * f - 6 * back * back
            dw = -16 * f / 107 + 12 * back / 44
            dh = -38 * f / 107 + 12 * back / 44
            for j, (sy, sz, ny, nz, r) in enumerate(profile):
                y = sy * (width - r - inset) + r * ny
                z = (height if sz > 0 else 3) - sz * (r + inset) + r * nz
                vs.append((x, y, z))
                slope = -sy * ny * dw - (nz * dh if sz > 0 else 0)
                normals.append(
                    Vector(
                        (sin(bend) + slope * cos(bend), ny * cos(bend), nz * cos(bend))
                    ).normalized()
                )
                if i:
                    k = i * count + j
                    l = i * count + (j + 1) % count
                    fs.append((k - count, l - count, l, k))
        if stations[0][2] == -pi / 2:
            fs.append(tuple(reversed(range(count))))
        if stations[-1][2] == pi / 2:
            fs.append(tuple(range(len(vs) - count, len(vs))))
        mesh(mat, (0, 0, 0), Z, vs, fs, custom_normals=normals)

    def lip(x, r, sign):
        return [
            (x + r * sin(a), r * (1 - cos(a)), a)
            for a in [sign * pi * j / (2 * steps) for j in range(1, steps + 1)]
        ]

    rear = lip(-114, 6, -1)[::-1] + [(x, 0, 0) for x in (-114, -103, -92, -76)]
    front = [(14 + 101 * j / (steps + 1), 0, 0) for j in range(steps + 2)] + lip(
        115, 6, 1
    )
    if far:
        sweep("satin", rear + front)
    else:
        # Narrow recessed joint. Neither edge shares a face with the gasket.
        sweep("satin", rear + [(11.7, 0, 0), (12.25, 0.25, 0.45), (12.5, 0.75, 1.2)])
        sweep("rubber", [(12.5, 0.75, 0), (13.5, 0.75, 0)])
        sweep("satin", [(13.5, 0.75, -1.2), (13.75, 0.25, -0.45)] + front)


def aircraft(far):
    select("fardrone" if far else "drone")
    fuselage(
        "carbon",
        [
            (-124, 28, -12, 8),
            (-110, 41, -25, 12),
            (-66, 48, -35, 13),
            (48, 49, -36, 12),
            (85, 47, -30, 10),
            (113, 39, -23, 8),
            (120, 30, -12, 6),
        ],
    )
    canopy(far)
    if not far:
        box("black", (-60, 0, 40.35), (28, 12, 1), 0.45)
        for i in range(4):
            box("light", (-69 + i * 5.8, 0, 41.05), (2, 7, 0.5), 0.23, steps=1)
        for s in [-1, 1]:
            box("black", (-30, s * 47.4, 15), (75, 4, 15), 1.8)
            for i in range(11):
                box(
                    "guard",
                    (-61 + 6.25 * i, s * 49.5, 15),
                    (2.4, 1.8, 12),
                    0.65,
                    rot(0.3, "Y"),
                    1,
                )
            box("rubber", (-84, s * 46, 15), (21, 8, 9), 2)
            for i in range(4):
                box("carbon", (-90 + i * 4, s * 50, 15), (1.6, 1, 6), 0.3, steps=1)
            box("amber", (69, s * 46, 14), (21, 1.8, 4), 0.6)
            for x in [-50, 40]:
                screw((x, 49 * s, -12), 2.4, Y if s == 1 else Y @ rot(pi, "X"))
        box("black", (-118, 0, -6), (16, 48, 24), 4)
        for i in range(6):
            box("carbon", (-126, 0, -14 + i * 3.25), (2, 39, 1.6), 0.7, steps=1)
        # A dark forward fairing, with the camera carried underneath.
        box("black", (119, 0, 6), (11, 63, 17), 5)
        for i in range(9):
            box("void", (124.7, 5 * i - 20, 6), (1, 2.8, 10), 0.45, steps=1)
    for s in [-1, 1]:
        rod("black", (82, s * 20, -20), (98, s * 26, -58), 5, 8)
        cyl("alloy", (100, s * 26, -58), 10, 6, 1, Y, 12)
        # Low skids with replaceable rubber feet.
        rod("carbon", (-87, s * 56, -88), (92, s * 56, -88), 3.7, 8)
        for q in [-1, 1]:
            rod("black", (q * 53, s * 31, -22), (q * 73, s * 56, -88), 4.5, 8)
            if not far:
                rod("rubber", (q * 65, s * 56, -88), (q * 87, s * 56, -88), 5.5, 12, 1)
            motor(q, s, far)


def rail(c, far):
    # Continuous radial normals across the closing sector. The distant
    # guard keeps a solid return lip when the whole rotor spans a few pixels.
    profile = (
        [(114, 4, -1, -1), (120, 4, 1, -1), (120, 16, 1, 1), (114, 16, -1, 1)]
        if far
        else [
            (115, 5, -0.55, -1),
            (118, 5, 0.5, -1),
            (119.5, 6.5, 1, -0.25),
            (119.5, 14.5, 1, 0.25),
            (118, 16, 0.5, 1),
            (115, 16, -0.55, 1),
            (114.5, 15, -1, 0.12),
            (114.5, 6, -1, -0.12),
        ]
    )
    vs, fs, normals = [], [], []
    n = 32 if far else 96
    size = len(profile)
    for i in range(n):
        a = tau * i / n
        for j, (r, z, u, v) in enumerate(profile):
            vs.append((r * cos(a), r * sin(a), z))
            normals.append(Vector((u * cos(a), u * sin(a), v)).normalized())
            k = (j + 1) % size
            row = i * size
            next_row = (i + 1) % n * size
            fs.append((row + j, next_row + j, next_row + k, row + k))
    mesh("guard", c, Z, vs, fs, custom_normals=normals)


def motor(q, s, far):
    x, y = 135 * q, 155 * s
    a = atan2(123 * s, 75 * q)
    A = rot(a) @ rot(-0.072, "Y")
    # Tapered arm and folding hinge pin.
    box(
        "guard",
        ((x + 60 * q) / 2, (y + 32 * s) / 2, -11),
        (148, 21, 17),
        0 if far else 6,
        A,
    )
    cyl("alloy", (69 * q, 45 * s, -9), 18, 26, 1.5, Z, 10 if far else 20)
    if not far:
        box("satin", ((x + 60 * q) / 2, (y + 32 * s) / 2, -4), (129, 19, 8), 3.8, A)
        cyl("black", (69 * q, 45 * s, 5), 14, 5, 1, Z, 20)
        screw((69 * q, 45 * s, 8), 6)
        box("amber", (x - 31 * cos(a), y - 31 * sin(a), 3.6), (7, 18, 3), 1, A, 1)
    c = (x, y, 0)
    if far:
        cyl("black", c, 22, 34, 0, Z, 10)
        rail(c, far)
        for i in range(3):
            t = a + i * tau / 3
            rod("guard", (x, y, -16), (x + 116 * cos(t), y + 116 * sin(t), 6), 4, 6)
        return
    lathe("carbon", c, [(13, -29), (18, -27), (22, -20), (22, -6), (21, -4)], Z, 24)
    face("rubber", (x, y, -29), 13, rot(pi, "X"), 20)
    cyl("black", (x, y, -4), 20, 5, 1, Z, 20)
    cyl("alloy", (x, y, 4), 17, 12, 0.7, Z, 20)
    for i in range(12):
        t = i * tau / 12
        box("copper", (x + 17 * cos(t), y + 17 * sin(t), 3), (4, 6, 7), 1.6, rot(t), 1)
    lathe("black", c, [(17, 6), (21, 6), (21, 11), (20, 13), (13, 15), (8, 15)], Z, 28)
    cyl("steel", (x, y, 14), 8, 6, 1, Z, 16)
    for i in range(6):
        t = i * tau / 6
        cyl("void", (x + 14 * cos(t), y + 14 * sin(t), 14.6), 2.35, 0.8, 0, Z, 8)
    # A lightweight bump rail, carried by three moulded struts.
    rail(c, far)
    for i in range(3):
        t = a + i * tau / 3
        rod(
            "guard",
            (x + 18 * cos(t), y + 18 * sin(t), -16),
            (x + 117 * cos(t), y + 117 * sin(t), 6),
            3.25,
            8,
        )


def optics(far):
    select("fargimbal" if far else "gimbal")
    box("black", (0, 0, 0), (43, 46, 40), 4 if far else 9, steps=1 if far else 3)
    cyl("alloy", (22, 0, 0), 18, 13, 1, X, 12 if far else 32)
    cyl("black", (30, 0, 0), 16, 10, 1, X, 12 if far else 36)
    if far:
        face("optic", (35.2, 0, 0), 13, X, 12)
        return
    lathe("chrome", (0, 0, 0), [(16, 31), (16.3, 31), (16.3, 32), (16, 32)], X, 32)
    lathe("black", (0, 0, 0), [(14, 35.2), (12, 35.8), (11.5, 35.3)], X, 36)
    lathe("optic", (0, 0, 0), [(11.5, 35.3), (9, 36.5), (4, 37.2), (0, 37.4)], X, 36)
    face("glass", (37.5, 0, 0), 5, X, 24)
    for s in [-1, 1]:
        screw((0, s * 29, 0), 4, Y if s > 0 else Y @ rot(pi, "X"))


def prop(far):
    select("farprop" if far else "prop")
    if far:
        for i in range(3):
            mesh(
                "carbon",
                (0, 0, 19),
                rot(tau * i / 3),
                [
                    (0, -5, 0),
                    (71, -5, 0),
                    (111, 9, 0),
                    (109, 18, 0),
                    (71, 16, 0),
                    (0, 5, 0),
                ],
                [(0, 1, 2, 3, 4, 5)],
            )
        return
    cyl("black", (0, 0, 19), 10, 10, 1, Z, 20)
    screw((0, 0, 24), 4)
    # Sweep and pitch decay outboard. Thin closed airfoil with a warning stripe.
    stations = [
        (5, 0, 4, 0.58),
        (26, 1, 10, 0.43),
        (65, 5, 11, 0.24),
        (96, 10, 8, 0.15),
        (101, 11, 7, 0.14),
        (110, 14, 5, 0.13),
        (113, 16, 2, 0.12),
    ]
    for i in range(3):
        for j, (r, o, w, t) in enumerate(stations[:-1]):
            vs = []
            for R, O, W, T in stations[j : j + 2]:
                for u, h in [(-1, 0), (-0.4, 1.2), (0.6, 1), (1, 0), (0.1, -1)]:
                    vs.append((R, O + W * u, 19 + h + u * W * T))
            fs = [(k, k + 5, (k + 1) % 5 + 5, (k + 1) % 5) for k in range(5)]
            mesh("amber" if j == 3 else "carbon", (0, 0, 0), rot(tau * i / 3), vs, fs)


def pressed_panel(at, A):
    # Each strip runs from the flat sheet through a tangential pressing
    # to a flat crown. Shared boundaries have identical positions and normals.
    panel = []
    normals = []
    uv = []
    faces = []
    for rib in range(8):
        cy = (rib - 3.5) * 68
        rings = []
        for inset, height, tilt in [
            (0, 0, 0),
            (2, 0.5, 0.48),
            (4, 2.6, 0.96),
            (6, 4.7, 0.48),
            (8, 5.2, 0),
        ]:
            ring = []
            for sy, sz, corner in [(1, 1, 0), (-1, 1, 1), (-1, -1, 2), (1, -1, 3)]:
                for j in range(6):
                    a = (corner + j / 5) * pi / 2
                    y = sy * 7 + (11 - inset) * cos(a)
                    z = sz * 96 + (11 - inset) * sin(a)
                    ring.append((y, z, height, cos(a) * sin(tilt), sin(a) * sin(tilt)))
            rings.append(ring)
        # The outer perimeter of a strip is rectangular. Map one point to
        # each corner and distribute the remaining points along the edges.
        edge = []
        for sy, sz in [(1, 1), (-1, 1), (-1, -1), (1, -1)]:
            width = 49 if (rib == 0 and sy < 0) or (rib == 7 and sy > 0) else 34
            corner = [(1, 0.72), (1, 0.89), (1, 1), (0.82, 1), (0.64, 1), (0.46, 1)]
            if sy != sz:
                corner.reverse()
            for u, v in corner:
                edge.append((sy * width * u, sz * 131 * v, 0, 0, 0))
        rings.insert(0, edge)
        n = len(edge)
        for k, ring in enumerate(rings):
            start = len(panel)
            for j, (y, z, h, dy, dz) in enumerate(ring):
                panel.append((h, cy + y, z))
                normals.append(Vector((sqrt(1 - dy * dy - dz * dz), dy, dz)))
                uv.append((0.5 + (cy + y) / 590, 0.5 + z / 278))
                if k:
                    a = start + j
                    b = start + (j + 1) % n
                    faces.append((a - n, b - n, b, a))
        faces.append(tuple(range(start, start + n)))
    mesh("coat", at(16, 0, 150), A, panel, faces, uv, custom_normals=normals)


def rim(mat, p, width, depth, radius, profile, steps=5):
    # Extrude a rolled edge around a rounded rectangle. The corner radius in
    # plan is independent of the small tangent fillets on the top and bottom.
    vs, fs, normals = [], [], []
    count = 4 * (steps + 1)
    for row, (z, inset, tilt) in enumerate(profile):
        for sx, sy, corner in [(1, 1, 0), (-1, 1, 1), (-1, -1, 2), (1, -1, 3)]:
            for i in range(steps + 1):
                a = (corner + i / steps) * pi / 2
                x = sx * (width / 2 - radius) + (radius - inset) * cos(a)
                y = sy * (depth / 2 - radius) + (radius - inset) * sin(a)
                k = len(vs)
                vs.append((x, y, z))
                normals.append(
                    Vector((cos(a) * cos(tilt), sin(a) * cos(tilt), sin(tilt)))
                )
                if row:
                    l = row * count + (k + 1) % count
                    fs.append((k - count, l - count, l, k))
    fs.append(tuple(reversed(range(count))))
    fs.append(tuple(range(len(vs) - count, len(vs))))
    mesh(mat, p, Z, vs, fs, custom_normals=normals)


def station(far):
    select("fardock" if far else "dock")
    origin = (0, 0, 0)
    if far:
        rim("trim", origin, 620, 610, 34, [(1, 0, 0), (76, 0, 0)], 2)
    else:
        rim(
            "trim",
            origin,
            614,
            606,
            32,
            [
                (2, 11, -pi / 2),
                (5, 4, -0.8),
                (12, 0, 0),
                (59, 0, 0),
                (64, 3, 0.9),
                (65, 7, pi / 2),
            ],
        )
        rim("boot", origin, 609, 601, 30, [(63, 0, 0), (69, 0, 0)])
        rim(
            "trim",
            origin,
            614,
            606,
            32,
            [
                (68, 4, -pi / 2),
                (69, 1, -0.6),
                (71, 0, 0),
                (74, 1, 0.7),
                (76, 5, pi / 2),
            ],
        )
    decal("print", (0, 0, 76.2), 589, 589)
    for s in [-1, 1]:
        for q in [-1, 1]:
            if far:
                continue
            corner = (q * 270, s * 266, 0)
            rim(
                "boot",
                corner,
                97,
                98,
                26,
                [
                    (0, 8, -pi / 2),
                    (3, 2, -0.65),
                    (9, 0, 0),
                    (66, 0, 0),
                    (73, 3, 0.75),
                    (78, 9, pi / 2),
                ],
            )
            rim(
                "guard",
                corner,
                85,
                86,
                19,
                [(76, 0, 0), (80, 0, 0), (83, 1, 0.7), (84, 4, pi / 2)],
            )
            for a in [-1, 1]:
                screw((q * 270 + a * 22, s * 266, 84.5), 5)
        if far:
            continue
        for j in range(2):
            x = (-1 if j == 0 else 1) * 178
            box("rubber", (x, s * 303, 42), (56, 22, 70), 5)
            box("steel", (x, s * 315, 48), (40, 9, 50), 3)
            rod("alloy", (x - 24, s * 320, 60), (x + 24, s * 320, 60), 5, 12)
            box("black", (x, s * 322, 40), (32, 10, 31), 3)
            box("amber", (x, s * 328, 35), (24, 3, 6), 1)
        box("black", (0, s * 303, 34), (207, 12, 52), 5)
        for i in range(13):
            box("void", ((i - 6) * 14, s * 310, 34), (8, 2, 32), 0.8, steps=1)
        box("boot", (307, 155 * s, 35), (9, 69, 23), 4, steps=3)
    if not far:
        for s in [-1, 1]:
            box("trim", (310, 85 * s, 35), (22, 33, 47), 5)
            screw((321, 85 * s, 36), 6, X)
            rod("alloy", (321, 85 * s, 36), (349, 85 * s, 36), 8)
        rod("rubber", (349, -88, 36), (349, 88, 36), 12, 20, 3)
        box("black", (309, 0, 68), (8, 120, 14), 3)
        box("light", (314, 0, 68), (2, 94, 4), 0.8)
        # Recessed power inlet and protective boot.
        cyl("black", (310, 220, 34), 17, 15, 2, X, 20)
        cyl("steel", (319, 220, 34), 12, 7, 1, X, 24)
        face("void", (323, 220, 34), 10, X, 20)
        for i in [-1, 1]:
            cyl("brass", (324, 220 + i * 4, 34), 1.7, 4, 0.4, X, 8)
        shadow((0, 0, 1), 474, 452)
        select("padShadow")
        decal("print", (0, 0, 77), 520, 510)
    # Bifold cover folds back against itself clear of the landing circle.
    select("farlid" if far else "lid")
    A = rot(-1.48, "Y")
    hinge = Vector((-303, 0, 74))

    def at(x, y, z):
        return hinge + A @ Vector((x, y, z))

    box("trim", at(-11, 0, 149), (27, 607, 298), 10, A, 1 if far else 3)
    box("rubber", at(4, 0, 150), (9, 594, 282), 4, A, 1)
    if far:
        for j in range(8):
            box("trim", at(10, (j - 3.5) * 68, 150), (6, 32, 210), 0, A)
        return
    for s in [-1, 1]:
        rod("alloy", at(21, s * 279, 163), (-185, s * 279, 88), 4, 12)
        tip = at(21, s * 279, 163)
        foot = Vector((-185, s * 279, 88))
        rod("trim", tip, tip.lerp(foot, 0.55), 7, 16)
        for end in [foot, tip]:
            cyl("guard", end, 8, 18, 1, Y, 16)
    box("rubber", at(10, 0, 150), (10, 578, 270), 4, A)
    pressed_panel(at, A)
    for s in [-1, 1]:
        for z in [38, 261]:
            screw(at(16, s * 262, z), 6, A @ X)
        for z in [0, 293]:
            cyl("guard", at(0, s * 184, z), 13, 125, 2, Y, 16)
            for j in [-1, 1]:
                cyl("boot", at(0, s * 184 + j * 54, z), 15, 27, 2, Y, 16)
    for y in [-260, -125, 0, 125, 260]:
        box("black", at(-25, y, 149), (8, 22, 266), 3, A, 1)


def model():
    for far in [False, True]:
        aircraft(far)
        optics(far)
        prop(far)
        select("fardisc" if far else "disc")
        face("alloy", (0, 0, 18), 113, Z, 24 if far else 56)
        station(far)
