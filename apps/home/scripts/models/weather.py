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
    # Unroll the rounded shoulder of the clod into the same UV island as
    # the top. The last and first sectors share their vertices and normals.
    n = 96
    vs, fs, uv = [], [], []
    profile = [
        (0.76, -246, 199),
        (0.9, -242, 185),
        (0.976, -233, 172),
        (1, -222, 161),
        (0.98, -212, 150),
        (0.92, -206, 139),
        (0.81, -203, 122),
        (0.66, -201, 99),
        (0.49, -201, 74),
        (0.32, -200, 48),
        (0.15, -200, 23),
        (0, -200, 0),
    ]
    for j, (r, z, unrolled) in enumerate(profile):
        for i in range(n):
            a = tau * i / n
            outline = (
                1
                + 0.027 * sin(5 * a)
                + 0.021 * cos(8 * a)
                + 0.013 * sin(13 * a)
                + 0.009 * cos(23 * a)
            )
            f = r * outline
            x, y = 149 * f * cos(a), 145 * f * sin(a)
            height = (sin(11 * a) * 1.3 + cos(17 * a) + rng.uniform(-0.85, 0.85)) * min(
                1, 2 * r
            )
            vs.append((x, y, z + height))
            uv.append((0.5 + unrolled * cos(a) / 413, 0.5 - unrolled * sin(a) / 413))
            if j:
                k = j * n + i
                l = j * n + (i + 1) % n
                fs.append((k - n, l - n, l, k))
    mesh("print", (0, 0, 0), Z, vs, fs, uv)
    mesh("void", (0, 0, 0), Z, vs[:n], [tuple(reversed(range(n)))])
    # Sparse blades along the edge give the fork a scale reference.
    for x, y in [(-104, -38), (20, -99), (-62, 98)]:
        for i in range(3):
            a = rng.random() * tau
            h = rng.uniform(12, 26)
            tip = rng.uniform(7, 22)
            vs = [
                (-0.9, 0, -8),
                (0.9, 0, -8),
                (0.54, tip * 0.35, h * 0.66),
                (-0.54, tip * 0.35, h * 0.66),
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
    # Blunt, partly buried fragments, scattered by area.
    for i in range(48):
        a = tau * rng.random()
        r = 136 * rng.random() ** 0.5
        x, y = cos(a) * r, sin(a) * r
        z = -201 - 4 * (r / 136) ** 4
        b = rng.uniform(1.6, 5.9)
        mat = rng.choice(["white", "red"])
        angle = rot(a) @ rot(rng.uniform(-0.48, 0.48), "X")
        lathe(
            mat,
            (x, y, z),
            [(b, -5), (b * 0.89, 1), (b * 0.49, b * 0.63), (0, b * 0.8)],
            angle,
            n=5,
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
