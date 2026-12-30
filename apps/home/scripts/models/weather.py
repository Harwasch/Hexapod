"""Three-cup anemometer, louvred radiation shield and soil fork."""

from math import cos, sin, tau
from random import Random

from geometry import (
    X,
    Y,
    Z,
    box,
    cable,
    cyl,
    face,
    lathe,
    mesh,
    panel,
    rod,
    rot,
    screw,
    select,
    shadow,
)
from mathutils import Vector
from mathutils.geometry import interpolate_bezier


def earth():
    rng = Random(129)
    n = 64
    outline = [
        1 + 0.032 * sin(tau * i * 5 / n) + rng.uniform(-0.027, 0.027) for i in range(n)
    ]

    def surface(profile, side):
        vs, fs, uv = [], [], []
        for j, (r, z) in enumerate(profile):
            for i in range(n + 1):
                a = tau * i / n
                f = r * outline[i % n]
                x, y = 149 * f * cos(a), 145 * f * sin(a)
                v = sin(i * tau * 19 / n) * 1.5 + cos(i * tau * 9 / n)
                noise = (
                    0
                    if j in (0, len(profile) - 1) or i in (0, n)
                    else rng.uniform(-1.8, 1.8)
                )
                vs.append((x, y, z + (v + noise) * r))
                uv.append(
                    (abs((i % 16) / 8 - 1), (0.5 - (z + 226) / 57))
                    if side
                    else (0.5 + x / 335, 0.5 - y / 335)
                )
                if j and i:
                    k = len(vs) - 1
                    fs.append((k - n - 2, k - n - 1, k, k - 1))
        mesh("void" if side else "lcd", (0, 0, 0), Z, vs, fs, uv)

    surface(
        [(0, -247), (0.84, -246), (0.95, -241), (0.99, -230), (1, -218), (0.98, -208)],
        True,
    )
    surface(
        [(0.98, -208)] + [(1 - i / 10, -204 + 5 * sin(i * 0.28)) for i in range(1, 11)],
        False,
    )
    # Sparse blades along the edge give the fork a scale reference.
    for x, y in [(-85, -61), (-107, -37), (34, -97), (42, -89), (-51, 107)]:
        for i in range(5):
            a = rng.random() * tau
            h = rng.uniform(14, 36)
            tip = rng.uniform(7, 22)
            vs = [
                (-2, 0, -8),
                (2, 0, -8),
                (1.4, tip * 0.35, h * 0.66),
                (-1.4, tip * 0.35, h * 0.66),
                (0, tip, h),
            ]
            mesh(
                "coat",
                (x + rng.uniform(-6, 6), y + rng.uniform(-6, 6), -201),
                rot(a),
                vs,
                [(0, 1, 2, 3), (3, 2, 4), (3, 2, 1, 0), (4, 2, 3)],
                smooth=False,
            )
    for i in range(45):
        a = tau * rng.random()
        r = rng.uniform(25, 123)
        p = (cos(a) * r, sin(a) * r, -201 - r * 0.031)
        b = rng.uniform(1.65, 5.5)
        lathe(
            "boot" if i % 2 else "white",
            p,
            [(b * 0.98, -4), (b, 1), (b * 0.72, 3), (0, b * 0.95)],
            n=6,
            flat=True,
        )


def model():
    select("weather")
    earth()
    cyl("steel", (0, 0, -59), 10, 309, 1, n=32)
    cyl("trim", (0, 0, 0), 23, 96, 2, n=32)
    for i in range(6):
        z = -45 + i * 17
        lathe(
            "satin",
            (0, 0, z),
            [(23, 9), (56, -3), (59, -2), (58, 1), (49, 5), (23, 11)],
            n=44,
        )
    cyl("satin", (0, 0, 56), 58, 8, 2, n=56)
    for i in range(3):
        a = tau * i / 3
        x, y = 32 * cos(a), 32 * sin(a)
        cyl("guard", (x, y, 6), 2.3, 106, n=10)
        screw((x, y, 60.2), 4, n=10)
    panel("guard", (0, -12, 94), 30, 226, 14, 11, 2.6, Z, n=4, steps=2)
    for z in (-51, -113):
        cyl("guard", (0, 0, z), 14, 14, 1, n=24)
    box("guard", (9, 1, -110), (17, 23, 23), 2)
    screw((18, 1, -110), 5, X)

    for y in (-104, 80):
        cyl("flange", (0, y, 114), 11, 29, 1.5, n=24)
        cyl("trim", (0, y, 134), 13, 23, 2, n=24)
    cyl("alloy", (0, 80, 149), 6, 18, n=20)
    # Counterweighted vane
    rod("guard", (0, -153, 148), (0, -54, 148), 2.6, 16)
    cyl("alloy", (0, -53, 148), 7, 20, 1, Y, 20)
    panel("anodised", (0, -162, 148), 38, 48, 7, 4, 2, n=4, steps=2)
    for z in (137, 159):
        screw((3.7, -152, z), 3, X, 10)
    cyl("trim", (0, -104, 148), 13, 27, 2, n=24)
    # Two exposed tines continue below the soil line.
    for y in (27, 72):
        cyl("steel", (87, y, -178), 4, 87, 0.66, n=20)
        cyl("boot", (87, y, -144), 7, 16, 0.9, n=16)
    panel("trim", (87, 49, -115), 76, 54, 32, 10, 5, n=6)
    panel("flange", (103, 49, -115), 74, 51, 9, 9, 3, n=5, steps=2)
    for y in [22, 76]:
        screw((108, y, -115), 3.55, X, 12)
    panel("guard", (108, 49, -115), 30, 13, 3, 6, 1, n=3, steps=1)
    face("light", (110, 49, -115), 3.7, X, 20)
    cyl("guard", (87, 49, -85), 8, 17, 1, n=16)
    path = [(87, 49, -82), (87, 49, -46), (14, 1, -47), (14, 1, -110)]
    cable("boot", interpolate_bezier(*map(Vector, path), 32), 3.2, 10)

    shadow((0, 0, -251), 213, 214)
    select("cups")
    cyl("trim", (0, 0, 0), 15, 22, 3, n=32)
    for i in range(3):
        a = tau * i / 3
        c = (75 * cos(a), 75 * sin(a), 0)
        rod("guard", (0, 0, 0), (54 * cos(a), 54 * sin(a), 0), 3, 12)
        lathe(
            "boot",
            c,
            [
                (0, -23),
                (9, -21),
                (17, -16),
                (22, -9),
                (23, 0),
                (23, 4),
                (21, 5),
                (20, -3),
                (17, -12),
                (11, -17),
                (0, -20),
            ],
            rot(a) @ Y,
            32,
        )
