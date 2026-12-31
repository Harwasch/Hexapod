"""Service biped. Every link starts at the original joint, along local +X."""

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
    mesh,
    panel,
    rot,
    screw,
    select,
    shadow,
)

side = rot(pi) @ Y


def casting(mat, p, axis, profile):
    # Shallow, rounded rectangular sections with a gradual draw taper.
    vs, fs = [], []
    n = 32
    for z, x, y in profile:
        for j in range(n):
            a = tau * j / n
            k = (cos(a) ** 4 + sin(a) ** 4) ** -0.25
            i = len(vs)
            vs.append((x * k * cos(a), y * k * sin(a), z))
            if i >= n:
                h = i - j + (j + 1) % n
                fs.append((i - n, h - n, h, i))
    fs.extend([tuple(reversed(range(n))), tuple(range(len(vs) - n, len(vs)))])
    mesh(mat, p, axis, vs, fs)


def motor(r, w):
    cyl("trim", (0, 0, 0), r, w, 4, Y, 24)
    for s, a in [(-1, side), (1, Y)]:
        face("black", (0, s * (w / 2 + 0.4), 0), r * 0.88, a, 28)
        face("flange", (0, s * (w / 2 + 1.2), 0), r * 0.75, a, 28)
        cyl("guard", (0, s * (w / 2 + 3.8), 0), r * 0.51, 6, 1.6, a, 16)
        face("trim", (0, s * (w / 2 + 7), 0), r * 0.26, a, 8)
        for i in range(6):
            t = i * tau / 6
            face(
                "boot",
                (r * 0.63 * cos(t), s * (w / 2 + 1.7), r * 0.63 * sin(t)),
                r * 0.078,
                a,
                8,
            )


def link(length, r, finish):
    motor(r, r * 1.98)
    panel(
        "guard",
        (length * 0.5, 0, 0),
        length,
        r * 0.93,
        r * 0.93,
        r * 0.43,
        r * 0.2,
        Y,
        n=4,
        steps=2,
    )
    casting(
        finish,
        (0, 0, 0),
        X,
        [
            (length * t, r * b, r * h)
            for t, b, h in [
                (0.17, 0.48, 0.44),
                (0.2, 0.79, 0.77),
                (0.27, 0.82, 0.88),
                (0.53, 0.76, 0.82),
                (0.73, 0.7, 0.7),
                (0.78, 0.64, 0.63),
                (0.8, 0.54, 0.54),
            ]
        ],
    )
    for s, a in [(-1, side), (1, Y)]:
        for f in [0.29, 0.64]:
            face(
                "alloy",
                (length * f, s * r * (0.829 if f < 0.4 else 0.735), 0),
                4.5,
                a,
                12,
            )
            face(
                "void", (length * f, s * r * (0.843 if f < 0.4 else 0.75), 0), 2.4, a, 6
            )
    cable(
        "boot",
        [
            (x * length, 0, z * r)
            for x, z in [
                (0, 0.46),
                (0.15, 0.94),
                (0.29, 1.07),
                (0.66, 1.07),
                (0.82, 0.96),
                (1, 0.31),
            ]
        ],
        r * 0.115,
        8,
    )


def model():
    select("ubody")
    panel("guard", (0, 0, 15), 216, 113, 131, 51, 23, n=6)
    cyl("trim", (0, 0, 123), 79, 132, 11, n=32)
    for z in [83, 110, 137]:
        cyl("boot", (0, 0, z), 85, 19, 4, n=28)
    panel("trim", (-20, 0, 295), 274, 267, 168, 72, 40, n=7)
    panel("coat", (-74, 0, 303), 244, 239, 97, 59, 23, n=5, steps=2)
    casting(
        "satin",
        (28, 0, 0),
        Z,
        [
            (198, 39, 85),
            (200, 60, 101),
            (216, 71, 115),
            (295, 82, 143),
            (375, 80, 157),
            (415, 72, 149),
            (434, 63, 129),
            (445, 41, 93),
            (446, 30, 84),
        ],
    )
    for z in (258, 271, 284):
        panel("trim", (107 + (z - 258) * 0.14, 0, z), 94, 6, 6, 2.8, 1.9, n=2, steps=1)

    panel("guard", (104, 0, 354), 167, 62, 25, 25, 6, n=5, steps=2)
    panel("black", (117, 0, 354), 148, 39, 7, 18, 3, n=4, steps=2)
    panel("light", (121, 0, 354), 54, 7, 2, 3, 0.8, n=3, steps=1)
    for s in [-1, 1]:
        cyl("alloy", (19, s * 156, 399), 49, 73, 4, Y, 24)
        for z in [314, 391]:
            screw((106, s * 92, z), 5, X, 10)
        for j in range(6):
            box("boot", (-36, s * 136, 259 + 13 * j), (53, 4, 6), 1.6, steps=1)
    cyl("boot", (8, 0, 454), 42, 85, 6, n=36)
    cyl("flange", (8, 0, 469), 45, 13, 3, n=32)
    select("uhead")
    panel("satin", (0, 0, 80), 178, 150, 144, 66, 35, n=9)
    panel("guard", (59, 0, 82), 180, 119, 61, 55, 23, n=7)
    panel("black", (79, 0, 82), 168, 106, 42, 50, 18, n=8)
    for s, a in [(-1, side), (1, Y)]:
        cyl("trim", (0, s * 86, 80), 42, 18, 6, a, 32)
        cyl("coat", (0, s * 95, 80), 32, 8, 3, a, 28)
        face("guard", (0, s * 99.3, 80), 22, a, 28)
        lathe(
            "trim", (0, s * 38, 85), [(24, 97), (23, 104), (17, 104), (16, 102)], X, 32
        )
        face("objective", (102.3, s * 38, 85), 17, X, 40)
    for s in (-1, 1):
        for z in (68, 80, 92):
            box("trim", (0, 99.7 * s, z), (24, 2, 4), 0.85, steps=1)
    select("uthigh")
    link(350, 59, "satin")
    select("ushin")
    link(350, 53, "coat")
    for s in (-1, 1):
        panel("guard", (151, s * 41, 0), 98, 15, 5, 6, 2, Y, n=3, steps=1)
    select("ufoot")
    motor(38, 76)
    panel("guard", (29, 0, -31), 183, 89, 47, 32, 14, Z, n=6, steps=2)
    panel("boot", (33, 0, -57), 211, 99, 24, 33, 8, Z, n=6, steps=2)
    for i in range(6):
        box("trim", (-38 + i * 29, 0, -68), (14, 80, 4), 1.8, steps=1)
    select("uarm")
    link(240, 49, "satin")
    select("ufore")
    link(250, 38, "coat")
    cyl("boot", (234, 0, 0), 33, 39, 5, X, 24)
    box("trim", (262, 0, 0), (45, 45, 71), 9)
    for s in (-1, 1):
        box("guard", (296, 0, s * 28), (51, 34, 17), 5, rot(s * 0.2, "Y"))
        box("boot", (317, 0, s * 21), (24, 32, 14), 5, rot(s * 0.58, "Y"))
    shadow((0, 0, 0), 170, 95)
