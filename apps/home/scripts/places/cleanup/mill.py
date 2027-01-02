"""Four bays on masonry piers. Keep the second window as a garden wall."""

from math import cos, exp, sin, sqrt, tau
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


def coping(m, p, dx, dy, dz):
    # Give the pale stone its own chart with room for the light gradient
    # and dirt. Small brick charts bled red onto the coping in lower mips.
    x, y, z = p
    rim = [
        (dx - 0.016, dy),
        (-dx + 0.016, dy),
        (-dx, dy - 0.016),
        (-dx, -dy + 0.016),
        (-dx + 0.016, -dy),
        (dx - 0.016, -dy),
        (dx, -dy + 0.016),
        (dx, dy - 0.016),
    ]
    m.chart(
        [
            [[x + w * a, y + b * w, z + h] for a, b in rim]
            for h, w in [(-dz, 0.97), (-dz + 0.013, 1), (dz - 0.012, 1), (dz, 0.98)]
        ],
        [color("bbae95") * v for v in [0.68, 0.84, 0.94, 1.04]],
        "coping",
        True,
        True,
        size=(30, 22),
    )


def bay(m, j, level, glazed):
    # A brick is 194 x 92 x 57 mm, plus the joints. Use a recessed
    # continuous mortar bed behind each course, including the back.
    rng = Random(32 + j)
    r = rng.uniform
    a = PIER + BAY * j
    mid = a + BAY / 2

    def fired(x, z):
        # Soot washed down by rain, salt bloom and damp at the footing.
        age = sin(3 * x + 1.7 * z) + 0.72 * cos(13 * x - z) + 0.53 * sin(6 * x + 9 * z)
        runoff = (1 + 0.45 * age) * exp(-max(0, 3.62 - z) * 2.4) if z < 3.62 else 0
        if z < 0.84 and abs(mid - x) < 1.08:
            runoff += 0.86 * exp(-(0.84 - z) * 3.5) * (1 + 0.4 * cos(12 * x))
        salt = max(0, cos(5 * x + 8 * z) + 0.7 * age - 1.22) * 0.47

        soot = (
            0.96
            - 0.22 * runoff
            + 0.09 * sin(2.4 * x + 0.8 * z)
            + 0.05 * sin(3 * z)
            - 0.22 * max(0, 1 - z * 2)
        )
        brick = color(
            rng.choice(
                [
                    "884936",
                    "9e6550",
                    "634439",
                    "af7460",
                    "713d33",
                    "815244",
                    "75453a",
                ]
            )
        ) * r(0.941, 1.071)

        return (brick * 0.48 + color("915342") * 0.52) * soot + np.array(
            [53, 60, 64]
        ) * salt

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
                [(end - start) * 0.5, 0.143, 0.034],
                "d3c8b6",
            )
            pos = start
            while pos < end - 0.014:
                w = min(end - pos, 0.1015 if row % 2 and pos == start else 0.203)
                if w < 0.014:
                    break
                m.box(
                    [pos + w / 2, LINE, z + r(-0.0005, 0.0005)],
                    [(w - 0.009) * 0.5, r(0.145, 0.15), r(0.027, 0.0288)],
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
            m.chart(arc, fired(mid + t, 3) * 1.09, "paint", True, True)
        # Chipped sill nose and a short rust run below the steel frame.
        m.box([mid, LINE + 0.014, 0.905], [0.925, 0.21, 0.057], "af9c81")
        for i in range(37):
            stain = 0.61 if i in (7, 8, 24) else 1
            m.box(
                [mid + 0.05 * (i - 18), LINE - 0.21, 0.905],
                [0.025, 0.014, 0.057 if i not in (1, 8, 9, 32) else 0.034],
                color("ad9984") * stain,
            )
        m.box([mid, LINE, 0.856], [0.892, 0.18, 0.032], "705c47")
        # Projecting dogtooth band beneath the stone coping.
        top = level * course
        m.box([mid, LINE, top - 0.13], [BAY / 2, 0.203, 0.045], "674033")
        for i in range(14):
            m.box(
                [a + (i + 0.5) * 0.203, LINE - 0.17, top - 0.24],
                [0.052, 0.058, 0.073],
                fired(a + i * 0.203, top),
            )
        for i in range(4):
            coping(
                m,
                [a + (i + 0.5) * BAY / 4, LINE, top + 0.043],
                BAY / 8 - 0.004,
                0.234,
                0.046,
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
    first = len(m.charts)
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
        m.box([a, LINE, h * 0.5], [0.186, 0.231, h * 0.5], "b2a699")
        pier = Random(815 + i)
        for row in range(n):
            tone = color(
                pier.choice(["753f32", "885845", "643c33", "864939", "915949"])
            )
            for s in [-1, 1]:
                m.box(
                    [a + s * 0.102, LINE, (row + 0.5) * course],
                    [0.096, 0.237, 0.029],
                    tone * 0.48 + color("814c39") * 0.52,
                )
                # Mortar wraps around the return with a staggered head
                # joint on the long side. Keep it level with the front.
                yy = LINE + (0.074 if row % 2 else -0.032)
                m.chart(
                    [
                        [
                            [a + s * 0.1985, yy + dy, (row + 0.5) * course + dz]
                            for dy in [-0.005, 0.005]
                        ]
                        for dz in [-0.029, 0.029]
                    ],
                    "b4a697",
                    "paint",
                    size=(6, 6),
                )
        if n < 56:
            for t in [-1, 1]:
                m.box(
                    [a + t * 0.102, LINE, h + 0.032],
                    [0.096, 0.173 if t > 0 else 0.21, 0.032],
                    "805745",
                )
            continue
        m.box([a, LINE, h - 0.16], [0.235, 0.277, 0.065], "673d35")
        coping(m, [a, LINE, h + 0.07], 0.244, 0.304, 0.077)
        m.box([a, LINE, 0.174], [0.232, 0.307, 0.174], "7c7163")

    if date in ("dec", "sim"):
        # The 1024 scan raster is half the resolution of the light atlas.
        # A 7x9 box leaves just one light texel per face across the strip.
        # 16x8 gives each exposed face a 2x2 footprint in the scan, even
        # after packing. The same triangles serve depth, colour and paint.
        for j in range(first, len(m.charts)):
            start, n, k, mat, size = m.charts[j]
            if mat == "paint" and not size and (n, k) == (2, 4):
                m.charts[j] = (start, n, k, mat, (16, 8))


def ring(m, o, r, z, t, c, n=32):
    m.tube([o + xy(tau * i / n, r, z) for i in range(n + 1)], t, c, 6, caps=False)


def tank(m):
    m.part("vessel")
    o = np.array([3.17, 7.43, 0.0])
    m.rod(o, o + UP * 0.24, 1.96, "857e70", 48)
    m.rod(o + UP * 0.23, o + UP * 0.33, 1.803, "51453d", 48)
    # Offset vertical welds from one course to the next. The 1.36 m
    # plates have almost square texels, including on the back.
    rng = Random(2138)
    for j in range(4):
        lo, hi = 0.318 + 1.05 * j, 1.368 + 1.05 * j
        for i in range(8):
            a = tau * (i + 0.5 * (j % 2)) / 8
            hue = color("93958e") * rng.uniform(0.91, 1.095)
            rings = []
            for z in np.linspace(lo, hi, 10):
                rings.append(
                    [o + xy(t, 1.74, z) for t in np.linspace(a, a + tau / 8, 11)]
                )
            m.chart(
                rings,
                hue,
                "tankbase" if not j else "roofline" if j == 3 else "tank",
                size=(78, 62),
            )
            p = o + xy(a, 1.74, lo)
            m.rod(
                p,
                p + UP * (hi - lo),
                0.006,
                rng.choice(["67422b", "9b9c98", "767873", "7a5f46"]),
                5,
                mat="paint",
            )
    for j in range(32):
        p = o + xy(j * tau / 32, 1.79, 0.24)
        m.rod(p, p + UP * 0.114, 0.036, "544739")
        m.rod(p + UP * 0.08, p + UP * 0.098, 0.058, "865134")
    m.tube(
        [o + UP * z for z in [4.51, 4.57, 4.81, 4.84]],
        [1.79, 1.78, 0.38, 0.21],
        "665448",
        48,
        mat="rust",
        size=(490, 64),
        seam=True,
    )
    for z in [0.35, 1.368, 2.418, 3.468, 4.51]:
        ring(m, o, 1.741, z, 0.009, "704732" if z < 0.4 or z > 4 else "8a8274", 48)
        for j in range(75):
            p = o + xy(tau * j / 75, 1.75, z + 0.073)
            m.rod(
                p,
                p + xy(tau * j / 75, 0.021),
                0.015,
                rng.choice(["755339", "978374", "90897b"]),
                5,
                mat="paint",
            )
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
        hue = ["80877d", "765039", "8e897b"][j]
        pts = [[4.72, y, z], [6, y, z], [x - 0.38, y, z]]
        pts.extend(
            [x - 0.38 + 0.38 * sin(t), y + 0.38 * (1 - cos(t)), z]
            for t in np.linspace(0.12, tau / 4, 8)
        )
        m.tube(pts + [[x, 10.6, z]], r, hue, 16, mat="rust", size=(54, 185), seam=True)
        for a in [5.33, 7.55, 9.57]:
            for b in [a, a + 0.061]:
                m.rod([b, y, z], [b + 0.052, y, z], r + 0.053, steel, 14)
        for u in [5.37, 7.59, 9.61]:
            for ang in np.arange(8) * tau / 8:
                p = np.array(
                    [u, y + (r + 0.033) * sin(ang), z + (r + 0.033) * cos(ang)]
                )
                m.rod(p - [0.06, 0, 0], p + [0.093, 0, 0], 0.015, "867363")
        m.rod([x, 10.16, z], [x, 10.34, z], r + 0.095, steel, 18)


def bund(m):
    m.part("bund")
    m.box([3.24, 2.98, 0.066], [1.88, 1.02, 0.066], "766c5d")
    for s in [-1, 1]:
        m.box([3.24 + s * 1.78, 2.98, 0.191], [0.099, 1.02, 0.191], "a59579")
        m.box([3.24, 2.98 + s * 0.94, 0.191], [1.69, 0.082, 0.191], "a59579")
    for j in range(49):
        m.box([1.604 + j * 0.068, 2.98, 0.359], [0.018, 0.864, 0.048], "524b3e")
    rng = Random(302)
    # Two drums stored horizontally in chocks, away from the upright seals.
    for j, c in enumerate(
        ["485e60", "714535", "4a5354", "886d48", "5d4943", "813e2d", "505858", "536460"]
    ):
        sideways = j >= 6
        if j < 5:
            x0, y0 = 1.93 + 0.649 * j, 3.36
        else:
            x0, y0 = [1.95, 2.947, 4.134][j - 5], 2.59
        if sideways:
            for k in [-1, 1]:
                m.box(
                    [x0, y0 + 0.265 * k, 0.455],
                    [0.331, 0.034, 0.048],
                    "795c40",
                    mat="wood",
                )
        o = np.array([x0, y0, 0.407])
        angle = rng.uniform(-0.081, 0.081)
        p = o + [-0.438, 0, 0.711 - 0.407] if sideways else o
        d = xy(angle) if sideways else UP
        v = xy(angle + tau / 4) if sideways else xy(angle)
        side = np.cross(d, v)
        hue = color(c)
        heights = [
            0,
            0.027,
            0.042,
            0.245,
            0.254,
            0.273,
            0.292,
            0.567,
            0.585,
            0.601,
            0.619,
            0.836,
            0.848,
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
        phi = rng.uniform(-2.85, -0.92)
        rows = []
        hues = []
        for z, rad in zip(heights, rr):
            rows.append(
                [
                    p
                    + z * d
                    + (v * cos(t) + side * sin(t))
                    * (
                        rad
                        - 0.06
                        * exp(-(((z - 0.423) / 0.12) ** 2) - ((t - phi) / 0.32) ** 2)
                    )
                    for t in np.linspace(-3.14159, 3.14159, 33)
                ]
            )
            hues.append(hue if rad < 0.3 else hue * 0.51 + color("643421") * 0.58)
        m.chart(rows, hues, "drum", size=(106, 54))
        for z in [0.009, 0.858]:
            m.rod(p + z * d, p + (z + 0.01) * d, 0.296, hue * 0.77, 28)
        for z in [0.014, 0.26, 0.596, 0.865]:
            m.rod(
                p + d * (z - 0.009),
                p + d * (z + 0.009),
                0.306,
                "513729",
                26,
                caps=False,
            )
            m.rod(p + d * z, p + d * (z + 0.008), 0.307, "977763", 26, caps=False)
        for t, rad in [(j, 0.046), (j + 3, 0.023)]:
            q = p + d * 0.858 + (v * cos(t) + side * sin(t)) * 0.196
            m.rod(q, q + d * 0.024, rad, "392f26", 9)
            m.rod(q + d * 0.023, q + d * 0.028, rad * 0.8, "6e6354", 6)
        if j in (0, 1, 3, 4, 6):
            alpha = (
                -1.21 + 0.59 * sin(j * 5) if not sideways else 2.18 + 0.44 * sin(2 * j)
            )
            m.chart(
                [
                    [
                        p
                        + (v * cos(alpha + t) + side * sin(alpha + t)) * 0.296
                        + d
                        * (z + 0.01 * sin(t * (17 + j) + j) + t * 0.041 * cos(j * 1.3))
                        for t in np.linspace(-0.23 - j * 0.016, 0.24, 10)
                    ]
                    for z in [0.334 + 0.033 * sin(j), 0.494 - 0.046 * cos(j)]
                ],
                ["887d61", "7b6046", "6c685c", "ab8758", "969692", "807150", "aaa389"][
                    j
                ],
                "rust",
                size=(18, 17),
            )


def disuse(m):
    from salvage import pallet
    from shared.meadow import grass
    from shared.plants import bunch

    r = m.r.uniform
    m.part("scrap")
    pallet(m, 10.53, 2.84)
    for j in range(3):
        m.box(
            [10.37 + 0.121 * j, 2.77 + 0.12 * j, 0.171 + 0.05 * j],
            [0.772, 0.093, 0.025],
            "876743",
            0.32 - 0.22 * j,
            mat="wood",
        )
    # Sections of fallen insulation. Both layers have a torn open seam.
    for p, a, length in [
        ([8.26, 3.54, 0.144], -0.381, 1.67),
        ([10.91, 4.52, 0.107], 0.96, 0.84),
    ]:
        for k in [0, 1]:
            rows = []
            for t in np.linspace(0, length, 9):
                row = []
                for b in np.linspace(-1.27, 3.56, 16):
                    d = (0.142 if k else 0.117) * (0.96 + 0.067 * sin(7 * b + 17 * t))
                    row.append(
                        np.array(p)
                        + xy(a, t - length * 0.5 + r(-0.046, 0.046))
                        + xy(a + tau / 4, d * cos(b), d * sin(b))
                    )
                rows.append(row)
            m.chart(rows, "89857a" if k else "584937", "rust", size=(32, 78))
    # Flush storm channel, a dirty lip and one corner of broken glass.
    m.box([7.724, 1.517, 0.004], [1.782, 0.164, 0.004], "393631")
    for s in [-1, 1]:
        m.box([7.724, 1.517 + s * 0.147, 0.013], [1.787, 0.018, 0.013], "876d54")
    for i in range(59):
        m.box([5.977 + i * 0.06, 1.517, 0.015], [0.014, 0.147, 0.007], "655448")
    for i in range(272):
        a, b = m.r.choice(
            [
                (11.4, 8.64),
                (9.92, 4.18),
                (10.53, 2.26),
                (5.84, 5.11),
                (3.27, 1.4),
                (7.41, 1.74),
            ]
        )
        q = np.array([a + r(-1.03, 0.93), b + r(-0.44, 0.53), 0.003])
        size = r(0.017, 0.077)
        m.leaf(
            q,
            xy(i, size, 0.006),
            size * 0.37,
            m.r.choice(
                ["799292", "abc2bc", "69797b"]
                if a > 11
                else ["654631", "936d47", "70503e", "b39661"]
            ),
            UP * 0.008,
            xy(i + 1.57),
            steps=3,
        )
    m.part("margin")
    m.grass_tiles = [0] * 6
    for j in range(162):
        u = 0.94 + 3.16 * m.r.randrange(4)
        v = r(0.79, 10.11)
        if (
            sin(1.8 * v + u) < -0.29
            or u < 4.4
            and 1.65 < v < 9.5
            or 9.92 < u < 11
            and 2 < v < 3.7
        ):
            continue
        p = np.array([u + r(-0.033, 0.033), v, 0])
        m.site(p, "joint")
        bunch(m, p, r(0.09, 0.37))
        if j % 2:
            grass(lambda x, y: (x, y, 0), m, p, r(0.24, 0.58), j % 3 == 1)
