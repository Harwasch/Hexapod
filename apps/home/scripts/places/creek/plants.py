"""Growth habits, in metres. Every shoot is grown separately, including the two ranks of Arundo."""

from math import sin, tau

import numpy as np
from geometry import X, Y, UP, xy, color
from valley import foot, stream, section
from sprigs import sprig
from fieldwork import stabilize, rubbish, tube, work, kit


def tuft(m, p, h, kind="sedge", count=24):
    r = m.r
    tint = color(r.choice(["97af43", "8c9b39", "818d39", "5f812a", "b3aa50"]))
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
                r.uniform(0.008, 0.019),
                c,
                xy(a, -0.105 * g, 0.44 * d * g),
                xy(a + 1.57, 1, r.uniform(-1, 1)),
                steps=4,
            )


def reed(m, p, cut):
    r = m.r
    for i in range(r.randint(12, 22)):
        a = i * 2.4 + r.uniform(-0.3, 0.3)
        b = p + xy(a, r.uniform(0.05, 0.34))
        if min(b[0], b[1], X - b[0], Y - b[1]) < 0.04:
            continue
        base = foot(*b[:2]) - 0.035 * UP
        h = 5.71 + 0.58 * sin(1.65 * p[0]) + r.uniform(-0.12, 0.39)
        u = xy(a, r.uniform(0.22, 1.95))
        # A few older culms have lodged against their neighbours.
        lodged = i == 2 and int(p[0]) % 3 == 0
        if lodged:
            h = 1.58
            u = xy(-1.49 if p[1] > stream(p[0]) else 1.52, 4.21)

        def stalk(t):
            return base + t * h * UP + u * t**1.62

        if cut:
            end = base + UP * r.uniform(0.13, 0.28)
            m.rod(base, end, 0.021, "b49854", 6)
            m.rod(end, end + 0.005 * UP, 0.015, "603a24", 6)
            continue
        c = color(
            r.choice(["6d9048", "708955", "6f9162", "91a467", "95a054", "c7b273"])
        )
        m.tube(
            [stalk(t) for t in (0, 0.36, 0.74, 1)],
            [0.027, 0.021, 0.015, 0.007],
            "c6ac64",
            4,
            caps=False,
        )
        lean = r.random() * tau
        for j in range(21):
            t = 0.092 + j * 0.043
            phi = lean + (j % 2) * 3.14159 + r.uniform(-0.25, 0.25)
            length = r.uniform(0.55, 0.86) * (1 - 0.5 * max(0, (t - 0.8) * 5))
            d = 0.84 * t - 0.48 + r.uniform(-0.2, 0.16)
            m.leaf(
                stalk(t),
                xy(phi, length, d * length),
                r.uniform(0.027, 0.045),
                c * r.uniform(0.85, 1.2)
                if t > r.uniform(0.24, 0.41)
                else color("c3a670"),
                xy(phi, -0.076, 0.28),
                xy(phi + 1.57, 1.0, r.uniform(-0.49, 0.55)),
                steps=4 if i % 3 else 3,
            )
        if i % 4 == 1:
            for j in range(10):
                m.leaf(
                    stalk(0.97),
                    xy(j * 2.4, 0.112, r.uniform(0.38, 0.66)),
                    0.023,
                    "ddc792",
                    xy(j * 2.4, 0.04, 0.06),
                    xy(j * 2.4 + 1.57),
                )


def tree(m, p, h, kind):
    r = m.r
    willow = kind == "willow"
    shrub = kind == "mulefat"
    c = color({"willow": "91ad55", "cotton": "96b44a", "mulefat": "80994c"}[kind])
    bark = "735643" if willow else "837464"
    for f in range(5 if willow else 5 if shrub else 1):
        a = r.uniform(0, tau)
        height = h * r.uniform(0.68, 1.12) if f else h
        lean = xy(a, height * (0.32 if willow or shrub else 0.1))

        def point(s):
            return (
                p
                + lean * s
                + UP * (height * s - 0.06)
                + xy(a + 1.57, 0.047 * sin(s * 11))
            )

        rad = height * (0.024 if not willow else 0.019)
        m.tube(
            [point(t) for t in (0, 0.2, 0.44, 0.63, 0.87, 1)],
            [rad * z for z in (1, 0.72, 0.62, 0.42, 0.22, 0.07)],
            bark,
            7,
            size=(22, 94) if not shrub else (8, 30),
        )
        branches = 9 if willow else 4 if shrub else 22
        for j in range(branches):
            s = 0.19 + 0.79 * j / branches
            alpha = j * 2.4 + a + r.uniform(-0.43, 0.43)
            b = point(s)
            out = xy(
                alpha,
                r.uniform(0.17, 0.37) * (1.35 - s) * height,
                height * (1 - s) * r.uniform(0.24, 0.73),
            )
            q = b + out
            mid = b + out * 0.54 + xy(alpha + 1, 0.12, 0.04)
            m.tube([b, mid, q], [rad * 0.38, rad * 0.18, 0.008], bark, 4, caps=False)
            count = 7 if not shrub else 3
            tint = c * r.uniform(0.83, 1.34)
            for l in range(count):
                theta = alpha + 2.4 * l
                root = mid + (q - mid) * (l / (count - 1))
                vec = xy(theta, r.uniform(0.22, 0.48), r.uniform(-0.13, 0.39)) * (
                    0.56 if shrub else 1
                )
                end = root + vec
                m.rod(root, end, [0.01, 0.004], "7b5732", 3, caps=False, size=(5, 7))
                for v in range(3 if not shrub else 2):
                    tip = theta + 2.4 * v
                    delta = xy(
                        tip,
                        r.uniform(0.26, 0.44),
                        r.uniform(-0.31, 0.34) if willow else r.uniform(0.16, 0.39),
                    )
                    sprig(
                        m,
                        root + vec * (1 - 0.3 * v),
                        delta,
                        kind,
                        tint * r.uniform(0.84, 1.25),
                    )


def bunch(m, p, h):
    r = m.r
    tint = color(r.choice(["817331", "718333", "bd9b55", "829444", "969b53", "c9a963"]))
    bases, tips, widths, hues = [], [], [], []
    for j in range(r.randint(8, 15)):
        a = j * 2.4
        g = h * r.uniform(0.54, 1.33)
        bases.append(p + xy(a, 0.06 * g, -0.022))
        tips.append(xy(a, r.uniform(0.17, 0.79) * g, g))
        widths.append(xy(a + 1.57, 0.018))
        hues.append(tint * r.uniform(0.74, 1.35))
    m.spray(bases, tips, widths, hues)


def plant(m, date):
    r = m.r
    r.seed(259)
    m.part("fringe")
    for i in range(1660):
        x, y = r.uniform(0.18, X - 0.18), r.uniform(0.16, Y - 0.16)
        d, b = section(x, y)
        if b < 0.1 or (d < 0 and 0.65 < x < 12.22 and y > 0.52 and b > 1.22):
            continue
        p = foot(x, y)
        m.site(p, "tuft")
        bunch(m, p, r.uniform(0.16, 0.56))
    clumps = []
    for side in (1, -1):
        for x in np.linspace(0.42, 12.53, 15):
            y = stream(x) + side * r.uniform(1.09, 2.04)
            if 0.35 < y < Y - 0.35:
                clumps.append(foot(x, y))
    if date in ("mar", "jul"):
        for j, p in enumerate(clumps):
            m.part("cane" + str(j // 5) if date == "mar" else "stubble")
            m.site(p, "reed")
            reed(m, p, date == "jul")
            if date == "mar" and j % 2:
                m.part("wrack")
                for l in range(7):
                    v = xy(l * 0.32, 0.45, 0.028)
                    m.rod(
                        p - v + UP * 0.147,
                        p + v + 0.207 * UP,
                        [0.024, 0.008],
                        "9a825d",
                        4,
                    )
                rubbish(m, p + 0.2 * UP, j)
    if date != "mar":
        kit(m)
    if date == "jul":
        stabilize(m, clumps)
    if date in ("dec", "sim"):
        for j, (x, y, h, kind) in enumerate(
            [
                (1.92, 6.88, 4.15, "willow"),
                (6.22, 10.05, 5.92, "cotton"),
                (9.65, 7.86, 3.52, "willow"),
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
        for i in range(212):
            x = r.uniform(0.19, X - 0.19)
            y = stream(x) + r.choice([-1, 1]) * r.uniform(1.22, 2.16)
            if not 0.3 < y < Y - 0.3:
                continue
            p = foot(x, y)
            m.site(p, "sedge")
            tuft(
                m,
                p,
                r.uniform(0.42, 0.97),
                "rush" if i % 5 == 2 else "sedge",
                count=r.randint(13, 32),
            )

        m.part("poppies")
        for x, y in (
            (0.74, 0.46),
            (2.88, 2.91),
            (4.54, 3.21),
            (5.66, 0.33),
            (8.59, 0.42),
            (10.44, 4.64),
            (11.99, 1.02),
            (12.53, 3.84),
            (4.1, 9.52),
            (7.56, 9.11),
            (9.65, 10.42),
            (1.18, 10.62),
            (7.55, 3.2),
            (2.45, 7.71),
        ):
            for j in range(r.randint(7, 19)):
                u, v = x + r.uniform(-0.37, 0.37), y + r.uniform(-0.24, 0.24)
                p = foot(u, v)
                m.site(p, "poppy")
                bunch(m, p, r.uniform(0.12, 0.23))
                q = p + xy(j * 2.4, 0.072, r.uniform(0.22, 0.51))
                m.rod(p - 0.022 * UP, q, 0.004, "688049", 3, caps=False, mat="leaf")
                golden = color(r.choice(["fa9413", "ffc341", "ff831c", "ffad23"]))
                size = r.uniform(0.032, 0.052)
                for i in range(4):
                    a = i * 1.57 + j
                    m.leaf(
                        q,
                        xy(a, size, size),
                        size * 0.6,
                        golden,
                        xy(a, -0.006, 0.003),
                        xy(a + 1.57),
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
    if date == "sim":
        work(m)
