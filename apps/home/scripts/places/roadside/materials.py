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
        * smooth((3.84 - y + horizon) * 37),
    )
    return mix(strip, aggregate, smooth((4.91 - y + horizon * 2 - depth) * 3))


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
    zone = (dist < 1.95) | ((y > 3.72) & (y < 5.89))
    rocks = cobbles(x[zone], y[zone], rng)
    shoulder[zone] = mix(shoulder[zone], rocks, 0.48 + 0.1 * patch[zone])
    verge = mix(
        shoulder,
        meadow,
        smooth((y - 4.47 + worn * 2.8 + 0.13 * np.sin(1.63 * x)) * 0.82),
    )
    verge[zone] = mix(verge[zone], rocks * [0.83, 0.84, 0.82], wet[zone])
    verge *= (1 - (0.62 if date == "mar" else 0.29) * wet)[..., None]
    # Aggregate, oxidised tire paths and cracked sealant.
    road = tile(folder, "asphalt_02", 625, shape) * [0.77, 0.82, 0.93]
    track = np.exp(-(((y - 0.57 + 0.047 * patch) / 0.19) ** 2))
    road *= (1 + 1.5 * worn - 0.173 * track)[..., None]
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
            1 - 0.49 * smooth(1.7 - abs(dx) * 58) * smooth(2.73 - y + 0.27 * patch)
        )[..., None]
    line = smooth((0.081 - abs(y - 1.025) + worn * 0.052) * 180)
    paint = np.stack([204 + 16 * grain, 202 + 12 * grain, 184 + 11 * grain], axis=-1)
    road = mix(road, paint, line * smooth(1.4 + grit * 0.35 + worn * 2) * 0.94)
    # Milled scallops. Dark wall, exposed lip and a dust-filled centre.
    d = ((x + 0.1524) % 0.3048) - 0.1524
    rho = np.maximum(abs(d) / 0.089, abs(y - 1.355) / 0.18)
    road *= (1.0 + smooth((1.11 - rho) * 9) * (0.29 * np.sin(d * 33) - 0.25))[..., None]
    road *= (1 + 0.23 * smooth((y - 2.97) * 1.5 + 0.08 * patch))[..., None]
    c = mix(road, verge, smooth((y - 3.81 + worn * 0.49) * 21))
    if date == "mar":
        glint = noise(shape, 6, rng)
        reflected = np.sin(29 * y + 3 * x + glint * 0.86 + patch)
        c = mix(
            c,
            np.array([108, 133, 139]) + reflected[..., None] * [14, 18, 17],
            0.68 * smooth((-0.094 - z + 0.16 * worn) * 36),
        )
    sun = (
        [1.31, 1.3, 1.19]
        if date in ("dec", "sim")
        else ([1.03, 1.09, 1.13] if date == "eve" else [1.11, 1.1, 1.06])
    )
    lit = c * light * sun
    return np.minimum(lit, 195) + 51 * (1 - np.exp(-np.maximum(0, lit - 195) / 51))
