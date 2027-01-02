"""A shallow pad with protective casing. All loose survey gear has a closed base."""

from math import cos, sin, tau

import numpy as np
from grade import WELL, foot
from shared.geometry import UP, color, xy
from shared.tools import vessel

movable = ("basket", "cooler", "case", "pail", "chest")


def enamel(m, p, dx, dy, h, r, c):
    # Small chamfers with separate highlights around a rolled lid.
    outline = []
    for i, (u, v) in enumerate([(1, 1), (-1, 1), (-1, -1), (1, -1)]):
        for a in np.linspace(tau * i / 4, tau * (i + 1) / 4, 5):
            outline.append([(dx - r) * u + r * cos(a), (dy - r) * v + r * sin(a), 0])
    # The rolled edges have many short segments. Subdivide the long flat
    # steel faces too, so they get a full share of the texture resolution.
    if m.name == "well":
        rim = np.array(outline)
        outline = []
        for i, a in enumerate(rim):
            b = rim[(i + 1) % len(rim)]
            outline.append(a)
            if i % 5 == 4:
                outline.extend(a * (1 - t) + b * t for t in np.arange(1, 10) * 0.1)
    m.chart(
        [
            [p + np.array(point) * scale + UP * t for point in outline]
            for t, scale in [(0, 0.95), (0.008, 1), (h - 0.009, 1), (h, 0.965)]
        ],
        [color(c) * s for s in [0.58, 0.79, 1.12, 1.31]],
        "coating" if m.name == "well" else "polymer",
        True,
        True,
        (96, 114) if h > 0.56 else (132, 38),
    )


def well(m, date):
    m.part("well")
    p = foot(*WELL)
    m.box(p + UP * 0.024, [0.462, 0.462, 0.066], "a29784")
    for d in [-0.13, 0.13]:
        for x in [-0.14, 0.14]:
            a = p + [x, d, 0.09]
            m.rod(a, a + 0.03 * UP, 0.018, "6c6051")
    m.box(p + UP * 0.104, [0.198, 0.185, 0.016], "777566")
    enamel(m, p + UP * 0.117, 0.108, 0.108, 0.81, 0.013, "c19632")
    for j in range(14):
        z = 0.203 + 0.117 * sin(j * 7.26) if j < 7 else 0.824 + 0.042 * cos(j)
        q = p + [0.105 * (-1) ** j, -0.107, max(0.148, z)]
        m.ball(q, [0.005, 0.003, 0.009 + 0.006 * cos(j * 2)], "71422a", 6, 4)
    for z, w, c in [
        (0.165, 0.03, "88602b"),
        (0.681, 0.035, "ded4af"),
        (0.881, 0.031, "765622"),
    ]:
        m.box(p + UP * z, [0.109, 0.109, w], c)
    m.rod(p + 0.918 * UP, p + 0.993 * UP, 0.071, "dedccc", 16)
    m.rod(p + 0.992 * UP, p + 0.998 * UP, 0.056, "393e3e", 16)
    if date == "sim":
        m.box(p + 0.993 * UP, [0.126, 0.127, 0.074], "8f6a38")
    else:
        enamel(m, p + [0, 0.131, 0.916], 0.119, 0.03, 0.24, 0.016, "cea241")
        m.box(p + [0, 0.098, 1.036], [0.099, 0.006, 0.09], "4d4a3a")
        m.box(p + [0, 0.086, 1.141], [0.031, 0.032, 0.009], "897765")
        m.rod(p + [-0.021, -0.126, 0.841], p + [0.021, -0.126, 0.841], 0.017, "a49d8b")
        for s in (-1, 1):
            m.box(p + [s * 0.048, 0.108, 0.93], [0.022, 0.033, 0.054], "999381")
            m.box(p + [s * 0.016, -0.111, 0.842], [0.008, 0.019, 0.067], "605446")
        m.rod(p + [-0.13, 0.11, 0.928], p + [0.13, 0.11, 0.928], 0.024, "585449")
    for s, t in [(1, -1), (1, 1), (-1, 1)]:
        a = p + [s * 0.567, t * 0.578, 0]
        m.rod(a, a + 0.062 * UP, 0.111, "888575", 18)
        m.tube(
            [a + z * UP for z in [0.045, 0.092, 0.173, 0.418, 0.723, 0.802]],
            0.071,
            [
                color(c)
                for c in ["69533c", "9d7127", "bc8b32", "d0a944", "d3a83e", "aa741c"]
            ],
            20,
            mat="coating",
            size=(54, 97),
            seam=True,
        )
        for j in range(25):
            angle = 7.7 * j + s - 2 * t
            z = (
                0.116 + 0.041 * cos(12 * j + angle)
                if j < 14
                else 0.764 + 0.032 * cos(j * 2.82 + t)
            )
            q = a + xy(angle, 0.071, z)
            m.ball(
                q,
                [
                    0.0015,
                    0.003 + 0.011 * (0.5 + 0.5 * sin(angle)),
                    0.003 + 0.018 * (0.5 + 0.5 * sin(j * 1.22 + s)),
                ],
                "744926" if j < 14 else "62584a",
                5,
                3,
                a=angle,
            )
        m.rod(a + 0.791 * UP, a + 0.809 * UP, 0.074, "5e5647", 20)
        for i in range(4):
            o = a + xy(i * tau / 4, 0.087, 0.061)
            m.rod(o, o + 0.024 * UP, 0.013, "5c5047")
        m.rod(a + UP * 0.636, a + 0.712 * UP, 0.073, "e4d9ba", 14)
        m.rod(a + UP * 0.806, a + 0.83 * UP, [0.071, 0.042], "b8b2a4", 14)


def case(m, name, x, y, c, h, w, b, top):
    p = foot(x, y)
    m.part(name)
    enamel(m, p, w, b, h, 0.037, c)
    enamel(m, p + UP * (h - 0.023), w + 0.006, b + 0.006, 0.014, 0.032, "343935")
    enamel(m, p + UP * (h - 0.009), w + 0.012, b + 0.012, 0.064, 0.043, top)
    for j in [-1, 1]:
        for offset in [w - 0.062, w - 0.084]:
            m.box(
                p + [j * offset, -b, h * 0.47],
                [0.006, 0.008, h * 0.357],
                color(c) * 0.82,
            )
        m.box(p + [j * w * 0.5, b + 0.011, h + 0.011], [0.054, 0.014, 0.038], "4a514b")
    for s in [-1, 1]:
        m.box(
            p + [w * 0.62 * s, -b - 0.014, h - 0.014], [0.029, 0.009, 0.047], "a7a79e"
        )
        m.box(p + [w * s, 0, h * 0.69], [0.013, b * 0.44, 0.021], "383832")
    for j in [-1, 1]:
        m.box(p + [j * 0.109, 0, h + 0.068], [0.012, 0.023, 0.019], "433f3a")
    m.box(p + UP * (h + 0.084), [0.119, 0.023, 0.012], "373831")


def supplies(m, date):
    well(m, date)
    case(m, "cooler", 7.1, 5.07, "456675", 0.334, 0.296, 0.176, "bcbcb0")
    case(m, "case", 7.21, 6.46, "a27d39", 0.208, 0.295, 0.211, "986b2b")
    m.part("pail")
    vessel(m, foot(9.62, 5.21), 0.162, 0.351, "bbb8a2")
    p = foot(9.62, 5.21)
    for s in (-1, 1):
        m.rod(p + [0.152 * s, 0, 0.29], p + [0.181 * s, 0, 0.29], 0.017, "675f55")
    m.tube(
        [
            p + [0.174 * cos(t), -0.156 * sin(t), 0.29 - 0.083 * sin(t)]
            for t in np.linspace(0, tau / 2, 14)
        ],
        0.006,
        "857f69",
        5,
    )
    if date == "sim":
        m.part("basket")
        vessel(m, foot(1.37, 4.56), 0.273, 0.644, "64746e")
        case(m, "chest", 4.81, 6.21, "667359", 0.398, 0.459, 0.236, "434d3e")
