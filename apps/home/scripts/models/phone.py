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
    # Stepped camera island. Machined rings, optical stops and coated glass.
    panel("flange", (5.3, 12, 51), 43, 42, 2.8, 10, 1.25, n=9)
    panel("coat", (6.55, 12, 51), 41.7, 40.7, 1, 9.2, 0.43, n=9)
    for y, z, r in [(21, 60, 8.8), (21, 42, 8.4), (3, 51, 8.9)]:
        c = (0, y, z)
        lathe(
            "steel",
            c,
            [(r, 6.8), (r, 8.4), (r - 0.35, 8.85), (r - 0.9, 8.85), (r - 1, 8.6)],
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
        face("objective", (8.15, y, z), r - 4.15, X, 56)
    face("guard", (7.14, 2, 64), 3.45, X)
    face("brass", (7.22, 2, 64), 2.5, X)
    face("white", (7.26, 2, 64), 2.28, X)
    for i in [-1, 1]:
        face("satin", (7.29, 2 + i * 0.95, 64), 0.85, X, 24)
        face("brass", (7.32, 2 + i * 0.95, 64), 0.48, X, 24)
    face("boot", (7.13, 2, 38), 1.25, X)
    face("void", (7.22, 2, 38), 0.93, X)
    select("glass")
    for y, z in ((21, 60), (21, 42), (3, 51)):
        lathe("glass", (0, y, z), [(7.25, 8.75), (6.8, 8.79), (6.5, 8.8)], X, 56)
    shadow((0, 0, -77.9), 36, 66)
