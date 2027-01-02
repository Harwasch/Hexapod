"""Road crew. Palm sockets are the origin of each tool."""

from math import cos, sin, tau

import numpy as np
from shared.crew import crew, loft, supplies
from shared.geometry import Model, color, xy


def helmet(m, i):
    c = color(["efbd36", "eeeada"][i])
    loft(
        m,
        [
            (0.139, 0.017, 0, 0.159, 0.117),
            (0.145, 0.02, 0, 0.164, 0.12),
            (0.153, 0, 0, 0.121, 0.11),
            (0.177, 0, 0, 0.12, 0.105),
            (0.214, -0.004, 0, 0.099, 0.094),
            (0.245, -0.007, 0, 0.061, 0.06),
            (0.251, -0.01, 0, 0.029, 0.035),
        ],
        c,
        25,
    )
    for j in [-1, 0, 1]:
        m.tube(
            [
                [
                    0.113 * cos(t) - 0.005,
                    0.029 * j,
                    0.158 + 0.098 * sin(t) - 0.003 * j * j,
                ]
                for t in np.linspace(0.42, 2.7, 10)
            ],
            0.009,
            c * 1.04,
            6,
        )
    loft(m, [(0.155, 0, 0, 0.124, 0.111), (0.172, 0, 0, 0.122, 0.109)], c * 0.83, 24)


def vest(m, i, profile):
    lime = color(["d3d646", "e2ce43"][i])
    rows, hues = [], []
    for h in [
        0.113,
        0.121,
        0.172,
        0.18,
        0.219,
        0.226,
        0.293,
        0.301,
        0.346,
        0.354,
        0.397,
        0.45,
        0.471,
        0.477,
    ]:
        x, _, u, v = [
            np.interp(h, np.array(profile)[:, 0], col)
            for col in np.array(profile).T[1:]
        ]
        row, colors = [], []
        for t in np.arange(40) * tau / 40:
            w = sin(4 * t + h * 31 + i) * 0.008 + 0.006 * sin(8 * t - h * 42)
            a = x + (u + 0.027 + w) * cos(t)
            b = (v + 0.021 + w) * sin(t)
            z = h + 0.009 * sin(2 * t + 0.51) + 0.003 * sin(12 * t)
            row.append([a, b, z])
            silver = (
                0.18 <= h <= 0.219
                or 0.301 <= h <= 0.346
                or (0.064 < abs(b) < 0.125 and h > 0.22)
            )
            tint = color("d2d6c9") if silver else lime
            if a > 0.1 and abs(b) < 0.021:
                tint = color("51574d")
            colors.append(tint * (0.96 + w * 7 - 0.16 * (h == 0.113)))
        rows.append(row)
        hues.append(colors)
    m.chart(rows, hues, "cloth", True)


def grabber(m):
    m.part("grabber")
    m.rod([-0.079, 0, 0], [0.098, 0, 0], 0.021, "35383a", 10)
    m.rod([0.034, 0, 0.027], [0.83, 0, 0.027], 0.014, "b6bbb8", 9)
    m.rod([0.046, 0, 0.029], [0.146, 0, 0.029], 0.023, "c39840", 8)
    for s in [-1, 1]:
        m.tube(
            [
                [0.774, 0, 0.027],
                [0.834, 0, 0.027 + 0.045 * s],
                [0.902, 0, 0.027 + 0.048 * s],
                [0.94, 0, 0.027 + 0.019 * s],
            ],
            0.014,
            "545b59",
            6,
        )
        m.rod(
            [0.908, 0, 0.027 + 0.039 * s],
            [0.941, 0, 0.027 + 0.017 * s],
            0.019,
            "2b2d2c",
            7,
        )
    for i in range(2):
        liner(m, i)


def liner(m, i):
    m.part("liner" + str(i))
    m.tube([[-0.067, 0, 0], [0.076, 0, 0]], 0.018, "42494a", 9)
    m.tube(
        [[0, 0, 0], [0, 0, -0.057], [0, 0, -0.107]], [0.017, 0.046, 0.026], "676d62", 8
    )
    rows = []
    hues = []
    tint = color(["465953", "3c4749"][i])
    profile = [
        (-0.08, 0.028),
        (-0.13, 0.083),
        (-0.18, 0.136),
        (-0.29, 0.164),
        (-0.46, 0.197),
        (-0.55, 0.183),
        (-0.61, 0.134),
        (-0.63, 0.067),
    ]
    for j, (z, w) in enumerate(profile):
        row = []
        col = []
        for a in np.arange(30) * tau / 30:
            fold = (
                0.16 * sin(6 * a + z * 5)
                + 0.093 * cos(12 * a - z * 4)
                + 0.09 * sin(9 * a + z * 17)
            )
            crumple = (0.97 + fold + 0.083 * sin(2 * a)) * w
            row.append(
                xy(
                    a,
                    crumple * (0.81 if i else 1),
                    z * (0.88 if i else 1) + 0.142 * w * sin(3 * a + z * 2),
                )
                + xy(0.6, -0.12 * z)
            )
            col.append(
                tint
                * (
                    0.92
                    + fold * 0.97
                    + 0.18 * cos(4 * a + j * 0.6)
                    + 0.11 * sin(11 * a - j)
                )
            )
        rows.append(row)
        hues.append(col)
    m.chart(rows, hues, "cloth", True, True)
    m.rod([0, 0, -0.062], [0, 0, -0.084], 0.033, "aba28c", 11)


def butterflies(m):
    m.part("swallowtail")
    m.rod([-0.023, 0, 0], [0.019, 0, 0], [0.003, 0.005], "4f402d", 6)
    for s in [-1, 1]:
        m.rod([0.017, 0, 0], [0.031, s * 0.012, 0.004], 0.0009, "453729", 3)
        m.part("wing" + str(s))
        for a, b, t, u in [
            (0.024, 0.009, 0.033, 0.052),
            (0.01, -0.008, 0.011, 0.056),
            (-0.004, -0.019, -0.006, 0.041),
            (-0.017, -0.021, -0.036, 0.039),
        ]:
            rows = []
            for v in [0, 0.3, 0.69, 0.83, 0.94, 1]:
                rows.append(
                    [
                        [a + (t - a) * v, s * u * v, 0.004 * sin(v * 3)],
                        [b + (t - b) * v, s * (u - 0.009) * v, 0.005 * sin(2 * v)],
                    ]
                )
            m.chart(
                rows,
                [
                    color(x)
                    for x in [
                        "393326",
                        "e0bb43",
                        "f4df94",
                        "2c261e",
                        "f2d78d",
                        "423324",
                    ]
                ],
                "cloth",
            )
        m.part("swallowtail")


class CrewModel(Model):
    """Reuse a few rings from the full patterns when the crew are only 60 px tall."""

    def chart(self, vertices, c, mat, wrap=False, caps=False, size=None):
        super().chart(vertices, c, mat, wrap, caps, size)
        if not self.name.startswith(("crew", "glove", "liner", "grabber")):
            return
        p = np.array(vertices)
        if max(np.ptp(p.reshape(-1, 3), axis=0)) < 0.036:
            return
        name = self.name
        self.part("far_" + name)
        n, w = p.shape[:2]
        j = np.linspace(0, n - 1, min(n, 9 if name.endswith("chest") else 6), dtype=int)
        i = np.linspace(
            0, w, min(w, 5 if name == "grabber" else 10), endpoint=False, dtype=int
        )
        if not wrap:
            i[-1] = w - 1
        hues = color(c)
        if hues.ndim > 1:
            hues = hues[j]
        if hues.ndim > 2:
            hues = hues[:, i]
        super().chart(p[j][:, i], hues, mat, wrap, caps, size)
        self.part(name)


def create():
    m = CrewModel()
    crew(m, helmet, vest)
    grabber(m)
    supplies(m)
    butterflies(m)
    # Low-resolution shadow casters follow exactly the same joint matrices.
    for i in range(2):
        name = "shadow_crew" + str(i)
        m.part(name + "chest")
        m.ball([0, 0, 0.216], [0.154, 0.204, 0.306], "696969", 8, 6)
        m.part(name + "face")
        m.ball([0, 0, 0.122], [0.128, 0.113, 0.144], "696969", 8, 6)
        m.part(name + "boot")
        m.ball([0.04, 0, 0.08], [0.142, 0.058, 0.081], "696969", 6, 4)
        for piece, h, w in [
            ("thigh", 0.448, 0.091),
            ("calf", 0.426, 0.079),
            ("sleeve", 0.318, 0.078),
            ("fore", 0.294, 0.051),
        ]:
            m.part(name + piece)
            m.rod([0, 0, -0.022], [0, 0, h + 0.017], [w, w * 0.75], "696969", 6)
    for part in ["glove", "gloveR"]:
        m.part("shadow_" + part)
        m.ball([0, 0, 0], [0.059, 0.046, 0.041], "696969", 6, 4)
    return m
