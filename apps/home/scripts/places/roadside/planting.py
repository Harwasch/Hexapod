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
            for j in range(7):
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
                    rib = np.array([sin(t), cos(t)]) * r(0.052, 0.112)
                    side = rib[::-1] * [-1, 1] * r(0.267, 0.416)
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
            for j in range(23):
                spread = r(-0.465, 0.465)
                h = r(0.16, 0.78) * (1 - 0.92 * abs(spread))
                bow = r(-0.077, 0.077)
                dots = [
                    np.array(
                        [
                            0.5 + spread * (0.29 + 0.71 * t**1.34) + bow * t * (1 - t),
                            0.006 + h * t + abs(spread) * 1.76 * t * (1 - t),
                        ]
                    )
                    for t in np.linspace(0, 1, 10)
                ]
                for l in range(9):
                    path(
                        dots[l : l + 2],
                        rng.randint(136, 210),
                        max(1, round((10 - l) * r(0.35, 0.67))),
                    )
                if j % 13 == 0:
                    path(dots[-2:], 211, 4)
            # Fine, divergent awns above the tuft. Later tiles have drooping oat panicles.
            for sign in [-1, 1]:
                a = np.array([0.5, 0.012])
                b = np.array([r(0.26, 0.74), r(0.68, 0.94)])
                bend = np.array([0.08 * sign, 0.018])
                path([a, 0.5 * (a + b) - bend, b], 178, 3)
                for j in range(5):
                    v = b + 0.043 * j * (0.5 * (a - b) - bend)
                    w = v + np.array(
                        [(-1) ** j * r(0.012, 0.066), 0.035 if i < 12 else -0.011]
                    )
                    path([v, w], 211, 2)
                    path([w, w + [0.013 * sign, 0.056 if i < 12 else -0.054]], 234, 5)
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
        pts = [base]
        # Heavy spreading limbs sag before the new growth turns up.
        arc = unit(vec + UP * 0.12)
        mid = r(-0.32, 0.27) * size
        for j in range(1, 6):
            t = j / 5
            bend = sin(t * 3.14)
            dip = 0.38 if w > 0.06 and arc[2] < 0.88 else 0.09
            pts.append(
                base
                + t * vec
                + bend
                * (
                    d * (mid + 0.083 * sin(j * 2.7 + phase))
                    + xy(phase + j * 2.4, 0.086, r(-0.11, 0.13) - dip) * size
                )
            )
        m.tube(
            pts,
            np.array([1, 0.91, 0.79, 0.72, 0.55, 0.31]) * w,
            wood * r(0.84, 1.26),
            n,
            mat="oak",
            size=(36, 64) if w > 0.065 else (7, 12),
        )
        return pts

    # Flaring butt, bark flutes and roots tapering into the actual hillside.
    rows = []
    for z, w in [
        (-0.31, 0.43),
        (-0.035, 0.427),
        (0.095, 0.317),
        (0.36, 0.225),
        (0.7, 0.206),
        (0.97, 0.183),
        (1.3, 0.166),
        (1.56, 0.127),
    ]:
        row = []
        for b in np.arange(16) * tau / 16:
            spread = w * (
                1
                + 0.083 * sin(5 * b + phase)
                + 0.047 * sin(9 * b + z)
                + 0.091 * cos(3 * b + z)
            )
            off = xy(phase + 0.35 * z, 0.16 * z, z) + xy(
                b, spread, 0.039 * sin(4 * b + z)
            )
            row.append(p + off * size)
        rows.append(row)
    m.chart(rows, wood * 1.09, "oak", True, True, (98, 66))
    for j in range(5):
        b = j * 1.23 + r(-0.38, 0.44)
        length = r(0.42, 1.04)
        root = [p + xy(b, 0.134, 0.186) * size]
        for t in [0.24, 0.51, 0.73, 1.0]:
            q = p + xy(b + 0.156 * sin(j + 5 * t), (0.08 + length * t) * size)
            root.append(foot(*q[:2]) - (t * 0.09 - 0.02) * UP)
        m.tube(
            root,
            np.array([0.143, 0.124, 0.085, 0.044, 0.01]) * size,
            wood * 1.14,
            7,
            mat="oak",
            size=(18, 42),
        )
    m.part("crown" + m.name[-2:])
    for i in range(9):
        a = phase + i * 2.398 + r(-0.24, 0.25)
        length = r(1.56, 2.42) if i < 6 else r(0.18, 0.89)
        height = r(0.47, 1.47) if i < 6 else r(1.52, 2.16)
        z = 0.76 + 0.14 * i if i < 6 else 1.47
        collar = p + xy(phase + 0.35 * z, 0.16 * z, z) * size
        limb = fork(collar, xy(a, length, height) * size, r(0.106, 0.151) * size, 8)
        for j in range(5):
            b = a + r(-1.29, 1.29)
            v = xy(b, r(0.44, 0.93), r(0.36, 1.54) if i < 6 else r(0.29, 0.82)) * size
            branch = fork(limb[3 + j % 3], v, 0.048 * size, 5)
            tint = color(m.r.choice(["5f7743", "455e35", "627a49", "3f5b3e", "798e52"]))
            for k in range(5):
                theta = b + k * 2.4
                base = branch[3 + k % 3]
                tip = base + xy(theta, r(0.12, 0.54), r(-0.19, 0.45)) * size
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
                    span = r(0.42, 0.69) * size**0.68
                    axis = unit(np.cross(ray, xy(r(0, tau), 1, r(-1, 1)))) * span * 0.54
                    fan(
                        m,
                        o,
                        ray * span,
                        axis,
                        tint * r(0.69, 1.18),
                        m.r.randrange(8),
                        UP * 0.037,
                    )


def grass(m, p, h, dry, oat=False):
    r = m.r.uniform
    tint = color(
        m.r.choice(
            ["a69563", "c0af78", "978959", "b59f6a", "868451"]
            if dry
            else ["7d9244", "828d48", "758845", "708b5b", "a59d4d"]
        )
    )
    a = r(0, tau)
    for j in range(2):
        t = a + 1.68 * j
        v = xy(t + 0.64, h * r(0.03, 0.68), h * r(0.69, 1.19))
        s = xy(t, h * r(0.32, 0.51))
        fan(
            m,
            p - 0.037 * UP,
            v,
            s,
            tint * r(0.78, 1.24),
            (12 if oat else 8) + m.r.randrange(4),
            xy(t - 0.58, h * 0.135, h * 0.077),
        )


def vnear(x, y):
    return (
        abs(x - 5.53) < 0.59
        and abs(y - 4.87) < 0.53
        or abs(x - 7.58) < 0.76
        and abs(y - 5.33) < 0.56
        or 8.13 < x < 9.56
        and 4.26 < y < 5.18
        or y < 4.56
        and x > 7.8
        or 3.9 < y < 4.45
        and 1.93 < x < 5.88
    )


def flower(m, p, kind):
    r = m.r.uniform
    h = (
        r(0.29, 0.68) * (0.61 if p[1] < 4.3 else 1)
        if kind != "mustard"
        else r(0.74, 1.28)
    )
    a = r(0, tau)
    tip = p + xy(a, h * r(0.053, 0.41), h)
    m.rod(p - 0.023 * UP, tip, 0.005, "748648", 3, mat="leaf", caps=False)
    if kind == "lupine":
        # Blue whorls with pale standards, above palmately divided leaves.
        tint = color(m.r.choice(["605899", "7066bf", "747bcb", "544897", "595ba5"]))
        # Open florets lower down, buds tight to the rachis at the top.
        v = xy(a + 0.38, h * r(0.009, 0.16), h * r(0.28, 0.51))
        m.rod(tip, tip + v, [0.006, 0.002], "969880", 3, mat="leaf", caps=False)
        turns = m.r.randrange(5, 9)
        for j in range(turns):
            t = j / turns
            origin = tip + t * v
            hue = tint * (0.83 + 0.5 * t)
            size = r(0.036, 0.062) * (1 - 0.66 * t * t)
            # Flat-topped standards, with deep gaps between whorls.
            angles = [a + j * 1.47 + i * 1.59 for i in range(4)]
            m.spray(
                [origin] * 4,
                [
                    xy(theta, size * r(0.68, 1.16), size * r(0.23, 1.08))
                    for theta in angles
                ],
                [
                    xy(theta + 1.57, 0.34 * size, 0.008 * sin(theta * 2))
                    for theta in angles
                ],
                [
                    hue * r(0.69, 1.46) if i else 0.65 * hue + 0.35 * color("ece9f8")
                    for i in range(4)
                ],
            )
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
                [0.041, 0.036, 0.019],
                m.r.choice(["f3efd6", "dfd8bc"]) if kind == "yarrow" else "f5d74d",
                5,
                3,
                mat="leaf",
                rough=0.3,
            )


def meadow(m, date):
    m.r.seed(453123)
    m.part("keep_01")
    oak(m, 2.48, 9.49, 1.04, 1.7)
    m.part("keep_02")
    oak(m, 8.56, 10.49, 0.67, -0.95)
    m.part("meadow")
    for a, b in [(2.48, 9.49), (8.56, 10.49)]:
        for j in range(56):
            x, y, _ = xy(j * 2.4, m.r.uniform(0.37, 1.31))
            p = foot(a + x, b + y)
            m.site(p, "duff")
            bunch(m, p, m.r.uniform(0.08, 0.36))
    r = m.r.uniform
    spring = date in ("sim", "dec")
    for i in range(1057):
        x, y = r(0.16, 12.84), r(3.92, 11.8)
        dist = np.hypot(x - INLET[0], (y - INLET[1]) * 0.84)
        if dist < 1.11 or abs(x - 10.74) < 1.3 and y < 8.41 and y > 5.83:
            continue
        field = (
            0.4 * sin(x * 2.38 + y)
            + 0.36 * sin(y * 3.71 - x * 1.6)
            + 0.24 * cos(6 * y + x)
        )
        if y < 6.54 + 0.18 * sin(3 * x) and 1.53 < x < 9.23 and date != "mar":
            continue
        if y < 5.9 and date != "mar" and x < 8.3:
            continue
        if field < r(-1.04, 0.13) or np.hypot(x - 2.48, y - 9.49) < 1.23:
            continue
        p = foot(x, y)
        m.site(p, "clump")
        h = r(0.25, 0.67) * (1 + field * 0.46)
        if date == "jul":
            h *= 0.57
        if date == "mar":
            h *= 1.8
            if vnear(x, y):
                continue
        grass(
            m,
            p,
            h,
            not spring or i % 7 == 0,
            i % 3 != 0 if date == "mar" else i % 3 == 0,
        )
        if i % 4 == 0:
            tuft(m, p, h * r(0.59, 1.06), count=m.r.randrange(7, 14))
        elif i % 3 == 0:
            bunch(m, p, h * 0.76)
    # A shorter layer follows the slope under the taller grasses.
    for i in range(695):
        x, y = r(0.13, 12.84), r(4.58, 11.78)
        if y < 6.64 and 1.41 < x < 9.17 and date != "mar":
            if 4.27 < y < 5.89 and cos(3 * x + y) < 0.77:
                continue
            if abs(x - 4.79) < 0.52 or abs(x - 6.1) < 0.52 or abs(x - 8.13) < 0.51:
                continue
        if 9.45 < x < 12.02 and y < 8.3:
            continue
        if date == "mar" and vnear(x, y):
            continue
        p = foot(x, y)
        m.site(p, "annual")
        bunch(m, p, r(0.08, 0.37) if y > 6.48 else r(0.061, 0.143))
    if date == "mar":
        for a, b in [
            (1.61, 7.4),
            (4.72, 9.8),
            (6.2, 6.9),
            (9.42, 6.5),
            (11.82, 10.41),
            (3.33, 5.32),
        ]:
            for i in range(7):
                p = foot(a + r(-0.65, 0.65), b + r(-0.47, 0.47))
                m.site(p, "mustard")
                flower(m, p, "mustard")
    if spring:
        m.part("flowers")
        # Broken swaths of curved, pale blades flank the mown maintenance strip.
        for i in range(122):
            u = r(0.26, 12.71)
            v = 7.65 + 0.54 * sin(0.72 * u) + 0.32 * sin(u * 2.12) + r(-0.54, 0.76)
            if 9.36 < u < 12.16 and v < 8.37:
                continue
            p = foot(u, v)
            m.site(p, "bunchgrass")
            tuft(m, p, r(0.21, 0.56), count=m.r.randint(6, 10))
        for a, b in [
            (0.7, 5.24),
            (2.68, 6.81),
            (7.47, 6.97),
            (8.7, 4.52),
            (3.37, 4.43),
            (4.31, 8.12),
            (3.6, 6.86),
            (4.79, 9.42),
            (5.68, 6.82),
            (7.38, 9.42),
            (8.6, 7.35),
            (12.51, 6.77),
            (2.46, 4.26),
            (9.36, 4.44),
            (6.21, 11.05),
            (12.17, 9.8),
        ]:
            for j in range(m.r.randint(10, 17)):
                u, v = a + r(-0.53, 0.52), b + r(-0.31, 0.44)
                if u > 12.85 or u < 0.14 or (9.51 < u < 12.01 and v < 8.42):
                    continue
                kind = "lupine" if int(a * 10) % 3 or j < 4 else "yarrow"
                p = foot(u, v)
                m.site(p, kind)
                flower(m, p, kind)

        for x, y in [
            (1.08, 6.75),
            (4.57, 7.22),
            (6.42, 6.87),
            (5.62, 9.04),
            (7.83, 8.84),
            (0.56, 4.42),
            (4.25, 4.12),
            (3.26, 4.21),
            (6.78, 3.96),
            (8.88, 4.5),
            (2.1, 7.43),
            (7.44, 6.79),
            (3.7, 7.39),
            (5.89, 9.58),
            (5.8, 7.3),
            (6.91, 7.51),
            (8.98, 7.21),
            (12.23, 5.48),
            (11.8, 10.23),
            (4.8, 10.78),
            (9.42, 9.38),
        ]:
            for j in range(m.r.randint(13, 22)):
                u, v = x + r(-0.57, 0.57), y + r(-0.31, 0.34)
                if abs(u - 10.74) < 1.25 and v < 8.4 or v < 3.84:
                    continue
                p = foot(u, v)
                m.site(p, "poppy")
                poppy(m, p, j)
                angles = [j + k * 2.4 for k in range(5)]
                m.spray(
                    [p - 0.016 * UP] * 5,
                    [xy(t, r(0.05, 0.15), r(0.057, 0.21)) for t in angles],
                    [xy(t + 1.56, r(0.009, 0.023)) for t in angles],
                    [color("6c9669") * r(0.83, 1.26) for _ in angles],
                )
    m.part("margin")
    for i in range(135):
        x, y = r(0.12, 12.88), r(3.41, 3.92)
        if sin(x * 2.7) < r(-1.4, 0.24):
            continue
        p = foot(x, y)
        m.site(p, "fringe")
        bunch(m, p, r(0.083, 0.33) if date != "mar" else r(0.18, 0.61))
    for x, y in [(9.52, 5.9), (12.01, 6.59), (11.59, 4.82)]:
        for j in range(4):
            p = foot(x + r(-0.17, 0.19), y + r(-0.21, 0.14))
            m.site(p, "rush")
            tuft(m, p, r(0.28, 0.58), "rush", 8)
