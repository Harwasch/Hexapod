"""Two snap-on modules with plug-in screw terminals on 35 mm top-hat rail."""

from math import pi

from geometry import (
    X,
    Y,
    box,
    cable,
    cyl,
    decal,
    face,
    lathe,
    panel,
    rot,
    select,
    shadow,
)
from mathutils import Vector
from mathutils.geometry import interpolate_bezier


def model():
    select("plc")
    z = -29
    box("steel", (-39, 0, z), (1.5, 174, 26), 0.24)
    for s in [-1, 1]:
        box("steel", (-35.6, 0, z + s * 12.5), (8, 174, 1.4), 0.2)
        box("steel", (-32, 0, z + s * 14.9), (1.3, 174, 5.2), 0.2)
        panel("void", (-38.2, s * 73, z), 15, 6, 0.4, 2.98, 0.12, n=4, steps=1)
    for y, w, pins in [(-19, 76, 10), (38, 37, 5)]:
        box("trim", (-27, y, z), (10, w - 1, 83), 1)
        box("coat", (-9, y, z), (30, w, 87), 1.4)
        box("boot", (6, y, z), (1.2, w - 0.7, 85), 0.35, steps=1)
        box("coat", (10, y, z), (7, w, 86), 0.87)
        box("trim", (22, y, z), (19, w - 0.8, 52), 1.3)
        box("guard", (31, y, z), (2, w - 2, 50), 0.72)
        box("boot", (32, y, z), (1.5, w - 4, 47), 0.5)
        for s in [-1, 1]:
            h = z + s * 34
            box("boot", (16, y, h), (6, w - 3, 17), 0.55, steps=1)
            box("satin", (23, y, h), (12, w - 4, 15.5), 0.65)
            box("satin", (29, y, h + 6 * s), (2, w - 4, 3), 0.35, steps=1)
            for i in range(pins):
                u = y + 6.65 * (i - (pins - 1) / 2)
                # Insulated recess, slotted clamp screw and wire entry.
                face("void", (29.13, u, h - 1 * s), 2.72, X, 20)
                lathe("alloy", (29.15, u, h - s), [(2, 0), (1.75, 0.43)], X, 16)
                face("flange", (29.61, u, h - s), 1.65, X, 16)
                box(
                    "void",
                    (29.7, u, h - s),
                    (0.2, 0.57, 3.15),
                    A=rot(1.79 * i + 0.72 * s, "X"),
                )
                box("boot", (23, u, h + 7.8 * s), (5, 4.6, 0.3))
                box("brass", (23, u, h + 8 * s), (2.4, 2, 0.15))
                box("trim", (33, u, z + s * 18), (1, 4.45, 3.55), 0.3, steps=1)
                box(
                    "light" if (i * 3 + s) % 5 < 2 else "guard",
                    (33.5, u, z + s * 18),
                    (0.54, 3.3, 2.4),
                    0.22,
                    steps=1,
                )
    for y, w in [(-19, 64), (38, 27)]:
        for j in range(int(w / 6.8)):
            box(
                "trim",
                (-9, y - w / 2 + 3 + j * 6.8, z + 43.5),
                (17, 3.5, 0.35),
                0.15,
                steps=1,
            )
    for j in range(10):
        for s in [-1, 1]:
            panel(
                "trim",
                (-8, -57.1, z + s * (14 + j * 2.75)),
                18,
                1.55,
                0.42,
                0.76,
                0.18,
                rot(pi) @ Y,
                n=2,
                steps=1,
            )
        for sign in [-1, 1]:
            box("void", (-8, -57.37, z + sign * (14 + j * 2.75)), (16.8, 0.15, 0.86))
    decal("lcd", (32.85, -19, z), 66, 30, X)
    # Shielded jack and its spring contacts.
    box("steel", (34, 38, z), (4, 18, 16), 0.6)
    box("void", (36, 38, z), (1, 15, 11), 0.36)
    box("void", (36, 38, z - 5), (1, 7, 5), 0.32)
    for j in range(8):
        box("brass", (36.59, 38 + (j - 3.5) * 1.47, z + 3), (0.24, 0.69, 3))
    for sign in [-1, 1]:
        box("alloy", (36.7, 38 + sign * 7, z), (1, 1.1, 6), 0.22, steps=1)
        box("trim", (36.7, 38 + sign * 6, z + 6.3), (0.6, 4, 1.9), 0.19, steps=1)
    # Ferrules and short tails leave the lower plug.
    for i, ink in [(0, "white"), (1, "guard"), (4, "boot"), (6, "guard"), (7, "white")]:
        u = -19 + 6.65 * (i - 4.5)
        cyl("alloy", (23, u, -72), 1.94, 5, 0.23, n=12)
        cyl("boot", (23, u, -75), 2.14, 4, 0.26, n=12)
        points = [
            (23, u, -76),
            (23, u, -88),
            (16 + i, u + 4 - i, -95),
            (15 + i, u + 4 - i, -105),
        ]
        cable(ink, interpolate_bezier(*map(Vector, points), 14), 1.56, 10)
        face(ink, points[-1], 1.56, rot(pi, "X"), 12)
        face("brass", (15 + i, u + 4 - i, -105.05), 0.88, rot(pi, "X"), 12)
    shadow((17, -15, -105), 50, 75)
