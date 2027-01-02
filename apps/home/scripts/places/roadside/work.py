"""Separate collection sites and sealed movable equipment."""

from math import sin, tau

import numpy as np
from grade import foot, ground
from highway import cone
from shared.geometry import UP, color, xy
from shared.tools import rubbish, vessel

movable = ("basket", "case", "bollard", "pail", "barrier")
SITES = [
    (0.69, 4.14),
    (2.23, 4.24),
    (3.68, 4.12),
    (5.21, 4.18),
    (7.12, 4.16),
    (8.83, 4.12),
    (0.62, 5.3),
    (2.74, 4.76),
    (3.45, 5.71),
    (4.37, 4.62),
    (5.63, 5.61),
    (6.72, 6.09),
    (7.34, 5.29),
    (8.54, 6.42),
    (9.15, 5.06),
    (2.16, 6.42),
    (3.46, 7.09),
    (4.81, 7.24),
    (6.22, 7.39),
    (7.54, 7.07),
    (9.19, 7.52),
    (11.86, 4.18),
    (12.42, 6.14),
    (12.25, 7.63),
]


def seat(m, first):
    v = np.array(m.verts[first:])
    z = ground(*v[:, :2].T)
    v[:, 2] -= min(v[:, 2] - z)
    m.verts[first:] = list(v)


def sack(m, p, h):
    r = m.r.uniform
    tilt = xy(r(0, tau), r(0.012, 0.102))
    a = np.arange(12) * tau / 12
    rows = []
    for z, w in [
        (0, 0.213),
        (0.09, 0.341),
        (0.38, 0.432),
        (0.68, 0.359),
        (0.88, 0.187),
        (0.964, 0.046),
        (0.987, 0.052),
        (1.11, 0.137),
    ]:
        rows.append(
            [
                p
                + tilt * z
                + xy(
                    t,
                    w * h * (1 + 0.128 * sin(t * 5 + z * 3) + r(-0.127, 0.147)),
                    h * z * (1 + r(-0.057, 0.057)),
                )
                for t in a
            ]
        )
    m.chart(
        rows,
        color(m.r.choice(["464e4c", "374142", "505a55"]))
        * np.array([0.66, 0.83, 0.97, 1.13, 1.2, 1.41, 0.96, 1.23])[:, None],
        "paint",
        True,
        True,
        (51, 43),
    )
    m.rod(p + 0.93 * h * UP + tilt, p + 1.02 * h * UP + tilt, 0.078 * h, "b79e6d")


def debris(m, p, i):
    if i % 8 == 3:
        m.ball(p, [0.183, 0.142, 0.068], "d6cfba", 8, 5, i, rough=0.42)
        for s in [-1, 1]:
            a = p + xy(i + s * 0.49, 0.125)
            m.tube(
                [a, a + 0.069 * UP, a + xy(i, 0.087, 0.077), a + xy(i, 0.1, -0.021)],
                0.018,
                "e4dfc7",
                4,
                mat="paint",
            )
    elif i % 8 == 5:
        m.tube(
            [
                p + xy(i, x, z)
                for x, z in (
                    (-0.22, 0.034),
                    (-0.16, 0.062),
                    (-0.09, 0.071),
                    (0.07, 0.047),
                    (0.21, 0.039),
                )
            ],
            [0.01, 0.049, 0.078, 0.072, 0.026],
            "393736",
            6,
            mat="paint",
        )
    else:
        a = i * 2.4
        if i % 3 == 0:
            # Ribbed drinks bottle, shoulder, label, neck and cap.
            def axis(t):
                return p + xy(a, t, 0.057)

            m.tube(
                [
                    axis(t)
                    for t in [-0.161, -0.154, -0.13, -0.047, 0.003, 0.088, 0.116, 0.156]
                ],
                [0.038, 0.057, 0.055, 0.049, 0.056, 0.055, 0.023, 0.021],
                "9ebfb3",
                8,
                mat="paint",
            )
            m.rod(axis(-0.07), axis(0.048), 0.058, "c4d8db", 9, mat="paint")
            m.rod(
                axis(-0.05),
                axis(0.028),
                0.06,
                ["367d9f", "966844"][i % 2],
                9,
                mat="paint",
            )
            m.rod(axis(0.147), axis(0.18), 0.024, "457181", 8, mat="paint")
        elif i % 3 == 2:

            def axis(t):
                return p + xy(a, t, 0.064 - 0.143 * t)

            m.rod(axis(-0.118), axis(0.104), [0.087, 0.052], "e5e2d2", 11, mat="paint")
            m.rod(axis(-0.081), axis(0.016), [0.084, 0.071], "b96242", 11, mat="paint")
            m.rod(axis(-0.13), axis(-0.114), 0.091, "f4eee6", 11, mat="paint")
            m.rod(axis(-0.14), axis(-0.13), 0.067, "6c5947", 10, mat="paint")
        else:
            rubbish(m, p, i)


def mess(m, date):
    m.part("refuse")
    # Windborne refuse catches on posts and slides down to the low
    # point. The Simulate survey instead distributes tasks across the bank.
    found = SITES[:6] + [
        (1.2, 3.84),
        (2.11, 3.99),
        (3.18, 4.32),
        (4.85, 4.38),
        (5.1, 4.18),
        (9.24, 4.74),
        (8.18, 4.19),
        (8.49, 4.04),
        (9.63, 4.12),
        (9.93, 4.56),
        (10.28, 4.1),
        (10.73, 4.32),
        (11.26, 4.14),
        (11.56, 4.32),
        (11.91, 4.86),
        (12.3, 4.07),
        (6.43, 3.97),
        (6.69, 4.54),
    ]
    for i, (x, y) in enumerate(SITES if date == "sim" else found, 1):
        p = foot(x, y)
        if date == "sim":
            m.part(f"litter_{i:02}")
        at = len(m.verts)
        debris(m, p, i)
        seat(m, at)
        if date == "sim":
            m.part(f"native_{i:02}")
            for j in range(8):
                h = m.r.uniform(0.15, 0.34)
                d = xy(j * 2.4, m.r.uniform(0.04, 0.19))
                m.tube(
                    [p - 0.028 * UP, p + d * 0.43 + UP * h * 0.74, p + d + UP * h],
                    [0.005, 0.021, 0.002],
                    m.r.choice(["72904a", "68934e", "9eaa58"]),
                    3,
                    mat="leaf",
                )
            m.ball(p + UP * h + d, [0.045, 0.041, 0.039], "f1bb36", 5, 3, rough=0.26)
    if date == "sim":
        return
    # Film snagged on the back edge of the corrugation.
    for j, x in enumerate([1.36, 4.24, 8.92, 11.52]):
        rows = []
        for t in np.linspace(0, 1, 8):
            rows.append(
                [
                    [
                        x
                        + 0.127 * t
                        + (0.14 + 0.128 * t + 0.091 * sin(x)) * u
                        + 0.012 * sin(u * 14 + 6 * t),
                        3.29
                        - 0.14 * sin(t * 3.18)
                        - 0.12 * t
                        + 0.022 * sin(u * 8 + 3 * t),
                        0.794
                        - (0.26 + 0.18 * sin(x * 3.51) ** 2) * t
                        + 0.041 * t * sin(u * 4 + 5 * t),
                    ]
                    for u in np.linspace(-1, 1, 9)
                ]
            )
        m.chart(
            rows, ["f3efda", "94a6ae", "dbdbc4", "e3dfc7"][j], "paint", size=(18, 42)
        )
    # Torn sidewall, partly settled into the weeds.
    a = foot(5.53, 4.87)
    rubber = []
    for r, h in [
        (0.22, 0.031),
        (0.34, 0.015),
        (0.381, 0.072),
        (0.379, 0.191),
        (0.36, 0.232),
        (0.27, 0.251),
        (0.218, 0.211),
        (0.205, 0.163),
        (0.22, 0.031),
    ]:
        rubber.append(
            [
                a + xy(t, r * (1 + 0.039 * sin(3 * t)), h + 0.013 * sin(4 * t))
                for t in np.arange(30) * tau / 30
            ]
        )
    m.chart(
        rubber,
        [
            color("393736") * w
            for w in [0.57, 0.82, 0.84, 0.99, 1.08, 1.23, 0.72, 0.54, 0.57]
        ],
        "iron",
        True,
        size=(181, 36),
    )
    for t in np.arange(31) * tau / 31:
        p = a + xy(t, 0.38 * (1 + 0.039 * sin(3 * t)), 0.131 + 0.013 * sin(4 * t))
        m.box(p, [0.011, 0.021, 0.069], "352f2b", t, mat="paint")
    # Soggy carton, flattened tread, a snarl of film on the grating.
    p = foot(7.58, 5.33)
    for s in [-1, 1]:
        m.box(p + [0.333 * s, 0, 0.19], [0.013, 0.25, 0.19], "937048", mat="wood")
        m.box(p + [0, 0.251 * s, 0.19], [0.34, 0.012, 0.19], "b88e5c", mat="wood")
        m.box(
            p + [0.451 * s, 0, 0.38],
            [0.142, 0.226, 0.009],
            "b18b60",
            0.073 * s,
            mat="wood",
        )
    m.box(p + UP * 0.016, [0.315, 0.24, 0.016], "7f5d3d")
    for sign in [-1, 1]:
        m.chart(
            [
                [p + [u, 0.25 * sign, 0.38] for u in [-0.31, 0.31]],
                [p + [u, 0.162 * sign, 0.239] for u in [-0.302, 0.303]],
            ],
            "af8e68",
            "paint",
            size=(18, 42),
        )
        m.box(
            p + [sign * 0.096, -0.268, 0.226],
            [0.094, 0.009, 0.06],
            "dad2ba" if sign == 1 else "977452",
        )
    for s in [-1, 0, 1]:
        pts = [
            foot(8.35 + t, 4.77 + 0.22 * sin(t * 4) + s * 0.069)
            + UP * (0.033 + 0.091 * sin(3.14 * t))
            for t in np.linspace(0, 1, 12)
        ]
        m.tube(pts, 0.041, "28272a", 7, mat="paint")
        for j in range(1, 11):
            m.box(
                pts[j] + 0.039 * UP,
                [0.022, 0.042, 0.011],
                "3a3834",
                0.63 * sin(j * 0.65) + 0.33 * s,
            )
    for i in range(12):
        a = xy(i * 2.4, 0.32 + 0.034 * i)
        x, y = 10.74 + a[0], 5.51 + 0.73 * a[1]
        at = len(m.verts)
        debris(m, np.array([x, y, 0.0]), i)
        v = np.asarray(m.verts[at:])
        support = np.maximum(ground(*v[:, :2].T), -0.158)
        v[:, 2] -= min(v[:, 2] - support)
        m.verts[at:] = list(v)


def equipment(m, date):
    if date in ("mar", "sim"):
        mess(m, date)
    if date in ("mar", "dec"):
        return
    m.part("basket")
    vessel(m, foot(1.39, 4.59), 0.273, 0.644, "687875")
    m.part("pail")
    vessel(m, foot(8.12, 4.41), 0.171, 0.309, "9f7043")
    m.part("case")
    p = foot(4.34, 6.2)
    m.box(p + UP * 0.166, [0.352, 0.211, 0.166], "6d8275")
    m.box(p + UP * 0.341, [0.369, 0.218, 0.042], "526056")
    for s in [-1, 1]:
        m.box(p + [s * 0.21, -0.225, 0.313], [0.038, 0.011, 0.058], "b2b6b0")
    m.part("bollard")
    cone(m, foot(0.93, 6.05), 0.23)
    if date == "sim":
        m.part("barrier")
        p = foot(6.18, 4.88)
        m.tube(
            [
                p + xy(0, t, z)
                for t, z in (
                    (-0.63, 0.183),
                    (-0.41, 0.175),
                    (0.26, 0.202),
                    (0.612, 0.163),
                )
            ],
            [0.174, 0.165, 0.187, 0.157],
            "78624b",
            14,
            mat="oak",
            size=(98, 66),
        )
        for s in [-1, 1]:
            q = p + xy(0, s * 0.617, 0.163 if s > 0 else 0.183)
            # End grain visible within the rough bark.
            for j in range(7):
                m.rod(
                    q - s * 0.017 * xy(0),
                    q + s * (0.018 + j * 0.001) * xy(0),
                    0.15 - 0.019 * j,
                    "af8963" if j % 2 else "bf996f",
                    13,
                    mat="paint",
                )
        for a in [0.73, -0.42]:
            q = p + xy(a, 0.16, 0.245)
            m.rod(
                q,
                q + xy(a + 0.32, 0.121, 0.091),
                [0.067, 0.038],
                "584839",
                8,
                mat="oak",
                size=(18, 42),
            )
        seat(m, m.parts["barrier"][0][0])
    if date == "jul":
        m.part("sacks")
        for x, y in [
            (3.08, 4.16),
            (3.61, 4.59),
            (3.98, 4.07),
            (9.34, 4.09),
            (9.91, 4.15),
            (10.57, 4.12),
            (7.03, 4.16),
            (7.48, 4.62),
            (8.79, 4.1),
        ]:
            i = len(m.verts)
            sack(m, foot(x, y), m.r.uniform(0.59, 0.82))
            seat(m, i)
