"""Grass and wildflower masks and geometry for California meadows."""

from math import cos, sin, tau
from random import Random

import numpy as np
from PIL import Image, ImageDraw

from .geometry import UP, color, xy


def silhouettes():
    rng = Random(832)
    r = rng.uniform
    page = Image.new("L", (2048, 2048))
    for i in range(16):
        tile = Image.new("L", (512, 512))
        pen = ImageDraw.Draw(tile)

        def path(points, value, width, pen=pen):
            pen.line([tuple(p * 512) for p in points], fill=value, width=width)

        if i < 8:
            # Lateral spurs with cupped, alternate 3-6 cm leaves.
            drift = r(-0.08, 0.08)
            for j in range(7):
                sign = (-1) ** j
                a = drift if j == 5 else sign * r(0.27, 0.76)
                p = np.array([0.5, 0.004])
                start = p
                p = p + np.array([drift, 1]) * (j * 0.093 if j < 5 else 0)
                path([start, p], 120, 7)
                for n in range(10 if j < 5 else 16):
                    a += r(-0.18, 0.16) - a * 0.057
                    v = np.array([sin(a), cos(a)])
                    q = p + v * r(0.032, 0.052)
                    path([p, q], 132, 5 if n < 4 else 3)
                    p = q
                    t = a + (-1) ** n * r(0.48, 1.48)
                    rib = np.array([sin(t), cos(t)]) * r(0.048, 0.104)
                    side = rib[::-1] * [-1, 1] * r(0.224, 0.381)
                    base = p + 0.09 * rib
                    path([p, base], 141, 2)
                    val = rng.randint(132, 212)
                    for d in [-1, 1]:
                        edge = [
                            base
                            + rib * s
                            + d
                            * side
                            * sin(s * 3.14) ** 0.57
                            * (1 + 0.055 * sin(s * 37))
                            for s in np.linspace(0, 1, 19)
                        ]
                        pen.polygon([tuple(v * 512) for v in edge], fill=val + 18 * d)
                    path([base, base + rib], val + 33, 2)
        elif i >= 14:
            # Neighbouring stems in the lower layer. The same drifts also
            # contain individually modelled flowers with cupped petals.
            extra = Random(439 + i)
            for j in range(11 if i == 14 else 7):
                u = extra.uniform(0.076, 0.91)
                h = extra.uniform(0.55, 0.91)
                start = np.array([0.42 + 0.16 * extra.random(), 0.01])
                top = np.array([u, h])
                mid = (
                    0.66 * start
                    + 0.34 * top
                    + np.array([extra.uniform(-0.07, 0.06), 0])
                )
                path([start, mid, top], 134, 5)
                if i == 14:
                    for b in range(4):
                        dx = extra.uniform(-0.039, 0.039)
                        v = extra.uniform(0.023, 0.062)
                        left = (u + dx - 0.034) * 512
                        pen.ellipse(
                            (left, (h - 0.018) * 512, left + 36, (h + v) * 512),
                            fill=extra.randint(157, 228),
                        )
                else:
                    # Spaced blue whorls and smaller buds at the spire.
                    bend = extra.uniform(-0.076, 0.076)
                    length = extra.uniform(0.203, 0.31)
                    for b in range(9):
                        t = b / 9
                        stem = top + np.array([bend * t * t, (t - 1) * length])
                        for side in (-1, 1):
                            w = extra.uniform(8, 15) * (1 - 0.58 * t)
                            x, y = stem * 512
                            a = extra.uniform(-3, 4)
                            pen.polygon(
                                [
                                    (x, y - 4),
                                    (x + w * side, y + a - 6),
                                    (x + 1.55 * w * side, y + 9 + a),
                                    (x + 7 * side, y + 8 + a),
                                    (x, y + 3),
                                ],
                                fill=extra.randint(143, 233),
                            )
                    path(
                        [
                            top - [0, length],
                            top + [bend * 0.4, -0.48 * length],
                            top + [bend, 0],
                        ],
                        147,
                        4,
                    )
        else:
            # An irregular patch of several separate crowns seen edge-on.
            # Tall oats carry most of their mass low on the culm.
            oat = i >= 11
            clumps = [(r(0.13, 0.87), r(0.31, 0.92)) for _ in range(6)]
            for j in range(32 if oat else 31):
                root, size = clumps[j % len(clumps)]
                reach = 0.59 if oat else 1
                spread = min(0.96 - root, max(0.04 - root, r(-0.32, 0.41)))
                h = r(0.43, 1.06) * reach * size * (1 - 0.84 * abs(spread))
                bow = r(-0.077, 0.077)
                dots = [
                    np.array(
                        [
                            root + spread * (0.08 + 0.92 * t**1.63) + bow * t * (1 - t),
                            0.006 + h * t + abs(spread) * 1.32 * t * (1 - t),
                        ]
                    )
                    for t in np.linspace(0, 1, 10)
                ]
                for l in range(9):
                    path(
                        dots[l : l + 2],
                        rng.randint(131, 183),
                        max(1, round((10 - l) * r(0.43, 0.81))),
                    )
                if j % 13 == 0:
                    path(dots[-2:], 211, 8)
            # Slender culms run into the panicle. Draw the seed branches
            # from points on that same curve so they cannot detach at a bend.
            for j in range(9 if oat else 3):
                base_x = clumps[j % 6][0]
                direction = min(0.83 - base_x, max(0.16 - base_x, r(-0.19, 0.26)))
                height = r(0.58, 0.99) if oat else r(0.49, 0.94)
                bend = r(-0.105, 0.097)

                def point(
                    t, base_x=base_x, direction=direction, height=height, bend=bend
                ):
                    return np.array(
                        [
                            base_x + direction * t + bend * t * t,
                            0.006 + height * t - 0.097 * t**3,
                        ]
                    )

                for v in range(11):
                    path(
                        [point(v / 11), point((v + 1) / 11)],
                        rng.randint(153, 186),
                        4 if v > 6 else 6,
                    )
                for k in range(rng.randint(3, 7)):
                    t = 1 - r(0.027, 0.061) * k
                    v = point(t)
                    sign = -1 if k % 2 else 1
                    base = v + np.array([sign * r(0.012, 0.057), r(0.017, 0.048)])
                    end = base + np.array(
                        [
                            r(0.004, 0.024) * sign,
                            r(-0.075, -0.027) if i >= 11 else r(0.013, 0.047),
                        ]
                    )
                    path([v, base], 156, 3)
                    path([base, end], rng.randint(155, 204), rng.randint(3, 6))
                    path([end, end + 0.45 * (end - base)], 164, 2)
        page.paste(tile, (i % 4 * 512, i // 4 * 512))
    # Taper the tips back from the boundary of the UV tile so the sky
    # sees a cluster of leaves instead of the square edge of a spray.
    data = np.asarray(page.resize((512, 512), Image.Resampling.LANCZOS)).astype(float)
    v, u = np.indices((256, 512))
    edge = np.hypot((u % 128 - 64) / 63, (v % 128 - 56) / 71)
    data[:256] *= np.clip((1.015 - edge + 0.054 * np.sin(u * 2 + v * 0.3)) * 12, 0, 1)
    return Image.fromarray(np.uint8(data))


def fan(m, p, v, s, tint, tile, bend):
    a = p + v * 0.48 + bend
    m.chart(
        [[p - s, p + s], [a - s, a + s], [p + v - s, p + v + s]],
        [tint * 0.63, tint, tint * 1.18],
        "twig",
        size=tile,
    )


def grass(foot, m, p, h, dry, oat=False, single=False):
    r = m.r.uniform
    tint = color(
        m.r.choice(
            ["d1bb75", "ccbb84", "ada270", "d3b67d", "a6a064"]
            if dry
            else ["7d9244", "828d48", "758845", "708b5b", "a59d4d"]
        )
    )
    a = r(0, tau)
    for j in range(2):
        t = a + 1.68 * j
        lean = sin(p[0] * 2.3 - p[1]) * 0.18 + 0.16
        wind = 0.9 * sin(p[1] * 2.3 + p[0]) + 0.64 * cos(p[0] * 4.1)
        v = xy(t + 0.64, h * r(0.068, 0.41), h * r(0.69, 1.19))
        v += xy(wind, h * lean)
        s = xy(t, h * r(0.24, 0.43))
        s[2] = (foot(*(p + s)[:2])[2] - foot(*(p - s)[:2])[2]) * 0.5
        rgb = tint * r(0.82, 1.24)
        tile = (3 if oat else 0) + m.r.randrange(4) % 3
        if single and j:
            break
        # Share the six masks evenly so each blade group has a unique scan
        # address, retaining two columns for compound flower heads.
        counts = m.grass_tiles
        if counts[tile] > min(counts) + 9:
            tile = counts.index(min(counts))
        counts[tile] += 1
        fan(
            m,
            p - 0.037 * UP,
            v,
            s,
            rgb,
            8 + tile,
            xy(t - 0.58, h * 0.042, h * 0.061),
        )


def flower(m, p, kind):
    r = m.r.uniform
    h = (
        r(0.32, 0.76) * (0.61 if p[1] < 4.3 else 1)
        if kind != "mustard"
        else r(0.74, 1.28)
    )
    a = r(0, tau)
    tip = p + xy(a, h * r(0.057, 0.51), h)
    m.rod(p - 0.023 * UP, tip, 0.005, "748648", 3, mat="leaf", caps=False)
    if kind == "lupine":
        # Blue whorls with pale standards, above palmately divided leaves.
        tint = color(m.r.choice(["605899", "7066bf", "747bcb", "544897", "595ba5"]))
        # Open florets lower down, buds tight to the rachis at the top.
        v = xy(a + 0.38, h * r(0.017, 0.22), h * r(0.28, 0.51))
        m.rod(tip, tip + v, [0.006, 0.002], "969880", 3, mat="leaf", caps=False)
        turns = m.r.randrange(5, 8)
        for j in range(turns):
            t = j / turns
            origin = tip + t * v
            hue = tint * (1.11 + 0.56 * t)
            size = r(0.045, 0.067) * (1 - 0.66 * t * t)
            # Flat-topped standards, with deep gaps between whorls.
            angles = [a + j * 1.47 + i * 1.59 for i in range(4)]
            first = len(m.verts)
            m.spray(
                [origin] * 4,
                [
                    xy(theta, size * r(0.68, 1.16), size * r(0.23, 1.08))
                    for theta in angles
                ],
                [
                    xy(theta + 1.57, 0.39 * size, 0.008 * sin(theta * 2))
                    for theta in angles
                ],
                [
                    hue * r(0.69, 1.46) if i else 0.65 * hue + 0.35 * color("ece9f8")
                    for i in range(4)
                ],
            )
            # The upper standard opens behind the lateral wings. Shade the
            # throat separately, with a scalloped edge towards the tip.
            for i, theta in enumerate(angles):
                a0 = first + 4 * i
                offset = m.verts[a0 + 3] - origin
                lift = (0.16 + 0.21 * sin(theta * 4)) * offset - UP * 0.012
                m.verts[a0 + 1] += lift + UP * 0.008
                m.verts[a0 + 2] += lift - UP * 0.003
                m.verts[a0 + 3] += UP * (0.016 + 0.01 * cos(theta))
                m.colors[a0 + 1] *= 1.16
                m.colors[a0 + 2] *= 0.79
        for t in [0.26, 0.47]:
            petiole = p + (tip - p) * t
            m.spray(
                [petiole] * 7,
                [xy(b + a, r(0.074, 0.171), r(-0.043, 0.074)) for b in range(7)],
                [xy(b + a + 1.57, r(0.011, 0.026)) for b in range(7)],
                [color("577b55") * r(0.82, 1.39) for _ in range(7)],
            )
    else:
        for j in range(4):
            v = tip + xy(a + 1.83 * j, 0.064 if j else 0.006, r(-0.012, 0.019))
            if kind == "mustard":
                v += xy(a + 1.83 * j, 0.12, -0.087 * j)
            m.rod(
                tip - (0.094 if kind == "yarrow" else 0.17 + j * 0.094) * (tip - p) / h,
                v,
                0.004,
                "76844a",
                3,
                caps=False,
                mat="leaf",
            )
            m.ball(
                v,
                [0.024, 0.019, 0.012] if kind == "yarrow" else [0.038, 0.04, 0.024],
                m.r.choice(["dbc991", "d6be89"]) if kind == "yarrow" else "f5d74d",
                5,
                3,
                mat="leaf",
                rough=0.3,
            )
            if kind == "yarrow":
                # Scatter ivory rays around separate warm disks.
                petals = [a + t * 1.28 for t in range(5)]
                m.spray(
                    [v] * 5,
                    [
                        xy(
                            t,
                            0.036 + 0.009 * sin(4 * t + j),
                            0.012 + 0.009 * cos(7 * t),
                        )
                        for t in petals
                    ],
                    [xy(t + 1.57, 0.016, 0.003 * sin(t * 7)) for t in petals],
                    [color("ebe3c7") * (0.88 + 0.12 * cos(2 * t + j)) for t in petals],
                )
