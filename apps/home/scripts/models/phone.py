"""Unbranded 155 mm handset. The tile looks at the camera side."""

from math import pi

from geometry import X, Z, box, face, lathe, panel, rot, select, shadow

side = rot(pi / 2, "X")
bottom = rot(pi, "X")
front = rot(pi) @ X


def model():
    select("phone")
    # Satin milled frame, narrow isolation bands and a glass back.
    panel("steel", (0, 0, 0), 75, 155, 7.4, 12.3, 0.95, n=14, steps=4)
    panel("boot", (3.46, 0, 0), 74, 154, 0.85, 12, 0.35, n=11, steps=2)
    panel("label", (3.84, 0, 0), 73.6, 153.6, 1, 11.8, 0.44, n=14, steps=3)
    panel("boot", (-3.52, 0, 0), 74, 154, 0.96, 12, 0.4, n=10, steps=2)
    panel("glass", (-3.9, 0, 0), 73.5, 153.5, 1, 11.7, 0.44, n=12)
    face("trim", (-4.45, 0, 69), 2.6, front)
    face("objective", (-4.5, 0, 69), 1.9, front)
    panel("void", (-4.5, 0, 75), 13, 0.85, 0.32, 0.42, 0.1, front, n=3, steps=1)
    for s in [-1, 1]:
        for z in [-59, 59]:
            box("guard", (0, s * 37.5, z), (5.8, 0.15, 1.4))
    # Two volume keys and the power key on the opposite side.
    for s, z, h in [(-1, 37, 12), (-1, 22, 12), (1, 15, 18)]:
        A = side if s < 0 else rot(-pi / 2, "X")
        panel("trim", (0, s * 37.5, z), 3.4, h + 0.7, 0.46, 1.68, 0.21, A, n=4, steps=1)
        panel("coat", (0, s * 37.9, z), 2.8, h, 0.86, 1.36, 0.34, A, n=5, steps=2)
    panel("trim", (0.1, -37.6, -36), 3.9, 21, 0.33, 1.9, 0.13, side, n=5, steps=1)
    panel("flange", (0.1, -37.79, -36), 3.45, 20.6, 0.18, 1.7, 0.08, side, n=5, steps=1)
    face("void", (0.1, -37.95, -43), 0.55, side, 16)
    panel("void", (0, 0, -77.6), 3.3, 10, 0.3, 1.62, 0.11, bottom, n=5, steps=1)
    box("trim", (0, 0, -77.85), (0.65, 7.5, 0.3))
    for s in [-1, 1]:
        for i in range(6):
            face("boot", (0, s * (11 + i * 2.3), -77.61), 0.76, bottom, 14)
    face("void", (0, -20, 77.61), 0.52, Z, 14)
    # Independent seats on a shallow diagonal, each with its own gasket.
    lenses = [(15, 51, 11.2, -0.6), (-8, 60, 8.2, -1.35)]
    for y, z, r, lift in lenses:
        c = (lift, y, z)
        lathe(
            "trim",
            c,
            [(r + 0.9, 4.26 - lift), (r + 0.7, 4.8 - lift), (r, 5.1 - lift)],
            X,
            64,
        )
        lathe(
            "alloy",
            c,
            [
                (r, 4.9 - lift),
                (r, 8.4),
                (r - 0.35, 8.85),
                (r - 0.9, 8.85),
                (r - 1, 8.6),
            ],
            X,
            56,
        )
        lathe(
            "void",
            c,
            [
                (r - 1, 8.15),
                (r - 1, 8.6),
                (r - 1.35, 8.67),
                (r - 3.1, 8.67),
                (r - 3.7, 8.15),
            ],
            X,
            64,
        )
        lathe("optic", c, [(r - 3.5, 8.2), (r - 3.7, 8.4), (r - 4.25, 8.1)], X, 56)
        face("objective", (8.15 + lift, y, z), r - 4.15, X, 56)
    panel("trim", (4.4, -23, 61), 5.2, 9.4, 0.76, 2.58, 0.35, n=7, steps=2)
    panel("satin", (4.76, -23, 61), 4, 8, 0.4, 1.97, 0.16, n=7, steps=2)
    for z in (59.25, 62.75):
        face("white", (5, -23, z), 1.58, X, 32)
        face("brass", (5.05, -23, z), 0.91, X, 32)
    face("guard", (4.39, -8, 46), 1.3, X)
    face("void", (4.47, -8, 46), 0.84, X)
    select("glass")
    for y, z, r, lift in lenses:
        lathe(
            "glass",
            (lift, y, z),
            [(r - 1.6, 8.75), (r - 2, 8.79), (r - 2.4, 8.8)],
            X,
            64,
        )
    shadow((0, 0, -77.9), 36, 66)
