from math import cos, pi, sin, tau

from geometry import (
    X,
    Z,
    box,
    cable,
    cyl,
    decal,
    face,
    lathe,
    rot,
    screw,
    select,
    shadow,
)
from mathutils import Vector
from mathutils.geometry import interpolate_bezier


def model():
    select("lidar")
    c = (0, 0, 0)
    # Mounting plate, isolation feet, finned extrusion, bearing and seals.
    cyl("carbon", (0, 0, -103), 113, 16, 3, Z, 64)
    cyl("rubber", (0, 0, -90), 99, 18, 2, Z, 56)
    for z in [-92, -84, -76]:
        lathe(
            "black",
            c,
            [
                (97, z - 2),
                (106, z - 2),
                (108, z - 1),
                (108, z + 1),
                (106, z + 2),
                (97, z + 2),
            ],
            Z,
            56,
        )
    cyl("alloy", (0, 0, -67), 105, 12, 1.8, Z, 64)
    cyl("rubber", (0, 0, -60), 96, 6, 1, Z, 56)
    lathe(
        "steel",
        c,
        [(95, -60), (100, -60), (102, -58), (102, -53), (101, -52), (97, -52)],
        Z,
        72,
    )
    for i in range(4):
        a = tau * i / 4 + 0.4
        x, y = 92 * cos(a), 92 * sin(a)
        cyl("rubber", (x, y, -114), 12, 8, 1, Z, 12)
        screw((x, y, -118), 5, rot(pi, "X"), 8)
        screw((105 * cos(a), 105 * sin(a), -67), 3.1, rot(a) @ X)
    # Strain relief, locking ring and cable loop.
    A = rot(-2.5) @ X
    for mat, d, r, h, n in [
        ("black", 104, 12, 17, 6),
        ("steel", 116, 10, 10, 24),
        ("rubber", 127, 8, 14, 20),
    ]:
        cyl(mat, (d * cos(-2.5), d * sin(-2.5), -84), r, h, 1, A, n)
    # Cubic spans share tangents at each join. Hide both ends inside
    # the connector boot and the rear of the mounting plate.
    points = [
        (-103, -77, -84),
        (-124, -93, -88),
        (-141, -135, -111),
        (-102, -140, -111),
        (-63, -145, -111),
        (-9, -138, -111),
        (-3, -91, -111),
    ]
    controls = [Vector(p) for p in points]
    path = interpolate_bezier(*controls[:4], 24)[:-1] + interpolate_bezier(
        *controls[3:], 24
    )
    cable("rubber", path, 5.5, 16)
    for d in [124, 128, 132]:
        cyl("carbon", (d * cos(-2.5), d * sin(-2.5), -84), 8.7, 2, 0.55, A, 12)
    select("lidarhead")
    lathe(
        "black",
        c,
        [(94, -54), (99, -51), (99, -45), (97, -42), (96, 49), (99, 53), (99, 57)],
        Z,
        80,
    )
    lathe("glass", c, [(97, -46), (98, -44), (98, 49), (97, 51)], Z, 112)
    # Narrow smoked window aligned with the rays drawn by the page.
    box("black", (97, 0, 3), (4, 38, 81), 1.8)
    box("glass", (99, 0, 3), (1.4, 32, 75), 0.6)
    for z in [-22, 0, 22]:
        for y in [-7, 7]:
            face("optic", (99.8, y, z), 5.6, X, 20)
            face("glass", (99.95, y, z), 3.7, X, 16)
            face("steel", (100, y - 1, z + 2), 0.85, X, 8)
    box("optic", (100, 0, 0), (0.4, 2.4, 54), 0.15)
    lathe(
        "alloy",
        c,
        [
            (98, 51),
            (103, 52),
            (104, 54),
            (104, 66),
            (103, 68),
            (98, 72),
            (96, 73),
            (92, 73),
        ],
        Z,
        88,
    )
    lathe("black", c, [(103, 56), (104.4, 56), (104.4, 58), (103, 58)], Z, 80)
    face("alloy", (0, 0, 72.9), 94, Z, 80)
    cyl("black", (0, 0, 73), 77, 2, 0.6, Z, 64)
    face("print", (0, 0, 74.1), 74, Z, 80)
    for i in range(6):
        a = tau * i / 6
        p = (86 * cos(a), 86 * sin(a), 73.1)
        face("black", p, 5, Z, 16)
        screw(p, 3.7, Z)
    for i in range(64):
        a = tau * i / 64
        p = (104.2 * cos(a), 104.2 * sin(a), 62)
        decal("black", p, 2.6, 5, rot(a) @ X)
    shadow((0, 0, -119), 208, 198)
