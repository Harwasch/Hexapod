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
                        m.r.choice(["9c5742", "b16a4b", "974934", "b8876b", "ad6048"])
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
    for x in [8.85, 11.62]:
        m.box([x, 3.33, 0.069], [0.105, 1.193, 0.069], "8a6645", mat="wood")
    for i in range(5):
        y = 2.39 + i * 0.245
        x = 10.28 + r(-0.21, 0.22)
        for k in range(3):
            z = 0.15 + k * 0.248
            for t in [0, 0.224]:
                m.box([x, y, z + t], [1.86, 0.103, 0.012], "8b5840")
            m.box([x, y, z + 0.112], [1.84, 0.013, 0.116], "534337")
    for k in range(3):
        for i in range(4 - k):
            p = np.array(
                [
                    10.18 + r(-0.19, 0.18),
                    3.62 + 0.259 * (i + 0.5 * k),
                    0.267 + k * 0.225,
                ]
            )
            c = m.r.choice(["79776b", "955d40", "a78762", "7d796f"])
            m.tube(
                [p + [t, 0, 0] for t in [-1.85, 1.85, 1.85, -1.85, -1.85]],
                [0.129, 0.129, 0.106, 0.106, 0.129],
                [color(c), color(c), color("453a30"), color("29251f"), color(c)],
                14,
                caps=False,
                mat="rust",
                size=(32, 38),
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


def cover(m):
    m.part("sheet")
    # Tension at the skirt, long creases between sandbags, dart folds on top.
    for x, y, a, b, h in [
        (3.19, 5.91, 1.91, 2.44, 1.57),
        (4.71, 3.84, 1.277, 1.45, 0.984),
    ]:
        rows = []
        hues = []
        for t in np.linspace(1, 0, 24):
            row = []
            tones = []
            for angle in np.linspace(0, tau, 87):
                w = 1 + 0.056 * sin(4 * angle) + 0.034 * cos(7 * angle + t * 1.74)
                z = (1 - t**2) ** 1.55 * (1 + 0.086 * cos(5 * angle) * t)
                fold = (
                    sin(31 * angle + 3 * t) * 0.011
                    - 0.026 * max(sin(21 * angle + sin(5 * t)), 0) ** 4
                )
                z = max(0, h * z + fold * sin(t * 3.141) * 3)
                row.append([x + cos(angle) * a * t * w, y + sin(angle) * b * t * w, z])
                tones.append(
                    color("71817f")
                    * (0.95 + fold * 10 + 0.17 * sin(59 * angle + t * 5))
                    * (0.77 + 0.25 * z)
                )
            rows.append(row)
            hues.append(tones)
        m.chart(rows, hues, "sheet", size=(348, 152))
        for i in range(18):
            j = i * tau / 18
            p = np.array(rows[0][round(i * 86 / 18)])
            if x > 4 and p[1] > 4 and p[0] < 4.7 or x < 4 and p[0] > 3.1 and p[1] < 5.1:
                continue
            first = len(m.verts)
            m.ball(
                p + UP * 0.073,
                [0.244, 0.121, 0.087],
                "ab9873",
                8,
                5,
                j + 1.57,
                mat="fiber",
                rough=0.111,
            )
            for v in m.verts[first:]:
                v[2] = max(0, v[2])


def fence(m):
    m.part("enclosure")
    # Galvanised welded mesh clipped between framed panels.
    corners = [(0.64, 1.74), (6.98, 1.74), (6.98, 9.13), (0.64, 9.13), (0.64, 1.74)]
    for k, ((x, y), (u, v)) in enumerate(itertools.pairwise(corners)):
        n = 3 if k % 2 == 0 else 4
        step = np.array([u - x, v - y, 0]) / n
        for j in range(n):
            p = np.array([x, y, 0]) + step * j
            m.box(p + UP * 0.074, [0.215, 0.114, 0.074], "5b5753", k * tau / 4)
            m.rod(p, p + UP * 1.862, 0.031, "aaaa98")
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
                    "d4b55b" if q % 3 else "484236",
                    "paint",
                )
            if j == 1:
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
    m.box(p + [0, 0, 1.284], [0.216, 0.162, 0.204], "c9c9b4")
    m.box(p + [0, -0.165, 1.28], [0.148, 0.009, 0.102], "343d3d")
    m.box(p + [0, -0.177, 1.297], [0.126, 0.006, 0.061], "69827d")
    m.rod(p + UP * 1.778, p + UP * 1.945, 0.058, "dfdccc", 12)
    m.rod(p + UP * 1.916, p + UP * 1.991, [0.119, 0.041], "b1b2a5", 12)
    m.tube(
        [p + [0, 0.17, 1.39], p + [0, 0.29, 1.15], p + [0, 0.21, 0.59], p + UP * 0.543],
        0.01,
        "363833",
    )
