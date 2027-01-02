"""Dressed shoulders, worn aggregate and the section beneath the highway."""

import numpy as np
from grade import INLET, ground
from PIL import Image, ImageDraw
from shared.atlas import H, W, cobbles, mix, noise, tile
from shared.geometry import X, Y
from shared.ground import smooth


def pavement(strip, cut, depth, p, gravel, horizon):
    # The chart has two rows, bottom then top. They have the same XY.
    p = p[len(p) // 2 :]
    t = np.linspace(0, len(p) - 1, W)
    y = np.interp(t, np.arange(len(p)), p[:, 1])
    z = np.interp(t, np.arange(len(p)), p[:, 2]) - depth
    # Root mat, clay subsoil and discontinuous lenses of washed gravel.
    # These belong to the vertical faces. A cut runs with the strata in z,
    # independent of the varying thickness of fill above.
    rng = np.random.default_rng(700 + cut)
    height = depth.shape[0]
    u = np.linspace(0, 12, W)
    d = depth + 0.064 * np.sin(1.93 * u) + 0.023 * np.sin(4 * u) + 0.46 * horizon
    fine = noise(z.shape, 1, rng)
    grade = z - 0.19 * np.sin(0.61 * u) + 0.16 * horizon + 0.012 * fine
    clay = mix(
        strip * [1.05, 1.01, 0.97], strip * [0.85, 0.82, 0.91], smooth((0.35 - d) * 17)
    )
    clay = mix(clay, strip * [0.87, 0.95, 1.05], smooth((-0.37 - grade) * 7))
    lenses = np.exp(-(((d - 0.41) / 0.089) ** 2)) + 0.74 * np.exp(
        -(((grade + 0.73) / 0.14) ** 2)
    )
    clay = mix(clay, gravel * [0.85, 0.72, 0.61], np.minimum(1, lenses) * 0.86)
    clay *= (1 + 0.11 * fine + 0.07 * np.sin(27 * grade + 0.38 * fine))[..., None]
    if cut == 1:
        # The catch basin discharges laterally through 450 mm pipe. Draw
        # the bedding, backfill and sawn end in metres on the true cut plane.
        r = np.hypot(y - INLET[1], z + 0.766)
        trench = smooth(
            (0.512 + (z + 0.85) * 0.42 - abs(y - INLET[1]) + 0.18 * horizon) * 32
        )
        trench *= smooth((z + 1.158) * 31) * smooth((depth - 0.115) * 28)
        clay = mix(clay, gravel * [1.26, 1.17, 1.11], trench)
        clay = mix(clay, gravel * 0.52, smooth((0.322 - r) * 66))
        clay = mix(
            clay,
            (1 + 0.064 * fine[..., None]) * [183, 174, 151],
            smooth((0.29 - r) * 131),
        )
        clay = mix(
            clay, (1 + 0.037 * fine[..., None]) * [56, 54, 49], smooth((0.23 - r) * 123)
        )
        bore = smooth((0.203 - r) * 86)
        clay = mix(clay, (1 + 0.56 * np.sin(10 * z)[..., None]) * [29, 29, 27], bore)
    # Broken stone inclusions and fine roots along the top of the section.
    surface = Image.fromarray(np.uint8(np.clip(clay, 0, 255)))
    pen = ImageDraw.Draw(surface)
    for j in range(290):
        x = rng.integers(0, W)
        v = rng.integers(3, height - 3)
        if cut == 1 and r[v, x] < 0.32:
            continue
        width = int(rng.uniform(1, 1 + 8 * rng.random() ** 2))
        h = max(1, int(width * rng.uniform(0.23, 0.8)))
        tone = tuple(int(c) for c in gravel[v, x] * rng.uniform(0.51, 0.96))
        pen.ellipse((x - width, v - h, x + width, v + h + 1), fill=(68, 53, 39))
        pen.ellipse((x - width, v - h, x + width, v + h - 1), fill=tone)
    for j in range(72):
        x = rng.uniform(0, W)
        roots = [(x, 0.0)]
        for i in range(rng.integers(3, 10)):
            x += rng.uniform(-11, 10)
            v = roots[-1][1] + rng.uniform(1, 5)
            if v >= height or depth[int(v), int(np.clip(x, 0, W - 1))] > 0.49:
                break
            roots.append((x, v))
        if len(roots) < 2:
            continue
        pen.line(roots, (45, 37, 24), width=3 if j % 5 else 5)
        pen.line(roots, (155, 123, 76), width=1 if j % 5 else 2)
    strip = np.asarray(surface, dtype=float)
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
    field *= [0.606, 0.803, 0.62] if restored else [1.04, 1.04, 0.81]
    if date == "mar":
        # Dry, flattened annual straw below the oat stems.
        field *= [1.36, 1.27, 1.16]
    if date == "jul":
        # Shallow windrows follow the bank after mowing.
        rake = np.sin(32 * (y + 0.025 * patch + 0.083 * np.sin(x * 1.79)) + 0.46 * grit)
        thatch = smooth((y - 5.7) * 1.2) * smooth(0.44 + 0.26 * patch + 0.45 * rake)
        field = mix(field, litter * [1.48, 1.38, 1.03], 0.54 * thatch)
    grass = smooth(0.61 + 0.193 * patch + 1.21 * worn - 0.42 * wet)
    meadow = mix(earth, field, grass)
    # Worn mineral soil and broken straw on the footway under the crew.
    # Cool the short grass where the outer shoulder dries.
    tread = smooth(1.07 - abs(y - 5.31 - 0.24 * np.sin(x * 2.4)) + 0.19 * patch)
    tread *= smooth((x - 0.6) * 1.45) * smooth(9.5 - x)
    track = tile(folder, "gravelly_sand", 439, shape) * [1.14, 1.13, 1.16]
    meadow = mix(meadow, track * 0.58 + earth * 0.42, 0.49 * tread)
    rng_lines = np.random.default_rng(4672)
    debris = Image.new("L", (W, H), 128)
    pen = ImageDraw.Draw(debris)
    for a, b, d, angle in rng_lines.uniform(
        [0.11, 4.1, 2, -3.14], [9.34, 6.84, 13, 3.14], (6700, 4)
    ):
        x0, y0 = a * W / X, b * H / Y
        pen.line(
            (x0, y0, x0 + d * np.cos(angle), y0 + d * np.sin(angle)),
            int(rng_lines.integers(42, 244)),
        )
    meadow *= (1 + ((np.asarray(debris, dtype=float) - 128) / 236) * tread)[..., None]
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
    fringe = 2.91 + 0.077 * np.sin(x * 1.53) + 0.075 * patch + 0.09 * grain
    # Rectangular saw cuts, with an uneven line of oxidised binder around
    # each repair. Wind collects little oak leaves at the rail posts.
    for u, v, w, h in [(3.33, 2.09, 1.44, 0.52), (10.91, 1.28, 0.88, 0.39)]:
        edge = (
            np.maximum(abs(x - u + 0.036 * patch) - w, abs(y - v + 0.026 * patch) - h)
            + 0.01 * grain
        )
        inside = smooth((0.019 - edge) * 83)
        tar = smooth((0.027 - abs(edge)) * 64)
        road *= (1 - 0.185 * inside - 0.284 * tar)[..., None]
    c = mix(road, verge, smooth((y - 3.01 + worn * 0.49) * 21))
    c = mix(c, shoulder, smooth((y - fringe) * 21) * smooth((3.27 - y) * 14))
    if date == "jul":
        # Broken boot marks in the loose shoulder parallel to the bags.
        for j in range(12):
            a = 2.6 + j * 0.53
            b = 4.86 + 0.24 * np.sin(0.94 * j) + 0.114 * (-1) ** j
            row, col = int(b * 110.6), int(a * 110.6)
            where = np.s_[row - 20 : row + 20, col - 20 : col + 20]
            u, v = x[where] - a, y[where] - b
            v = v - 0.25 * u * np.cos(j)
            sole = np.minimum(
                np.hypot((u + 0.092) / 0.062, v / 0.049),
                np.hypot((u - 0.064) / 0.084, v / 0.056),
            )
            c[where] *= (
                1
                - 0.46
                * smooth((1.1 - sole) * 9)
                * smooth(0.87 + np.cos(187 * u + abs(v) * 50) + grain[where] * 0.32)
            )[..., None]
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
    if date == "mar":
        c *= 1 + slope[..., None] * [0.195, 0.183, 0.14]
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
    if date in ("sim", "dec"):
        # Bounce light on the grassy slope beneath the oaks.
        light = light + (smooth((y - 4.2) * 0.68) * (0.15 + 0.041 * patch))[..., None]
    if date == "mar":
        light += (0.113 * slope)[..., None]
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
        runoff = sample(c, x, y, metal)[0]
        wet = smooth((0.39 - v + d * 0.25 + 0.33 * (runoff - 1)) * 3)
        c *= np.clip(0.94 + 1.63 * d + 0.47 * (runoff - 1), 0.42, 1.48)[..., None]
        c *= 1 - wet[..., None] * [0.47, 0.4, 0.51]
        lip = np.minimum(1 - v, np.minimum(u, 1 - u))
        return c * (1 - 0.24 * smooth((0.1 - lip + d * 0.13) * 12))[..., None]

    def body(c, x, y):
        rough, v, u = sample(c, x, y, metal)
        dust = smooth((0.41 - v + 0.54 * (rough - 1)) * 3)
        c *= np.clip(1.0 + 0.49 * (rough - 1), 0.78, 1.24)[..., None]
        c *= 1 - dust[..., None] * [0.28, 0.31, 0.395]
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
                1.03
                + 1.24 * (grain - 1)
                + 0.094 * np.sin(128 * _u + 8 * _v + grain * 5),
                0.44,
                1.72,
            )[..., None]
        )

    def glass(c, x, y):
        grain, v, u = sample(c, x, y, concrete)
        # Slant of the horizon and the reflected tree line across the glass.
        sky = smooth(12 * (v - 0.39 - 0.091 * np.cos(13 * u) - 0.47 * (grain - 1)))
        c *= (1 - 0.3 * smooth((0.049 - abs(u - 0.46 + 0.19 * v)) * 36))[..., None]
        return c * (0.83 + 0.36 * sky[..., None]) + sky[..., None] * [23, 26, 24]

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

    # Keep a second scale of real scan detail for grazing close views.
    grain = []
    for scan in [intensity("forest_ground_04"), oak, concrete, metal]:
        band = scan[93:165, 54:126]
        grain.append(
            np.clip(128 + (band - band.mean()) * 36 / max(0.01, band.std()), 12, 243)
        )

    return {
        "grain": grain,
        "contacts": contacts,
        "cone": rubber,
        "concrete": cast,
        "body": body,
        "timber": timber,
        "oak": bark,
        "glass": glass,
        "iron": iron,
    }


def contacts(terrain, m, date):
    """Small contact penumbrae under hard edges and roots at atlas resolution."""

    def falloff(x, y, rx, ry, density):
        a, b = x * ((W - 1) / X), y * ((H - 1) / Y)
        rx *= (W - 1) / X
        ry *= (H - 1) / Y
        i, j = max(0, int(a - 2 * rx)), max(0, int(b - 2 * ry))
        u, v = min(W, int(a + 2 * rx + 2)), min(H, int(b + 2 * ry + 2))
        if i >= u or j >= v:
            return
        r, c = np.ogrid[j:v, i:u]
        distance = ((c - a) / rx) ** 2 + ((r - b) / ry) ** 2
        terrain[j:v, i:u] *= (1 - density * np.exp(-1.14 * distance))[..., None]

    if date != "mar":
        falloff(*INLET, 1.07, 0.783, 0.48)
    falloff(10.74, 7.52, 0.86, 0.26, 0.55)
    for sign in [-1, 1]:
        for t in np.linspace(0, 1, 12):
            falloff(
                10.74 + sign * (0.744 + 0.476 * t), 7.57 - 1.14 * t, 0.148, 0.18, 0.42
            )
    for x, y, size in [(2.48, 9.49, 0.43), (8.56, 10.49, 0.3)]:
        falloff(x, y, 1.51 * size, 1.51 * size, 0.69)
    if date == "mar":
        falloff(5.53, 4.87, 0.41, 0.42, 0.63)
        falloff(7.58, 5.33, 0.43, 0.32, 0.55)
    vegetation = []
    for part, kind, (x, y, z) in m.sites:
        if kind == "stone":
            vegetation.append((x, y))
        elif kind in ("bunchgrass", "clump"):
            falloff(x, y, 0.14, 0.12, 0.27)
    points = iter(vegetation)
    for start, n, k, mat, _ in m.charts:
        if mat == "stone":
            x, y = next(points)
            lo, hi = np.ptp(np.asarray(m.verts[start : start + n * k])[:, :2], axis=0)
            falloff(x, y, lo * 0.65 + 0.009, hi * 0.66 + 0.009, 0.72)
    for part, faces in m.parts.items():
        if part.startswith("keep_0") and part != "keep_03":
            pts = np.asarray(m.verts)[np.unique(faces)]
            z = pts[:, 2] - ground(*pts[:, :2].T)
            for a, b, _ in pts[(z > -0.06) & (z < 0.067)]:
                falloff(a, b, 0.077, 0.073, 0.085)
        if part == "refuse":
            v = np.asarray(m.verts)[np.unique(faces)]
            for a, b, c in v[::5]:
                if c < 0.081:
                    falloff(a, b, 0.109, 0.077, 0.16)

    if date == "mar":
        # The silt is suspended at the surface, above the shadows on the bed.
        region = np.s_[410:860, 950:1410]
        x, y = np.meshgrid(
            np.linspace(0, X, W)[region[1]], np.linspace(0, Y, H)[region[0]]
        )
        ripple = np.cos(46 * y + x * 1.5 + 1.9 * np.sin(12 * x + 5 * y))
        drift = np.sin(x * 3 + y) * np.sin(8 * y + x + 0.4 * ripple)
        silt = (110 + 8 * ripple + 11 * drift)[..., None] * [1.05, 0.803, 0.54]
        terrain[region] = mix(
            terrain[region], silt, 0.67 * smooth((-0.089 - ground(x, y)) * 19)
        )
