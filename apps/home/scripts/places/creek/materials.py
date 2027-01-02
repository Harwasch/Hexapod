"""Stream bed and wakes."""

import numpy as np
from fieldwork import SITES
from shared.atlas import H, W, cobbles, mix, noise, tile
from shared.geometry import WATER, X, Y
from valley import ground, section, smooth, stream


def dirt(folder, date, light):
    rng = np.random.default_rng(570)
    shape = (H, W)
    y, x = np.indices(shape, dtype="f")
    x, y = x * (X / (W - 1)), y * (Y / (H - 1))
    s, d = section(x, y)
    z = ground(x, y)
    v = (
        noise(shape, 38, rng) * 0.12
        + noise(shape, 165, rng) * 0.24
        + noise(shape, 6, rng) * 0.1
    )
    path = np.abs(y - 1.55 - 0.28 * np.sin(x * 1.4) + 0.22 * v)
    worn = smooth(1.18 - 1.38 * path + 0.36 * v) * smooth(x - 1.45) * smooth(13.8 - x)
    grass = smooth(0.87 + v + 0.17 * np.sin(y * 1.5) - worn)
    c = mix(
        tile(folder, "brown_mud_dry", 425, shape),
        tile(folder, "leafy_grass", 564, shape),
        grass,
    )
    c = mix(
        c, tile(folder, "gravelly_sand", 350, shape) * [0.89, 1.05, 1.23], worn * 0.88
    )
    c = mix(c, tile(folder, "forest_ground_04", 600, shape), smooth(1.85 - d + v))
    # Broken heel and toe marks along the compacted centreline.
    for j in range(13):
        u = 3.83 + j * 0.564
        w = 1.55 + 0.28 * np.sin(u * 1.4) + 0.117 * (-1) ** j
        a = 0.24 * np.cos(u * 1.4) + 0.1 * (-1) ** j
        region = np.s_[
            int((w - 0.28) * 110) : int((w + 0.28) * 110),
            int((u - 0.28) * 110) : int((u + 0.28) * 110),
        ]
        dx = x[region] - u
        dy = y[region] - w
        toe = dx + a * dy
        width = dy - a * dx
        shoe = np.minimum(
            np.hypot((toe - 0.063) / 0.097, width / 0.059),
            np.hypot((toe + 0.09) / 0.057, width / 0.048),
        )
        tread = smooth(1.9 - 1.53 * shoe + v[region]) * (0.6 + 0.4 * np.sin(221 * toe))
        c[region] *= (1 - 0.29 * tread)[..., None]
    if date == "jul":
        c = mix(
            c,
            tile(folder, "wood_chips", 621, shape) * [1.66, 1.86, 2.3],
            smooth(2.98 - d + v) * smooth(d * 2 - 0.35),
        )
        # Frayed open weave on the graded banks. The strands follow the
        # terrain exactly, so there is no second coplanar skin to z-fight.
        u = (x + 0.017 * v) * 21
        w = (s + 0.014 * v) * 17
        yarn = np.minimum(abs(u - np.round(u)), abs(w - np.round(w)))
        cover = (
            smooth((d - 0.4) * 7)
            * smooth((1.59 - d + 0.09 * v) * 7)
            * smooth((0.45 - np.cos(1.96 * x)) * 6)
        )
        c = mix(c, [182, 146, 93], cover * 0.84 * smooth((0.22 - yarn) * 7))
    damp = smooth(1.26 - (z - WATER) * 2.3 + v * 0.62)
    a, b = np.gradient(z)
    grade = smooth((np.hypot(a, b) * 110 - 0.15) * 1.28)
    c *= (1.15 + 0.15 * v - 0.27 * damp - 0.11 * grade)[..., None]
    wet = z <= WATER + 0.16
    stone = cobbles(x[wet] + 0.008 * v[wet], y[wet], rng)
    depth = smooth((WATER - z) * 2.5)
    gravel = mix(c[wet], stone, 0.86 * smooth((WATER + 0.16 - z[wet]) * 6.25))
    # The shallows still show individual stones. Sky light is scattered most in the pools.
    water = mix(
        gravel, gravel * [0.45, 0.49, 0.43] + [14, 23, 17], 0.28 + 0.72 * depth[wet]
    )
    c[wet] = mix(gravel, water, smooth((WATER + 0.01 - z[wet]) * 48))
    # Ribbons of reflected sky are broken into individual riffles by the shader.
    flicker = noise(shape, 8, rng)
    band = np.sin(28 * s + 5 * v + 1.65 * flicker)
    reflected = smooth((0.5 + 0.35 * band + 0.25 * v) * 1.4)
    sky = [217, 128, 75] if date == "eve" else [151, 185, 196]
    pool = smooth((WATER + 0.01 - z) * 45)
    sky = mix(
        np.asarray(sky),
        np.array([68, 91, 47]),
        smooth(0.44 + 0.49 * s + v + 0.2 * flicker) * 0.72,
    )
    if date == "sim":
        # Both states use the same little patch of disturbed soil at the base.
        # The five draggable items get only dynamic shadows.
        for u, w in SITES:
            region = np.s_[
                int((w - 0.34) * 110) : int((w + 0.34) * 110),
                int((u - 0.34) * 110) : int((u + 0.34) * 110),
            ]
            dist = np.hypot(x[region] - u, y[region] - w)
            c[region] *= (1 - 0.39 * smooth(1.37 - 8 * dist + 0.22 * v[region]))[
                ..., None
            ]
    if date in ("dec", "jul", "eve"):
        # Additional small contact penumbrae, below the resolution of the sky bake.
        for u, w, rx, ry in (
            (3.77, 2.03, 0.425, 0.113),
            (3.09, 0.79, 0.216, 0.22),
            (8.04, 0.77, 0.147, 0.145),
            (11.24, 3.53, 0.34, 0.21),
            (11.65, 2.3, 0.085, 0.15),
            (11.43, 1.59, 0.051, 0.12),
            (11.87, 1.59, 0.051, 0.12),
        ):
            dist = np.hypot(
                (x - u) / rx, (y - w - (0.14 * (x - u) if u == 3.77 else 0)) / ry
            )
            c *= (1 - 0.4 * smooth(2 - dist))[..., None]
    if date in ("dec", "sim"):
        # Sun on the planted banks. Roll off the brightest gravel and worn ground.
        sun = np.array([1.31, 1.29, 1.18]) + (grass * (1 - worn))[..., None] * [
            0.05,
            0.061,
            0.02,
        ]
        sun = mix(sun, np.array([1.31, 1.34, 1.29]), pool)
        lit = c * light * sun
        lit = np.minimum(lit, 192) + 51 * (1 - np.exp(-np.maximum(0, lit - 192) / 51))
        return mix(lit, sky, (0.07 + 0.126 * reflected) * pool)
    if date == "eve":
        light = light * (1 + pool[..., None] * [0.116, 0.143, 0.196])
    return mix(c * light, sky, (0.06 + 0.105 * reflected) * pool)


def wakes(m):
    """Pack wake strength, canopy reflection and depth into the free atlas corner."""
    y, x = np.mgrid[0:Y:240j, 0:X:320j]
    path = y - stream(x)
    w = np.zeros_like(x)
    for name, kind, (a, b, z) in m.sites:
        if kind != "stone" or z > WATER + 0.064:
            continue
        # Flow in channel coordinates. Bow wave, then two trailing arms.
        i, j = int(319 * a / X), int(239 * b / Y)
        region = np.s_[max(0, j - 30) : j + 38, max(0, i - 6) : i + 22]
        d = x[region] - a
        cross = np.abs(path[region] - b + stream(a))
        strength = np.exp(
            -(((cross - 0.124 - 0.37 * d) / 0.105) ** 2) - (d / 0.47) ** 2
        )
        w[region] = np.maximum(w[region], strength)
    branches = noise(x.shape, 6, np.random.default_rng(81))
    trees = smooth(0.48 + 0.34 * path + 0.14 * branches + 0.24 * np.sin(x * 1.07))
    deep = smooth((WATER - ground(x, y)) * 2.5)
    return np.stack([w, trees, deep], axis=-1) * 255
