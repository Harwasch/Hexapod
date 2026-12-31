"""Compact interchangeable-lens camera on a folding tabletop tripod."""

from math import cos, pi, sin, tau

from geometry import (
    X,
    Y,
    Z,
    box,
    cyl,
    face,
    lathe,
    panel,
    rod,
    rot,
    screw,
    select,
    shadow,
)
from mathutils import Vector


def model():
    select("tricam")
    rear = rot(pi) @ X
    side = rot(pi) @ Y
    # Magnesium chassis with a deep grip, top plate and recessed rear monitor.
    panel("boot", (9, 0, 11), 117, 65, 39, 8.6, 3.5, n=6)
    panel("guard", (9, 0, 40), 41, 118, 10, 8, 1.7, Z)
    panel("black", (10, 0, -19), 40, 117, 5.5, 7, 1.1, Z, n=5, steps=2)
    panel("label", (29, -43.2, 9), 33, 57, 33, 9, 5.4, n=7)
    panel("trim", (2, -58.6, 5), 17, 38, 1.35, 3, 0.51, side, n=3, steps=2)
    panel("boot", (2, -59.26, 5), 15.2, 35.8, 0.86, 2.5, 0.4, side, n=3, steps=1)
    box("black", (2, -59.73, 11), (14.6, 0.34, 0.72))
    for z in [-9, 15]:
        box("guard", (-3, -59.92, z), (2, 0.51, 4), 0.2, steps=1)
    panel("trim", (27, -43, 37), 35, 34, 12, 10, 3, Z)
    cyl("alloy", (33, -42, 44), 8, 4, 0.7, n=32)
    cyl("steel", (33, -42, 46), 6, 2, 0.68, n=32)
    panel("trim", (-11, 7, 9), 84, 51, 5, 3, 1.2, rear, n=3, steps=1)
    panel("glass", (-13.61, 7, 9), 77, 45, 0.72, 2, 0.32, rear, n=4, steps=1)
    for j in range(4):
        cyl("guard", (-11, -45, 25 - 11 * j), 3.67, 3, 0.6, rear, 16)
    for y, r in [(-34, 10), (42, 11)]:
        cyl("black", (2, y, 48), r, 8, 0.64, n=36)
        cyl("guard", (2, y, 52), r - 1, 1, 0.3, n=32)
        for j in range(16):
            a = tau * j / 16
            box(
                "alloy",
                (2 + r * cos(a), y + r * sin(a), 48),
                (0.54, 1.4, 5.7),
                A=rot(a),
            )
    panel("trim", (6, 8, 47), 29, 34, 6, 4, 1.75, Z, n=4)
    box("boot", (5, 8, 51), (19, 20, 3), 0.74)
    for s in [-1, 1]:
        box("steel", (5, 8 + s * 8, 53), (19, 3, 2), 0.55, steps=1)
        box("alloy", (9, s * 59, 30), (9, 4, 8), 1, steps=1)
        face("void", (9, s * 61.25, 30), 2.8, Y if s > 0 else side, 18)
    # Bayonet, control ring, rubber focus sleeve and a coated front element.
    c = (0, 10, 10)
    lathe("steel", c, [(30, 27), (32, 29), (32, 32), (31, 33)], X, 64)
    lathe(
        "black",
        c,
        [
            (31, 32),
            (31, 42),
            (29, 43),
            (29, 56),
            (29, 57),
            (29, 68),
            (31, 69),
            (31, 73),
            (30, 74),
            (30, 81),
            (29, 82),
            (26, 82),
        ],
        X,
        72,
    )
    lathe("anodised", c, [(31.1, 34), (31.1, 35.4)], X, 64)
    lathe("boot", c, [(29, 48), (31, 49), (31, 68), (29, 69)], X, 72)
    lathe("alloy", c, [(30.1, 76), (30.1, 77.1)], X, 72)
    for i in range(60):
        a = tau * i / 60
        box(
            "boot",
            (58, 10 + 31 * cos(a), 10 + 31 * sin(a)),
            (18, 0.93, 1.78),
            A=rot(a, "X"),
        )
    lathe("void", c, [(26, 82), (25, 81), (25, 78), (22, 78), (21, 75)], X, 72)
    lathe("optic", c, [(22, 74), (21, 76), (19, 77)], X, 72)
    face("objective", (76.9, 10, 10), 19.4, X, 72)
    cyl("trim", (30, 47, 26), 5.2, 4, 0.6, X, 24)
    face("optic", (32.1, 47, 26), 4, X, 24)
    # Quick-release shoe and ball joint.
    panel("trim", (10, 0, -25), 36, 51, 8, 5, 1.6, Z, n=3, steps=2)
    cyl("black", (10, 0, -34), 13, 12, 0.97)
    lathe("steel", (10, 0, -43), [(6, -8), (9, -5), (10, 0), (9, 4), (6, 8)], Z, 36)
    cyl("trim", (10, 0, -56), 16, 19, 1.6, n=40)
    cyl("alloy", (10, -17, -49), 6, 9, 1, side, 24)
    screw((10, -22, -49), 4, side)
    for i in range(3):
        select("tricam")
        a = 0.53 + tau * i / 3
        unit = Vector((cos(a), sin(a), 0))

        def pt(r, z, unit=unit):
            return Vector((10, 0, z)) + unit * r

        A = rot(a)
        box("trim", pt(15, -64), (18, 19, 19), 2.3, A)
        rod("guard", pt(15, -65), pt(79, -122), 7.3, 16, 0.57)
        rod("boot", pt(65, -110), pt(78, -122), 7.8, 14, 0.84)
        cyl("boot", pt(79, -124), 8.5, 10, 1.5, n=20)
        rod("black", pt(59, -104), pt(65, -110), 7.8, 12, 0.78)
        rod("trim", pt(18, -68), pt(26, -75), 8.23, 12, 0.73)
        for s in [-1, 1]:
            screw(
                pt(15, -64) + A @ Vector((0, 9.5 * s, 0)), 3, A @ (Y if s > 0 else side)
            )
        shadow(pt(79, -129.1), 25, 22)
    shadow((10, 0, -129), 122, 125)
