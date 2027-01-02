"""Shoulder furniture, maintenance vehicle and inlet. All dimensions in metres."""

from math import cos, sin, tau

import numpy as np
from grade import INLET, bed, foot, x, y
from shared.geometry import UP, color, xy
from shared.ground import slab


def prism(m, rows, c, material, size):
    # Six independent projections keep the top and both returns as sharp
    # as the front face. The trapezoids of the wing walls have their own UVs.
    lower, upper = np.asarray(rows)
    for j in range(4):
        i = (j + 1) % 4
        short = np.linalg.norm(lower[j] - lower[i]) < 0.21
        m.chart(
            [[lower[j], lower[i]], [upper[j], upper[i]]],
            c,
            material,
            size=(18, 42) if short else size,
        )
    for face in (lower[::-1], upper):
        m.chart(
            [face[:2], face[3:1:-1]],
            color(c) * 1.05,
            material,
            size=(98, 32) if material == "concrete" else (14, 21),
        )


def block(m, p, r, c, material, size):
    x, y, z = r
    rows = [
        [np.add(p, [u, v, w]) for u, v in [(-x, -y), (x, -y), (x, y), (-x, y)]]
        for w in [-z, z]
    ]
    prism(m, rows, c, material, size)


def cone(m, p, a):
    m.box(p + UP * 0.029, [0.194, 0.194, 0.029], "393530", a)
    z = [
        0.053,
        0.077,
        0.083,
        0.238,
        0.24,
        0.342,
        0.346,
        0.427,
        0.43,
        0.583,
        0.586,
        0.693,
        0.71,
        0.71,
        0.684,
    ]
    hues = [
        "c74e22",
        "aa3d19",
        "d65823",
        "f46628",
        "e6dfcc",
        "d4d7ca",
        "d95625",
        "f96829",
        "e2dfd4",
        "dddacb",
        "d85820",
        "ff7230",
        "e25d26",
        "8b3716",
        "5d3422",
    ]
    m.tube(
        [p + UP * t for t in z],
        [0.14, 0.14] + [0.139 - 0.154 * t for t in z[2:-2]] + [0.02, 0.019],
        [
            color(h) * (0.94 + 0.115 * sin(j * 0.36 + a * 17))
            for j, h in enumerate(hues)
        ],
        12,
        mat="cone",
        size=(18, 42),
    )


def rail(m, date):
    m.part("rail")
    profile = [
        (0, 0.468),
        (0.016, 0.494),
        (0.071, 0.533),
        (0.081, 0.559),
        (0.076, 0.576),
        (0.017, 0.618),
        (0.017, 0.644),
        (0.077, 0.685),
        (0.081, 0.709),
        (0.074, 0.727),
        (0.017, 0.768),
        (0, 0.79),
    ]
    for a, b in zip([0, 1.7375, 5.5475, 9.3575], [1.7375, 5.5475, 9.3575, 13]):
        points = np.linspace(a, b, 10)
        rings = [[[u, 3.289 - depth, h] for u in points] for depth, h in profile]
        t = color("adb3b6")
        m.chart(
            rings,
            [
                t * f
                for f in [
                    0.57,
                    0.67,
                    1,
                    0.92,
                    1.18,
                    0.81,
                    0.72,
                    0.76,
                    0.93,
                    1.19,
                    1.11,
                    1.24,
                ]
            ],
            "iron",
            size=(181, 36),
        )
        for h in (0.468, 0.79):
            m.rod([a, 3.29, h], [b, 3.29, h], 0.008, "c6c7c2", 4, mat="paint")
        if b != 13:
            for h in [0.51, 0.604, 0.658, 0.751]:
                for j in [-1, 1]:
                    m.rod(
                        [b + 0.046 * j, 3.259, h],
                        [b + 0.046 * j, 3.235, h],
                        0.016,
                        "727771",
                        6,
                        mat="paint",
                    )
    for j in range(7):
        a = 0.785 + j * 1.905
        t = color("94806a") * m.r.uniform(0.84, 1.11)
        block(m, [a, 3.607, 0.342], [0.076, 0.102, 0.433], t, "timber", (18, 42))
        block(m, [a, 3.39, 0.585], [0.076, 0.119, 0.181], t * 0.88, "timber", (18, 42))
        m.rod([a, 3.722, 0.631], [a, 3.245, 0.631], 0.017, "545456", 6, mat="paint")
        if j % 3 == 1:
            m.box([a, 3.49, 0.827], [0.018, 0.068, 0.06], "c2c3b7")
            m.box([a + 0.019, 3.49, 0.83], [0.004, 0.049, 0.037], "eae6c9")
    m.part("fence")
    last = None
    for j in range(6):
        a = 0.17 + j * 2.515
        p = foot(a, 11.18 + 0.27 * cos(a * 0.53))
        sway = xy(m.r.random() * tau, m.r.uniform(0.013, 0.064))
        m.tube(
            [p - 0.12 * UP, p + UP * 1.34 + sway],
            [0.085, 0.071],
            "907864",
            7,
            size=(18, 42),
        )
        if j in (0, 5):
            v = 1 if not j else -1
            end = foot(a + v * 1.17, p[1])
            m.rod(p + UP * 0.95, end, 0.049, "786f59")
        wires = []
        for u in [0.25, 0.52, 0.762, 1.0, 1.24]:
            b = p + u * UP + sway * u * 0.74 + xy(-1.57, 0.062)
            if last:
                c = last[len(wires)]
                mid = (c + b) * 0.5 - UP * m.r.uniform(0.048, 0.087)
                if date == "mar" and (j, len(wires)) in ((4, 3), (2, 1), (5, 2)):
                    # A handle catches a barb and twists round the lower strand.
                    m.rod(mid, mid - 0.147 * UP, 0.018, "c0ba9e", 5)
                    rows = []
                    for t in np.linspace(0, 1, 7):
                        rows.append(
                            [
                                mid
                                + np.array(
                                    [
                                        0.24 * t * u + 0.13 * t,
                                        0.06 * sin(9 * u + 4 * t) - 0.39 * t * t,
                                        -0.107 - 0.38 * t + 0.058 * sin(3 * u + 2 * t),
                                    ]
                                )
                                for u in np.linspace(-1, 1, 11)
                            ]
                        )
                    m.chart(rows, "ede5c8", "paint", size=(18, 42))
                    m.ball(
                        mid + [0.127, -0.233, -0.376],
                        [0.225, 0.143, 0.103],
                        "d2cdb5",
                        8,
                        4,
                        0.38,
                        rough=0.31,
                    )
                m.tube(
                    [c, mid, b],
                    0.006,
                    "8b8b82",
                    3,
                    mat="paint",
                    caps=False,
                )
            wires.append(b)
        last = wires


def drain(m, date):
    m.part("keep_03")
    a, b = INLET
    # Sunken apron, perimeter angle, cross braces and iron bearing bars.
    block(m, [a, b, -0.345], [0.77, 0.586, 0.109], "958e7e", "concrete", (98, 66))
    m.box([a, b, -0.222], [0.621, 0.411, 0.016], "2c302d")
    for s in (-1, 1):
        m.box([a + 0.654 * s, b, -0.211], [0.041, 0.454, 0.047], "6b6255")
        m.box([a, b + 0.429 * s, -0.211], [0.618, 0.029, 0.047], "736b5f")
        m.box([a, b + 0.21 * s, -0.19], [0.62, 0.016, 0.019], "554f41")
    for u in np.linspace(-0.58, 0.58, 16):
        m.box([a + u, b, -0.174], [0.019, 0.413, 0.016], "786e5d")
    # Eroded concrete shoulder tapers down onto the stone apron.
    for sign in [-1, 1]:
        for axis in [0, 1]:
            row = []
            for k in range(4):
                w = 0.027 * k
                row.append(
                    [
                        [a + sign * (0.69 + w), b + v * (0.45 + w), -0.184 - 0.031 * k]
                        if axis
                        else [
                            a + v * (0.69 + w),
                            b + sign * (0.45 + w),
                            -0.184 - 0.031 * k,
                        ]
                        for v in [-1, 1]
                    ]
                )
            m.chart(row, "7c7463", "concrete", size=(98, 32))
    # The poured collar surrounds a 610 mm bore, daylighting above the grate.
    by = 7.57
    block(
        m, [a, by + 0.263, 0.31], [0.872, 0.22, 0.608], "b7afa2", "concrete", (138, 89)
    )
    block(
        m, [a, by + 0.223, 0.934], [0.916, 0.269, 0.061], "afa89b", "concrete", (98, 32)
    )
    for sign in [-1, 1]:
        for z in [0.274, 0.745]:
            p = np.array([a + 0.633 * sign, by + 0.041, z])
            m.rod(p, p - [0, 0.008, 0], 0.021, "524e45", 7)
        # Bits of spall below the cap and moss on the damp return.
        for i in range(16):
            t = m.r.uniform(0.04, 0.97)
            p = np.array(
                [a + sign * (0.657 + 0.476 * t), by - 1.14 * t, 0.803 - 0.747 * t]
            )
            m.ball(
                p,
                [0.018, 0.044, 0.027],
                m.r.choice(["8c886b", "807b5b", "676e4b"]),
                5,
                3,
                rough=0.32,
            )
    c = np.array([a, by, 0.31])

    def rim(offset, r):
        return [c + [r * cos(t), offset, r * sin(t)] for t in np.arange(28) * tau / 28]

    m.chart(
        [
            rim(d, r)
            for d, r in [
                (0.096, 0.41),
                (-0.053, 0.416),
                (-0.082, 0.401),
                (-0.082, 0.317),
                (-0.064, 0.305),
                (0.01, 0.305),
                (0.039, 0.305),
            ]
        ],
        list(
            map(
                color,
                ["a49b85", "c2b7a2", "cec4b1", "b2af9e", "706d61", "433d33", "201f1c"],
            )
        ),
        "concrete",
        True,
        True,
        (121, 46),
    )
    # Battered splayed wing walls.
    for sign in [-1, 1]:
        rows = []
        for t in (0, 1):
            rows.append(
                [
                    [
                        a + sign * (0.744 + 0.476 * u + v),
                        by - 1.14 * u,
                        -0.254 + t * (1.102 - 0.747 * u),
                    ]
                    for u, v in ((0, -0.083), (1, -0.083), (1, 0.083), (0, 0.083))
                ]
            )
        lower, upper = np.array(rows)
        for j in range(4):
            n = (j + 1) % 4
            if j % 2 == 0:
                faces = []
                for d in np.linspace(0, 1, 10):
                    a0 = lower[j] + (upper[j] - lower[j]) * d
                    a1 = lower[n] + (upper[n] - lower[n]) * d
                    faces.append([a0, a1])
                m.chart(faces, "b2aa93", "concrete", size=(98, 66))
            else:
                m.chart(
                    [[lower[j], lower[n]], [upper[j], upper[n]]],
                    "a59c86",
                    "concrete",
                    size=(18, 42),
                )
        m.chart([upper[:2], upper[3:1:-1]], "b9b19f", "concrete", size=(58, 24))
    if date == "mar":
        m.part("water")
        m.chart(
            [[[u, v, -0.125] for u in [9.08, 12.42]] for v in [4.02, 7.41]],
            "846648",
            "pool",
        )
        m.part("keep_03")
        for j in range(33):
            u, b0 = m.r.uniform(-0.64, 0.44), m.r.uniform(-0.46, 0.51)
            p = np.array([a + u, b + b0, -0.139])
            m.rod(
                p,
                p + xy(j * 2.4, m.r.uniform(0.15, 0.58), m.r.uniform(0.016, 0.085)),
                [0.021, 0.009],
                "736047",
                4,
            )
            m.ball(
                p + UP * 0.041,
                [0.159, 0.115, 0.064],
                m.r.choice(["978658", "594936", "928357"]),
                6,
                3,
                rough=0.19,
            )
        m.ball(
            [a + 0.14, b + 0.31, -0.035],
            [0.346, 0.219, 0.112],
            "c4c1a8",
            10,
            5,
            rough=0.28,
        )


def terrain(m, date):
    for _ in slab(m, x, y, bed):
        pass

    # Show the drain wall and bed in shallow relief against the sawn
    # section. The near end projects through the plane of the earth.
    def ring(u, r):
        return [
            [13 + u, INLET[1] + r * cos(t), -0.766 + r * sin(t)]
            for t in np.arange(32) * tau / 32
        ]

    m.chart(
        [
            ring(u, rad)
            for u, rad in [
                (0, 0.286),
                (0.043, 0.287),
                (0.062, 0.272),
                (0.062, 0.229),
                (0.051, 0.221),
                (0.001, 0.221),
            ]
        ],
        [
            color(c)
            for c in ["79766d", "c7bfa9", "e8d9b8", "cabda2", "615b52", "393730"]
        ],
        "concrete",
        True,
        size=(58, 24),
    )
    saved = m.r.getstate()
    for j in range(40):
        b = INLET[1] + 0.463 * sin(j * 2.4) * m.r.uniform(0.65, 1)
        z = -1.095 + m.r.uniform(-0.043, 0.052)
        if np.hypot(b - INLET[1], z + 0.766) < 0.335:
            continue
        m.ball(
            [13.0, b, z],
            [0.024, 0.069, 0.042],
            m.r.choice(["837e76", "c5b8a8", "a99987", "7d7461"]),
            5,
            3,
            rough=0.31,
        )
    m.r.setstate(saved)
    m.part("stones")
    r = m.r.uniform
    for i in range(391):
        if i < 287:
            u, v = r(0.06, 12.93), r(2.75, 4.39)
            h = r(0.012, 0.047)
            if 3.24 < v < 3.82:
                continue
        else:
            u, v = r(9.32, 12.65), r(4.33, 7.55)
            h = r(0.035, 0.142)
            if abs(u - INLET[0]) < 0.81 and abs(v - INLET[1]) < 0.61:
                continue
            if v > 6.5 and 0.71 < abs(u - INLET[0]) < 1.31:
                continue
        p = foot(u, v)
        m.site(p, "stone")
        m.ball(
            p,
            [1.16 * h, h, 0.67 * h],
            m.r.choice(["988a75", "aea38e", "726d5f", "c2bbab"]),
            8 if h > 0.058 else 5,
            5 if h > 0.058 else 3,
            i,
            mat="stone",
            rough=0.176,
        )
    rail(m, date)
    drain(m, date)


def truck(m):
    m.part("service")

    # Short cab and utility bed. Local x runs from the radiator to the tailgate.
    def at(x, y, z):
        return np.array([0.14 + x, 1.79 + y, z])

    def panel(x, y, z, w, d, h, c):
        if max(w, d) > 0.56 and h > 0.24:
            block(m, at(x, y, z), [w * 0.5, d * 0.5, h * 0.5], c, "body", (58, 24))
        else:
            m.box(at(x, y, z), [w * 0.5, d * 0.5, h * 0.5], c)

    def shell(rows, shade):
        rings = []
        for z, left, right, w, r in rows:
            rings.append(
                [
                    at(u, v, z)
                    for u, v in (
                        (left, -w + r),
                        (left + r, -w),
                        (right - r, -w),
                        (right, -w + r),
                        (right, w - r),
                        (right - r, w),
                        (left + r, w),
                        (left, w - r),
                    )
                ]
            )
        mat = "glass" if isinstance(shade, list) else "body"
        for j in range(8):
            m.chart(
                [[ring[j], ring[(j + 1) % 8]] for ring in rings],
                shade,
                mat,
                size=(58, 24) if j % 2 == 0 else (18, 42),
            )
        for i in (0, -1):
            ring = rings[i]
            tint = shade[i] if isinstance(shade, list) else shade
            m.chart(
                [
                    [ring[0], ring[1], ring[2], ring[3]],
                    [ring[7], ring[6], ring[5], ring[4]],
                ],
                tint,
                mat,
                size=(58, 24),
            )

    ivory = color("c2c3b8")
    dark = "34383c"
    steel = "9fa4a2"
    panel(2.81, 0, 0.421, 5.23, 1.42, 0.229, dark)
    shell(
        [
            (0.63, 0.09, 2.99, 0.89, 0.1),
            (0.83, 0.079, 3, 0.928, 0.06),
            (1.156, 0.12, 3.0, 0.955, 0.055),
            (1.22, 0.27, 2.97, 0.92, 0.09),
        ],
        ivory,
    )
    shell(
        [
            (1.216, 1.26, 2.944, 0.913, 0.086),
            (1.313, 1.34, 2.925, 0.907, 0.09),
            (1.89, 1.87, 2.87, 0.79, 0.11),
            (1.941, 1.98, 2.81, 0.729, 0.08),
        ],
        list(map(color, ["222b32", "33434c", "526776", "303842"])),
    )
    shell(
        [
            (1.882, 1.834, 2.904, 0.811, 0.117),
            (1.96, 1.92, 2.866, 0.793, 0.123),
            (1.99, 2.046, 2.768, 0.702, 0.079),
        ],
        ivory,
    )
    panel(0.081, 0, 0.543, 0.153, 1.969, 0.185, steel)
    panel(0.083, 0, 0.89, 0.069, 1.27, 0.392, dark)
    for z in [0.741, 0.841, 0.941, 1.041]:
        panel(0.039, 0, z, 0.026, 1.24, 0.026, steel)
    panel(4.26, 0, 0.719, 2.43, 1.714, 0.214, "6b6861")
    panel(5.443, 0, 0.984, 0.101, 1.998, 0.604, ivory)
    panel(5.544, 0, 0.521, 0.225, 2.007, 0.132, steel)
    # Hinges, recessed tailgate latch, step, safety reflectors and ribs.
    panel(5.501, 0, 1.139, 0.019, 0.253, 0.102, "343c3d")
    panel(5.518, 0, 1.149, 0.022, 0.191, 0.036, "949993")
    panel(5.631, 0, 0.461, 0.132, 0.92, 0.058, dark)
    panel(5.428, 0, 1.299, 0.177, 1.95, 0.036, "636c6c")
    for j in range(14):
        panel(4.239, (j - 6.5) * 0.107, 0.834, 2.248, 0.041, 0.023, "676960")
    for s in [-1, 1]:
        for j in range(2):
            panel(5.497, s * (0.36 + 0.32 * j), 0.717, 0.035, 0.155, 0.056, "5f625b")
            panel(5.621, s * (0.66 + 0.176 * j), 0.536, 0.016, 0.159, 0.031, "a8463c")
        panel(5.573, 0.903 * s, 0.592, 0.24, 0.194, 0.023, dark)
        panel(5.432, 0.793 * s, 0.984, 0.149, 0.016, 0.553, "686c6b")
        panel(1.56, 0.957 * s, 0.908, 0.016, 0.023, 0.538, "4f554f")
        panel(2.175, 0.957 * s, 0.676, 1.334, 0.022, 0.043, "545859")
        panel(2.2, 1.006 * s, 0.456, 1.43, 0.124, 0.023, dark)
        panel(4.833, 0.879 * s, 0.394, 0.04, 0.303, 0.479, dark)
        # Pillar, rubber window seals and a narrow quarter light.
        for a in [2.51, 2.77]:
            m.rod(
                at(a, 0.909 * s, 1.236),
                at(a, 0.789 * s, 1.887),
                0.021,
                dark,
                5,
                mat="paint",
            )
        m.rod(
            at(1.89, 0.793 * s, 1.869),
            at(2.79, 0.793 * s, 1.869),
            0.031,
            dark,
            5,
            mat="paint",
        )
        for j in range(3):
            panel(2.398, 0.25 * s + j * 0.147 * s, 2.106, 0.204, 0.014, 0.094, "ad812c")
        panel(0.115, 0.752 * s, 0.938, 0.124, 0.412, 0.186, "c4caca")
        panel(0.17, 0.925 * s, 0.921, 0.073, 0.085, 0.139, "d18229")
        panel(2.224, s * 0.898, 0.851, 1.391, 0.1, 0.732, ivory)
        panel(2.23, s * 0.983, 0.442, 1.631, 0.146, 0.07, "696963")
        panel(2.714, s * 0.961, 1.12, 0.189, 0.036, 0.048, dark)
        panel(2.322, s * 0.952, 1.22, 1.21, 0.032, 0.043, dark)
        panel(2.92, s * 0.947, 0.906, 0.014, 0.013, 0.673, "756e61")
        for pos, end, w in [
            ((1.301, 0.835 * s, 1.219), (1.919, 0.74 * s, 1.922), 0.053),
            ((2.859, 0.856 * s, 1.218), (2.8, 0.73 * s, 1.94), 0.088),
            ((1.37, 0.84 * s, 1.305), (1.69, 1.13 * s, 1.427), 0.029),
        ]:
            m.rod(at(*pos), at(*end), w, ivory if w > 0.03 else dark, 6, mat="paint")
        m.ball(at(1.672, s * 1.143, 1.415), [0.067, 0.131, 0.104], dark, 8, 5)
        # Tray-side lockers with inset seams, latches, safety tape and tail lights.
        panel(4.25, s * 0.88, 1.065, 2.46, 0.246, 0.577, ivory)
        for u, w in [(3.385, 0.7), (4.26, 0.99), (5.13, 0.655)]:
            panel(u, s * 1.007, 1.073, w, 0.015, 0.491, "777871")
            panel(u, s * 1.017, 1.073, w - 0.031, 0.018, 0.455, ivory * 0.974)
            panel(u + 0.116, s * 1.034, 1.177, 0.122, 0.019, 0.058, dark)
            panel(u + 0.116, s * 1.045, 1.185, 0.08, 0.008, 0.024, steel)
        panel(4.26, s * 1.011, 1.331, 2.429, 0.034, 0.044, "c78c35")
        panel(5.503, s * 0.91, 1.015, 0.044, 0.145, 0.311, "983f33")
        panel(5.53, s * 0.91, 1.036, 0.016, 0.148, 0.071, "d8cbbb")
        for u in [0.967, 4.267]:
            m.tube(
                [
                    at(u, s * d, 0.4)
                    for d in [0.713, 0.758, 0.913, 0.989, 1.013, 1.023, 1.021]
                ],
                [0.323, 0.4, 0.4, 0.371, 0.305, 0.239, 0.215],
                list(
                    map(
                        color,
                        [
                            "212120",
                            "212123",
                            "303033",
                            "333232",
                            "282626",
                            "1d1e20",
                            "484847",
                        ],
                    )
                ),
                20,
                mat="paint",
                axis=UP,
            )
            m.tube(
                [at(u, s * d, 0.4) for d in [1.014, 1.033, 1.035, 1.029, 1.055]],
                [0.209, 0.215, 0.193, 0.142, 0.09],
                list(map(color, ["5c5c5b", "b7b6ae", "bec0bc", "686865", "a29f97"])),
                16,
                mat="paint",
            )
            for i in range(6):
                a = tau * i / 6
                m.rod(
                    at(u + 0.143 * cos(a), s * 1.028, 0.4 + 0.143 * sin(a)),
                    at(u + 0.143 * cos(a), s * 1.041, 0.4 + 0.143 * sin(a)),
                    0.028,
                    dark,
                    5,
                    mat="paint",
                )
            for a in [0, 1]:
                panel(u + (-1) ** a * 0.651, s * 0.881, 0.62, 0.337, 0.239, 0.32, ivory)
            # Dust on sidewalls, bright rim, central hub.
            for rad, w, hue in [
                (0.308, 0.009, "4b4641"),
                (0.218, 0.013, "898781"),
                (0.091, 0.012, "d2c8b5"),
            ]:
                m.tube(
                    [
                        at(
                            u + rad * cos(t),
                            s * (1.052 if rad < 0.1 else 1.029),
                            0.4 + rad * sin(t),
                        )
                        for t in np.linspace(0, tau, 23)
                    ],
                    w,
                    hue,
                    4,
                    mat="paint",
                    caps=False,
                )
            m.rod(
                at(u, 1.04 * s, 0.4),
                at(u, 1.078 * s, 0.4),
                0.061,
                "676563",
                10,
                mat="paint",
            )
            arc = np.linspace(0.04, 3.1, 15)
            m.tube(
                [
                    at(u + 0.452 * cos(a), s * 0.986, 0.406 + 0.452 * sin(a))
                    for a in arc
                ],
                0.04,
                "575550",
                5,
                mat="paint",
            )
        for u in [3.16, 5.16]:
            panel(u, 0.713 * s, 1.641, 0.056, 0.056, 1.681, "565550")
        panel(4.16, 0.713 * s, 2.47, 2.049, 0.071, 0.063, "605c55")
    panel(2.398, 0, 2.035, 0.22, 1.32, 0.066, dark)
    panel(2.398, 0, 2.109, 0.19, 1.25, 0.095, "e6a226")
    # Vehicle-mounted arrow board in shoulder caution mode (four corner lamps).
    panel(5.202, 0, 2.349, 0.126, 1.876, 0.929, "292c2b")
    for row in [-1, 0, 1]:
        for col in range(-4, 5):
            if row and abs(col) < 2:
                continue
            on = abs(col) == 4 and row
            p = at(5.261, 0.196 * col, 2.347 + row * 0.29)
            m.rod(p, p + [0.077, 0, 0], 0.079, "42413b", 8, mat="paint")
            m.rod(
                p + [0.078, 0, 0],
                p + [0.084, 0, 0],
                0.063,
                "ffbf35" if on else "584e34",
                8,
                mat="paint",
            )


def coneline(m, date):
    m.part("closure")
    line = (
        [0.67, 3.42, 6.06, 8.13, 10.63, 12.36] if date == "jul" else [4.17, 6.53, 8.62]
    )
    for i, u in enumerate(line):
        cone(m, np.array([u, 0.38 + 0.094 * sin(i * 2.25), 0]), 0.239 * cos(u))
