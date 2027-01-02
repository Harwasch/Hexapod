"""Separated salvage, exclusion fence, sheeting and dust sampler."""

import itertools
from math import cos, sin, tau

import numpy as np
from shared.geometry import UP, color, xy


def pallet(m, x, y):
    for i in [-1, 0, 1]:
        m.box([x + i * 0.456, y, 0.056], [0.042, 0.605, 0.056], "785537", mat="wood")
    for i in range(8):
        m.box(
            [x, y + (i - 3.5) * 0.157, 0.129],
            [0.508, 0.064, 0.017],
            "b19165",
            mat="wood",
        )


def sort(m):
    r = m.r.uniform
    m.part("reclaimed")
    for a, b, n in [
        (8.62, 8.12, 12),
        (9.93, 8.17, 14),
        (11.34, 8.01, 8),
        (9.61, 6.38, 10),
    ]:
        pallet(m, a, b)
        for k in range(n):
            for i in range(5):
                for j in range(10):
                    if k == n - 1 and r(0, 1) < 0.23:
                        continue
                    c = color(
                        m.r.choice(["885038", "734a3b", "654136", "ad8678", "925d49"])
                    )
                    m.box(
                        [
                            a + (i - 2) * 0.201 + r(-0.004, 0.004),
                            b + (j - 4.5) * 0.102,
                            0.175 + 0.058 * k,
                        ],
                        [0.097, 0.047, 0.029],
                        c,
                        r(-0.026, 0.026),
                    )
        for i in [-1, 1]:
            for j in [-1, 1]:
                m.box(
                    [a + i * 0.293, b + j * 0.52, n * 0.029 + 0.087],
                    [0.018, 0.006, n * 0.029 + 0.079],
                    "484945",
                )
            m.box(
                [a + i * 0.293, b, 0.146 + n * 0.058], [0.018, 0.527, 0.004], "4a4f49"
            )
    m.part("salvage")
    for x in [9.05, 11.34]:
        m.box([x, 3.34, 0.069], [0.111, 1.197, 0.069], "71543e", mat="wood")
    # Weathered rolled sections, angles nested inside each other, plate and pipe.
    for i in range(3):
        y = 2.38 + i * 0.247
        for k in range((2, 3, 1)[i]):
            z = 0.148 + k * 0.219
            x = 10.23 + r(-0.116, 0.16)
            length = r(1.49, 1.86)
            tone = color(m.r.choice(["543a2b", "5f5547", "644334", "79513a"]))
            for t in [0, 0.199]:
                m.box([x, y, z + t], [length, 0.107, 0.01], tone)
                m.chart(
                    [
                        [
                            [x - length, y + side, z + t + 0.0106],
                            [x + length, y + side, z + t + 0.0106],
                        ]
                        for side in [-0.106, 0.106]
                    ],
                    tone * 1.15,
                    "rust",
                    size=(116, 12),
                )
            m.box([x, y, z + 0.103], [length, 0.012, 0.098], tone * 0.69)
            for s in [-1, 1]:
                m.chart(
                    [
                        [
                            [x - length, y + s * 0.0123, h],
                            [x + length, y + s * 0.0123, h],
                        ]
                        for h in [z + 0.01, z + 0.192]
                    ],
                    tone * 0.71,
                    "rust",
                    size=(116, 12),
                )
    for k in range(6):
        m.box(
            [10.22 + r(-0.13, 0.17), 3.332, 0.152 + k * 0.028],
            [1.61, 0.22, 0.014],
            m.r.choice(["5b5347", "735542", "575556"]),
        )
    for i in range(2):
        for k in range(i + 2):
            a = 3.142 + i * 0.211 + k * 0.016
            z = 0.314 + k * 0.017
            m.box([10.07, a + 0.074, z], [1.6, 0.074, 0.008], "71513b")
            m.box([10.07, a, z + 0.071], [1.6, 0.008, 0.079], "584132")
    for k in range(3):
        for i in range(3 - k):
            p = np.array(
                [
                    10.26 + r(-0.17, 0.12),
                    3.736 + 0.283 * (i + 0.5 * k),
                    0.279 + k * 0.245,
                ]
            )
            h = r(1.28, 1.82)
            c = color(m.r.choice(["655c4a", "815238", "9c7854", "64655b"]))
            m.tube(
                [p + [t, 0, 0] for t in [-h, h, h, -h, -h]],
                [0.141, 0.141, 0.119, 0.119, 0.141],
                [c, c, c * 0.5, c * 0.21, c],
                20,
                caps=False,
                mat="rust",
                size=(36, 42),
            )
            if i == 0:
                m.rod(
                    p + [h - 0.121, 0, 0],
                    p + [h - 0.064, 0, 0],
                    0.168,
                    c * 0.72,
                    22,
                    caps=False,
                )
    m.part("rubble")
    # A low steel roll-off box with a mixed top layer of broken slab.
    p = np.array([10.12, 1.076, 0])
    m.box(p + UP * 0.37, [1.974, 0.656, 0.37], "475857")
    m.box(p + UP * 0.764, [2.012, 0.689, 0.049], "6d7466")
    for s in [-1, 1]:
        for j in range(7):
            m.box(
                p + [(j - 3) * 0.63, s * 0.667, 0.396], [0.062, 0.04, 0.365], "58665b"
            )
    # The fragments sit in a continuous bed of finer crushed concrete.
    m.chart(
        [
            [
                [
                    p[0] + u,
                    p[1] + v,
                    0.809 + 0.21 * max(0, 1 - u * u * 0.29 - 3.36 * v * v),
                ]
                for u in np.linspace(-1.875, 1.875, 21)
            ]
            for v in np.linspace(-0.535, 0.535, 10)
        ],
        "a9a295",
        "stone",
        size=(116, 40),
    )
    for i in range(277):
        x, y = r(-1.85, 1.85), r(-0.49, 0.49)
        size = r(0.061, 0.184)
        m.ball(
            p
            + [
                x,
                y,
                0.805 + 0.208 * max(0, 1 - x * x * 0.29 - 3.36 * y * y) * r(0.88, 1.09),
            ],
            [size, size * 0.79, size * 0.75],
            m.r.choice(["b8b0a2", "858178", "c0b09f", "928c79"]),
            6,
            4,
            i,
            mat="stone",
            rough=0.27,
        )


def bag(m, p, ang):
    # A flattened, sewn sack. The centre bulges between the tucked ends.
    rows = []
    hues = []
    phase = 11 * p[0] + 5.6 * p[1]
    length = 0.54 + 0.065 * cos(phase)
    tint = color("948866") * (0.91 + 0.19 * sin(phase))
    for i in range(11):
        t = i / 10
        row = []
        hue = []
        for j in range(16):
            a = j * tau / 16
            roll = 0.021 + (0.055 + 0.019 * sin(phase)) * sin(t * 3.14) ** 0.43
            w = 0.143 - 0.04 * cos(t * 6.28) + 0.017 * cos(3 * a + 7 * t + phase)
            z = max(
                0,
                0.039
                + roll * sin(a)
                - 0.028 * cos(6.28 * t)
                + 0.011 * sin(19 * t + phase + a * 2),
            )
            row.append(p + xy(ang, (t - 0.5) * length) + xy(ang + 1.57, w * cos(a), z))
            hue.append(tint * (0.94 + 0.08 * sin(8 * a + 3 * t) - 0.14 * cos(6.28 * t)))
        rows.append(row)
        hues.append(hue)
    m.chart(rows, hues, "sacking", True, True, size=(49, 23))
    # Gathering stitches pull the mouth below the bulge. The seam follows
    # the bag at its shoulder, with a short tail tucked in at the end.
    m.tube([np.asarray(row[2]) for row in rows], 0.004, "7e6848", 4)
    m.tube([np.asarray(row[6]) for row in rows], 0.004, "ae9771", 4)
    for s in [-1, 1]:
        o = p + xy(ang, length * 0.49 * s, 0.024)
        m.rod(o + xy(ang + 1.57, -0.112), o + xy(ang + 1.57, 0.112), 0.009, "796541", 5)


def cover(m):
    m.part("sheet")
    # A long barrow and a smaller lobe under two overlapping runs of
    # reinforced polyethylene. The slack runs down to separate pinch points.
    x0, x1 = 1.09, 5.58
    y0, y1 = 3.34, 8.52

    def sheet(x, y, panel):
        u, v = (x - x0) / (x1 - x0), (y - y0) / (y1 - y0)
        # Rounded shoulder and a lower, offset second pile. Across the
        # saddle the cover spans the gap, touching down between sandbags.
        a = (x - 2.91 + 0.13 * sin(y * 1.83)) / 1.87
        b = (y - 6.51 + 0.065 * sin(3 * x)) / 1.88
        c = (x - 4.05 + 0.099 * cos(y * 2.5)) / 1.54
        d = (y - 4.98 + 0.087 * sin(x * 1.58)) / 1.56
        z = max(
            0,
            1.11 - 0.87 * (a * a + b * b) ** 0.66,
            0.814 - 0.677 * (c * c + d * d) ** 0.69,
        )
        edge = min(u, 1 - u, v, 1 - v)
        h = min(1, max(0, edge * 7))
        sag = 0.038 * sin(4 * x + y) + 0.043 * cos(2.7 * y + x)
        t = x + 0.081 * sin(y * 1.77 + x) + 0.048 * cos(4 * y - 0.53 * x)
        fold = (
            0.012 * sin(t * 19 + 2 * y)
            + 0.008 * cos(t * 38 - y * 8)
            + 0.009 * sin(13 * y + 2.41 * x)
        )
        for k in (-1, 1):
            draw = (x - 3.1) * k - (6.11 - y) * 0.568
            fold += (
                0.062 * max(0, 1 - abs(draw) * 4.11) ** 2 * max(0, 1 - abs(5 - y) * 0.6)
            )
        for py, px, coef in [
            (4.2, 3.44, 1.68),
            (5.2, 2.11, -0.23),
            (7.74, 2.42, 0.88),
            (5.95, 4.8, 1.46),
        ]:
            dx, dy = x - px, y - py
            r = (dy * dy + dx * dx) ** 0.5
            fold += (
                0.056
                * max(0, 1 - abs(dx * cos(coef) + dy * sin(coef)) * 11) ** 1.7
                * max(0, 1 - r / 1.08)
            )
        z = 0.009 + 0.013 * cos(3 * x + 4 * y) + h * (z + 0.087 + sag + fold)
        # The corner between two bags turns back in the wind.
        lift = 0.186 * max(0, 1 - 7 * (v + u))
        offset = panel * (0.028 + 0.018 * sin(y * 7))
        return [
            x + 0.081 * cos(y * 2.2 + x),
            y + 0.078 * sin(3.8 * x + y),
            max(0.014 if panel == 0 and u == 0 else 0, z) + offset + lift,
        ], 0.85 + 0.109 * h + fold * 2.4 - 0.13 * sag

    for panel in range(2):
        rows, hues = [], []
        for y in np.linspace(y0, y1, 56):
            row, hue = [], []
            for t in np.linspace(0, 1, 39):
                x = x0 + (2.56 * t if panel == 0 else 2.27 + (x1 - x0 - 2.27) * t)
                p, shade = sheet(x, y, panel)
                row.append(p)
                hue.append(
                    color("818779" if panel else "586c73")
                    * shade
                    * (0.62 if t == 0 or t == 1 else 1)
                )
            rows.append(row)
            hues.append(hue)
        m.chart(rows, hues, "sheet", size=(138, 246))
        m.tube([row[0] for row in rows], 0.006, "666657", 5)
        for j in (12, 38):
            m.tube([np.array(p) + UP * 0.007 for p in rows[j]], 0.007, "967950", 5)
    for s in [0, 1]:
        for v in [0.098, 0.246, 0.493, 0.694, 0.876]:
            bag(
                m,
                np.array(
                    [x0 if not s else x1, y0 + v * (y1 - y0) + 0.1 * sin(8 * v + s), 0]
                ),
                1.52 + 0.14 * sin(42 * v),
            )
        for u in [0.172, 0.379, 0.526, 0.806]:
            bag(
                m,
                np.array([x0 + u * (x1 - x0), y0 if not s else y1, 0]),
                0.17 * sin(36 * u),
            )


def fence(m):
    m.part("enclosure")
    # Galvanised welded mesh clipped between framed panels.
    corners = [(0.64, 1.74), (6.98, 1.74), (6.98, 9.13), (0.64, 9.13), (0.64, 1.74)]
    for k, ((x, y), (u, v)) in enumerate(itertools.pairwise(corners)):
        n = 3 if k % 2 == 0 else 4
        step = np.array([u - x, v - y, 0]) / n
        for j in range(n):
            if k == 0:
                # The access opening is wider than a fixed panel.
                x = 0.64 if j == 0 else 3.53 + 1.725 * (j - 1)
                step = np.array([2.89 if j == 0 else 1.725, 0, 0])
                p = np.array([x, y, 0])
            else:
                p = np.array([x, y, 0]) + step * j
            m.box(p + UP * 0.074, [0.215, 0.114, 0.074], "5b5753", k * tau / 4)
            m.rod(p, p + UP * 1.862, 0.031, "aaaa98")
            if k == 0 and j == 0:
                # Mesh access panel slid across its neighbour, a low
                # drop chain across the opening in front of the operator.
                for l in range(18):
                    pts = [
                        p + step * t + UP * (0.74 - 0.27 * sin(3.14 * t))
                        for t in (l / 18, (l + 1) / 18)
                    ]
                    m.rod(*pts, 0.016, "e4ba58" if l % 3 else "433b34", 5)
                m.rod(p + step, p + step + 1.84 * UP, 0.044, "8c8b7a", 6)
                continue
            for z in [0.156, 1.837]:
                m.rod(p + UP * z, p + step + UP * z, 0.023, "a5a18d")
            for i in range(1, 17):
                a = p + step * i / 17
                m.rod(a + UP * 0.15, a + UP * 1.849, 0.0046, "818778", 3, caps=False)
            for i in range(1, 10):
                a = p + UP * (0.15 + i * 0.169)
                m.rod(a, a + step, 0.0046, "87867b", 3, caps=False)
            # A slack two-tone marker band, no lettering.
            for q in range(12):
                a, b = q / 12, (q + 1) / 12
                m.chart(
                    [
                        [
                            p
                            + step * t
                            + UP * (z - 0.091 * sin(t * 3.14))
                            + 0.034 * xy(k * tau / 4 - 1.57)
                            for t in [a, b]
                        ]
                        for z in [0.94, 1.034]
                    ],
                    color("c7a847" if q % 3 else "483e31")
                    * (0.93 + 0.12 * cos(k + 4 * j + q)),
                    "paint",
                )
            if j == 1:
                # A faded triangular caution pictogram on the gate sign.
                centre = p + step * 0.5 + UP * 1.418 + xy(k * tau / 4 - 1.57, 0.026)
                arrow = xy(k * tau / 4, 0.077)
                a, b = centre - arrow - UP * 0.051, centre + arrow - UP * 0.051
                tip = centre + UP * 0.072
                m.tube([a, tip, b, a], 0.007, "473d32", 5)
                m.rod(centre - UP * 0.012, centre + UP * 0.033, 0.009, "544635")
                m.ball(centre - UP * 0.032, [0.009, 0.009, 0.008], "544635", 6, 4)
                m.box(
                    p + step * 0.5 + UP * 1.431,
                    [0.171, 0.021, 0.119],
                    "d4bd77",
                    k * tau / 4,
                )
                m.box(
                    p + step * 0.5 + UP * 1.526,
                    [0.172, 0.022, 0.024],
                    "865238",
                    k * tau / 4,
                )


def monitor(m):
    m.part("sampler")
    p = np.array([7.624, 2.84, 0])
    for a in np.arange(3) * tau / 3 + 0.26:
        q = p + xy(a, 0.45)
        m.rod(q, q + 0.05 * UP, 0.052, "545749")
        m.rod(q + UP * 0.024, p + UP * 1.19, 0.021, "a3a398")
        m.rod(q * 0.41 + (p + UP * 1.19) * 0.59, p + UP * 0.573, 0.01, "606257")
    m.rod(p + 0.486 * UP, p + UP * 1.92, 0.029, "b1b1a5", 9)
    m.box(p + [0, 0, 1.284], [0.216, 0.162, 0.204], "b4b4a6")
    m.box(p + [0, 0, 1.477], [0.225, 0.177, 0.011], "7c7c69")
    for s in [-1, 1]:
        for j in range(6):
            m.box(
                p + [0.216 * s, 0.022, 1.179 + 0.017 * j],
                [0.004, 0.081, 0.005],
                "6a6c63",
            )
        m.box(p + [s * 0.184, -0.162, 1.336], [0.011, 0.009, 0.032], "565c52")
        m.rod(
            p + [s * 0.096, -0.165, 1.178],
            p + [s * 0.096, -0.178, 1.178],
            0.013,
            "636c59",
            9,
        )

    m.box(p + [0, -0.165, 1.28], [0.148, 0.009, 0.102], "343d3d")
    m.box(p + [0, -0.177, 1.297], [0.126, 0.006, 0.061], "69827d")
    m.rod(p + UP * 1.778, p + UP * 1.945, 0.058, "dfdccc", 12)
    m.rod(p + UP * 1.916, p + UP * 1.991, [0.119, 0.041], "b1b2a5", 12)
    m.tube(
        [p + [0, 0.17, 1.39], p + [0, 0.29, 1.15], p + [0, 0.21, 0.59], p + UP * 0.543],
        0.01,
        "363833",
    )
