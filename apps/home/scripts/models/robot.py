"""Camera carrier. Hip spacing and 200 mm links follow four()."""

from math import cos, pi, sin, tau

from geometry import (
    X,
    Y,
    Z,
    box,
    cable,
    cyl,
    face,
    lathe,
    panel,
    rot,
    screw,
    select,
    shadow,
)

side = rot(pi) @ Y


def optic(x, y, z, r):
    c = (x, y, z)
    lathe("black", c, [(r + 3, -2), (r + 3, 2), (r, 3)], X, 48)
    lathe("anodised", c, [(r, 2), (r, 6), (r - 1, 7), (r - 3, 7)], X, 52)
    lathe("void", c, [(r - 3, 7), (r - 4, 5), (r - 6, 5)], X, 40)
    face("objective", (x + 5.1, y, z), r - 5.6, X, 48)


def joint(x, r, w):
    cyl("trim", (x, 0, 0), r, w, 2, Y, 28)
    for s, a in [(-1, side), (1, Y)]:
        face("black", (x, s * (w / 2 + 0.2), 0), r * 0.86, a, 28)
        face("flange", (x, s * (w / 2 + 0.6), 0), r * 0.7, a, 28)
        cyl("guard", (x, s * (w / 2 + 1.9), 0), r * 0.47, 3, 0.7, a, 16)
        face("trim", (x, s * (w / 2 + 3.6), 0), r * 0.23, a, 8)
        for i in range(5):
            t = i * tau / 5
            face(
                "void",
                (x + r * 0.58 * cos(t), s * (w / 2 + 1), r * 0.58 * sin(t)),
                r * 0.081,
                a,
                8,
            )


def model():
    select("qbody")
    panel("trim", (0, 0, -11), 460, 176, 104, 47, 17, Z, n=9)
    panel("boot", (0, 0, 25), 446, 180, 16, 42, 5, Z, n=6)
    panel("satin", (0, 0, 49), 455, 183, 43, 44, 14, Z, n=9)
    panel("guard", (-3, 0, -60), 336, 145, 21, 25, 8, Z, n=4, steps=2)
    # Recessed equipment rails with individual captive fasteners.
    for s in (-1, 1):
        panel("guard", (-12, s * 55, 72), 307, 17, 9, 8, 3, Z, n=4, steps=2)
        for x in (-144, -12, 120):
            screw((x, s * 55, 77), 4.5, n=12)
        panel("coat", (0, s * 87, -5), 217, 76, 15, 17, 5, Y, n=4, steps=2)
        a = Y if s > 0 else side
        for x in [-95, 95]:
            for z in (-29, 19):
                screw((x, s * 95, z), 3.2, a, 10)
        for j in range(9):
            box("boot", (-70 + j * 13, s * 95, -6), (6, 2.4, 36), 1, rot(-0.24, "Y"), 1)
        panel("trim", (68, s * 95, -6), 51, 39, 4, 6, 1.8, Y, n=3, steps=1)
        box("light", (68, s * 97.4, -6), (30, 1.6, 4))
    # Wide stereo module with separate protective windows and lens barrels.
    panel("boot", (236, 0, 16), 130, 89, 58, 32, 12, n=6)
    panel("coat", (270, 0, 26), 187, 112, 78, 36, 16, n=10)
    panel("trim", (304, 0, 26), 185, 109, 16, 34, 5, n=8, steps=2)
    panel("black", (312, 0, 26), 176, 97, 9, 32, 4, n=10, steps=2)
    for s in (-1, 1):
        optic(316, s * 48, 31, 33)
        for z in (-6, 58):
            screw((316.7, s * 64, z), 2.75, X, 10)
    panel("glass", (317, 0, 2), 28, 9, 2, 4, 0.8, n=3, steps=1)
    for y in (-8, 0, 8):
        face("light", (318.3, y, 2), 1.9, X, 16)
    panel("boot", (-228, 0, -4), 108, 59, 8, 16, 3, n=4, steps=2)
    for y in (-33, 33):
        cyl("alloy", (-234, y, -5), 14, 7, 1, X, 24)
        face("black", (-238, y, -5), 11, rot(pi) @ X, 24)
    select("qhip")
    lathe(
        "guard",
        (0, 0, 0),
        [(42, -43), (47, -40), (47, -36), (47, 13), (46, 16), (42, 18)],
        Y,
        32,
    )
    face("guard", (0, -43, 0), 42, side, 28)
    lathe("alloy", (0, 0, 0), [(47.5, 6), (47.5, 12)], Y, 32)
    cyl("boot", (0, 20, 0), 42, 19, 2, Y, 28)
    face("anodised", (0, 30.1, 0), 38, Y, 32)
    face("black", (0, 30.5, 0), 34, Y, 32)
    select("qthigh")
    panel("flange", (100, 0, 0), 206, 49, 33, 23, 6, Y, n=5, steps=2)
    panel("satin", (98, 0, 0), 141, 52, 42, 21, 7, Y, n=5, steps=2)
    joint(0, 37, 56)
    joint(200, 31, 49)
    for s in [-1, 1]:
        for x in (55, 141):
            face("alloy", (x, s * 21.4, 0), 4, Y if s > 0 else side, 12)
            face("void", (x, s * 21.7, 0), 2.3, Y if s > 0 else side, 6)
    cable(
        "boot",
        [
            (17, 0, 18),
            (35, 0, 32),
            (56, 0, 37),
            (126, 0, 37),
            (163, 0, 32),
            (183, 0, 19),
        ],
        4.6,
        9,
    )
    for s in [-1, 1]:
        box("coat", (98, s * 21.5, 0), (58, 2, 9), 0.88, steps=1)
    select("qshin")
    panel("trim", (96, 0, 0), 188, 30, 23, 14, 4, Y, n=4, steps=2)
    panel("guard", (80, 0, 0), 105, 33, 25, 12, 5, Y, n=3, steps=1)
    for s in (-1, 1):
        box("flange", (82, s * 12.5, 0), (83, 2, 9), 0.85, steps=1)
    cyl("alloy", (163, 0, 0), 17.8, 12, 1.2, X, 16)

    rodpath = [(15, 0, 13), (30, 0, 24), (52, 0, 26), (117, 0, 23), (153, 0, 11)]
    cable("boot", rodpath, 4, 8)
    lathe(
        "boot",
        (200, 0, 0),
        [
            (16, -34),
            (18, -31),
            (18, -16),
            (21, -11),
            (22, 0),
            (19, 10),
            (13, 17),
            (0, 21),
        ],
        X,
        24,
    )
    shadow((0, 0, 0), 62, 55)
