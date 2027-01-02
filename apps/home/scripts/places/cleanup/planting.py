"""Three staked saplings and a grape on the last bay, over a seeded meadow."""

from math import cos, sin, tau

import numpy as np
from grade import LINE, NURSERY, foot, path
from PIL import Image, ImageDraw
from shared.geometry import UP, Y, color, unit, xy
from shared.meadow import fan, flower, grass
from shared.meadow import silhouettes as meadow_masks
from shared.plants import bunch, poppy, tuft
from shared.sprigs import silhouettes as stream_masks


def silhouettes():
    page = meadow_masks()
    other = stream_masks()
    # Reserve masks 3,4 for the triangular cottonwood blades and 5 for
    # the grey-green, narrow leaves of the young willow.
    for i, j in [(3, 8), (4, 11), (5, 2)]:
        x, y = j % 4 * 128, j // 4 * 128
        page.paste(other.crop((x, y, x + 128, y + 128)), (i % 4 * 128, i // 4 * 128))
    # Small, overlapping petals on curved branching stems at a distance.
    # Use the clumps only in the full view. The close plants have real cups.
    rng = np.random.default_rng(3004)
    tile = Image.new("L", (512, 512))
    pen = ImageDraw.Draw(tile)
    for j in range(21):
        x, y = rng.uniform(33, 478), rng.uniform(253, 474)
        pen.line(
            [(rng.uniform(176, 322), 0), (0.62 * x + 94, y * 0.52), (x, y)], 125, 4
        )
        size = rng.uniform(11, 19)
        for k in range(4):
            a = tau * k / 4 + j
            u = x + size * 0.61 * cos(a)
            v = y + size * 0.46 * sin(a)
            pen.ellipse(
                (u - size * 0.65, v - size * 0.59, u + size * 0.65, v + size * 0.59),
                int(rng.integers(171, 244)),
            )
        pen.ellipse((x - 3, y - 3, x + 3, y + 3), 126)
    page.paste(tile.resize((128, 128), Image.Resampling.LANCZOS), (256, 384))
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
    if tile in (6, 7):
        # The runner fans out along the face rather than into the opening.
        # Stay in a shallow plane outside the mortar and the pier steps.
        v[1] = 0.108 * v[1] - 0.013
        w = unit(np.cross(v, [0, 1, 0])) * 0.46 * np.linalg.norm(v)
        # Keep each cut-out completely on its own side of the jambs.
        # Both the blade and the twig must stay inside that half-plane.
        width = abs(w[0]) + max(0, v[0] if p[0] < 5 else -v[0])
        reach = 4.33 - p[0] if p[0] < 5 else p[0] - 6.01
        factor = min(1, max(0.01, reach) / max(0.001, width))
        w[0] *= factor
        v[0] *= factor
    fan(m, p, v, w, c, tile, UP * m.r.uniform(0.018, 0.077))


def sapling(m, index, x, y, h, spread):
    r = m.r.uniform
    p = foot(x, y)
    m.part("stems")
    m.site(p, ("oak", "cottonwood", "willow")[index - 1])
    a = r(0, tau)
    trunk = [
        p
        + xy(
            a + (0.45 if index == 1 else 0.16) * t,
            (0.022 if index == 1 else 0.012) * t,
            s * h,
        )
        + xy(t * 2, 0.021 if t > 1 else 0)
        for t, s in enumerate([-0.041, 0.0, 0.17, 0.34, 0.52, 0.67, 0.8, 0.92])
    ]
    m.tube(
        trunk,
        np.array([0.144, 0.149, 0.083, 0.067, 0.054, 0.041, 0.028, 0.014])
        * [0.366, 0.307, 0.256][index - 1],
        "655349",
        11,
        mat="oak",
        size=(28, 108),
        seam=True,
    )
    # Keep a clear central leader above the lateral shoots.
    apex = trunk[-1] + xy(a, 0.041, 0.163 * h)
    m.rod(trunk[-1], apex, [0.006, 0.002], "67573b", 5)
    m.part("crown0" + str(index))
    for j in range(4):
        base = trunk[-1] + (apex - trunk[-1]) * 0.245 * j
        foliage(
            m, base, xy(2.39 * j, 0.085, 0.167), color("97aa53"), [1, 4, 5][index - 1]
        )
    m.part("stems")
    # Round nursery posts with a broad flexible tie around the sapling.
    theta = 2.31 + 2.7 * index
    for sign in [-1, 1]:
        stake = foot(*(p + xy(theta, 0.361 * sign))[:2])
        m.site(stake, "stake")
        height = 0.63 * h + 0.026 * sign
        m.tube(
            [stake + z * UP for z in [-0.036, 0.033, height - 0.021, height]],
            [0.034, 0.034, 0.031, 0.027],
            [color(c) for c in ["433323", "91704a", "b28351", "c2a476"]],
            9,
            mat="wood",
            size=(28, 108),
            seam=True,
        )
        fixed = stake + 0.58 * h * UP
        collar = trunk[4] * 0.6 + trunk[5] * 0.4
        perp = xy(theta + 1.57)
        for j in (-1, 1):
            wrap = [
                collar + perp * 0.018 * j,
                fixed * 0.44 + collar * 0.56 + perp * 0.008 * j - 0.039 * UP,
                fixed + perp * 0.031 * j,
            ]
            m.chart([[q - 0.019 * UP, q + 0.019 * UP] for q in wrap], "455447", "paint")
        m.rod(fixed - 0.022 * UP, fixed + 0.022 * UP, 0.036, "3c4b43", 9)
    # Alternating axils along a crooked leader. Forks shorten near the top.
    shoots = [12, 13, 10][index - 1]
    phase = 0
    for j in range(shoots):
        t = (j + 0.5) / shoots
        s = 3.89 + 2.81 * t if index == 3 else 3.99 + 2.55 * t
        o = trunk[int(s)] * (1 - s % 1) + trunk[int(s) + 1] * (s % 1)
        theta = a + 2.401 * j + r(-0.45, 0.45)
        # Short internodes high on the leader. Leave sky between the
        # windward shoots, with a low spreading fork on the oak.
        crown = [1.43 - 0.72 * t, 1.22 - 1.05 * t, 0.83 + 0.41 * sin(t * 5 + 0.3)][
            index - 1
        ]
        length = spread * crown * r(0.53, 1.36) * (0.88 + 0.25 * sin(3 * theta + 0.8))
        if j % 4 == 1:
            length *= 0.48
        v = xy(
            theta, length, h * r(0.035, 0.149) if index == 1 else h * r(0.072, 0.188)
        )
        if index == 3:
            v += xy(a, 0.127, 0.013 - 0.18 * abs(sin(theta)))
        elbow = o + v * 0.48 + xy(theta + 1.57, r(-0.075, 0.075), -0.063)
        tip = o + v
        m.part("stems")
        m.tube([o, elbow, tip], [0.016 - 0.008 * t, 0.009, 0.003], "614a38", 6)
        for g in range(5):
            az = theta + r(-1.45, 1.45)
            base = elbow + (tip - elbow) * (g / 4)
            q = base + xy(az, r(0.087, 0.218), r(0.021, 0.172))
            m.part("stems")
            m.rod(base, q, [0.006, 0.002], "58402e", 4, caps=False)
            m.part("crown0" + str(index))
            hue = color(
                m.r.choice(
                    [
                        ["738846", "8e9d56", "5e783f", "7a904b", "5c763f"],
                        ["8eab4d", "83a650", "779844", "639449", "9eb65e"],
                        ["6c8e67", "719578", "79986a", "8baa82", "5e7958"],
                    ][index - 1]
                )
            ) * (0.79 + 0.26 * t)
            for k in range([6, 5, 4][index - 1]):
                phase += 1
                d = xy(az + k * 2.4, r(0.143, 0.599), r(-0.24, 0.48))
                size = 1 if (g + 3 * j) % 5 else 0.39
                foliage(
                    m,
                    q if k else base,
                    unit(d) * size * r(0.219, 0.379)
                    if index == 1
                    else unit(d) * size * r(0.236, 0.409),
                    hue * r(0.76, 1.22),
                    [phase % 3, 3 + phase % 2, 5][index - 1],
                )


def vine(m):
    m.part("grape")
    r = m.r.uniform
    for i, x in enumerate([3.68, 4.01, 6.36, 6.57, 6.71]):
        p = foot(x, LINE - 0.392)
        m.site(p, "grape")
        pts = [p]
        for j in range(1, 22):
            t = j / 21
            q = np.array(
                [
                    x
                    + 0.13 * sin(19 * t + 3 * i)
                    + (0.126 if i < 2 else -0.107) * t**3,
                    LINE - 0.248 - 0.009 * cos(9 * t + j),
                    t * [2.68, 2.14, 1.89, 1.23, 1.08][i],
                ]
            )
            pts.append(q)
        m.tube(pts, np.linspace(0.036, 0.009, 22), "5c4933", 6)
        for j, p in enumerate(pts[1:]):
            if j % 3 == 0:
                # Tendrils hooked into the mortar beds.
                m.tube(
                    [p, p + [0.041, 0.046, 0.024], p + [0.026, 0.109, 0.019]],
                    [0.005, 0.004, 0.002],
                    "755535",
                    4,
                )

            if j < 3 + i % 3:
                continue
            s = (-1) ** (j + i)
            v = np.array([s * r(0.09, 0.29), -r(0.042, 0.098), r(-0.07, 0.23)])
            v[0] = (
                np.clip(p[0] + v[0], 3.41 if i < 2 else 6.09, 4.24 if i < 2 else 6.96)
                - p[0]
            )
            q = p + v
            m.rod(p, q, [0.009, 0.003], "686539", 4)
            for k in range(4):
                direction = unit(xy(r(-2.95, -0.14), r(0.16, 0.59), r(-0.41, 0.267)))
                hue = color(
                    m.r.choice(
                        ["5a8237", "7c943b", "445d2a", "355b31", "8a9b32", "72452e"]
                    )
                )
                foliage(
                    m,
                    p + (k / 3) * v,
                    direction * r(0.18, 0.484),
                    hue * (0.57 + 0.19 * k),
                    6 + k % 2,
                )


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

    for j, tree in enumerate(NURSERY, 1):
        sapling(m, j, *tree)

    def mulched(x, y):
        return any((x - a) ** 2 + (y - b) ** 2 < 0.53**2 for a, b, *_ in NURSERY)

    vine(m)
    m.part("meadow")
    for j in range(1600):
        x, y = r(0.104, 12.91), r(0.119, Y - 0.111)
        d = path(x, y)
        if d < r(0.45, 1.21) or abs(y - 5.38) < 1.51 or y < 0.66:
            continue
        if mulched(x, y) or (3.37 < x < 6.97 and abs(y - LINE) < 0.42):
            continue
        p = foot(x, y)
        m.site(p, "clump")
        h = (
            r(0.47, 1.19)
            * (0.83 + 0.29 * sin(1.29 * x + y * 2.21) + 0.15 * cos(3.27 * x - y * 0.68))
            * min(1, 0.84 * d)
        )
        grass(foot, m, p, h, j % 7 == 0, j % 4 == 2, single=j % 5 != 0)
        if j % 2 == 0:
            bunch(m, p, h * 0.71)
        if j % 7 == 0:
            tuft(m, p, h * 0.72, count=8)

    # Needlegrass and deer grass on both sides of a narrow, curving walk.
    # Some seed heads clear the flowers. Keep the horizontal street level.
    m.part("margin")
    for i in range(850):
        x = r(0.16, 12.84)
        y = r(3.16, 7.53) if i < 524 else r(0.58, 11.68)
        d = path(x, y)
        if (
            d < r(0.38, 0.83)
            or (6.32 < x < 10.67 and 3.88 < y < 6.78)
            or (abs(y - 5.38) < 1.52 and (x < 3.57 or 4.19 < x < 5.36 and y > 5.89))
        ):
            continue
        if mulched(x, y) or (3.36 < x < 7.09 and abs(y - LINE) < 0.5):
            continue
        p = foot(x, y)
        m.site(p, "bunch")
        h = r(0.18, 0.78) * min(1, 0.67 * d) * (0.89 + 0.31 * sin(3.1 * x + 1.75 * y))
        if 3.77 < y < 6.97:
            h *= 0.42
        bunch(m, p, h)
        if i % 3 == 0:
            tuft(m, p, h, count=7)
    for x, y in [
        (1.43, 3.72),
        (3.61, 3.21),
        (4.86, 1.23),
        (7.76, 1.64),
        (8.5, 3.44),
        (10.88, 1.41),
        (12.18, 6.76),
        (7.15, 7.68),
        (5.52, 7.89),
        (3.13, 7.57),
        (1.12, 9.14),
        (11.35, 10.19),
        (0.41, 5.89),
    ]:
        p = foot(x, y)
        m.site(p, "deer grass")
        h = r(0.54, 0.91)
        tuft(m, p, h, count=46)
        for j in range(13):
            a = j * 2.4 + x
            q = p + xy(a, r(0.12, 0.51), h * r(0.67, 1.19))
            tip = q + xy(a, r(0.034, 0.213), r(0.11, 0.27))
            bend = xy(a, -0.046, 0.027)
            m.tube(
                [p - 0.018 * UP, 0.45 * p + 0.55 * q + bend, q],
                [0.0038, 0.003, 0.0024],
                "79783e",
                3,
                mat="leaf",
                caps=False,
            )
            # The panicle bends away from the culm. Break its outline
            # into shorter lateral clusters instead of a single cone.
            tint = color(m.r.choice(["a4945c", "c1b582", "92864b", "b9a575", "908557"]))
            m.tube(
                [q, (q + tip) * 0.5 + bend * 0.37, tip],
                [0.005, 0.006, 0.001],
                tint,
                3,
                mat="leaf",
                caps=False,
            )
            for t in range(5):
                root = q + (tip - q) * (0.166 * t) + 0.37 * bend * sin(0.166 * t * 3.14)
                v = (tip - q) * 0.31 + xy(a + t * 2.39, 0.033 - 0.004 * t)
                m.rod(
                    root,
                    root + v,
                    [0.0047, 0.001],
                    tint * (1.2 - 0.068 * t),
                    3,
                    mat="leaf",
                    caps=False,
                )
    for x in [0.75, 1.59, 3.31, 5.13, 6.65, 8.53, 11.75, 12.49]:
        for i in range(10):
            p = foot(x + r(-0.18, 0.16), r(0.53, 0.84))
            m.site(p, "seam")
            bunch(m, p, r(0.087, 0.291))
    for j, (kind, a, b, dx, dy, count, wide) in enumerate(
        [
            ("lupine", 2.14, 8.15, 1.78, 1.86, 43, 79),
            ("clarkia", 4.76, 7.51, 2.46, 1.16, 84, 55),
            ("poppy", 8.69, 8.43, 2.63, 1.58, 103, 58),
            ("lupine", 11.39, 8.11, 1.19, 2.77, 31, 46),
            ("tidy", 4.39, 2.74, 3.27, 1.27, 91, 57),
            ("clarkia", 6.05, 1.64, 2.64, 0.94, 92, 70),
            ("lupine", 2.69, 1.42, 2.21, 0.71, 36, 69),
            ("tidy", 11.86, 2.69, 0.88, 2.24, 58, 43),
            ("lupine", 8.29, 3.29, 1.57, 0.67, 24, 41),
        ]
    ):
        for i in range(count + wide):
            t = r(-1, 1)
            u = a + t * dx
            v = b + dy * (
                sin(4.17 * t + j) * 0.41 + r(-0.84, 0.81) * (1 - t * t) ** 0.5
            )
            if (
                mulched(u, v)
                or v < 0.74
                or v > 11.81
                or path(u, v) < 0.79
                or 3.85 < v < 6.91
            ):
                continue
            v += 0.14 * sin(7 * u + 1.2 * j) * cos(4 * v)
            p = foot(u, v)
            if i < count:
                m.part("flowers")
                m.site(p, kind)
                if kind == "poppy":
                    poppy(m, p, i, scale=1.26, ruffled=True)
                elif kind == "lupine":
                    flower(m, p, kind)
                else:
                    annual(m, p, kind)
            else:
                m.part("drifts")
                m.site(p, kind)
                a0 = r(0, tau)
                blue = kind == "lupine"
                hue = color(
                    {
                        "lupine": "6c63df",
                        "tidy": "fff097",
                        "clarkia": "f278ae",
                        "poppy": "ff9414",
                    }[kind]
                )
                s = xy(a0, r(0.325, 0.522))
                s[2] = (foot(*(p + s)[:2])[2] - foot(*(p - s)[:2])[2]) * 0.5
                v = xy(
                    a0 + 0.5, r(0.014, 0.26), r(0.68, 1.04) if blue else r(0.591, 0.983)
                )
                p = p - UP * 0.026
                m.chart(
                    [[q - s, q + s] for q in [p, p + 0.49 * v + UP * 0.049, p + v]],
                    [
                        color("455827"),
                        hue * 0.79 + color("364630") * 0.24,
                        hue
                        * r(0.92, 1.34)
                        * [1, 0.96 + 0.12 * sin(a0 * 9), 1 + 0.094 * cos(a0 * 7)],
                    ],
                    "twig",
                    size=15 if blue else 14,
                )

    # A short sward gives way to the mown metre around the curve.
    # Keep the sampling apron and the two extra supply footprints clear.
    m.part("margin")
    for i in range(822):
        x, y = r(0.24, 12.75), r(3.39, 7.06)
        dist = min(path(x, y), np.hypot((x - 8.19) * 0.73, y - 5.72) - 0.86)
        if dist < r(0.392, 0.69) or mulched(x, y) or max(m.grass_tiles) >= 306:
            continue
        if (6.46 < x < 10 and 4.66 < y < 6.88) or (
            date == "sim"
            and (
                (3.96 < x < 5.51 and y > 5.77) or (0.86 < x < 1.82 and 4.14 < y < 5.07)
            )
        ):
            continue
        p = foot(x, y)
        m.site(p, "verge")
        height = r(0.21, 0.61) * min(1, dist * 0.84)
        if 3.77 < y < 6.97:
            height *= (1.28 if x < 6 or x > 10.7 else 0.72) if date != "sim" else 0.35
        grass(foot, m, p, height, i % 9 == 0, i % 4 == 0, single=i % 4 != 1)
    # Tilt and taper the brightest straw highlights.
    for start, n, k, mat, shape in m.charts:
        if mat == "leaf" and k == 2 and n == 4:
            for j in range(4):
                a = start + 2 * j
                mid = (m.verts[a] + m.verts[a + 1]) * 0.5
                for v in (a, a + 1):
                    m.verts[v] = mid + (m.verts[v] - mid) * (0.96 - 0.083 * j)
                    m.colors[v] = m.colors[v] * (0.91 + 0.083 * sin(start * 0.38))
    # Sun on the upper leaves and grasses. Keep the darker bases and
    # shaded stems. The evening uses the same albedo under its own light.
    for start, n, k, mat, _ in m.charts:
        if mat in ("leaf", "twig"):
            for j in range(start, start + n * k):
                t = ((j - start) // k) / max(1, n - 1)
                m.colors[j] = m.colors[j] * (1 + t * np.array([0.143, 0.124, 0.08]))


def annual(m, p, kind):
    # Farewell-to-spring has four pink fans with a crimson eye. Tidy tips
    # has eight rays, each yellow at the disk and white at its outside edge.
    r = m.r.uniform
    clarkia = kind == "clarkia"
    h = r(0.275, 0.77)
    a = r(0, tau)
    top = p + xy(a, r(0.037, 0.238), h)
    m.rod(p - 0.021 * UP, top, 0.0046, "657446", 3, caps=False, mat="leaf")
    for i in [1, 2, 3]:
        b = i * 2.4 + a
        m.leaf(
            p + (top - p) * (0.166 * i),
            xy(b, r(0.068, 0.149), r(0.033, 0.137)),
            0.012,
            color("66864a"),
            UP * 0.024,
            xy(b + 1.57),
        )
    count = 4 if clarkia else 8
    tint = color(
        m.r.choice(["dd6993", "ea93ae", "eeadbb", "cf6482", "e88dba"])
        if clarkia
        else "f0ba3d"
    )
    lean = 0.47 * sin(3 * a + 7 * h)
    opening = 0.83 + 0.29 * cos(a * 3 + h)
    for j in range(count):
        b = tau * j / count + a + 0.112 * sin(j * 3.12 + a)
        end = r(0.033, 0.058) * opening
        tilt = r(0.48, 0.94) if clarkia else r(-0.09, 0.38)
        rings = []
        for distance, w in [(0.09, 0.31), (0.64, 0.8), (1, 0.72)]:
            rings.append(
                [
                    top
                    + xy(
                        b + t * w * 4 / count,
                        distance * end * (1 - 0.08 * t * t),
                        end
                        * distance
                        * (
                            tilt
                            + lean * cos(b - a)
                            + 0.125 * t * t
                            + 0.063 * sin(5 * b + t)
                        ),
                    )
                    for t in [-1, 0, 1]
                ]
            )
        hues = (
            [color("a13251"), tint * 0.94, tint * 1.24]
            if clarkia
            else [tint * 0.82, tint, color("fffadb")]
        )
        m.chart(rings, hues, "leaf")
    m.ball(top + 0.007 * UP, [0.011, 0.011, 0.008], "c08025", 5, 3, mat="leaf")
    if clarkia:
        for j in range(4):
            m.rod(
                top,
                top + xy(a + j * 1.57, 0.008, 0.021 + 0.009 * sin(j + a)),
                [0.002, 0.0027],
                "ecba75",
                3,
                caps=False,
                mat="leaf",
            )
        q = p * 0.28 + top * 0.72
        bud = q + xy(a + 1.89, 0.081, 0.127)
        m.rod(q, bud, 0.0028, "667041", 3, caps=False, mat="leaf")
        m.tube(
            [bud, bud + UP * 0.017, bud + UP * 0.037],
            [0.006, 0.012, 0.003],
            [color("6e804b"), tint * 0.62, tint],
            5,
            mat="leaf",
            caps=False,
        )
