"""Coast live oak sprays, nodding bunchgrass and swathes of spring annuals."""

from math import cos, sin, tau
from random import Random

import numpy as np
from grade import INLET, foot
from PIL import Image, ImageDraw
from shared.geometry import UP, color, unit, xy
from shared.plants import bunch, poppy, tuft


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
            for j in range(6):
                sign = (-1) ** j
                a = drift if j == 5 else sign * r(0.27, 0.76)
                p = np.array([0.5, 0.004])
                start = p
                p = p + np.array([drift, 1]) * (j * 0.108 if j < 5 else 0)
                path([start, p], 120, 7)
                for n in range(10 if j < 5 else 16):
                    a += r(-0.18, 0.16) - a * 0.057
                    v = np.array([sin(a), cos(a)])
                    q = p + v * r(0.034, 0.061)
                    path([p, q], 132, 5 if n < 4 else 3)
                    p = q
                    t = a + (-1) ** n * r(0.48, 1.48)
                    rib = np.array([sin(t), cos(t)]) * r(0.063, 0.122)
                    side = rib[::-1] * [-1, 1] * r(0.21, 0.41)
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
        else:
            for j in range(38):
                spread = r(-0.465, 0.465)
                h = r(0.38, 0.95) * (1 - 0.51 * abs(spread))
                bow = r(-0.077, 0.077)
                dots = [
                    np.array(
                        [
                            0.5 + spread * (0.08 + 0.92 * t**1.63) + bow * t * (1 - t),
                            0.006 + h * t + abs(spread) * 1.43 * t * (1 - t),
                        ]
                    )
                    for t in np.linspace(0, 1, 10)
                ]
                for l in range(9):
                    path(
                        dots[l : l + 2],
                        rng.randint(136, 210),
                        max(1, round((10 - l) * r(0.56, 1.19))),
                    )
                if j % 7 == 0:
                    path(dots[-2:], 237, 6)
        page.paste(tile, (i % 4 * 512, i // 4 * 512))
    return page.resize((512, 512), Image.Resampling.LANCZOS)


def fan(m, p, v, s, tint, tile, bend):
    a = p + v * 0.48 + bend
    m.chart(
        [[p - s, p + s], [a - s, a + s], [p + v - s, p + v + s]],
        [tint * 0.63, tint, tint * 1.18],
        "twig",
        size=tile,
    )


def oak(m, x, y, size, phase):
    p = foot(x, y)
    m.site(p, "oak")
    r = m.r.uniform
    wood = color("67594b")

    def fork(base, vec, w, n):
        d = unit(np.cross(vec, UP))
        pts = [
            base,
            base + vec * 0.32 + d * r(-0.15, 0.12) * size,
            base + vec * 0.67 + xy(r(0, tau), 0.09 * size, 0.08 * size),
            base + vec,
        ]
        m.tube(
            pts,
            np.array([1, 0.87, 0.72, 0.44]) * w,
            wood * r(0.74, 1.23),
            n,
            size=(22, 42) if w > 0.1 else (7, 12),
        )
        return pts

    root = fork(p - 0.32 * UP, xy(phase, 0.37, 1.63) * size, 0.241 * size, 10)
    for j in range(6):
        b = j * 1.024
        t = p + xy(b, r(0.52, 0.89) * size)
        m.tube(
            [p + 0.27 * UP, p + xy(b, 0.27, 0.081), foot(*t[:2]) - 0.082 * UP],
            [0.14, 0.135, 0.032],
            wood,
            6,
        )
    m.part("crown" + m.name[-2:])
    for i in range(8):
        a = phase + i * 2.398 + r(-0.24, 0.25)
        length = r(1.42, 2.54) * (1.0 if i < 6 else 0.37)
        height = r(0.57, 1.36) if i < 6 else r(1.86, 2.23)
        # The largest limbs sweep low on the downhill side.
        limb = fork(
            root[2 + i % 2], xy(a, length, height) * size, r(0.078, 0.133) * size, 7
        )
        for j in range(5):
            b = a + r(-1.29, 1.29)
            v = xy(b, r(0.41, 0.96), r(0.21, 1.18)) * size
            branch = fork(limb[2 + j % 2], v, 0.048 * size, 5)
            tint = color(m.r.choice(["637a3e", "576e39", "657b48", "4b633e", "799046"]))
            for k in range(5):
                theta = b + k * 2.4
                base = branch[2 + k % 2]
                tip = base + xy(theta, r(0.22, 0.7), r(-0.25, 0.57)) * size
                elbow = base * 0.49 + tip * 0.51 + xy(b, 0.065, 0.044)
                m.tube(
                    [base, elbow, tip],
                    [0.019, 0.012, 0.004],
                    wood * 1.15,
                    3,
                    caps=False,
                )
                for g in range(5):
                    o = elbow if g == 0 else tip
                    ray = unit(xy(theta + g * 2.17, 1, r(-1.56, 1.45)))
                    span = r(0.385, 0.62) * size**0.36
                    axis = unit(np.cross(ray, xy(r(0, tau), 1, r(-1, 1)))) * span * 0.47
                    fan(
                        m,
                        o,
                        ray * span,
                        axis,
                        tint * r(0.69, 1.18),
                        m.r.randrange(8),
                        UP * 0.037,
                    )


def grass(m, p, h, dry):
    r = m.r.uniform
    tint = color(
        m.r.choice(
            ["a69563", "c0af78", "978959", "b59f6a", "868451"]
            if dry
            else ["7d9244", "828d48", "758845", "708b5b", "a59d4d"]
        )
    )
    a = r(0, tau)
    for j in range(3):
        t = a + 2.1 * j
        v = xy(t + 0.64, h * r(0.05, 0.39), h * r(0.69, 1.19))
        s = xy(t, h * r(0.34, 0.62))
        fan(
            m,
            p - 0.037 * UP,
            v,
            s,
            tint * r(0.78, 1.24),
            8 + m.r.randrange(8),
            xy(t - 0.58, 0.042, 0.026),
        )


def meadow(m, date):
    m.r.seed(453123)
    m.part("keep_01")
    oak(m, 2.48, 9.49, 1.04, 1.7)
    m.part("keep_02")
    oak(m, 8.56, 10.49, 0.67, -0.95)
    m.part("meadow")
    r = m.r.uniform
    spring = date in ("sim", "dec")
    for i in range(842):
        x, y = r(0.16, 12.84), r(4.72, 11.8)
        dist = np.hypot(x - INLET[0], (y - INLET[1]) * 0.84)
        if dist < 1.11 or abs(x - 10.74) < 1.3 and y < 9.21 and y > 6.63:
            continue
        field = (
            0.4 * sin(x * 2.38 + y)
            + 0.36 * sin(y * 3.71 - x * 1.6)
            + 0.24 * cos(6 * y + x)
        )
        if y < 7.47 and x > 1.53 and x < 9.23 and date != "mar":
            continue
        if y < 6.7 and date != "mar" and x < 9.1:
            continue
        if field < r(-0.97, 0.11) or np.hypot(x - 2.48, y - 9.49) < 1.23:
            continue
        p = foot(x, y)
        m.site(p, "clump")
        h = r(0.27, 0.68) * (1 + field * 0.43)
        if date == "jul":
            h *= 0.57
        if date == "mar":
            h *= 1.59
        grass(m, p, h, not spring or i % 7 == 0)
        if i % 4 == 0:
            bunch(m, p, h * 0.72)
    if spring:
        m.part("flowers")
        for x, y in [
            (1.03, 7.65),
            (3.7, 8.19),
            (5.89, 9.58),
            (5.8, 8.1),
            (6.91, 8.31),
            (8.98, 8.01),
            (12.23, 6.28),
            (11.8, 10.23),
            (4.8, 10.78),
            (9.42, 9.38),
        ]:
            for j in range(m.r.randint(9, 24)):
                u, v = x + r(-0.57, 0.57), y + r(-0.31, 0.34)
                if abs(u - 10.74) < 1.25 and v < 9.2:
                    continue
                p = foot(u, v)
                m.site(p, "poppy")
                poppy(m, p, j)
    m.part("margin")
    for i in range(135):
        x, y = r(0.12, 12.88), r(4.21, 4.72)
        if sin(x * 2.7) < r(-1.4, 0.24):
            continue
        p = foot(x, y)
        m.site(p, "fringe")
        bunch(m, p, r(0.083, 0.33) if date != "mar" else r(0.18, 0.61))
    for x, y in [(9.52, 6.7), (12.01, 7.39), (11.59, 5.62)]:
        for j in range(4):
            p = foot(x + r(-0.17, 0.19), y + r(-0.21, 0.14))
            m.site(p, "rush")
            tuft(m, p, r(0.28, 0.58), "rush", 8)
