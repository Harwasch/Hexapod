"""Dressed shoulders, worn aggregate and the section beneath the highway."""

import numpy as np
from grade import INLET, ground
from shared.atlas import H, W, cobbles, mix, noise, tile
from shared.geometry import X, Y
from shared.ground import smooth


def pavement(strip, cut, depth, p, gravel, horizon):
    t = np.linspace(0, len(p) - 1, W)
    y = np.interp(t, np.arange(len(p)), p[:, 1])
    base = gravel * [0.89, 0.92, 0.95] + strip * 0.16
    cap = gravel * [0.43, 0.46, 0.48]
    cap *= (1 - 0.28 * smooth((depth - 0.058) * 230))[..., None]
    aggregate = mix(strip, base, smooth((0.53 + 1.2 * horizon - depth) * 13))
    aggregate = mix(
        aggregate, base * 0.78, smooth((0.28 + 0.34 * horizon - depth) * 41)
    )
    aggregate = mix(
        aggregate,
        cap,
        smooth((0.148 + 0.16 * horizon - depth) * 86)
        * smooth((3.04 - y + horizon) * 37),
    )
    return mix(strip, aggregate, smooth((4.11 - y + horizon * 2 - depth) * 3))


def dirt(folder, date, light):
    rng = np.random.default_rng(6840)
    shape = (H, W)
    y, x = np.indices(shape, dtype="f")
    x *= X / (W - 1)
    y *= Y / (H - 1)
    z = ground(x, y)
    grit = noise(shape, 1.1, rng)
    patch = noise(shape, 63, rng) + 0.43 * noise(shape, 17, rng)
    grain = noise(shape, 3, rng)
    worn = 0.045 * patch + 0.036 * grain + 0.016 * grit
    dist = np.hypot(x - INLET[0], (y - INLET[1]) * 0.77)
    wet = smooth((1.77 - dist) * 0.78 + 1.7 * worn)
    restored = date not in ("mar", "jul")
    litter = tile(folder, "forest_ground_04", 382, shape)
    earth = tile(folder, "brown_mud_dry", 460, shape) * [1, 1.03, 1.06]
    field = tile(folder, "leafy_grass", 408, shape)
    field *= [0.68, 0.88, 0.61] if restored else [0.94, 0.92, 0.82]
    grass = smooth(0.64 + 0.27 * patch + 1.45 * worn - 0.42 * wet)
    meadow = mix(earth, field, grass)
    duff = smooth(0.9 - (np.hypot(x - 2.48, y - 9.49) - 0.65) * 0.45 + 0.29 * patch)
    meadow = mix(meadow, litter, duff)
    grade = np.hypot(*np.gradient(z)) * 110
    meadow *= (1 + 0.55 * worn - 0.116 * grade)[..., None]
    shoulder = tile(folder, "gravelly_sand", 312, shape) * [0.87, 1.07, 1.42]
    shoulder *= (1 + 1.21 * worn)[..., None]
    # A loose fan of crushed stone at the outlet and along the pavement joint.
    zone = (dist < 1.95) | ((y > 2.92) & (y < 5.09))
    rocks = cobbles(x[zone], y[zone], rng)
    shoulder[zone] = mix(shoulder[zone], rocks, 0.48 + 0.1 * patch[zone])
    verge = mix(
        shoulder,
        meadow,
        smooth((y - 3.67 + worn * 2.8 + 0.13 * np.sin(1.63 * x)) * 0.82),
    )
    verge[zone] = mix(verge[zone], rocks * [0.83, 0.84, 0.82], wet[zone])
    verge *= (1 - (0.62 if date == "mar" else 0.29) * wet)[..., None]
    # Aggregate, oxidised tire paths and cracked sealant.
    road = tile(folder, "asphalt_02", 625, shape) * [0.82, 0.809, 0.825]
    track = np.exp(-(((y - 0.203 + 0.047 * patch) / 0.19) ** 2))
    road *= (1 + 1.15 * worn - 0.23 * track)[..., None]
    # Thin maintenance overlay and a second path along the aged lane edge.
    repair = np.maximum(
        abs(x - 8.14 + 0.019 * grain) - 1.426, abs(y - 0.14 - 0.021 * patch) - 0.219
    )
    road *= (
        1 - 0.24 * smooth(-repair * 94) - 0.22 * smooth((0.035 - abs(repair)) * 47)
    )[..., None]
    road += (8 * np.exp(-(((y - 0.12 + 0.05 * worn) / 0.195) ** 2)))[..., None]
    for cx in [1.43, 6.21, 10.19, 11.66]:
        dx = (
            x
            - cx
            - 0.09 * np.sin(y * 4 + cx)
            - 0.16 * y
            - 0.046 * np.sin(y * 12 + cx)
            - 0.014 * grain
            - 0.017 * grit
        )
        road *= (
            1 - 0.38 * smooth(1.7 - abs(dx) * 78) * smooth(2.73 - y + 0.27 * patch)
        )[..., None]
    line = smooth((0.081 - abs(y - 0.458) + worn * 0.052) * 180)
    paint = np.stack([204 + 16 * grain, 202 + 12 * grain, 184 + 11 * grain], axis=-1)
    road = mix(road, paint, line * smooth(1.4 + grit * 0.35 + worn * 2) * 0.94)
    # Milled scallops. Dark wall, exposed lip and a dust-filled centre.
    d = ((x + 0.1524) % 0.3048) - 0.1524
    rho = np.maximum(abs(d) / 0.089, abs(y - 0.791) / 0.18)
    road *= (1.0 + smooth((1.11 - rho) * 9) * (0.29 * np.sin(d * 33) - 0.25))[..., None]
    road *= (1 + 0.23 * smooth((y - 2.17) * 1.5 + 0.08 * patch))[..., None]
    c = mix(road, verge, smooth((y - 3.01 + worn * 0.49) * 21))
    if date == "mar":
        glint = noise(shape, 6, rng)
        reflected = np.sin(29 * y + 3 * x + glint * 0.86 + patch)
        c = mix(
            c,
            np.array([115, 99, 65])
            + reflected[..., None] * [11, 12, 13]
            + glint[..., None] * 3,
            0.79 * smooth((-0.082 - z + 0.12 * worn) * 42),
        )
    sun = (
        [1.31, 1.3, 1.19]
        if date in ("dec", "sim")
        else ([1.03, 1.09, 1.13] if date == "eve" else [1.11, 1.1, 1.06])
    )
    # The slope behind the rail is in skylight. Preserve penumbrae and
    # warm sun flecks in the meadow without clipping the lane stripe.
    slope = smooth((y - 3.28) * 0.61)
    if date in ("dec", "sim"):
        c *= 1 + slope[..., None] * [0.24, 0.242, 0.19]
        c *= 1 + smooth((y - 8) * 0.35)[..., None] * [0.06, 0.064, 0.12]
    elif date == "eve":
        c *= 1 + slope[..., None] * [0.19, 0.22, 0.24]
    if date != "sim":
        # Thin contact penumbrae for the tyres, timber rail and posts.
        spots = [(0.785 + j * 1.905, 3.606, 0.14, 0.164) for j in range(7)]
        if date == "jul":
            spots += [
                (u, v, 0.275, 0.167) for u in (1.107, 4.407) for v in (0.92, 2.66)
            ]
        for a, b, rx, ry in spots:
            region = np.s_[
                max(0, int((b - ry * 3) * 110)) : int((b + ry * 3) * 111),
                max(0, int((a - rx * 3) * 110)) : int((a + rx * 3) * 111),
            ]
            d = np.hypot((x[region] - a) / rx, (y[region] - b) / ry)
            c[region] *= (1 - 0.57 * smooth(1.74 - d))[..., None]
    lit = c * light * sun
    return np.minimum(lit, 195) + 51 * (1 - np.exp(-np.maximum(0, lit - 195) / 51))


def finish(folder, date):
    """Modulate unique face charts. Weathering runs down the local vertical axis."""

    def intensity(asset):
        t = tile(folder, asset, 325, (325, 325)).mean(axis=2)
        return np.clip(t / t.mean(), 0.49, 1.54)

    concrete = intensity("rough_concrete")
    oak = intensity("jolcham_oak_bark_01")
    metal = intensity("rusty_metal_sheet")
    wood = intensity("rough_wood")

    def sample(c, x, y, scan):
        h, w = c.shape[1:3]
        v, u = np.indices((h, w))
        a = x[:, None, None] + u
        b = y[:, None, None] + v
        return scan[b % 325, a % 325], v / h, u / w

    def cast(c, x, y):
        grain, v, u = sample(c, x, y, concrete)
        d = grain - 0.98
        runoff = sample(c, x, y, wood)[0]
        wet = smooth((0.39 - v + d * 0.25 + 0.33 * (runoff - 1)) * 3)
        c *= np.clip(0.99 + 1.53 * d + 0.34 * (runoff - 1), 0.48, 1.52)[..., None]
        c *= 1 - wet[..., None] * [0.47, 0.4, 0.51]
        lip = np.minimum(1 - v, np.minimum(u, 1 - u))
        return c * (1 - 0.24 * smooth((0.1 - lip + d * 0.13) * 12))[..., None]

    def body(c, x, y):
        rough, v, u = sample(c, x, y, metal)
        dust = smooth((0.32 - v + 0.4 * (rough - 1)) * 3)
        c *= np.clip(1.03 + 0.28 * (rough - 1), 0.78, 1.24)[..., None]
        c *= 1 - dust[..., None] * [0.23, 0.26, 0.33]
        lip = np.minimum(np.minimum(v, 1 - v), np.minimum(u, 1 - u))
        c *= (
            1
            - 0.25 * smooth((0.074 - lip) * 47)
            + 0.13 * smooth((0.031 - abs(0.083 - lip)) * 38)
        )[..., None]
        return c

    def timber(c, x, y):
        grain, v, _u = sample(c, x, y, wood)
        return c * (0.82 + 1.29 * (grain - 0.89) + 0.16 * v)[..., None]

    def bark(c, x, y):
        grain, _v, _u = sample(c, x, y, oak)
        return (
            c
            * np.clip(
                1.01 + 1.09 * (grain - 1) + 0.09 * np.sin(61 * _u + 4 * _v + grain * 2),
                0.44,
                0.92,
            )[..., None]
        )

    def glass(c, x, y):
        grain, v, u = sample(c, x, y, concrete)
        sky = smooth(13 * (v - 0.42 - 0.06 * np.cos(19 * u) - 0.14 * (grain - 1)))
        return c * (0.83 + 0.36 * sky[..., None]) + sky[..., None] * [7, 14, 17]

    def iron(c, x, y):
        patina, _v, _u = sample(c, x, y, metal)
        return (
            c
            * (0.18 + 0.81 * patina[..., None])
            * (1 + smooth((0.69 - patina) * 6)[..., None] * [0.22, -0.25, -0.45])
        )

    def rubber(c, x, y):
        grain, v, _ = sample(c, x, y, metal)
        dust = smooth((0.51 - v + 0.19 * (grain - 1)) * 2.89)
        return (
            c
            * np.clip(0.99 + 0.56 * (grain - 1), 0.69, 1.23)[..., None]
            * (1 - dust[..., None] * 0.26)
        )

    return {
        "cone": rubber,
        "concrete": cast,
        "body": body,
        "timber": timber,
        "oak": bark,
        "glass": glass,
        "iron": iron,
    }
