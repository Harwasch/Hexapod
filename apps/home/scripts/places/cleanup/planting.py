"""Young coast live oaks and a grape on the last bay, over a seeded meadow."""

from math import cos, sin, tau

import numpy as np
from grade import LINE, foot, path
from PIL import Image, ImageDraw
from shared.geometry import UP, Y, color, unit, xy
from shared.meadow import fan, flower, grass
from shared.meadow import silhouettes as meadow_masks
from shared.plants import bunch, poppy, tuft


def silhouettes():
    page = meadow_masks()
    # Broad lobed grape leaves, toothed along the margin. Five growth stages
    # per runner and a pale vein down each lobe.
    for i in [6, 7]:
        tile = Image.new("L", (512, 512))
        pen = ImageDraw.Draw(tile)
        start = (256, 0)
        for j in range(6):
            ax, ay = (256 + 23 * sin(j + i), 28 + j * 66)
            pen.line([start, (ax, ay)], 134, 7)
            start = ax, ay
            a = (1 if j % 2 else -1) * 1.17 + 0.63 * sin(6 * j + i)
            size = 117 - 6 * j
            x, y = ax + 81 * sin(a), ay + 59 * cos(a)
            pen.line([start, (x, y)], 157, 5)
            points = []
            for t in np.linspace(-2.74, 2.74, 94):
                length = (
                    size
                    * (0.85 + 0.16 * cos(5 * t) + 0.056 * cos(33 * t))
                    * (1 - 0.041 * t * t)
                )
                points.append((x + length * sin(a + t), y + length * cos(a + t)))
            pen.polygon([(x, y)] + points, 154 + j * 9)
            for n in [5, 26, 47, 68, 89]:
                pen.line([(x, y), points[n]], 225, 4)
        page.paste(
            tile.resize((128, 128), Image.Resampling.LANCZOS), (i % 4 * 128, 128)
        )
    return page


def foliage(m, p, v, c, tile):
    w = (
        unit(np.cross(v, xy(m.r.random() * tau, 1, m.r.uniform(-1, 1))))
        * 0.48
        * np.linalg.norm(v)
    )
    fan(m, p, v, w, c, tile, UP * m.r.uniform(0.018, 0.077))


def sapling(m, index, x, y, h, spread):
    r = m.r.uniform
    p = foot(x, y)
    m.part("stems")
    m.site(p, "oak")
    a = r(0, tau)
    trunk = [
        p + xy(a + 0.45 * t, 0.041 * t, s * h) + xy(t * 2, 0.047 if t > 1 else 0)
        for t, s in enumerate([-0.041, 0.0, 0.17, 0.34, 0.52, 0.67, 0.8, 0.92])
    ]
    m.tube(
        trunk,
        [0.144, 0.149, 0.083, 0.067, 0.054, 0.041, 0.028, 0.014],
        "655349",
        11,
        mat="oak",
        size=(42, 139),
        seam=True,
    )
    # Alternating axils along a crooked leader. Forks shorten near the top.
    for j in range(17):
        t = (j + 0.5) / 17
        s = 2.51 + 4.47 * t
        o = trunk[int(s)] * (1 - s % 1) + trunk[int(s) + 1] * (s % 1)
        theta = a + 2.401 * j + r(-0.45, 0.45)
        length = spread * r(0.62, 1.25) * sin(0.91 + t * 2.18) ** 0.6
        v = xy(theta, length, h * r(0.056, 0.218))
        elbow = o + v * 0.48 + xy(theta + 1.57, r(-0.16, 0.16), -0.13)
        tip = o + v
        m.part("stems")
        m.tube([o, elbow, tip], [0.041 - 0.019 * t, 0.022, 0.006], "614a38", 6)
        for g in range(5):
            az = theta + r(-1.45, 1.45)
            base = elbow + (tip - elbow) * (g / 4)
            q = base + xy(az, r(0.14, 0.39), r(0.043, 0.324))
            m.part("stems")
            m.rod(base, q, [0.014, 0.003], "58402e", 4, caps=False)
            m.part("crown0" + str(index))
            hue = color(
                m.r.choice(["657b43", "708540", "44663f", "7e8b50", "556b38"])
            ) * (0.78 + 0.29 * t)
            for k in range(5):
                d = xy(az + k * 2.4, r(0.143, 0.599), r(-0.24, 0.48))
                foliage(
                    m,
                    q if k else base,
                    unit(d) * r(0.45, 0.785),
                    hue * r(0.76, 1.22),
                    m.r.randrange(6),
                )


def vine(m):
    m.part("grape")
    r = m.r.uniform
    for i, x in enumerate([3.57, 3.97, 6.51, 6.76, 6.9]):
        p = foot(x, LINE - 0.392)
        m.site(p, "grape")
        pts = [p]
        for j in range(1, 22):
            t = j / 21
            q = np.array(
                [
                    x + 0.13 * sin(19 * t + 3 * i) + (0.62 if i < 2 else -0.5) * t**3,
                    LINE - 0.35 + 0.034 * cos(9 * t + j),
                    t * (4.03 if i != 4 else 2.27),
                ]
            )
            pts.append(q)
        m.tube(pts, np.linspace(0.036, 0.009, 22), "5c4933", 6)
        for j, p in enumerate(pts[1:]):
            s = (-1) ** (j + i)
            v = np.array([s * r(0.19, 0.43), -r(0.09, 0.28), r(-0.07, 0.23)])
            q = p + v
            m.rod(p, q, [0.009, 0.003], "686539", 4)
            for k in range(4):
                direction = unit(xy(r(-2.95, -0.14), r(0.16, 0.59), r(-0.41, 0.267)))
                hue = color(
                    m.r.choice(["73973e", "8e9e3e", "586f26", "556d38", "96a336"])
                )
                foliage(m, p + (k / 3) * v, direction * r(0.33, 0.57), hue, 6 + k % 2)


def grow(m, date):
    m.grass_tiles = [0] * 6
    r = m.r.uniform
    m.part("meadow")
    if date in ("mar", "jul"):

        def flat(x, y):
            return np.array([x, y, 0])

        for i in range(380):
            x = r(0.08, 12.93)
            y = r(0.17, 11.84)
            if i % 2:
                x = r(0.068, 0.56) if i % 3 else r(12.5, 12.93)
            if 0.56 < x < 12.48 and 1 < y < 11.33:
                continue
            if y <= 1 and x > 7.8 and date == "jul":
                continue
            p = flat(x, y)
            m.site(p, "volunteer")
            h = r(0.14, 0.77) * (0.37 if date == "jul" else 1)
            grass(flat, m, p, h, i % 4 != 1, True)
            bunch(m, p, 0.62 * h)
        return

    sapling(m, 1, 1.96, 7.32, 4.78, 1.26)
    sapling(m, 2, 9.22, 9.79, 3.87, 1.07)
    sapling(m, 3, 2.42, 2.38, 2.37, 0.67)
    vine(m)
    m.part("meadow")
    for j in range(1750):
        x, y = r(0.104, 12.91), r(0.119, Y - 0.111)
        d = path(x, y)
        if d < r(0.45, 1.21) or abs(y - 5.38) < 1.51 or y < 0.66:
            continue
        if 3.37 < x < 6.97 and abs(y - LINE) < 0.42:
            continue
        p = foot(x, y)
        m.site(p, "clump")
        h = (
            r(0.26, 0.86)
            * (0.83 + 0.29 * sin(1.29 * x + y * 2.21) + 0.15 * cos(3.27 * x - y * 0.68))
            * min(1, 0.57 * d)
        )
        grass(foot, m, p, h, j % 7 == 0, j % 4 == 2, single=j % 5 != 0)
        if j % 3 == 0:
            bunch(m, p, h * 0.71)
        if j % 12 == 0:
            tuft(m, p, h * 0.72, count=8)

    for j, (kind, a, b, dx, dy, count) in enumerate(
        [
            ("lupine", 2.31, 8.24, 1.83, 2.42, 31),
            ("yarrow", 5.02, 8.1, 1.39, 1.42, 23),
            ("poppy", 8.62, 8.49, 2.49, 1.25, 84),
            ("lupine", 11.49, 8.11, 1.02, 2.32, 34),
            ("poppy", 4.33, 2.41, 2.96, 1.26, 102),
            ("lupine", 6.22, 1.12, 2.09, 0.76, 49),
            ("yarrow", 11.88, 2.69, 0.75, 1.85, 21),
            ("yarrow", 1.26, 3.19, 0.99, 1.23, 18),
        ]
    ):
        for i in range(count + 58):
            t = r(-1, 1)
            u = a + t * dx
            v = b + dy * (sin(3.8 * t + j) * 0.36 + r(-0.79, 0.79) * (1 - t * t) ** 0.5)
            if v < 0.76 or v > 11.82 or path(u, v) < 0.88 or 3.9 < v < 6.94:
                continue
            p = foot(u, v)
            if i < count:
                m.part("flowers")
                m.site(p, kind)
                if kind == "poppy":
                    poppy(m, p, i, scale=1.27, ruffled=True)
                else:
                    flower(m, p, kind)
            else:
                m.part("drifts")
                m.site(p, kind)
                a0 = r(0, tau)
                blue = kind == "lupine"
                hue = color(
                    {"lupine": "6c63df", "yarrow": "fff2d5", "poppy": "ff9414"}[kind]
                )
                s = xy(a0, r(0.284, 0.479))
                s[2] = (foot(*(p + s)[:2])[2] - foot(*(p - s)[:2])[2]) * 0.5
                v = xy(
                    a0 + 0.5, r(0.014, 0.26), r(0.55, 0.89) if blue else r(0.42, 0.68)
                )
                p = p - UP * 0.026
                m.chart(
                    [[q - s, q + s] for q in [p, p + 0.49 * v + UP * 0.049, p + v]],
                    [
                        color("455827"),
                        hue * 0.61 + color("364630") * 0.36,
                        hue * r(0.88, 1.33),
                    ],
                    "twig",
                    size=15 if blue else 14,
                )
