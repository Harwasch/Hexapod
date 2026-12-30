"""Floor puck with a pair of low-mounted conductivity probes."""

from math import cos, pi, sin, tau

from geometry import (
    Z,
    cyl,
    face,
    lathe,
    mesh,
    panel,
    parts,
    rot,
    screw,
    select,
    shadow,
)
from mathutils import Vector


def spill():
    # Thin film with a rounded meniscus. Its top is just below the ripple.
    vs, fs = [], []
    n = 82
    for k, (scale, z) in enumerate(
        [(1, -64), (1, -62), (0.98, -60)]
        + [(0.94 - j * 0.047, -59.8) for j in range(21)]
    ):
        for i in range(n):
            a = tau * i / n
            r = scale * (
                1 + 0.069 * sin(a * 4) + 0.037 * cos(a * 7) + 0.048 * sin(a * 3)
            )
            x, y = 8 + 188 * r * cos(a), -10 + 185 * r * sin(a)
            wave = (
                sin(0.069 * x + 0.042 * y)
                + 0.47 * sin(0.1 * y + 0.029 * x)
                + 0.25 * cos(0.106 * x)
            )
            vs.append((x, y, z + wave * 0.91 * scale))
            if k:
                h = k * n + i
                j = k * n + (i + 1) % n
                fs.append((h - n, j - n, j, h))
    uv = [(0.5 + x / 460, 0.5 - y / 460) for x, y, _ in vs]
    mesh("glass", (0, 0, 0), Z, vs, fs, uv)
    mesh("glass", (0, 0, 0), Z, vs[:n], [tuple(reversed(range(n)))], uv[:n])
    for x, y, r in [(140, 145, 8), (125, 158, 5), (-134, -139, 9), (-148, -141, 4)]:
        lathe("optic", (x, y, -63), [(r, 0), (0.99 * r, 1), (0.7 * r, 3), (0, 4)], n=20)


def model():
    select("leak")
    spill()
    # Rolled surface at the two immersed contacts.
    for a in (-1.08, -0.16):
        lathe(
            "glass",
            (-58 + 95 * cos(a), -22 + 95 * sin(a), -60),
            [(16, -1), (13, 0.65), (10, 1.6), (8.5, 3)],
            n=32,
        )
    edges = len(parts["leak"])
    c = (-32, 20, 0)
    cyl("boot", (-32, 20, -30), 91, 27, 3, n=80)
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
    cyl("guard", (-32, 20, 24), 32, 2, 0.75, n=56)
    cyl("light", (-32, 20, 25), 29, 2, 0.65, n=56)
    cyl("white", (-32, 20, 26), 25, 3, 1.1, n=56)
    lathe("coat", c, [(45, 23.1), (43, 23.9), (42, 23.9), (41, 23.4)], n=70)
    for i in range(5):
        panel(
            "trim",
            (-32 + (i - 2) * 8, 72, 22.7),
            4,
            17 - 2 * abs(i - 2),
            2,
            1.9,
            0.87,
            Z,
            n=3,
            steps=1,
        )
    for a in [1.3, 3.4]:
        x, y = c[0] + 73 * cos(a), c[1] + 73 * sin(a)
        cyl("boot", (x, y, -48), 10, 19, 1.75, n=24)
    # Exposed contact posts and sealed bosses.
    for a in (-1.08, -0.16):
        x, y = c[0] + 95 * cos(a), c[1] + 95 * sin(a)
        panel(
            "guard",
            (x - 6 * cos(a), y - 6 * sin(a), -31),
            40,
            30,
            22,
            13,
            4,
            rot(a),
            n=4,
            steps=2,
        )
        cyl("alloy", (x, y, -42), 12, 9, 1.65, n=32)
        cyl("steel", (x, y, -54), 8.7, 17, 1.45, n=32)
        screw((x, y, -19), 7, n=20)
    for i in range(4):
        a = pi / 4 + i * pi / 2
        x, y = -32 + 71 * cos(a), 20 + 71 * sin(a)
        face("guard", (x, y, 22.5), 4.4, Z, 20)
        screw((x, y, 22.9), 3.4, Z, 12)
    for tri in parts["leak"][edges:]:
        tri[:] = [(p + Vector((-26, -42, 0)), n, uv, m) for p, n, uv, m in tri]
    shadow((-58, -22, -58.25), 150, 135)
    for a in (-1.08, -0.16):
        shadow((-58 + 95 * cos(a), -22 + 95 * sin(a), -58.2), 24, 27)
    select("drop")
    lathe(
        "optic",
        (0, 0, 0),
        [
            (0, -14),
            (7, -12),
            (11, -8),
            (13, -4),
            (13.5, 0),
            (12, 7),
            (9, 13),
            (5, 18),
            (2, 21),
            (0, 22),
        ],
        n=44,
    )
