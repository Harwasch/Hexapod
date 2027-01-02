"""Bank stabilisation, volunteer equipment and individually addressable work."""

from math import cos, sin, tau

import numpy as np

from geometry import UP, color, xy
from valley import foot, ground, stream

# Near-bank maintenance route. Real metres. Also the origin of each native replacement.
SITES = [
    (1.54, 0.84),
    (2.52, 2.46),
    (3.44, 2.78),
    (4.3, 2.41),
    (4.81, 0.74),
    (5.3, 1.49),
    (5.91, 2.52),
    (6.57, 0.67),
    (7.56, 1.63),
    (8.45, 0.71),
    (8.94, 2.42),
    (9.51, 2.94),
    (9.74, 0.59),
    (10.13, 1.84),
    (10.29, 3.51),
    (10.84, 0.89),
    (10.78, 4.22),
    (11.54, 4.57),
    (12.2, 5.42),
    (12.16, 3.45),
    (12.28, 2.86),
    (3.56, 1.45),
    (7.35, 0.76),
    (2.23, 1.56),
]


def vessel(m, p, rad, h, c):
    """Open top with rolled lip, lined inner wall and two closed bottom faces."""
    rim = [0.82, 1, 1.03, 1.03, 0.94, 0.92, 0.74]
    z = [0, 0.92, 0.935, 1, 1, 0.95, 0.06]
    m.chart(
        [
            [p + xy(a, scale * rad, t * h) for a in np.arange(24) * tau / 24]
            for t, scale in zip(z, rim)
        ],
        np.array([color(c) * t for t in [0.74, 1, 0.77, 1.23, 0.94, 0.65, 0.39]]),
        "basket" if m.name == "basket" else "paint",
        True,
        True,
        (52, 46),
    )


def rubbish(m, p, i):
    a = i * 2.4
    if i % 3 == 0:
        m.tube(
            [p + xy(a, t, 0.048) for t in (-0.132, -0.03, 0.05, 0.08, 0.114)],
            [0.04, 0.048, 0.042, 0.018, 0.017],
            "95afa9",
            7,
            mat="paint",
        )
        m.rod(p + xy(a, 0.114, 0.048), p + xy(a, 0.13, 0.048), 0.019, "305a79")
    elif i % 3 == 1:
        m.tube(
            [p + xy(a, t, 0.038) for t in (-0.063, -0.055, 0.056, 0.06)],
            [0.032, 0.038, 0.038, 0.031],
            list(map(color, ["bfc1bf", "bc5636", "965332", "c8bba3"])),
            8,
            mat="paint",
        )
    else:
        m.rod(p, p + 0.123 * UP, [0.036, 0.055], "e7dcca", 8, mat="paint")
        m.rod(p + 0.122 * UP, p + 0.136 * UP, 0.057, "805143", 8, mat="paint")


def barrow(m):
    m.part("barrow")
    v = lambda x, y, z: np.array([11.65 + x, 1.86 + y, z])
    # Wheel, steel dish, hardwood rails, legs, brace and grips.
    for w, rad, c in (
        (0.062, 0.182, "302c29"),
        (0.068, 0.113, "908675"),
        (0.138, 0.024, "484744"),
    ):
        m.rod(v(-w, 0.44, 0.182), v(w, 0.44, 0.182), rad, c, 20, mat="paint", axis=UP)
    for j in [-1, 1]:
        m.rod(v(j * 0.34, -1.07, 0.56), v(j * 0.113, 0.47, 0.185), 0.031, "a8723c", 6)
        m.rod(v(j * 0.345, -1.11, 0.57), v(j * 0.31, -0.92, 0.524), 0.033, "433934", 7)
        m.tube(
            [
                v(j * 0.24, -0.47, 0.412),
                v(j * 0.22, -0.34, 0.022),
                v(j * 0.22, -0.22, 0.022),
                v(j * 0.18, 0.02, 0.30),
            ],
            0.022,
            "465252",
            6,
            mat="paint",
        )
        m.rod(v(j * 0.126, 0.39, 0.22), v(j * 0.228, 0.48, 0.62), 0.016, "707872", 5)
    m.rod(v(0.22, -0.3, 0.126), v(-0.22, -0.3, 0.126), 0.013, "5f6766")
    rings = []
    for w, d, z in (
        (0.19, 0.28, 0.322),
        (0.25, 0.32, 0.391),
        (0.321, 0.459, 0.727),
        (0.339, 0.47, 0.735),
        (0.339, 0.47, 0.759),
        (0.316, 0.448, 0.759),
        (0.304, 0.439, 0.711),
        (0.23, 0.31, 0.418),
        (0.187, 0.268, 0.365),
    ):
        rings.append(
            [
                v(
                    w * np.sign(cos(a)) * abs(cos(a)) ** 0.55,
                    d * np.sign(sin(a)) * abs(sin(a)) ** 0.55,
                    z,
                )
                for a in np.arange(16) * tau / 16
            ]
        )
    m.chart(
        rings,
        [
            color("527978") * q
            for q in (0.6, 0.86, 0.98, 0.78, 1.2, 1.37, 0.9, 0.61, 0.4)
        ],
        "enamel",
        True,
        True,
        (69, 46),
    )
    for y in (-0.195, 0.195):
        m.box(v(0, y, 0.772), [0.34, 0.021, 0.013], "b78c58")


def kit(m):
    barrow(m)
    m.part("basket")
    p = foot(3.09, 0.79)
    vessel(m, p, 0.268, 0.41, "9d7241")
    for j in range(14):
        a = j * tau / 14
        m.rod(p + xy(a, 0.222, 0.012), p + xy(a, 0.269, 0.391), 0.008, "725737", 4)
    for s in (-1, 1):
        m.tube(
            [
                p + xy(a, 0.265, 0.37 + b)
                for a, b in zip(
                    np.linspace(s * 1.57 - 0.25, s * 1.57 + 0.25, 5),
                    (0, 0.081, 0.094, 0.081, 0),
                )
            ],
            0.011,
            "67472c",
            5,
        )
    m.part("pail")
    p = foot(8.04, 0.77)
    vessel(m, p, 0.173, 0.32, "c28548")
    m.tube(
        [
            p + xy(0.19, 0.18 * cos(a), 0.27 + 0.18 * sin(a))
            for a in np.linspace(0, tau / 2, 9)
        ],
        0.008,
        "8a8879",
        4,
        mat="paint",
    )
    for s in (-1, 1):
        m.rod(
            p + xy(0.19, s * 0.161, 0.27),
            p + xy(0.19, s * 0.186, 0.27),
            0.021,
            "646965",
            8,
            mat="paint",
        )
    m.part("log")
    p = foot(3.77, 2.03)
    axis = xy(0.14)
    across = xy(0.14 + tau / 4)
    # Tapered bark with a branch scar and growth rings at the sawn ends.
    radii = [0.132, 0.127, 0.118, 0.122, 0.12, 0.104, 0.107]
    m.chart(
        [
            [
                p + axis * t + h * (UP * (1 + cos(a)) - across * sin(a))
                for a in tau * np.arange(16) / 16
            ]
            for t, h in zip(np.linspace(-0.44, 0.44, len(radii)), radii)
        ],
        [color("614934") * v for v in (0.83, 1.14, 0.79, 0.94, 1.12, 0.87, 1.18)],
        "wood",
        True,
        True,
        (52, 46),
    )
    for s, rad in [(-1, 0.132), (1, 0.107)]:
        base = p + axis * 0.44 * s + UP * rad
        for j in range(10):
            offset = across * 0.0017 * j + UP * 0.0012 * j
            m.rod(
                base + offset + axis * (0.00076 * j * s),
                base + offset + axis * (0.00076 * (j + 1) * s),
                rad * (0.855 - 0.078 * j),
                ["ae895c", "a47e54", "b28b58", "a78358"][j % 4],
                20,
            )
        for a in (1.52, 4.98, 5.62):
            n = UP * cos(a) + across * sin(a)
            v = base + axis * 0.011 * s
            m.rod(v + n * 0.043, v + n * rad * 0.73, [0.001, 0.004], "5c422a", 4)
    m.rod(p + UP * 0.167, p + UP * 0.262 + across * 0.153, [0.046, 0.03], "745540", 8)
    for j in range(20):
        a = tau * j / 20
        n = UP * cos(a) + across * sin(a)
        if n[2] < -0.8:
            continue
        m.tube(
            [
                p + axis * t + UP * h + n * (h - 0.002)
                for t, h in zip(np.linspace(-0.42, 0.428, len(radii)), radii)
            ],
            0.006,
            ["76553f", "584331", "a8855d", "473b2e"][j % 4],
            4,
        )
    m.part("flat")
    p = foot(11.24, 3.53)
    m.box(p + UP * 0.024, [0.32, 0.22, 0.024], "443b2e")
    for i in range(6):
        for j in range(4):
            q = p + np.array([0.1 * i - 0.25, 0.1 * j - 0.15, 0.048])
            m.rod(q, q + 0.153 * UP, [0.036, 0.05], "4c493c", 6)
            c = m.r.choice(["899838", "728441", "879843"])
            base = q + 0.151 * UP
            h = 0.146 + 0.062 * sin(i * 8 + j)
            m.rod(base, base + UP * h, 0.004, "6b7137", 4, mat="leaf")
            for t in range(6):
                a = t * 2.4 + j * 1.49 + i
                b = base + UP * (0.27 + 0.139 * t) * h
                m.rod(b, b + xy(a, 0.043, 0.052), [0.014, 0.002], c, 4, mat="leaf")


def work(m):
    for i, (x, y) in enumerate(SITES):
        p = foot(x, y)
        key = f"{i + 1:02}"
        if i % 2:
            m.part("litter_" + key)
            start = len(m.verts)
            rubbish(m, p, i)
            # A faceted bottle rests on its lowest edge.
            low = min(v[2] for v in m.verts[start:])
            for v in m.verts[start:]:
                v[2] += p[2] - low
            m.site(p, "litter")
        else:
            m.part("weed_" + key)
            for j in range(7):
                a = j * 2.4
                tip = p + xy(a, 0.094, m.r.uniform(0.31, 0.63))
                m.rod(p, tip, [0.014, 0.009], "b29a54", 4)
                for k in range(3):
                    root = p + (tip - p) * (0.36 + 0.22 * k)
                    # Each resprouting leaf has thickness and two broad faces.
                    m.rod(
                        root,
                        root + xy(a + 3.14 * k, 0.136, 0.092),
                        [0.023, 0.003],
                        "a9ae50",
                        4,
                        mat="leaf",
                    )
            m.site(p, "weed")
        m.part("native_" + key)
        m.site(p, "native")
        for j in range(10):
            a = j * 2.4
            z = m.r.uniform(0.21, 0.55)
            m.tube(
                [p, p + xy(a, 0.063, z * 0.72), p + xy(a, 0.142, z)],
                [0.012, 0.014, 0.002],
                "809341",
                3,
                mat="leaf",
            )


def tube(m, x, y, i):
    p = foot(x, y)
    r = m.r
    a = r.uniform(-0.58, 0.58)
    m.site(p, "tube")
    h = r.uniform(0.45, 0.69)
    c = r.choice(["e6dcad", "b6c3a1", "c8cca6", "dcd4a6"])
    m.rod(p - 0.048 * UP, p + h * UP, 0.081, c, 10, mat="paint")
    m.rod(p + h * UP, p + (h + 0.003) * UP, 0.072, "514936", 10)
    b = p + xy(a, 0.1)
    m.rod(b - 0.073 * UP, b + 0.98 * UP, 0.018, "956434", 5)
    for z in (0.16, h - 0.07):
        m.rod(p + xy(a, 0.015, z), p + xy(a, 0.015, z + 0.009), 0.099, "877554", 9)
    m.rod(p + h * UP, p + UP * (h + 0.18), 0.008, "638036", 4)
    for j in range(7):
        m.leaf(
            p + (h + 0.14 * j / 7) * UP,
            xy(2.4 * j, 0.088, 0.082),
            0.022,
            "92b047",
            0.03 * UP,
            xy(j * 2.4 + 1.57),
        )
    if i % 4:
        points = [
            b + xy(a, t, 0.9 - 0.07 * t + 0.02 * sin(17 * t))
            for t in (0, 0.077, 0.152, 0.225)
        ]
        m.chart(
            [[q - 0.066 * UP, q + 0.066 * UP] for q in points],
            r.choice(["dc532c", "da6429", "ea8046"]),
            "paint",
        )


def stabilize(m, clumps):
    m.part("works")
    for i, p in enumerate(clumps[::2]):
        x, y = p[:2]
        tube(m, x, min(11.67, max(0.67, y + np.sign(y - stream(x)) * 0.98)), i)
    for sign in (1, -1):
        for lo, hi in ((0.5, 3.33), (3.39, 6.5), (6.56, 9.34), (9.39, 12.12)):
            # Follow a contour across each bank. Seat the bottom half in the
            # soil instead of tracing the vertical noise at constant offset.
            pts = []
            for x in np.linspace(lo, hi, 36):
                y = stream(x) + sign * np.linspace(1.1, 2.42, 180)
                height = -0.186 + 0.054 * sin(x * 2.4) + 0.018 * cos(x * 6)
                t = np.argmin(abs(ground(x, y) - height))
                pts.append(foot(x, y[t]) + 0.004 * UP)
            pts = np.array(pts)
            for _ in range(3):
                pts[1:-1] = 0.25 * (pts[2:] + 2 * pts[1:-1] + pts[:-2])
            if any(p[1] > 11.78 for p in pts):
                continue
            m.tube(pts, 0.118, "b8985c", 14, mat="fiber", size=(40, 128))
            for k in range(12):
                a = k * tau / 12
                # Loose strands twist around the straw core beneath the lashings.
                strand = [
                    b
                    + np.array([0, 0.12 * cos(a + j * 0.16), 0.12 * sin(a + j * 0.16)])
                    for j, b in enumerate(pts)
                ]
                m.tube(
                    strand,
                    0.004,
                    ["c4a268", "917147", "a38a61"][k % 3],
                    3,
                    caps=False,
                    size=(5, 8),
                )
            for j, b in enumerate(pts[1:-1]):
                axis = pts[j + 2] - pts[j]
                m.rod(
                    b - 0.037 * axis, b + 0.037 * axis, 0.122, "6f5435", 12, caps=False
                )
                if j % 7 == 0:
                    a = b + np.array([0, -sign * 0.118, 0])
                    m.rod(a - 0.23 * UP, a + 0.175 * UP, 0.031, "755431", 5)
                if j % 10 == 1:
                    q = foot(b[0], b[1] - 0.27 * sign)
                    v = q + xy(j, 0.07, m.r.uniform(0.32, 0.64))
                    m.rod(q - 0.14 * UP, v, [0.026, 0.019], "896347", 6)
                    for l in range(4):
                        m.leaf(
                            v - l * 0.047 * UP,
                            xy(l * 2.4, 0.061, 0.052),
                            0.012,
                            "7d9937",
                            0.018 * UP,
                            xy(l * 2.4 + 1.57),
                        )
