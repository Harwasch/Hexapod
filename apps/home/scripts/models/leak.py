"""Floor puck with a pair of low-mounted conductivity probes."""

from math import cos, pi, sin, tau

from geometry import (
    Z,
    cyl,
    face,
    lathe,
    mesh,
    panel,
    screw,
    select,
    shadow,
)
from mathutils import Vector


def spill():
    # A sub-millimetre film. Round over the outer 1.8 mm of the surface.
    vs, fs, normals = [], [], []
    n = 224
    for k, (inset, z, tilt) in enumerate(
        [
            (0, -60.55, 1.28),
            (0.28, -60.15, 0.65),
            (0.91, -59.91, 0.18),
            (1.8, -59.84, 0),
            (5, -59.84, 0),
            (180, -59.84, 0),
        ]
    ):
        for i in range(n):
            a = tau * i / n
            r = (1 - inset / 180) * (
                1 + 0.069 * sin(a * 4) + 0.037 * cos(a * 7) + 0.048 * sin(a * 3)
            )
            vs.append((8 + 188 * r * cos(a), -10 + 185 * r * sin(a), z))
            slope = 0.276 * cos(a * 4) - 0.259 * sin(a * 7) + 0.144 * cos(a * 3)
            normals.append(
                Vector(
                    (sin(tilt) * cos(a - slope), sin(tilt) * sin(a - slope), cos(tilt))
                )
            )
            if k:
                h = k * n + i
                j = k * n + (i + 1) % n
                fs.append((h - n, j - n, j, h))
    mesh("glass", (0, 0, 0), Z, vs, fs, custom_normals=normals)
    mesh("glass", (0, 0, 0), Z, vs[:n], [tuple(reversed(range(n)))])
    # Low spherical caps at the contact line.
    for x, y, r in [(140, 145, 9), (125, 158, 5), (-134, -139, 9), (-151, -138, 4)]:
        lathe(
            "optic",
            (x, y, -60.5),
            [
                (r, 0),
                (0.93 * r, 0.17 * r),
                (0.65 * r, 0.37 * r),
                (0.35 * r, 0.44 * r),
                (0, 0.46 * r),
            ],
            n=28,
        )


def model():
    select("leak")
    spill()
    c = (-58, -22, -7)
    cyl("boot", (-58, -22, -37), 91, 27, 3, n=80)
    lathe(
        "coat",
        c,
        [(82, -40), (88, -39), (92, -36), (94, -31), (94, -21), (94, -14), (91, -12)],
        n=96,
    )
    lathe(
        "satin",
        c,
        [
            (91, -13),
            (94, -9),
            (94, -5),
            (94, 3),
            (94, 6),
            (93, 11),
            (88, 17),
            (80, 21),
            (63, 23),
            (41, 23.4),
            (0, 23.4),
        ],
        n=96,
    )
    lathe("trim", c, [(94, -14), (94.6, -13), (94.6, -10), (94, -9)], n=80)
    # Test button and inset light pipe.
    cyl("guard", (-58, -22, 17), 32, 2, 0.75, n=56)
    cyl("light", (-58, -22, 18), 29, 2, 0.65, n=56)
    cyl("white", (-58, -22, 19), 25, 3, 1.1, n=56)
    lathe("coat", c, [(45, 23.1), (43, 23.9), (42, 23.9), (41, 23.4)], n=70)
    for i in range(5):
        panel(
            "trim",
            (-58 + (i - 2) * 8, 30, 15.7),
            4,
            17 - 2 * abs(i - 2),
            2,
            1.9,
            0.87,
            Z,
            n=3,
            steps=1,
        )
    # Contact pads crimped under the skirt, with the insulating seat inset.
    for a in [1.3, 3.4, -1.18, -0.13]:
        x, y = c[0] + 84 * cos(a), c[1] + 84 * sin(a)
        cyl("boot", (x, y, -46), 14, 9, 1.5, n=36)
        cyl("steel" if a < 0 else "boot", (x, y, -54), 11.6, 13, 2, n=40)
        if a < 0:
            lathe(
                "glass", (x, y, -60), [(14.5, -0.15), (12.5, 0.44), (11.4, 1.7)], n=48
            )
    for i in range(4):
        a = pi / 4 + i * pi / 2
        x, y = c[0] + 71 * cos(a), c[1] + 71 * sin(a)
        face("guard", (x, y, 15.5), 4.4, Z, 20)
        screw((x, y, 15.9), 3.4, Z, 12)
    shadow((-58, -22, -59.5), 126, 123)
    for a in (-1.18, -0.13):
        shadow((-58 + 84 * cos(a), -22 + 84 * sin(a), -59.4), 22, 21)
    select("drop")
    lathe(
        "optic",
        (0, 0, 0),
        [(9 * cos(a * pi / 16), 9.6 * sin(a * pi / 16)) for a in range(-8, 9)],
        n=40,
    )
