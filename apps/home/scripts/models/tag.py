"""Laminated inlay badge and a sealed coin tag with a split ring."""

from math import cos, pi, sin, tau

from geometry import (
    X,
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


def model():
    select("tagcard")
    panel("coat", (0, 0, 0), 86, 54, 2.4, 4, 0.75, n=12)
    panel("satin", (0.92, 0, 0), 85.4, 53.4, 1, 3.9, 0.46, n=12)
    decal("lcd", (1.46, 0, 0), 80, 48, X)
    # Black die and wire bonds under the protective film.
    panel("black", (1.52, 1, -2), 7, 5, 0.45, 0.75, 0.18, n=4)
    panel("trim", (1.73, 1, -2), 5.9, 4, 0.18, 0.38, 0.08, n=3, steps=1)
    for sign in (-1, 1):
        for i in range(3):
            panel(
                "brass",
                (1.65, 1 + sign * 3.8, i * 1.6 - 3.6),
                1.3,
                0.73,
                0.25,
                0.3,
                0.1,
                n=2,
                steps=1,
            )
    panel("boot", (1.5, 0, 20), 16, 4, 0.26, 1.99, 0.12, n=8, steps=1)
    panel("void", (1.64, 0, 20), 15.2, 3.3, 0.19, 1.64, 0.08, n=8, steps=1)
    panel("boot", (-1.22, 0, 20), 16, 4, 0.26, 1.99, 0.12, rot(pi) @ X, n=8, steps=1)

    # Folded retaining tab with a press stud.
    panel("boot", (0, 0, 30), 12, 20, 3.8, 2, 0.67, n=6)
    panel("trim", (1.9, 0, 30), 11, 18, 0.56, 1.8, 0.24, n=6)
    cyl("alloy", (2.3, 0, 28), 3.6, 1, 0.3, X, 40)
    cyl("steel", (2.8, 0, 28), 3, 0.66, 0.3, X, 40)
    panel("alloy", (0, 0, 43), 18, 9, 5, 2.5, 0.6, n=5)
    panel("steel", (2.45, 0, 43), 17, 8, 1.18, 1.9, 0.5, n=5)
    panel("boot", (3.1, 0, 44), 12, 3, 0.24, 1, 0.1, n=3, steps=1)
    for y in [-4.5, 4.5]:
        for z in [23, 26, 29, 32, 35]:
            face("boot", (2.23, y, z), 0.46, X, 10)
    select("tagdisc")
    c = (0, 0, 0)
    cyl("trim", c, 28, 10, 1.1, X, 88)
    cyl("satin", (2.7, 0, 0), 27.8, 5.5, 1.2, X, 96)
    cyl("coat", (-3.5, 0, 0), 27.5, 4, 1, X, 88)
    lathe("steel", c, [(24, 5.4), (23.6, 5.75), (23.1, 5.75), (23, 5.4)], X, 92)
    lathe(
        "satin",
        c,
        [(22.8, 5.41), (22, 5.98), (19, 6.48), (15, 6.7), (11, 6.74), (8, 6.74)],
        X,
        96,
    )

    cyl("guard", (6.7, 0, 0), 9, 0.65, 0.26, X, 64)
    cyl("boot", (7.08, 0, 0), 8, 0.6, 0.28, X, 64)
    face("light", (7.45, 0, 0), 2.35, X, 40)
    panel("trim", (0, 0, 27), 15, 12, 6, 5.8, 1.4)
    for s in (-1, 1):
        a = X if s > 0 else rot(pi) @ X
        face("alloy", (s * 3.1, 0, 29), 3, a)
        face("void", (s * 3.2, 0, 29), 2.35, a)
    path = []
    for i in range(129):
        a = tau * i / 69
        t = (i - 64) * 1.58 / 69
        path.append((9.7 * sin(a), 6 * sin(a) + t, 40.2 - 11.4 * cos(a)))
    cable("steel", path, 0.78, 12)
    shadow((32, 52, -66), 22, 42)
