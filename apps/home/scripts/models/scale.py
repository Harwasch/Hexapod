"""Stainless platform scale with a pole-mounted indicator."""

from math import pi

from geometry import (
    X,
    Y,
    Z,
    box,
    cyl,
    decal,
    face,
    lathe,
    panel,
    rot,
    screw,
    select,
    shadow,
)
from mathutils import Vector


def model():
    select("scale")
    # Rolled pan, isolation gap, load frame and levelling feet.
    panel("flange", (12, 0, -86), 277.6, 301.6, 15, 14, 3, Z, n=9)
    panel("steel", (12, 0, -77.8), 278, 302, 6.8, 14.4, 2.9, Z, n=9)
    panel("label", (12, 0, -74.48), 274, 298, 0.76, 12, 0.29, Z, n=9, steps=1)
    panel("black", (12, 0, -96), 268, 286, 7, 16, 3, Z, n=6, steps=2)
    panel("trim", (12, 0, -108), 271, 292, 18, 16, 4.5, Z, n=6, steps=2)
    panel("trim", (12, 0, -116), 258, 283, 9, 14, 3, Z, n=5, steps=2)
    for x in (-97, 122):
        for y in [-117, 117]:
            cyl("alloy", (x, y, -127), 8, 13, 1, n=20)
            cyl("flange", (x, y, -126), 13, 6, 1.2, n=6)
            cyl("boot", (x, y, -139), 19, 15, 2, n=36)
            lathe("trim", (x, y, 0), [(19.1, -141), (19.1, -138)], n=36)
        for s in [-1, 1]:
            screw((x, 146 * s, -110), 4, Y if s > 0 else rot(pi) @ Y, 16)
    for y in (-112, 112):
        face("boot", (147.61, y, -109), 5.6, X, 24)
        screw((148, y, -109), 4.25, X, 18)
    for i in range(6):
        panel("trim", (-27 + i * 13, -146, -109), 7, 10, 2, 3.45, 0.83, Y, n=4, steps=1)
    # Square mounting bracket, tube collars and cable exit.
    box("trim", (-137, 0, -102), (32, 80, 37), 4)
    cyl("guard", (-144, 0, -79), 17, 13, 1.7, n=36)
    cyl("steel", (-144, 0, 19), 12, 198, 1.3, n=48)
    cyl("boot", (-144, 0, 104), 17, 34, 3, n=36)
    box("guard", (-144, 0, 121), (29, 48, 28), 5)
    cyl("flange", (-144, 0, 94), 18, 7, 1, n=34)
    cyl("trim", (-144, 0, 75), 14, 7, 0.76, n=32)
    cyl("alloy", (-144, -17, 108), 7, 7, 1, Y, 24)
    screw((-144, -21, 108), 4, rot(pi) @ Y, 16)
    for s in (-1, 1):
        screw((-144, s * 24, 126), 6, Y if s > 0 else rot(pi) @ Y, 16)
        screw((-139, s * 30, -83), 4, n=16)
    origin = Vector((-144, 0, 151))
    A = rot(-0.26, "Y")

    def at(x, y=0, z=0):
        return origin + A @ Vector((x, y, z))

    panel("guard", origin, 167, 84, 48, 16, 7, A @ X)
    panel("boot", at(21), 166, 83, 10, 16, 3, A @ X, n=7, steps=2)
    panel("coat", at(25), 163, 80, 7, 15, 3, A @ X, n=8, steps=2)
    panel("black", at(28, -16), 115, 63, 6, 9, 2.7, A @ X, n=6)
    decal("lcd", at(31.2, -16), 103, 49, A @ X)
    for j in range(3):
        z = 21 * (1 - j)
        panel("trim", at(29, 59, z), 27, 18, 3, 5, 1.3, A @ X, n=4, steps=2)
        panel(
            "anodised" if j == 2 else "guard",
            at(31, 59, z),
            23,
            14,
            3.4,
            4,
            1.5,
            A @ X,
            n=4,
            steps=2,
        )
    # Shallow raised locating ridges on the keys.
    for j in range(3):
        box("trim", at(32.84, 59, 21 * (1 - j)), (0.44, 11, 1.48), 0.2, A, steps=1)
    for s in (-1, 1):
        for h in (-1, 1):
            screw(at(-24, s * 65, h * 26), 3.8, A @ rot(pi) @ X, 14)
    select("glass")
    panel("glass", at(31.6, -16), 105, 51, 0.7, 4, 0.24, A @ X, n=4, steps=1)
    for x in (-97, 122):
        for y in [-117, 117]:
            shadow((x, y, -147), 48, 42)
    shadow((0, 0, -148), 222, 229)
