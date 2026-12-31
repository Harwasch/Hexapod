"""Fixed industrial imager with a coated IR objective on a pan/tilt foot."""

from math import cos, pi, sin, tau

from geometry import X, Y, Z, box, cyl, face, lathe, panel, rot, screw, select, shadow

side = rot(pi / 2, "X")
back = rot(pi, "Z") @ X


def model():
    select("thermal")
    # Die-cast body, service panel and heat sink at the rear.
    panel("trim", (-20, 0, 33), 108, 100, 120, 13, 4)
    panel("boot", (-70, 0, 33), 110, 101, 4, 13, 1)
    for x in [-65, -55, -45, -35]:
        panel("guard", (x, 0, 33), 116, 108, 5.4, 14, 1.25, n=4, steps=2)
    panel("boot", (31, 0, 33), 109, 101, 4, 13, 1, n=4, steps=2)
    panel("guard", (39, 0, 33), 109, 101, 12, 13, 2, n=6, steps=2)
    for y in [-42, 42]:
        for z in [-5, 71]:
            screw((45.2, y, z), 3.2, X)
    panel("flange", (6, 0, 90), 167, 134, 5, 11, 1.5, Z, n=6, steps=2)
    panel("trim", (6, 0, 87.5), 164, 131, 3, 10, 1, Z, n=4, steps=2)
    panel("trim", (-14, 0, 86), 137, 89, 5, 9, 1.7, Z, n=4, steps=2)
    panel("boot", (-2, -54, 34), 51, 76, 2, 6, 0.7, side, n=4, steps=2)
    panel("boot", (-2, -55, 34), 48, 73, 2, 5, 0.7, side, n=4, steps=2)
    for z in [7, 61]:
        for x in [-18, 14]:
            screw((x, -56.1, z), 2.2, side)
    for i in range(5):
        panel("void", (-2, -56, 20 + i * 7), 34, 3.5, 1, 1.6, 0.35, side, n=3, steps=1)
        box("guard", (-2, -56.7, 21.35 + i * 7), (33, 1.5, 1.2), 0.5, steps=1)
    for y in [-21, 21]:
        cyl("black", (-85, y, 30), 14, 13, 1, back, 8)
        cyl("alloy", (-94, y, 30), 10, 9, 1, back, 32)
        face("void", (-99, y, 30), 7, back, 32)
        for i in range(4):
            a = i * pi / 2
            cyl("brass", (-99.5, y + 4 * cos(a), 30 + 4 * sin(a)), 0.9, 2, 0, back, 10)
    c = (0, 0, 33)
    lathe("black", c, [(45, 44), (45, 51), (43, 54), (41, 55), (41, 72)], X, 72)
    lathe("anodised", c, [(41, 54), (42, 55), (42, 58), (41, 59)], X, 72)
    lathe(
        "trim",
        c,
        [(40, 60), (42, 62), (42, 87), (41, 89), (38, 89), (37, 88), (37, 81)],
        X,
        72,
    )
    for i in range(28):
        a = i * tau / 28
        box(
            "trim",
            (75, 42 * cos(a), 33 + 42 * sin(a)),
            (17, 1.5, 3.8),
            0.7,
            rot(a, "X"),
            steps=1,
        )
    lathe("black", c, [(37, 82), (35, 82), (33, 79), (31, 79), (30, 78)], X, 72)
    lathe("alloy", c, [(32, 79), (31, 80), (30, 79)], X, 72)
    face("objective", (78, 0, 33), 30.6, X, 96)
    # Split pedestal, tilt pivot, isolation gasket and mounting bolts.
    cyl("boot", (-12, 0, -110), 47, 5, 1, Z, 64)
    lathe(
        "trim",
        (-12, 0, 0),
        [
            (47, -108),
            (47, -103),
            (46.8, -102),
            (43, -98),
            (42, -97),
            (41, -97),
            (28, -97),
            (26, -97),
            (25, -96),
            (22, -84),
            (21, -83),
        ],
        Z,
        64,
    )
    cyl("black", (-12, 0, -84), 21, 5, 1, Z, 48)
    cyl("guard", (-12, 0, -69), 17, 26, 2, Z, 48)
    panel("flange", (-12, 0, -35), 42, 46, 48, 7, 3, Z, n=4, steps=2)
    cyl("trim", (-12, 0, -51), 24, 55, 2, Y, 56)
    cyl("trim", (-12, -28, -51), 18, 3, 1, side, 48)
    cyl("flange", (-12, -30, -51), 9, 3, 0.7, side, 32)
    face("boot", (-12, -31.6, -51), 5, side, 6)
    for i in range(4):
        a = tau * (i + 0.5) / 4
        screw((-12 + 34 * cos(a), 34 * sin(a), -96.7), 3.5, Z)
    shadow((-12, 0, -113), 92, 81)
