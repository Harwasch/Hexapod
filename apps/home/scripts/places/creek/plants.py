"""Growth habits, in metres. Every shoot is grown separately, including the two ranks of Arundo."""

from math import sin, tau

import numpy as np

from fieldwork import kit, rubbish, stabilize, tube, work
from geometry import UP, X, Y, color, xy
from sprigs import sprig
from valley import foot, section, stream


def tuft(m, p, h, kind="sedge", count=24):
    r = m.r
    tint = color(r.choice(["839848", "748944", "83965a", "487442", "aba24c"]))
    for i in range(count):
        a = r.random() * tau
        g = r.uniform(0.52, 1.13) * h
        d = r.random() ** 0.66 * 0.82
        b = p + xy(a, d * 0.075, -0.037)
        c = tint * r.uniform(0.68, 1.28) if i % 8 else color("c8a458")
        if kind == "rush":
            q = b + xy(a, d * g * 0.31, g)
            m.rod(b, q, [0.009, 0.002], c, 3, mat="leaf", caps=False)
            if i % 5 == 2:
                m.rod(q - 0.09 * UP, q - 0.053 * UP, 0.014, "855927", 4)
        else:
            m.leaf(
                b,
                xy(a, g * d, g * (1 - 1.46 * d * d)),
                r.uniform(0.006, 0.016),
                c,
                xy(a, -0.105 * g, 0.44 * d * g),
                xy(a + 1.57, 1, r.uniform(-1, 1)),
                steps=4,
            )


def reed(m, p, cut):
    r = m.r
    anchors = []
    # A single rhizome patch shares age and lean. Scour presses whole groups
    # downstream, exposing tangled stems along the flood break.
    x, y = p[:2]
    near = y < stream(x)
    pressed = (near and (2.76 < x < 3.94 or 8.6 < x < 9.8)) or (
        not near and 4.6 < x < 5.1
    )
    bearing = 0.39 + 0.56 * sin(0.74 * x + y) + (0 if near else -0.83)
    drift = xy(bearing, 1.39 * sin(x * 0.62 + y * 0.33))
    green = 0.5 + 0.5 * sin(1.3 * x - y)
    for i in range(r.randint(12, 22)):
        a = i * 2.4 + r.uniform(-0.3, 0.3)
        b = p + xy(a, r.uniform(0.05, 0.34))
        if min(b[0], b[1], X - b[0], Y - b[1]) < 0.04:
            continue
        base = foot(*b[:2]) - 0.035 * UP
        h = 5.91 + 0.68 * sin(1.91 * p[0] + p[1]) + r.uniform(-0.21, 0.34)
        h = np.clip(
            h + 0.41 * sin(i * 1.35 + x) + 0.56 * sin(1.22 * x - 1.83 * y), 5, 6.93
        )
        if 2.06 < x < 3.58 and i % 5:
            h *= 0.86 + 0.10 * sin(i + 1.66 * x)
        u = drift + xy(a, r.uniform(0.15, 0.88))
        if near:
            u += xy(0.61, 0.18 * np.sign(x - 7.72))
        # A few older culms have lodged against their neighbours.
        lodged = not cut and ((pressed and i % 3 == 0) or r.random() < 0.047)
        if lodged:
            h = r.uniform(1.12, 2.43)
            u = xy(
                (2.72 if near else -0.41) + r.uniform(-0.48, 0.32),
                r.uniform(2.66, 4.16),
            )
        elif not cut and r.random() < 0.17:
            h *= r.uniform(0.6, 0.86)

        # Bend back into the stand at the cut edge. Wind and the weight of the
        # seed head give the long cane a shallow reverse curve near its tip.
        if not -0.26 < b[0] + u[0] < X + 0.26:
            u[0] *= -0.56
        bow = xy(a + 0.88, 0.27 * sin(2.79 * i + x))

        def stalk(t, base=base, h=h, u=u, bow=bow):
            return base + t * h * UP + u * t**1.47 + bow * sin(t * 5.19)

        if cut:
            end = base + UP * r.uniform(0.13, 0.28)
            m.rod(base, end, 0.021, "b49854", 6)
            m.rod(end, end + 0.005 * UP, 0.015, "603a24", 6)
            continue
        c = color(
            r.choice(["6a885e", "6e8765", "799869", "7c946d", "819769", "879468"])
        ) * [1.025 - 0.076 * green, 1 - 0.018 * green, 0.97 + 0.07 * green]
        if lodged:
            c = 0.37 * color("a49a73") + 0.63 * c
        m.tube(
            [stalk(t) for t in (0, 0.18, 0.39, 0.59, 0.77, 0.91, 1)],
            [0.027, 0.025, 0.021, 0.019, 0.014, 0.011, 0.007],
            [color("594633"), color("897042"), color("ae9758"), c, c, c, c],
            4,
            caps=False,
        )
        anchors.append(stalk(0.14 / h))
        lean = r.random() * tau
        for j in range(21):
            t = 0.093 + j * 0.043 + 0.011 * sin(12 * j + lean)
            phi = (
                lean
                + (j % 2) * 3.14159
                + 0.76 * sin(0.31 * j + a)
                + r.uniform(-0.32, 0.32)
            )
            length = r.uniform(0.41, 0.91) * (1 - 0.5 * max(0, (t - 0.8) * 5))
            d = 1.19 * t - 0.76 + r.uniform(-0.21, 0.26)
            m.leaf(
                stalk(t),
                xy(phi, length, d * length),
                r.uniform(0.027, 0.045),
                c * r.uniform(0.85, 1.2)
                if t > r.uniform(0.24, 0.41)
                else color("9a8659") * (0.82 + 0.24 * sin(j + a)),
                xy(phi, -0.076, r.uniform(0.11, 0.32))
                + xy(phi + 1.57, r.uniform(-0.09, 0.09)),
                xy(phi + 1.57, 1.0, r.uniform(-0.49, 0.55)),
                steps=5 if i % 2 else 4,
            )
        if not lodged and r.random() < 0.27 * (1 - green) + 0.051:
            for j in range(10):
                m.leaf(
                    stalk(0.97),
                    0.106 * u + xy(j * 2.4, 0.092, r.uniform(0.28, 0.58)),
                    0.017,
                    "c7b382",
                    xy(j * 2.4, 0.04, 0.06),
                    xy(j * 2.4 + 1.57),
                )

    return anchors


def tree(m, p, h, kind):
    r = m.r
    willow = kind == "willow"
    shrub = kind == "mulefat"
    c = color({"willow": "779568", "cotton": "819c46", "mulefat": "698552"}[kind])
    bark = "6b5544" if willow else "715843"
    for f in range(6 if willow else 5 if shrub else 1):
        a = r.uniform(0, tau)
        height = h * r.uniform(0.68, 1.12) if f else h
        lean = xy(a, height * (0.5 if willow else 0.29 if shrub else 0.081))
        if willow:
            lean += np.array([-0.14, -0.29, 0]) * height

        def point(s, a=a, lean=lean, height=height):
            return (
                p
                + lean * s
                + UP * (height * s - 0.06)
                + xy(a + 1.57, (0.085 if willow else 0.057) * sin(s * 11))
            )

        rad = height * (0.016 if willow or shrub else 0.017)
        m.tube(
            [point(t) for t in (0, 0.2, 0.44, 0.63, 0.87, 1)],
            [rad * z for z in (1, 0.72, 0.62, 0.42, 0.22, 0.07)],
            [color(bark) * v for v in (0.49, 0.73, 0.97, 1.09, 1.13, 1.18)],
            7,
            size=(22, 94) if not shrub else (8, 30),
        )
        branches = 8 if willow else 4 if shrub else 22
        for j in range(branches):
            s = (0.079 + 0.87 * j / branches) if willow else 0.19 + 0.79 * j / branches
            cotton = kind == "cotton"
            if cotton:
                s += 0.032 * sin(2.41 * j + 4)
            alpha = j * 2.4 + a + r.uniform(-0.43, 0.43)
            b = point(s)
            out = xy(
                alpha,
                r.uniform(0.17, 0.37) * (1.35 - s) * height,
                height * (1 - s) * r.uniform(0.24, 0.73),
            )
            q = b + out
            mid = b + out * 0.54 + xy(alpha + 1, 0.12, 0.04)
            if cotton:
                # The leader tapers. Shorter limbs emerge in loose tiers
                # and bow under their own weight before turning upwards.
                mid += xy(alpha - 1, 0.17 * sin(2 * j), -0.24 * (1 - s))
                base = (
                    b
                    + 0.54 * (mid - b)
                    + xy(alpha + 1.37, 0.069 * sin(1.28 * j), -0.15 * (1 - s))
                )
                m.tube(
                    [b, base, mid, q],
                    [
                        rad * (0.42 - 0.3 * s),
                        rad * (0.32 - 0.22 * s),
                        rad * (0.2 - 0.1 * s),
                        0.006,
                    ],
                    bark,
                    6,
                    caps=False,
                )
            else:
                m.tube(
                    [b, mid, q], [rad * 0.38, rad * 0.18, 0.008], bark, 4, caps=False
                )
            count = 7 if willow else 3 if shrub else 9
            tint = c * r.uniform(0.74, 1.21) * (0.82 + 0.31 * s)
            for l in range(count):
                theta = alpha + 2.4 * l
                root = mid + (q - mid) * (l / (count - 1))
                vec = xy(theta, r.uniform(0.19, 0.46), r.uniform(-0.23, 0.34)) * (
                    0.56 if shrub else 1
                )
                end = root + vec
                m.rod(root, end, [0.01, 0.004], "7b5732", 3, caps=False, size=(5, 7))
                for v in range(3 if willow else 2 if shrub else 4):
                    tip = theta + 2.4 * v + 0.34 * sin(3.82 * l + v)
                    delta = xy(
                        tip,
                        r.uniform(0.21, 0.361),
                        r.uniform(-0.27, 0.28) if willow else r.uniform(0.12, 0.33),
                    )
                    sprig(
                        m,
                        root + vec * (1 - 0.245 * v),
                        delta,
                        kind,
                        tint * r.uniform(0.82, 1.23),
                    )

                if kind == "cotton" and l % 2:
                    # Smaller off-axis shoots between the flat fans. Keep
                    # the seeded branch skeleton independent of this pass.
                    state = r.getstate()
                    for j2 in (-1, 1):
                        sprig(
                            m,
                            end,
                            xy(
                                theta + j2 * 0.73,
                                r.uniform(0.15, 0.27),
                                r.uniform(-0.09, 0.14),
                            ),
                            kind,
                            tint * r.uniform(0.93, 1.23),
                        )
                    r.setstate(state)
                if not shrub and l == count - 1:
                    for j2 in range(2):
                        # A second flush, with small terminal leaves breaking the outline.
                        sprig(
                            m,
                            end,
                            xy(theta + 1.31 * j2, 0.164, r.uniform(0.075, 0.20)),
                            kind,
                            tint * 1.08,
                        )


def bunch(m, p, h):
    r = m.r
    tint = color(r.choice(["776f39", "65794b", "b99760", "73944d", "8a9959", "c8a767"]))
    bases, tips, widths, hues = [], [], [], []
    phase = sin(1.83 * p[0] + 2.72 * p[1])
    lean = xy(phase + 0.82, 0.53 * sin(4.2 * p[0] - p[1]))
    for j in range(r.randint(8, 15)):
        a = j * 2.4
        g = h * r.uniform(0.54, 1.33)
        g *= 0.85 + 0.29 * sin(4.1 * j + phase)
        if 6.95 < p[0] < 8.97 and 2.7 < p[1] < 4.11:
            g *= 0.36
        bases.append(p + xy(a, (0.146 + phase * 0.11) * g, -0.026))
        tips.append(xy(a, r.uniform(0.17, 0.79) * g * (1 + 0.4 * phase), g) + lean * g)
        widths.append(xy(a + 1.57, 0.004 + 0.006 * (1 + sin(3.1 * j + g * 45)) * 0.5))
        hues.append(tint * r.uniform(0.74, 1.35))
    m.spray(bases, tips, widths, hues)


def plant(m, date):
    r = m.r
    r.seed(259)
    m.part("fringe")
    for i in range(1980):
        x, y = r.uniform(0.18, X - 0.18), r.uniform(0.16, Y - 0.16)
        d, b = section(x, y)
        patch = (
            0.48 * sin(x * 4.9 + y * 2.83)
            + 0.38 * sin(x * 1.97 - y * 6.3)
            + 0.31 * sin(y * 9 - x * 4.2)
        )
        if b < 0.08 or patch < -0.54:
            continue
        if d < 0 and b > 0.93:
            if 0.83 < x < 12.35 and 0.55 < y < 2.46:
                continue
            if abs(y - 1.55 - 0.28 * sin(1.4 * x)) < 0.81 - 0.27 * patch:
                continue
            if patch < -0.13:
                continue
            if 10.71 < x < 11.78 and 3.18 < y < 3.93:
                continue
        p = foot(x, y)
        m.site(p, "tuft")
        bunch(m, p, r.uniform(0.18, 0.58) * (0.88 + 0.21 * patch))
    # The flush of oat flowers forms irregular pools on the open slope.
    # Leave a walked lane and the volunteer's working area free.
    r.seed(4348)
    patches = [
        (0.87, 0.51, 0.66),
        (2.31, 0.25, 0.43),
        (4.37, 0.41, 0.61),
        (5.52, 0.38, 0.73),
        (8.71, 0.24, 0.58),
        (10.63, 0.35, 0.51),
        (12.59, 2.74, 0.31),
        (12.11, 4.62, 0.63),
        (2.85, 3.34, 0.54),
        (4.24, 10.01, 0.96),
        (5.22, 9.73, 0.76),
        (6.74, 9.17, 0.63),
        (1.43, 10.62, 0.96),
        (7.12, 10.24, 0.73),
        (8.61, 9.93, 0.42),
    ]
    for k, (u, w, scale) in enumerate(patches):
        for j in range(22):
            x, y = u + r.gauss(0, 0.46) * scale, w + r.gauss(0, 0.31) * scale
            if min(x, y, X - x, Y - y) < 0.115:
                continue
            if x < 12.47 and 0.48 < y < 2.88 and x > 1:
                continue
            if x > 11 and 3.17 < y < 3.97:
                continue
            p = foot(x, y)
            if p[2] < -0.03:
                continue
            m.site(p, "tuft")
            g = r.uniform(0.27, 0.59) * (0.54 + 0.6 * scale)
            bunch(m, p, g)
            s = xy(2.4 * j, 0.134, g * 1.08)
            tint = r.choice(["b59255", "e4c885", "b4a158", "d6b06c"])
            m.rod(
                p - 0.018 * UP, p + s, [0.004, 0.002], tint, 3, caps=False, mat="leaf"
            )
            for a in range(4):
                m.leaf(
                    p + s * (0.82 + 0.05 * a),
                    xy(a * 2.4, 0.035, 0.064),
                    0.009,
                    tint,
                    0.009 * UP,
                    xy(a * 2.4 + 1.57),
                )
    r.seed(734)
    # Fallen leaves in the verges, and gravel tracked up from the water.
    for j in range(245):
        x, y = r.uniform(0.32, 12.72), r.uniform(0.14, 3.89)
        if abs(y - 1.55 - 0.28 * sin(1.4 * x)) < 0.41 and j % 4:
            continue
        if (5 < x < 11.3 and abs(y - 1.86) < 0.35) or (11.19 < x < 12.06 and y < 2.58):
            continue
        p = foot(x, y)
        if p[2] < -0.01:
            continue
        if j % 3 == 0:
            m.ball(
                p,
                [0.041, 0.032, 0.023],
                r.choice(["847965", "9b8569", "796958"]),
                5,
                3,
                j,
                "stone",
                0.23,
            )
        else:
            m.leaf(
                p,
                xy(j, 0.106, 0.004),
                0.028,
                r.choice(["b38853", "af8544", "70543a"]),
                0.017 * UP,
                xy(j + 1.57),
            )
    r.seed(3173)
    clumps = []
    for side in (1, -1):
        for x in np.linspace(0.42, 12.53, 15):
            y = stream(x) + side * r.uniform(1.09, 2.04)
            if 0.35 < y < Y - 0.35:
                clumps.append(foot(x, y))
    if date in ("mar", "jul"):
        for j, p in enumerate(clumps):
            # The cleared access point is dug out completely rather than cut.
            if date == "jul" and p[1] < stream(p[0]) and abs(p[0] - 7.72) < 0.95:
                continue
            m.part("cane" + str(j // 5) if date == "mar" else "stubble")
            m.site(p, "reed")
            anchors = reed(m, p, date == "jul")
            if date == "mar" and j % 2:
                m.part("wrack")
                t = min(anchors, key=lambda b: np.linalg.norm(b - p))
                for l in range(7):
                    v = xy(l * 0.32, 0.45, 0.028)
                    m.rod(
                        t - v + UP * 0.019,
                        t + v + 0.042 * UP,
                        [0.024, 0.008],
                        "9a825d",
                        4,
                    )
                rubbish(m, t + 0.048 * UP, j)
    if date != "mar":
        kit(m)
    if date == "jul":
        stabilize(m, clumps)
    if date in ("dec", "sim"):
        for j, (x, y, h, kind) in enumerate(
            [
                (1.92, 6.88, 3.43, "willow"),
                (6.22, 10.05, 5.92, "cotton"),
                (9.65, 7.86, 2.86, "willow"),
                (1, 8.67, 1.85, "mulefat"),
                (6.4, 8.24, 2.1, "mulefat"),
                (11.68, 10.85, 1.74, "mulefat"),
                (2.0, 3.22, 1.16, "mulefat"),
                (11.9, 6.3, 1.55, "mulefat"),
            ]
        ):
            m.part(f"keep_{j + 1:02}")
            p = foot(x, y)
            m.site(p, kind)
            tree(m, p, h, kind)
        m.part("guard")
        tube(m, 4.12, 3.16, 1)
        tube(m, 10.5, 4.74, 2)
        m.part("sedges")
        for i in range(298):
            x = r.uniform(0.19, X - 0.19)
            y = stream(x) + r.choice([-1, 1]) * r.uniform(1.17, 2.14)
            if not 0.3 < y < Y - 0.3:
                continue
            p = foot(x, y)
            if 3.05 < x < 5.4 and y > stream(x) and p[2] < -0.15:
                continue
            if 4.55 < x < 6.38 and y < 2.94:
                continue
            if 6.4 < x < 7.86 and y < 3.4:
                continue
            m.site(p, "sedge")
            # Low cropped strip on the inside gravel lip, where the heron wades.
            low = 6.66 < x < 8.96 and y < 4.22
            tuft(
                m,
                p,
                r.uniform(0.42, 0.97) * (0.32 if low else 1),
                "rush" if i % 5 == 2 else "sedge",
                count=r.randint(13, 32),
            )

        m.part("poppies")
        for x, y in (
            (0.74, 0.46),
            (2.88, 2.91),
            (3.53, 9.61),
            (5.66, 0.33),
            (8.59, 0.42),
            (5.04, 10.91),
            (8.21, 9.16),
            (12.53, 3.84),
            (4.1, 9.52),
            (7.56, 9.11),
            (9.65, 10.42),
            (1.18, 10.62),
            (6.95, 9.65),
            (2.45, 8.95),
            (4.54, 9.03),
            (11.95, 3.05),
            (1.36, 0.32),
            (3.94, 0.29),
            (6.2, 0.31),
            (9.28, 0.34),
            (10.23, 0.32),
            (12.49, 2.96),
            (3.22, 3.36),
        ):
            for j in range(r.randint(9, 24) if y > 7 else r.randint(6, 12)):
                u, v = x + r.uniform(-0.37, 0.37), y + r.uniform(-0.24, 0.24)
                if (
                    v < 0.11
                    or (v < 0.65 and v > 0.46)
                    or (12.2 < u < 12.48 and v < 2.9)
                ):
                    continue
                p = foot(u, v)
                m.site(p, "poppy")
                bunch(m, p, r.uniform(0.12, 0.23))
                q = p + xy(j * 2.4, 0.072, r.uniform(0.22, 0.51))
                m.rod(p - 0.022 * UP, q, 0.004, "688049", 3, caps=False, mat="leaf")
                golden = color(r.choice(["fa9413", "ffc341", "ff831c", "ffad23"]))
                size = r.uniform(0.032, 0.052)
                for i in range(4):
                    a = i * 1.57 + j
                    spread = r.uniform(0.6, 0.94)
                    m.chart(
                        [
                            [
                                q
                                + size
                                * xy(a + u * angle, t * spread, h - u * u * curve)
                                for u in (-1, 0, 1)
                            ]
                            for t, h, angle, curve in (
                                (0.05, 0.0, 0.24, 0),
                                (0.69, 0.55, 0.92, 0.04),
                                (1, 1.19, 0.79, 0.21),
                            )
                        ],
                        [golden * 0.61, golden, golden * 1.12],
                        "leaf",
                    )
        # The old snag on the point, with broken ends and a fan of roots.
        m.part("snag")
        q = [foot(x, stream(x) + 1.72) + 0.067 * UP for x in np.arange(3.12, 4.6, 0.14)]
        m.tube(q, np.linspace(0.148, 0.082, len(q)), "a08b69", 9, size=(26, 46))
        for i, a in enumerate(np.arange(0, 6, 0.52)):
            root = q[i % 3]
            m.tube(
                [root, root + xy(a, 0.23, 0.19), root + xy(a + 0.43, 0.53, 0.13)],
                [0.069, 0.041, 0.008],
                "826845",
                5,
            )
        # New shoots on the banks, beneath the woody canopy.
        m.part("understory")
        for i in range(92):
            x = r.uniform(0.31, X - 0.31)
            y = stream(x) + r.uniform(1.57, 3.6)
            if y > Y - 0.32:
                continue
            p = foot(x, y)
            for j in range(3):
                sprig(
                    m,
                    p,
                    xy(j * 2.4, 0.22, r.uniform(0.24, 0.48)),
                    "mulefat",
                    color("789546") * r.uniform(0.76, 1.3),
                )
        # Scrub seedlings and low grass fill the open shelf. Only the
        # outer verge on the equipment side can grow this close to the path.
        r.seed(77506)
        for x, y, spread in (
            (12.63, 1.42, 0.27),
            (12.49, 2.49, 0.29),
            (12.17, 0.39, 0.31),
            (11.08, 0.27, 0.31),
            (9.59, 0.31, 0.24),
            (7.32, 0.25, 0.33),
            (3.43, 8.64, 0.67),
            (10.27, 8.31, 0.79),
            (8.57, 8.05, 0.58),
            (6.23, 9.47, 0.71),
            (2.34, 9.98, 0.62),
            (10.85, 10.37, 0.58),
            (4.54, 11.27, 0.73),
            (6.28, 11.17, 0.68),
        ):
            for i in range(35):
                u, v = x + spread * r.gauss(0, 1), y + spread * r.gauss(0, 1)
                if min(u, v, X - u, Y - v) < 0.117 or (0.46 < v < 3 and u < 12.54):
                    continue
                p = foot(u, v)
                if p[2] < -0.18:
                    continue
                m.site(p, "tuft")
                bunch(m, p, r.uniform(0.16, 0.43))
    if date == "sim":
        work(m)
