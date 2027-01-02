"""Separate collection sites and sealed movable equipment."""

from math import sin, tau

import numpy as np
from grade import foot, ground
from highway import cone
from shared.geometry import UP, color, xy
from shared.tools import rubbish, vessel

movable = ("basket", "case", "bollard", "pail", "barrier")
SITES = [
    (0.69, 4.94),
    (2.23, 5.04),
    (3.68, 4.92),
    (5.21, 4.98),
    (7.12, 4.96),
    (8.83, 4.92),
    (0.62, 6.1),
    (2.74, 5.56),
    (3.45, 6.51),
    (4.37, 5.42),
    (5.63, 6.41),
    (6.72, 6.89),
    (7.34, 6.09),
    (8.54, 7.22),
    (9.15, 5.86),
    (2.16, 7.22),
    (3.46, 7.89),
    (4.81, 8.04),
    (6.22, 8.19),
    (7.54, 7.87),
    (9.19, 8.32),
    (11.86, 4.98),
    (12.42, 6.94),
    (12.25, 8.43),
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
        rubbish(m, p, i)


def mess(m, date):
    m.part("refuse")
    for i, (x, y) in enumerate(SITES, 1):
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
    # Soggy carton, flattened tread, a snarl of film on the grating.
    p = foot(7.58, 6.13)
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
    for s in [-1, 0, 1]:
        pts = [
            foot(8.35 + t, 5.57 + 0.22 * sin(t * 4) + s * 0.069)
            + UP * (0.033 + 0.091 * sin(3.14 * t))
            for t in np.linspace(0, 1, 12)
        ]
        m.tube(pts, 0.041, "28272a", 7, mat="paint")
    for i in range(12):
        a = xy(i * 2.4, 0.42 + 0.04 * i)
        debris(m, np.array([10.74, 6.31, -0.065]) + a, i)


def equipment(m, date):
    if date in ("mar", "sim"):
        mess(m, date)
    if date == "mar":
        return
    m.part("basket")
    vessel(m, foot(1.39, 5.39), 0.273, 0.644, "687875")
    m.part("pail")
    vessel(m, foot(8.12, 5.21), 0.171, 0.309, "9f7043")
    m.part("case")
    p = foot(4.34, 7.0)
    m.box(p + UP * 0.166, [0.352, 0.211, 0.166], "6d8275")
    m.box(p + UP * 0.341, [0.369, 0.218, 0.042], "526056")
    for s in [-1, 1]:
        m.box(p + [s * 0.21, -0.225, 0.313], [0.038, 0.011, 0.058], "b2b6b0")
    m.part("bollard")
    cone(m, foot(0.93, 6.85), 0.23)
    m.part("barrier")
    p = foot(6.18, 5.68)
    m.tube(
        [
            p + xy(0, t, z)
            for t, z in ((-0.63, 0.183), (-0.41, 0.175), (0.26, 0.202), (0.612, 0.163))
        ],
        [0.174, 0.165, 0.187, 0.157],
        "775939",
        11,
        size=(58, 104),
    )
    for s in [-1, 1]:
        q = p + xy(0, s * 0.622, 0.175)
        m.rod(q - 0.021 * s * xy(0), q + 0.017 * s * xy(0), 0.151, "caa173", 12)
    seat(m, m.parts["barrier"][0][0])
    if date == "jul":
        m.part("sacks")
        for x, y in [
            (3.08, 4.96),
            (3.54, 5.31),
            (3.84, 4.86),
            (9.34, 4.89),
            (9.91, 4.95),
            (10.37, 4.89),
        ]:
            i = len(m.verts)
            sack(m, foot(x, y), m.r.uniform(0.59, 0.82))
            seat(m, i)
