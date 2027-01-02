from math import sin, tau

from .geometry import UP, color, xy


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


def bunch(m, p, h, *, low=False):
    r = m.r
    tint = color(r.choice(["776f39", "65794b", "b99760", "73944d", "8a9959", "c8a767"]))
    bases, tips, widths, hues = [], [], [], []
    phase = sin(1.83 * p[0] + 2.72 * p[1])
    lean = xy(phase + 0.82, 0.53 * sin(4.2 * p[0] - p[1]))
    for j in range(r.randint(8, 15)):
        a = j * 2.4
        g = h * r.uniform(0.54, 1.33)
        g *= 0.85 + 0.29 * sin(4.1 * j + phase)
        if low:
            g *= 0.36
        bases.append(p + xy(a, (0.146 + phase * 0.11) * g, -0.026))
        tips.append(xy(a, r.uniform(0.17, 0.79) * g * (1 + 0.4 * phase), g) + lean * g)
        widths.append(xy(a + 1.57, 0.004 + 0.006 * (1 + sin(3.1 * j + g * 45)) * 0.5))
        hues.append(tint * r.uniform(0.74, 1.35))
    m.spray(bases, tips, widths, hues)


def poppy(m, p, j, *, scale=1, ruffled=False):
    r = m.r
    q = p + xy(j * 2.4, 0.072, r.uniform(0.22, 0.51))
    m.rod(p - 0.022 * UP, q, 0.004, "688049", 3, caps=False, mat="leaf")
    golden = color(r.choice(["fa9413", "ffc341", "ff831c", "ffad23"]))
    size = r.uniform(0.032, 0.052) * scale
    if ruffled:
        # Different ages from a narrow, nearly closed cup to a broad flower.
        age = 0.5 + 0.5 * sin(76 * q[0] + 41 * q[1])
        tilt = xy(j * 2.4, 0.18 + 0.37 * age)
        golden = golden * [1, 0.75 + age * 0.37, 1.08 - age * 0.18]
    for i in range(4):
        a = i * 1.57 + j
        spread = r.uniform(0.6, 0.94)
        if ruffled:
            spread *= 0.54 + 0.94 * age
            rim = 1.35 - 0.53 * age + 0.12 * sin(j + a)
            rings = []
            for t, z, theta in [(0.052, 0, 0.24), (0.6, 0.55, 0.93), (1, rim, 0.84)]:
                row = []
                for u in (-1, -0.55, 0, 0.55, 1):
                    d = t * (0.99 - 0.129 * u * u)
                    roll = (0.147 * sin(5 * a + j * 3 + u * 2.4) - 0.19 * u * u) * t * t
                    row.append(
                        q + size * (xy(a + u * theta, d * spread, z + roll) + tilt * t)
                    )
                rings.append(row)
            m.chart(
                rings,
                [
                    golden * 0.51,
                    golden * (0.85 + 0.14 * sin(j + a)),
                    golden * (1.16 + 0.13 * sin(a + 4 * j)),
                ],
                "leaf",
                size=(5, 5),
            )
            continue
        m.chart(
            [
                [
                    q
                    + size
                    * xy(
                        a + u * angle,
                        t * spread,
                        h - u * u * curve,
                    )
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
