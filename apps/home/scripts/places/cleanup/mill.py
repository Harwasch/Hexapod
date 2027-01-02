"""Four bays on masonry piers. Keep the second window as a garden wall."""

from math import cos, sin, sqrt, tau
from random import Random

import numpy as np
from grade import BAY, LINE, PIER
from shared.geometry import UP, color, xy

course = 0.068
spring = 41 * course
radius = 1.57
half = 0.812
center = spring - sqrt(radius**2 - half**2)
steel = "504842"


def arch(u):
    return center + sqrt(radius**2 - u**2)


def bay(m, j, level, glazed):
    # A brick is 194 x 92 x 57 mm, plus the joints. Use a recessed
    # continuous mortar bed behind each course, including the back.
    rng = Random(32 + j)
    r = rng.uniform
    a = PIER + BAY * j
    mid = a + BAY / 2

    def fired(x, z):
        soot = (
            0.84
            + 0.09 * sin(2.4 * x + 0.8 * z)
            + 0.05 * sin(3 * z)
            - 0.22 * max(0, 1 - z * 2)
        )
        return (
            color(
                rng.choice(
                    [
                        "b36043",
                        "b96950",
                        "985243",
                        "bf6e50",
                        "8b4332",
                        "b65a3f",
                        "a75d4d",
                    ]
                )
            )
            * soot
            * r(0.91, 1.19)
        )

    for row in range(level):
        z = (row + 0.5) * course
        gap = 0
        if 14 <= row < 41:
            gap = half
        elif row >= 41 and z - course / 2 < center + radius:
            gap = sqrt(max(0, radius**2 - (z - course / 2 - center) ** 2))
        if level < 56:
            tail = BAY * max(0.14, min(1, (level - row) / 12 + 0.08 * sin(4 * row)))
        else:
            tail = BAY
        for start, end in (
            [(a, mid - gap), (mid + gap, a + tail)] if gap else [(a, a + tail)]
        ):
            end = min(end, a + tail)
            if end <= start:
                continue
            m.box(
                [(start + end) / 2, LINE, z],
                [(end - start) * 0.5, 0.14, 0.034],
                "857368",
            )
            pos = start
            while pos < end - 0.014:
                w = min(end - pos, 0.1015 if row % 2 and pos == start else 0.203)
                if w < 0.014:
                    break
                m.box(
                    [pos + w / 2, LINE, z + r(-0.001, 0.001)],
                    [(w - 0.009) * 0.5, r(0.146, 0.154), r(0.027, 0.03)],
                    fired(pos, z),
                )
                pos += w
    if level >= 51:
        # Voussoirs fan from a common centre above the cast sill.
        angle = np.arcsin(half / radius)
        for t in np.linspace(-angle, angle, 31, endpoint=False):
            arc = []
            for rad in [radius - 0.006, radius + 0.216]:
                arc.append(
                    [
                        [mid + rad * sin(q), LINE + s * 0.177, center + rad * cos(q)]
                        for q, s in [
                            (t, 1),
                            (t, -1),
                            (t + 2 * angle / 31 - 0.004, -1),
                            (t + 2 * angle / 31 - 0.004, 1),
                        ]
                    ]
                )
            m.chart(arc, fired(mid + t, 3) * 1.22, "paint", True, True)
        m.box([mid, LINE, 0.905], [0.925, 0.224, 0.057], "af9c81")
        m.box([mid, LINE, 0.856], [0.892, 0.18, 0.032], "705c47")
        # Projecting dogtooth band beneath the stone coping.
        top = level * course
        m.box([mid, LINE, top - 0.13], [BAY / 2, 0.203, 0.045], "7f4430")
        for i in range(14):
            m.box(
                [a + (i + 0.5) * 0.203, LINE - 0.17, top - 0.24],
                [0.052, 0.058, 0.073],
                fired(a + i * 0.203, top),
            )
        for i in range(4):
            m.box(
                [a + (i + 0.5) * BAY / 4, LINE, top + 0.043],
                [BAY / 8 - 0.004, 0.234, 0.046],
                "ab9981",
            )
    if glazed:
        for i in range(6):
            u = half * (i / 3 - 1)
            m.box(
                [mid + u, LINE, (arch(u) + 0.95) / 2],
                [0.018, 0.047, (arch(u) - 0.95) / 2],
                steel,
            )
            for k in range(6):
                bottom = 0.96 + k * 0.315
                h = 0.31 if k < 5 else arch(u + 0.135) - bottom
                if rng.random() < 0.085:
                    continue
                tint = (
                    color(
                        rng.choice(["465055", "687a80", "475962", "566168", "697375"])
                    )
                    * r(0.8, 1.2)
                    * (0.76 + 0.074 * k)
                )
                m.box(
                    [mid + u + 0.135, LINE, bottom + h / 2], [0.135, 0.014, h / 2], tint
                )
        for k in range(6):
            m.box([mid, LINE, 0.95 + k * 0.315], [half, 0.054, 0.018], steel)


def wall(m, date):
    m.part("brickwork")
    levels = {"mar": [56] * 4, "jul": [56, 56, 34, 12]}.get(date, [0, 56, 0, 0])
    for j, level in enumerate(levels):
        if level:
            bay(m, j, level, date == "mar")
    for i in range(5):
        n = max(([0] + levels)[i], (levels + [0])[i])
        if not n:
            continue
        a = PIER + i * BAY
        h = n * course
        m.box([a, LINE, h * 0.5], [0.186, 0.231, h * 0.5], "805b4e")
        for row in range(n):
            tone = color(m.r.choice(["924735", "a45940", "884333", "a95538", "ac6951"]))
            for s in [-1, 1]:
                m.box(
                    [a + s * 0.102, LINE, (row + 0.5) * course],
                    [0.097, 0.248, 0.029],
                    tone,
                )
        m.box([a, LINE, h - 0.16], [0.235, 0.277, 0.065], "884431")
        m.box([a, LINE, h + 0.07], [0.244, 0.304, 0.077], "baab90")
        m.box([a, LINE, 0.174], [0.232, 0.307, 0.174], "7c7163")


def ring(m, o, r, z, t, c, n=32):
    m.tube([o + xy(tau * i / n, r, z) for i in range(n + 1)], t, c, 6, caps=False)


def tank(m):
    m.part("vessel")
    o = np.array([3.17, 7.43, 0.0])
    m.rod(o, o + UP * 0.24, 1.96, "857e70", 48)
    m.rod(o + UP * 0.23, o + UP * 0.33, 1.803, "51453d", 48)
    m.tube(
        [o + UP * z for z in np.linspace(0.31, 4.52, 21)],
        1.74,
        "918776",
        48,
        mat="tank",
        size=(490, 206),
        seam=True,
        caps=False,
        axis=[0, 1, 0],
    )
    m.tube(
        [o + UP * z for z in [4.51, 4.57, 4.81, 4.84]],
        [1.79, 1.78, 0.38, 0.21],
        "665448",
        48,
        mat="rust",
        size=(490, 64),
        seam=True,
    )
    for z in [0.35, 1.41, 2.46, 3.51, 4.51]:
        ring(m, o, 1.746, z, 0.028, "634333", 48)
        for j in range(75):
            p = o + xy(tau * j / 75, 1.75, z + 0.073)
            m.rod(p, p + xy(tau * j / 75, 0.021), 0.018, "775341", 5)
    for a in np.arange(14) * tau / 14:
        p = o + xy(a, 1.652, 4.542)
        m.rod(p, p + UP * 0.991, 0.023, "87735a", 7)
        m.rod(p - xy(a, 1.38, -0.293), p, 0.019, "473d34")
    for h in [5.01, 5.52]:
        ring(m, o, 1.65, h, 0.024, "a38a5a")
    m.rod(o + 4.79 * UP, o + UP * 5.14, 0.128, steel, 16)
    m.rod(o + UP * 5.13, o + UP * 5.24, [0.24, 0.048], "7e5842", 18)
    # Outside ladder, bolted standoffs and cage.
    d = xy(-1.06)
    u = xy(-1.06 + tau / 4)
    base = o + 2.037 * d
    for s in [-1, 1]:
        p = base + s * 0.239 * u
        m.rod(p, p + 5.53 * UP, 0.027, "99744a")
        for z in [0.46, 1.91, 3.69, 4.52]:
            m.rod(p + z * UP, p + z * UP - 0.33 * d, 0.023, steel)
    for z in np.arange(0.31, 4.61, 0.29):
        m.rod(base - 0.24 * u + UP * z, base + 0.24 * u + UP * z, 0.018, "8d7351")
    for z in np.arange(2.21, 5.59, 0.64):
        ring(m, base + 0.23 * d, 0.366, z, 0.019, "927652", 20)
    for t in [-1.47, -0.72, 0, 0.72, 1.47]:
        p = base + 0.23 * d + xy(-1.06 + t, 0.366, 2.21)
        m.rod(p, p + UP * 3.2, 0.014, "67513d", 5)
    # Inspection hatch, bolted cover and bottom valve.
    d = xy(-1.92)
    p = o + 1.72 * d + UP * 1.07
    m.rod(p, p + 0.14 * d, 0.337, "4d4137", 24)
    m.rod(p + 0.13 * d, p + 0.19 * d, 0.384, "977051", 24)
    for a in np.arange(16) * tau / 16:
        v = p + d * 0.189 + 0.334 * (xy(-1.92 + tau / 4) * sin(a) + UP * cos(a))
        m.rod(v, v + d * 0.04, 0.027, steel)
    m.tube(
        [o + [t, 0, 0.748] for t in (1.7, 2, 2.6, 2.86)]
        + [o + [3, 0, 0.65], o + [3, 0, 0]],
        0.134,
        "836046",
        16,
    )
    for u in (1.97, 2.39, 2.73):
        m.rod(o + [u, 0, 0.748], o + [u + 0.095, 0, 0.748], 0.206, steel, 16)
    p = o + [2.217, 0, 0.748]
    m.rod(p, p + UP * 0.39, [0.124, 0.048], "69675a", 12)
    ring(m, p, 0.223, 0.39, 0.022, "983c28", 18)
    for j in range(5):
        m.rod(p + UP * 0.39, p + xy(j * tau / 5, 0.22, 0.39), 0.014, "983c28")


def bridge(m):
    m.part("gantry")
    for x in [5.89, 9.92]:
        for y in [6.62, 8.24]:
            m.box([x, y, 0.145], [0.261, 0.27, 0.145], "958779")
            m.box([x, y, 0.32], [0.195, 0.201, 0.032], steel)
            m.box([x, y, 1.69], [0.031, 0.096, 1.38], "554a40")
            for s in [-1, 1]:
                m.box([x, y + s * 0.092, 1.69], [0.103, 0.013, 1.38], "786355")
                m.rod([x, y, 2.13], [x + s * 0.8, y, 2.99], 0.042, "605248", 5)
        m.box([x, 7.43, 3.04], [0.124, 0.986, 0.104], "625044")
    for y in [6.62, 8.24]:
        for z in [2.89, 3.35]:
            m.box([7.95, y, z], [2.98, 0.068, 0.058], "706152")
        for j in range(12):
            m.rod(
                [4.97 + j * 0.49, y, 2.9 + 0.448 * (j % 2)],
                [5.46 + j * 0.49, y, 3.348 - 0.448 * (j % 2)],
                0.038,
                steel,
                4,
            )
    for j in range(3):
        y = 6.99 + j * 0.44
        r = [0.105, 0.17, 0.133][j]
        z = 3.147 + r
        x = 10.84 - j * 0.45
        hue = ["a7a191", "8d6146", "88897b"][j]
        pts = [[4.72, y, z], [6, y, z], [x - 0.38, y, z]]
        pts.extend(
            [x - 0.38 + 0.38 * sin(t), y + 0.38 * (1 - cos(t)), z]
            for t in np.linspace(0.12, tau / 4, 8)
        )
        m.tube(pts + [[x, 10.6, z]], r, hue, 16, mat="rust", size=(54, 185), seam=True)
        for a in [5.33, 7.55, 9.57]:
            for b in [a, a + 0.061]:
                m.rod([b, y, z], [b + 0.052, y, z], r + 0.053, steel, 14)
        m.rod([x, 10.16, z], [x, 10.34, z], r + 0.095, steel, 18)


def bund(m):
    m.part("bund")
    m.box([3.24, 2.98, 0.066], [1.88, 1.02, 0.066], "766c5d")
    for s in [-1, 1]:
        m.box([3.24 + s * 1.78, 2.98, 0.191], [0.099, 1.02, 0.191], "a59579")
        m.box([3.24, 2.98 + s * 0.94, 0.191], [1.69, 0.082, 0.191], "a59579")
    for j in range(49):
        m.box([1.604 + j * 0.068, 2.98, 0.359], [0.018, 0.864, 0.048], "524b3e")
    for j, c in enumerate(
        [
            "5d7474",
            "993f2b",
            "536467",
            "a08151",
            "865039",
            "944830",
            "445457",
            "65767a",
            "944329",
        ]
    ):
        a = (j % 5 - 2) * 0.655
        b = 0.38 if j < 5 else -0.36
        p = np.array([3.24 + a, 2.98 + b, 0.407])
        z = [
            0,
            0.034,
            0.045,
            0.25,
            0.259,
            0.277,
            0.29,
            0.569,
            0.592,
            0.601,
            0.622,
            0.839,
            0.851,
            0.876,
        ]
        rr = [
            0.3,
            0.3,
            0.292,
            0.292,
            0.303,
            0.303,
            0.292,
            0.292,
            0.303,
            0.303,
            0.292,
            0.292,
            0.3,
            0.3,
        ]
        m.tube(
            [p + t * UP for t in z],
            rr,
            color(c),
            24,
            mat="rust",
            size=(112, 64),
            seam=True,
            caps=False,
        )
        m.rod(p, p + 0.869 * UP, 0.29, color(c) * 0.79, 24)
        for a, r in [(j, 0.046), (j + 3, 0.023)]:
            q = p + xy(a, 0.197, 0.866)
            m.rod(q, q + 0.021 * UP, r, "463d33", 9)
        if j % 3 != 2:
            a = -1.12 + 0.58 * sin(j * 5)
            m.chart(
                [
                    [p + xy(a + t, 0.294, h) for t in [-0.27, 0, 0.27]]
                    for h in [0.37, 0.49]
                ],
                "bfae8c",
                "paint",
            )
