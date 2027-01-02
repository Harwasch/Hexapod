"""Moving pieces. Lengths and attachment sockets here are mirrored in the cast rig."""

from math import sin

import numpy as np
from scipy.interpolate import CubicSpline
from shared.crew import crew, supplies
from shared.geometry import UP, Model, color, xy


def seedlings(m):
    m.part("seedling")
    m.rod([0, 0, 0], [0, 0, 0.306], [0.012, 0.004], "757644", 6)
    m.ball([0, 0, 0.017], [0.084, 0.064, 0.031], "513b27", 9, 6)
    for j in range(16):
        m.leaf(
            np.array([0, 0, 0.121 + 0.011 * j]),
            xy(j * 2.4, 0.08, 0.069),
            0.017,
            "89a842",
            0.024 * UP,
            xy(j * 2.4 + 1.57),
        )
    m.part("dibble")
    m.rod([0, 0, -0.101], [0, 0, 0.095], 0.017, "93613b", 10)
    m.rod([0, 0, -0.143], [0, 0, -0.087], 0.011, "736e60", 8)
    m.tube(
        [[0, 0, -0.14], [0, 0, -0.186], [0, 0, -0.257]],
        [0.018, 0.039, 0.002],
        "abb4af",
        6,
    )


def tray(m):
    m.part("seedflat")
    m.box([0, 0, 0.014], [0.165, 0.264, 0.014], "3d3a30")
    for s in (-1, 1):
        m.box([s * 0.156, 0, 0.066], [0.009, 0.263, 0.047], "534435")
        m.box([0, s * 0.238, 0.058], [0.158, 0.006, 0.039], "604d32")
        for x in (-0.097, 0.097):
            m.box([x, s * 0.254, 0.098], [0.012, 0.026, 0.014], "645034")
        m.rod(
            [-0.097, s * 0.268, 0.101], [0.097, s * 0.268, 0.101], 0.014, "856844", 10
        )
    for i in range(3):
        for j in range(5):
            p = np.array([0.098 * (i - 1), 0.094 * (j - 2), 0.028])
            m.rod(p, p + 0.117 * UP, [0.033, 0.046], "32382e", 8)
            h = m.r.uniform(0.13, 0.26)
            m.rod(p + 0.117 * UP, p + (0.117 + h) * UP, 0.004, "635c26", 4)
            for n in range(8):
                a = n * 2.4 + i + j
                m.leaf(
                    p + (0.117 + h * (0.18 + n * 0.1)) * UP,
                    xy(a, 0.053, 0.064),
                    0.018,
                    m.r.choice(["6b8433", "96a532", "8b9e3f"]),
                    UP * 0.016,
                    xy(a + 1.57),
                )


def heron(m):
    m.part("wader")
    for s in (-1, 1):
        m.tube(
            [
                [0.027 * s, s * 0.056, -0.27],
                [-0.066 + 0.032 * s, s * 0.057, 0.223],
                [0.016, s * 0.062, 0.536],
            ],
            [0.011, 0.012, 0.019],
            "807358",
            8,
        )
        m.ball([-0.066 + 0.032 * s, s * 0.057, 0.223], [0.016, 0.015, 0.021], "6e5744")
    m.ball([-0.046, 0, 0.54], [0.293, 0.095, 0.105], "a5aca9", 25, 14)
    for s in (-1, 1):
        m.ball([-0.106, 0.053 * s, 0.577], [0.289, 0.066, 0.107], "797e80", 23, 14)
        m.ball([0.057, 0.081 * s, 0.586], [0.061, 0.021, 0.049], "85533b")
        # Fine coverts slope back over the longer, darker flight feathers.
        for row in range(3):
            for j in range(10):
                u = 0.5 + 0.5 * sin(2.84 * j + row)
                p = np.array(
                    [
                        0.088 - j * 0.023,
                        s * (0.092 + 0.024 * sin(j * 0.28)),
                        0.614 - row * 0.025 + 0.037 * sin(j * 0.3),
                    ]
                )
                m.leaf(
                    p,
                    [-0.104 - u * 0.037, s * 0.013, -0.03 - u * 0.026],
                    0.013,
                    color(["919a9b", "778286", "616c71"][row]) * (0.84 + 0.29 * u),
                    [0, s * 0.007, 0.013],
                    UP,
                    steps=5,
                )
        for i in range(12):
            p = np.array(
                [
                    0.118 - i * 0.018,
                    s * (0.063 + 0.036 * sin(i * 0.23)),
                    0.58 + 0.058 * sin(i * 0.27),
                ]
            )
            m.leaf(
                p,
                xy(3.14, 0.199 + i * 0.012, -0.049 - i * 0.008),
                0.031,
                ["889397", "6f7b81", "58636e", "3d4852"][i // 3],
                0.021 * UP,
                np.array([0.1, s * 0.36, 0.94]),
            )
    # Recurved neck. Fine breast streaks and the shoulder plumes follow its bends.
    spine = [
        [0.139, 0, 0.537],
        [0.237, 0, 0.593],
        [0.259, 0, 0.679],
        [0.219, 0, 0.774],
        [0.123, 0, 0.864],
        [0.099, 0, 0.997],
        [0.132, 0, 1.083],
        [0.215, 0, 1.109],
    ]
    radii = [0.1, 0.081, 0.062, 0.048, 0.039, 0.033, 0.034, 0.037]

    t = np.linspace(0, 7, 36)
    arc = CubicSpline(np.arange(8), spine)(t)
    rr = np.interp(t, np.arange(8), radii)
    m.tube(arc, rr, "cac4b4", 18)
    for j in range(8):
        a = (j - 3.5) * 0.24
        for i in range(4, 27, 3):
            p = arc[i] + xy(a, rr[i] * 0.93)
            m.leaf(
                p,
                arc[i - 3] - arc[i] + xy(a, 0.012),
                0.0046,
                ["63594d", "e6e0ce", "a79a81"][j % 3],
                xy(a, 0.007),
                xy(a + 1.57),
            )
    for i in range(9):
        p = np.array(spine[1]) + xy(i * 0.3 - 1.2, 0.074, 0.014)
        m.leaf(
            p,
            [0.04, -0.02, -0.124 - 0.072 * sin(i)],
            0.013,
            ["39414a", "eee8d1", "d3d0ba"][i % 3],
            [0.017, 0, 0],
            xy(1.57),
        )
    m.part("waderHead")
    m.ball([0.04, 0, 0.012], [0.094, 0.043, 0.044], "eee6d3", 19, 12)
    for s in (-1, 1):
        m.ball([0.014, 0.029 * s, 0.029], [0.084, 0.014, 0.014], "293340", 15)
        m.ball([0.078, 0.037 * s, 0.023], [0.012, 0.011, 0.012], "edbc4a")
        m.ball([0.08, 0.045 * s, 0.023], [0.006, 0.005, 0.006], "201a17")
        m.leaf(
            np.array([-0.042, 0.024 * s, 0.031]),
            [-0.166, s * 0.012, -0.072],
            0.009,
            "293443",
            [0, 0, 0.022],
            UP,
        )
    m.rod([0.116, 0, 0.012], [0.315, 0, -0.01], [0.021, 0.002], "dfa437", 9)
    m.rod([0.118, 0, -0.003], [0.314, 0, -0.011], [0.016, 0.002], "ba792c", 8)
    m.part("darner")
    m.rod([-0.067, 0, 0], [0.024, 0, 0], [0.002, 0.005], "2897a9", 6)
    m.ball([0.022, 0, 0], [0.009, 0.007, 0.008], "285445")
    m.part("wingpair")
    for s in (-1, 1):
        m.leaf(
            np.array([0.011, 0, 0]),
            [s * 0.019, 0.062, 0.003],
            0.007,
            "b8c6bc",
            [0, 0, 0.002],
            xy(0),
        )


class CastModel(Model):
    """Take fewer cross sections of the same garments, bird and tools at a distance."""

    def chart(self, vertices, c, mat, wrap=False, caps=False, size=None):
        super().chart(vertices, c, mat, wrap, caps, size)
        name = self.name
        if name in ("wingpair", "cplug", "plantbox"):
            return
        v = np.asarray(vertices)
        span = np.ptp(v.reshape(-1, 3), axis=0).max()
        n, k = v.shape[:2]
        # Keep the long curve of the neck and the brim of each hat. Buttons,
        # stitching and individual feather streaks are subpixel in the long view.
        for shadow in (False, True):
            if span < (0.075 if shadow else 0.038):
                continue
            if shadow and mat == "leaf":
                continue
            self.part(("far_shadow_" if shadow else "far_") + name)
            rows = 4 if shadow else 6
            if name == "wader" and n > 10:
                rows = 12 if shadow else 16
            cols = 4 if shadow else 7
            if name in ("seedflat", "glove", "gloveR", "seedling", "dibble"):
                cols = 3 if shadow else 5
                rows = 3
            j = np.linspace(0, n - 1, min(n, rows)).round().astype(int)
            i = np.linspace(0, k, min(k, cols), endpoint=False, dtype=int)
            if not wrap:
                i[-1] = k - 1
            hues = color(c)
            if hues.ndim > 1:
                hues = hues[j]
            if hues.ndim > 2:
                hues = hues[:, i]
            super().chart(v[j][:, i], hues, mat, wrap, caps, size)
        self.part(name)


def create():
    m = CastModel()
    crew(m)
    seedlings(m)
    tray(m)
    heron(m)
    return supplies(m)
