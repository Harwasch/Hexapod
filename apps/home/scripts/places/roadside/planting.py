"""Coast live oak sprays, nodding bunchgrass and swathes of spring annuals."""

from math import cos, sin, tau
from random import Random

import numpy as np
from grade import INLET, foot
from PIL import Image, ImageDraw
from scipy.interpolate import CubicSpline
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
        mid = r(-0.24, 0.23) * size
        for j in range(1, 6):
            t = j / 5
            bend = sin(t * 3.14)
            dip = 0.264 if w > 0.06 and arc[2] < 0.88 else 0.09
            pts.append(
                base
                + t * vec
                + bend
                * (
                    d * (mid + 0.046 * sin(j * 1.62 + phase))
                    + xy(phase + j * 1.43, 0.046, r(-0.069, 0.069) - dip) * size
                )
            )
        # Interpolate between fork sockets on the heavy boughs. Child
        # branches still emerge exactly at the original control points.
        t = np.arange(6)
        u = np.linspace(0, 5, 11) if w > 0.065 else t
        m.tube(
            CubicSpline(t, pts, bc_type="natural")(u),
            np.interp(u, t, [1.28, 0.91, 0.79, 0.72, 0.55, 0.31]) * w,
            wood * r(0.84, 1.26),
            n,
            mat="oak",
            seam=True,
            size=(36, 64) if w > 0.065 else (7, 12),
        )
        return pts

    # Flaring butt, bark flutes and roots tapering into the actual hillside.
    rows = []
    for z, w in [
        (-0.27, 0.329),
        (-0.048, 0.374),
        (0.025, 0.329),
        (0.099, 0.297),
        (0.22, 0.25),
        (0.36, 0.225),
        (0.7, 0.206),
        (0.97, 0.183),
        (1.3, 0.166),
        (1.56, 0.127),
    ]:
        row = []
        for b in np.arange(24) * tau / 24:
            spread = w * (
                1
                + 0.052 * sin(5 * b + phase)
                + 0.029 * sin(9 * b + z)
                + 0.065 * cos(3 * b + z)
            )
            off = xy(phase + 0.35 * z, 0.16 * z, z) + xy(
                b, spread, 0.039 * sin(4 * b + z)
            )
            point = p + off * size
            fade = max(0, 1 - max(0, z) / 0.48)
            point[2] += fade * (foot(*point[:2])[2] - p[2])
            row.append(point)
        rows.append(row)
    m.chart([r + r[:1] for r in rows], wood * 0.97, "oak", False, True, (98, 66))
    for j in range(5):
        b = j * 1.23 + r(-0.38, 0.44)
        length = r(0.82, 1.28)
        root = [p + xy(b, 0.129, 0.232) * size]
        for t in [0.24, 0.51, 0.73, 1.0]:
            q = p + xy(b + 0.223 * sin(j + 5 * t), (0.08 + length * t) * size)
            root.append(
                foot(*q[:2]) + (0.023 + 0.035 * sin(t * 8) - t * t * 0.098) * UP
            )
        steps = np.linspace(0, 4, 9)
        m.tube(
            CubicSpline(np.arange(5), root, bc_type="natural")(steps),
            np.interp(steps, np.arange(5), [0.142, 0.118, 0.069, 0.046, 0.012]) * size,
            wood * 0.96,
            9,
            mat="oak",
            seam=True,
            size=(18, 42),
        )
    m.part("crown" + m.name[-2:])
    for i in range(9):
        a = phase + i * 2.398 + r(-0.24, 0.25)
        length = r(1.56, 2.42) if i < 6 else r(0.18, 0.89)
        height = r(0.47, 1.47) if i < 6 else r(1.52, 2.16)
        z = 0.76 + 0.14 * i if i < 6 else 1.47
        collar = p + xy(phase + 0.35 * z, 0.16 * z, z) * size
        limb = fork(collar, xy(a, length, height) * size, r(0.084, 0.123) * size, 8)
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
                    span = r(0.4, 0.64) * size**0.68
                    axis = (
                        unit(np.cross(ray, xy(r(0, tau), 1, r(-1, 1)))) * span * 0.498
                    )
                    fan(
                        m,
                        o,
                        ray * span,
                        axis,
                        tint * r(0.69, 1.18),
                        m.r.randrange(8),
                        UP * 0.037,
                    )


def grass(m, p, h, dry, oat=False, single=False):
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


def meadow(m, date):
    m.r.seed(453123)
    m.grass_tiles = [0] * 6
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
    state = m.r.getstate()
    for x, y, size in [(2.48, 9.49, 0.4), (8.56, 10.49, 0.27)]:
        for j in range(24):
            a = j * 2.4
            q = foot(*(np.array([x, y]) + xy(a, m.r.uniform(1.01, 1.89) * size)[:2]))
            m.site(q, "duff")
            grass(m, q, m.r.uniform(0.16, 0.41), True)
    m.r.setstate(state)
    r = m.r.uniform
    spring = date in ("sim", "dec")
    for i in range(1007):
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
            h *= 0.65
        if date == "mar":
            h = min(1.51, (0.27 + 1.66 * h) * (0.91 + 0.21 * sin(x * 4.3 - 0.7 * y)))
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
    for i in range(631):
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
    # Rim grasses break up the skyline. In March the oats also lean
    # through gaps under the guardrail.
    for j in range(175):
        x = r(0.14, 12.86)
        y = r(10.98, 11.84)
        if date == "mar" and j % 2:
            y = r(3.66, 4.36)
            if vnear(x, y):
                continue
        p = foot(x, y)
        m.site(p, "ridge")
        grass(
            m,
            p,
            r(0.53, 1.31) if date == "mar" else r(0.24, 0.63),
            not spring,
            j % 3 == 0,
        )
    # Wisps along the cut strip leave short grass to grade into the bank.
    if spring:
        state = m.r.getstate()
        for j in range(331):
            x = r(0.16, 9.25)
            y = (4.45 if j % 3 == 0 else 6.31) + 0.24 * sin(x * 2.7) + r(-0.32, 0.44)
            if 5.57 < x < 6.72 and y < 5.9 or y < 4.1:
                continue
            p = foot(x, y)
            m.site(p, "regrowth")
            grass(
                m,
                p,
                r(0.063, 0.26) * (0.69 + 0.23 * sin(x * 3 - y)),
                j % 5 == 0,
                j % 6 != 0,
                single=True,
            )
        m.r.setstate(state)
    if date == "jul":
        for j in range(140):
            x, y = r(0.23, 12.78), r(6.67, 11.71)
            if 9.36 < x < 12.04 and y < 8.5:
                continue
            p = foot(x, y)
            m.site(p, "stubble")
            bunch(m, p, r(0.16, 0.33))
        state = m.r.getstate()
        # Cut culms catch the July sun. A few short wakes of fresh growth
        # follow water draining from the lower half of the slope.
        for a, b in [
            (1.48, 7.12),
            (4.56, 8.52),
            (6.67, 7.46),
            (9.41, 8.74),
            (11.85, 9.58),
        ]:
            for j in range(29):
                x = a + r(-1.04, 1.06)
                y = b + 0.29 * sin(3.16 * x) + r(-0.37, 0.47)
                if 9.36 < x < 12.04 and y < 8.5:
                    continue
                p = foot(x, y)
                m.site(p, "new growth")
                grass(m, p, r(0.14, 0.32), False, single=True)
                az = [r(0, tau) for _ in range(6)]
                m.spray(
                    [p - 0.011 * UP] * 6,
                    [xy(t, r(0.06, 0.174), r(0.05, 0.195)) for t in az],
                    [xy(t + 1.57, r(0.015, 0.032)) for t in az],
                    [
                        color(m.r.choice(["96b447", "afbd59", "628443", "8caa52"]))
                        * r(0.74, 1.21)
                        for t in az
                    ],
                )
        for j in range(177):
            x, y = r(0.17, 12.81), r(6.66, 11.58)
            if 9.36 < x < 12.04 and y < 8.5:
                continue
            p = foot(x, y)
            m.site(p, "stubble")
            az = [r(0, tau) for _ in range(7)]
            m.spray(
                [p + xy(t, 0.061, -0.023) for t in az],
                [xy(t, r(0.013, 0.097), r(0.093, 0.213)) for t in az],
                [xy(t + 1.57, 0.009) for t in az],
                [color("d5b478") * r(0.62, 1.17) for t in az],
            )
        m.r.setstate(state)
    if date == "mar":
        # Mowing missed a strip beside the posts. It hides parts of the beam
        # but leaves a view of the inlet, wheel and the crushed bottles.
        for _ in range(146):
            x, y = r(0.17, 9.64), r(3.64, 4.19)
            if abs(x - 5.5) < 0.55 or sin(2.7 * x) < -0.51:
                continue
            p = foot(x, y)
            m.site(p, "oats")
            grass(m, p, r(0.82, 1.47), True)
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
            tuft(m, p, r(0.24, 0.54), count=m.r.randint(6, 9))
        for a, b in [
            (0.7, 5.24),
            (2.38, 6.95),
            (8.71, 7.68),
            (8.7, 4.52),
            (3.37, 4.43),
            (4.92, 8.43),
            (1.76, 6.54),
            (4.79, 9.42),
            (5.64, 8.62),
            (7.38, 9.42),
            (8.14, 7.48),
            (12.51, 6.77),
            (2.46, 4.26),
            (9.36, 4.44),
            (6.21, 11.05),
            (10.86, 9.32),
        ]:
            for j in range(m.r.randint(10, 17)):
                u, v = a + r(-0.53, 0.52), b + r(-0.31, 0.44)
                if u > 12.85 or u < 0.14 or (9.51 < u < 12.01 and v < 8.42):
                    continue
                kind = "yarrow" if a < 2.55 or a > 10 or b < 5 else "lupine"
                p = foot(u, v)
                m.site(p, kind)
                flower(m, p, kind)

        for x, y in [
            (3.53, 7.38),
            (4.57, 7.22),
            (6.42, 6.87),
            (5.01, 7.09),
            (7.03, 6.94),
            (0.56, 4.42),
            (4.25, 4.12),
            (3.26, 4.21),
            (6.78, 3.96),
            (4.08, 7.44),
            (3.26, 7.62),
            (7.44, 6.79),
            (3.7, 7.39),
            (6.41, 10.22),
            (5.8, 7.3),
            (6.83, 10.16),
            (5.37, 7.14),
            (12.23, 5.48),
            (8.64, 9.05),
            (4.8, 10.78),
            (9.42, 9.38),
        ]:
            for j in range(m.r.randint(13, 22)):
                u, v = x + r(-0.57, 0.57), y + r(-0.31, 0.34)
                if abs(u - 10.74) < 1.25 and v < 8.4 or v < 3.84:
                    continue
                p = foot(u, v)
                m.site(p, "poppy")
                poppy(m, p, j, scale=1.28, ruffled=j % 2 == 0 or v < 6.6)
                angles = [j + k * 2.4 for k in range(5)]
                m.spray(
                    [p - 0.016 * UP] * 5,
                    [xy(t, r(0.05, 0.15), r(0.057, 0.21)) for t in angles],
                    [xy(t + 1.56, r(0.009, 0.023)) for t in angles],
                    [color("6c9669") * r(0.83, 1.26) for _ in angles],
                )
        # In the full view the grouped flower heads span the gaps between
        # the individual plants. At close range only real blooms are drawn.
        m.part("drifts")
        # Flowering runs on the contours of the bank. Use the plants
        # themselves to carry the colour even in the smallest view.
        state = m.r.getstate()
        for kind, lo, hi, y0, bow, count in [
            ("poppy", 2.94, 7.44, 7.21, -0.39, 121),
            ("poppy", 4.69, 8.11, 10.18, 0.28, 64),
            ("yarrow", 0.57, 2.95, 6.62, 0.28, 70),
            ("yarrow", 9.64, 12.32, 9.49, -0.44, 44),
            ("lupine", 3.48, 7.68, 8.83, -0.14, 112),
            ("lupine", 7.47, 9.29, 7.56, 0.16, 75),
            ("lupine", 10.71, 12.42, 10.75, 0.12, 33),
        ]:
            for i in range(count):
                f = r(0.01, 0.99)
                x = lo + (hi - lo) * f
                y = (
                    y0
                    + bow * sin(3.14 * f)
                    + 0.22 * sin(x * 2.31)
                    + r(-0.75, 0.67) * sin(f * 3.14) ** 0.37
                    + 0.174 * sin(6.34 * x)
                )
                p = foot(x, y)
                m.site(p, kind)
                a = r(0, tau)
                w = r(0.29, 0.47) if kind == "lupine" else r(0.25, 0.39)
                h = r(0.47, 0.79) if kind == "lupine" else r(0.345, 0.626)
                s = xy(a, w)
                s[2] = (foot(*(p + s)[:2])[2] - foot(*(p - s)[:2])[2]) * 0.5
                tip = xy(a + 0.5, r(0.017, 0.257), h)
                base = p - UP * 0.032
                mid = base + tip * 0.48 + xy(a - 0.4, 0.036, 0.04)
                end = base + tip
                hue = color(
                    {"poppy": "ff8716", "yarrow": "fff8dc", "lupine": "7060dc"}[kind]
                )
                m.chart(
                    [[base - s, base + s], [mid - s, mid + s], [end - s, end + s]],
                    [
                        color("4e692f"),
                        hue * 0.58 + color("47542c") * 0.39,
                        hue * r(0.82, 1.32),
                    ],
                    "twig",
                    size=15 if kind == "lupine" else 14,
                )
        m.r.setstate(state)
    m.part("margin")
    # Fallen leaves caught on the upwind side of the posts.
    state = m.r.getstate()
    for j in range(7):
        for l in range(3):
            x = 0.785 + j * 1.905 + r(-0.14, 0.21)
            y = r(3.18, 3.94)
            p = foot(x, y)
            m.site(p, "litterfall")
            az = [r(0, tau) for _ in range(6)]
            roots = [
                foot(x + r(-0.19, 0.19), y + r(-0.22, 0.22)) + 0.003 * UP for a in az
            ]
            m.spray(
                roots,
                [xy(a, r(0.052, 0.118), r(0.0, 0.021)) for a in az],
                [xy(a + 1.57, r(0.011, 0.024)) for a in az],
                [
                    color(
                        m.r.choice(["a47632", "83533b", "632e1c", "c99643", "876d35"])
                    )
                    for a in az
                ],
            )
    m.r.setstate(state)
    for i in range(213):
        x, y = r(0.12, 12.88), r(2.94, 3.96)
        if sin(x * 2.7) < r(-1.4, 0.24):
            continue
        p = foot(x, y)
        m.site(p, "fringe")
        if y < 3.24 and i % 2:
            grass(m, p, r(0.11, 0.31), i % 3 == 0, True)
        bunch(m, p, r(0.083, 0.33) if date != "mar" else r(0.18, 0.61))
    for x, y in [(9.52, 5.9), (12.01, 6.59), (11.59, 4.82)]:
        for j in range(4):
            p = foot(x + r(-0.17, 0.19), y + r(-0.21, 0.14))
            m.site(p, "rush")
            tuft(m, p, r(0.28, 0.58), "rush", 8)
