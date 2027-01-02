"""The same carved terrain and cobbles under all four states."""

import itertools
from math import sin, tau

import numpy as np

from geometry import UP, WATER, X, Y, color, xy

NX, NY = 104, 96


def smooth(t):
    a = np.clip(t, 0.0, 1.0)
    return a * a * (3 - 2 * a)


def stream(x):
    return 3.04 + 0.446 * x + 1.42 * np.sin(x * 0.57 - 0.22) + 0.12 * np.sin(x * 1.43)


def section(x, y):
    s = y - stream(x)
    width = (
        1.35
        + 0.21 * np.sin(1.7 * x)
        + 0.12 * np.sin(y * 2.7 + x)
        + 0.07 * np.cos(5 * x - y)
    )
    return s, abs(s) - width


def elevation(x, y):
    s, d = section(x, y)
    rock = (
        0.5 * np.sin(4 * x + 2 * y)
        + 0.19 * np.cos(7 * y - x)
        + 0.15 * np.sin(y * 13 + x * 15)
    )
    pool = -0.4 + 0.018 * (1 + rock) + 0.077 * (1 + np.cos(x * 1.67))
    z = WATER + pool * (1 - smooth((d + 0.98) / 0.98))
    # Gravel carried out of the bend. Lift the exposed shelf slightly above summer water.
    bar = (
        smooth((1.5 - np.abs(x - 4.25)) * 1.42)
        * smooth((s - 0.35) * 2.1)
        * smooth((1.8 - s) * 2.7)
    )
    z += bar * (WATER + 0.108 + 0.036 * rock - z)
    cut = smooth(0.45 + np.sin(0.93 * x) * 0.55) * (s > 0)
    bluff = 0.76 + 0.36 * np.sin(y * 1.5 + x * 0.29) + 0.082 * rock
    ridge = (s > 0) * bluff * smooth((d - 0.24) / 2.4)
    rise = smooth(d / (1.15 - 0.83 * cut))
    return z + rise * (-WATER + ridge + 0.18 * cut + 0.08 * rock * (1 - rise))


iy, ix = np.mgrid[0 : NY + 1, 0 : NX + 1]
gx, gy = X * ix / NX, Y * iy / NY
bed = elevation(gx, gy)


def ground(x, y):
    """Sample the actual two triangles, including on the steepest banks."""
    i, j = np.clip(x * NX / X, 0, NX - 0.00001), np.clip(y * NY / Y, 0, NY - 0.00001)
    a, b = np.floor(i).astype(int), np.floor(j).astype(int)
    u, v = i - a, j - b
    z00, z10, z01, z11 = bed[b, a], bed[b, a + 1], bed[b + 1, a], bed[b + 1, a + 1]
    return (
        z00
        + (z10 - z00) * u
        + (z01 - z00) * v
        + np.maximum(u + v - 1, 0) * (z00 + z11 - z01 - z10)
    )


def foot(x, y):
    return np.array([x, y, float(ground(x, y))])


def terrain(m):
    m.part("rug")
    m.chart(np.stack([gx, gy, bed], axis=-1), "bb9569", "land")
    # The four raw edges of the soil section.
    m.part("section")
    for p in (
        np.c_[gx[0], gy[0], bed[0]],
        np.c_[gx[:, -1], gy[:, -1], bed[:, -1]],
        np.c_[gx[-1], gy[-1], bed[-1]][::-1],
        np.c_[gx[:, 0], gy[:, 0], bed[:, 0]][::-1],
    ):
        bottom = p.copy()
        bottom[:, 2] = -1.24
        m.chart([bottom, p], "62442e", "cut")
        # At both open ends of the reach, clip each interval to the waterline.
        for a, b in itertools.pairwise(p):
            if min(a[2], b[2]) >= WATER:
                continue
            if max(a[2], b[2]) > WATER:
                q = a + (b - a) * (WATER - a[2]) / (b[2] - a[2])
                if a[2] > WATER:
                    a = q
                else:
                    b = q

            # A level meniscus and dark column above a gravel bed, even
            # where the bank slopes toward the cut plane. No per-quad facets.
            def profile(q):
                d = WATER - q[2]
                gravel = min(0.065, 0.31 * d)
                lip = min(0.016, 0.13 * d)
                return [
                    q,
                    q + UP * gravel * 0.72,
                    q + UP * gravel,
                    q + UP * d * 0.66,
                    q + UP * (d - lip),
                    q + UP * d,
                ]

            m.chart(
                list(zip(profile(a), profile(b))),
                list(
                    map(
                        color,
                        ["645840", "918066", "383e32", "414f42", "556659", "92a399"],
                    )
                ),
                "channel",
                size=(8, 29),
            )
    m.part("water")
    # Submerged geometry is retained in the cross section. Cycles sees through the
    # surface, so the opaque renderer can display the cobble bed on it.
    for i in range(104):
        xs = np.array([i, i + 1]) * X / 104
        m.chart(
            [
                np.c_[xs, np.clip(stream(xs) + a, 0, Y), np.full(2, WATER)]
                for a in (-2.14, 2.14)
            ],
            "669d99",
            "pool",
        )
    m.part("stones")
    m.r.seed(82643)
    r = m.r
    stones = []
    for i in range(970):
        x = r.uniform(0.15, X - 0.15)
        d = r.choice([-1, 1]) * r.uniform(0.32, 2.25)
        y = stream(x) + d
        a = r.uniform(0.12, 0.38) if i < 95 else r.uniform(0.04, 0.147)
        if min(x, y, X - x, Y - y) < a or any(
            (x - u) ** 2 + (y - v) ** 2 < (0.86 * (a + b)) ** 2 for u, v, b in stones
        ):
            continue
        p = foot(x, y)
        if p[2] < WATER - a * 0.52 or p[2] > -0.08:
            continue
        stones.append((x, y, a))
        m.site(p, "stone")
        c = color(
            r.choice(["aea391", "988b7e", "786757", "b5a581", "666664", "827b6e"])
        )
        m.ball(
            p,
            [a, a * r.uniform(0.61, 0.9), a * r.uniform(0.43, 0.88)],
            c,
            9 if a > 0.16 else 6,
            6 if a > 0.16 else 4,
            r.random() * tau,
            "stone",
            0.135,
        )

    # A low gravel spit inside the bend, sorted from shingle to larger clasts.
    for i in range(308):
        x = r.uniform(3.12, 5.83)
        y = stream(x) + r.uniform(0.63, 1.68)
        p = foot(x, y)
        a = r.uniform(0.028, 0.14)
        if p[2] < WATER - 0.34 * a or any(
            (x - u) ** 2 + (y - v) ** 2 < (0.78 * (a + b)) ** 2 for u, v, b in stones
        ):
            continue
        stones.append((x, y, a))
        m.site(p, "stone")
        m.ball(
            p,
            [a, 0.82 * a, 0.54 * a],
            r.choice(["a89180", "958574", "c2b298", "958f85"]),
            7,
            4,
            i,
            "stone",
            0.17,
        )
    # Woody crowns visible in the eroding face, descending from buried roots.
    m.part("roots")
    for x in (1.74, 2.51, 3.48, 5.8, 6.62, 7.14, 9.52, 10.93):
        p = foot(x, stream(x) + 1.97)
        for j in range(7):
            dx = r.uniform(-0.64, 0.64)
            q = [
                foot(x + dx * t, p[1] - 0.67 * t)
                + xy(0, 0, 0.06 * sin(t * 3.14) - 0.028)
                for t in np.linspace(0, 1, 7)
            ]
            m.tube(
                q,
                [0.075, 0.057, 0.048, 0.034, 0.02, 0.012, 0.004],
                r.choice(["765338", "a18a62", "6e4429"]),
                5,
            )
            mid = q[3]
            m.rod(
                mid, foot(mid[0] + dx * 0.6, mid[1] - 0.21), [0.019, 0.004], "875932", 4
            )

    # Small protrusions in the exposed horizon. Centres lie inside the slab.
    for side in (0, 1):

        def face(t, depth, z, side=side):
            return np.array([X - depth, t, z] if side else [t, depth, z])

        for j in range(65):
            t = r.uniform(0.16, (Y if side else X) - 0.16)
            z = -0.76 + 0.074 * sin(t * 1.3) + r.uniform(-0.084, 0.074)
            if z > ground(*face(t, 0, 0)[:2]) - 0.11:
                continue
            s = r.uniform(0.028, 0.093)
            m.ball(
                face(t, 0.011, z),
                [s * 0.44, s, s * 0.68] if side else [s, s * 0.44, s * 0.68],
                r.choice(["796651", "8a7866", "7b705f", "554436"]),
                6,
                4,
                0,
                "stone",
                0.19,
            )
        for j in range(15):
            t = r.uniform(0.32, (Y if side else X) - 0.32)
            z = ground(*face(t, 0, 0)[:2])
            if z < -0.05:
                continue
            points = [
                face(
                    t + 0.086 * sin(1.44 * a + j),
                    0.006 + 0.009 * sin(a * 1.7),
                    z - 0.03 - 0.074 * a,
                )
                for a in range(7)
            ]
            m.tube(
                points, [0.022, 0.019, 0.015, 0.012, 0.009, 0.007, 0.002], "765337", 4
            )
            m.rod(
                points[2],
                points[3] + face(0.1, 0, -0.09) - face(0, 0, 0),
                [0.01, 0.002],
                "886c50",
                4,
            )
