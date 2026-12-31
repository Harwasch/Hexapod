from math import cos, pi, sin, tau

from geometry import (
    X,
    Y,
    Z,
    box,
    cable,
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


def model():
    select("cam")
    c = (0, 0, 12)
    # Two shell mouldings joined on a recessed seal.
    lathe(
        "shell",
        c,
        [
            (21, -37),
            (29, -36),
            (33, -34),
            (35, -31),
            (36, -27),
            (36, 35),
            (35.8, 36),
            (34.8, 36.5),
        ],
        X,
        64,
    )
    face("shell", (-37, 0, 12), 22, X @ rot(pi, "X"))
    cyl("rubber", (37, 0, 12), 35, 2, 0.4, X, 56)
    lathe(
        "shell",
        c,
        [
            (34, 37.5),
            (35.6, 37.8),
            (36, 39),
            (36, 51),
            (35.6, 53),
            (34, 54.5),
            (32, 54.6),
            (31, 53),
        ],
        X,
        64,
    )
    lathe(
        "black",
        c,
        [(33, 52), (32, 55), (30.5, 56), (29, 56), (28, 55), (28, 53)],
        X,
        64,
    )
    face("glass", (54, 0, 12), 29, X, 64)
    lathe("rubber", c, [(35.8, -24), (36.5, -23), (36.5, -20), (35.9, -19)], X, 56)
    # Hood overhang increases towards the top and rolls back under the lip.
    vs = []
    fs = []
    for i in range(45):
        a = -0.18 + (pi + 0.36) * i / 44
        for j, (r, t) in enumerate(
            [
                (36.8, -1),
                (38.3, -1),
                (38.6, 0),
                (38.6, 1),
                (38.1, 2),
                (36.7, 2),
                (36.5, 1),
                (36.5, 0),
                (36.8, -1),
            ]
        ):
            x = -28 + 2 * t if t <= 0 else 53 + 14 * sin(a) + t
            vs.append((x, r * cos(a), 12 + r * sin(a)))
            if i and j:
                k = i * 9 + j
                fs.append((k - 10, k - 1, k, k - 9))
    for i in (0, 44):
        fs.append(tuple(i * 9 + j for j in range(8)))
    mesh("shell", (0, 0, 0), Z, vs, fs, smooth="weight")
    # Recessed hood fasteners, lower service hatch and a perforated grille.
    for x in [-14, 27]:
        for s in [-1, 1]:
            screw((x, s * 38.55, 16), 2.05, Y if s == 1 else Y @ rot(pi, "X"))
    box("rubber", (9, 0, -23.1), (39, 19, 2), 0.8)
    box("shell", (9, 0, -24), (38, 18, 2), 0.8)
    for x in [-6, 24]:
        screw((x, 0, -25), 1.4, rot(pi, "X"))
    for i in range(8):
        a = 0.65 + i * 0.105
        for x in [-18, -14]:
            face(
                "void",
                (x, -36.1 * cos(a), 12 - 36.1 * sin(a)),
                0.91,
                rot(pi / 2 + a, "X"),
                8,
            )
    # Recessed cable legend below the seam.
    decal("label", (10, -33.1, -3), 24, 6, rot(pi / 2 + 0.43, "X"))
    # Nested optical stops and curved, coated objective.
    lathe("carbon", c, [(20, 53), (20, 55), (19, 56.5), (18, 56.5), (17, 54)], X, 56)
    lathe(
        "black",
        c,
        [(17.7, 54), (16.8, 56), (15.7, 55.5), (14.6, 54), (13, 54.4), (12, 53.8)],
        X,
        56,
    )
    lathe("alloy", c, [(14.4, 54), (14, 54.8), (13.6, 54.7)], X, 56)
    face("print", (54.3, 0, 12), 13, X, 64)
    for i in range(12):
        a = tau * i / 12
        p = (54.15, 24 * cos(a), 12 + 24 * sin(a))
        face("black", p, 2.55, X, 16)
        face("optic", (54.3, *p[1:]), 1.97, X, 16)
        face("alloy", (54.4, p[1] - 0.6, p[2] + 0.6), 0.52, X, 8)
    face("light", (54.5, 0, -12), 1, X, 12)
    # Wall flange, sealed cable entry and tilt joint.
    A = rot(-0.2, "Y") @ X
    origin = Vector((-82, 0, -30))
    for mat, z, r, h in [
        ("rubber", 0, 36, 3),
        ("flange", 6, 35.5, 11),
        ("flange", 12, 19, 2),
        ("shell", 16, 17, 9),
    ]:
        cyl(
            mat,
            origin + A @ Vector((0, 0, z)),
            r,
            h,
            min(h * 0.3, 2),
            A,
            96 if r > 30 else 56,
        )
    for i in range(4):
        a = tau * (i + 0.5) / 4
        screw(origin + A @ Vector((28 * cos(a), 28 * sin(a), 11.6)), 2.6, A)
    rod("shell", (-66, 0, -26), (-28, 0, -31), 11, 24, 1)
    for mat, y, r, h in [
        ("shell", 0, 13, 27),
        ("alloy", -14, 10, 2),
        ("shell", -15, 8, 2),
    ]:
        cyl(mat, (-26, y, -30), r, h, 0.6, Y, 24)
    screw((-26, -16, -30), 4, Y @ rot(pi, "X"))
    box("shell", (-25, 0, -20), (18, 20, 20), 3)
    rod("black", (-33, 0, 0), (-46, 0, -3), 5, 12, 0.6)
    cable(
        "rubber",
        [
            (-44, 0, -3),
            (-51, 0, -5),
            (-57, 0, -8),
            (-61, 0, -11),
            (-67, 0, -15),
            (-79, 0, -17),
        ],
        3,
    )
    select("glass")
    lathe("glass", c, [(29, 56.2), (24, 56.35), (19, 56.34)], X, 64)
    shadow((-57, 0, -68), 98, 67)
