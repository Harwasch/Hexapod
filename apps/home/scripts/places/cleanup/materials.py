"""Oxides and concrete dust on the works, meadow over gravel and old fill."""

import numpy as np
from grade import path
from PIL import Image, ImageDraw
from shared.atlas import H, W, mix, noise, tile
from shared.geometry import X, Y
from shared.ground import smooth


def pavement(strip, cut, depth, p, gravel, horizon):
    p = p[len(p) // 2 :]
    u = np.linspace(0, len(p) - 1, W)
    y = np.interp(u, np.arange(len(p)), p[:, 1])
    rng = np.random.default_rng(618 + cut)
    fine = noise(depth.shape, 1.2, rng)
    seam = depth + 0.24 * horizon + 0.047 * np.cos(0.017 * np.arange(W)) + 0.009 * fine
    # Saw-cut asphalt at the street with two lifts and coarse base.
    stone = gravel * [0.9, 0.86, 0.82]
    soil = mix(strip, stone, smooth((0.12 - abs(seam - 0.55)) * 10) * 0.7)
    clay = mix(
        soil,
        soil * [1.22, 1.12, 1.14],
        smooth((seam - 0.29) * 16) * smooth((0.8 - seam) * 8),
    )
    road = mix(clay, stone * 1.12, smooth((0.51 - seam) * 12))
    road = mix(road, stone * 0.74, smooth((0.31 - depth + 0.43 * horizon) * 31))
    cap = (gravel * 0.28 + 19) * (1 - 0.24 * smooth((depth - 0.056) * 191))[..., None]
    road = mix(road, cap, smooth((0.151 - depth + 0.12 * horizon) * 121))
    c = mix(clay, road, smooth((0.69 + depth * 0.64 - y + 1.1 * horizon) * 6))
    face = Image.fromarray(np.uint8(np.clip(c * (1 + 0.092 * fine[..., None]), 0, 250)))
    draw = ImageDraw.Draw(face)
    for j in range(314):
        a, b = rng.integers([0, 6], [W, 109])
        r = rng.uniform(1.2, 7)
        col = tuple(int(v) for v in gravel[b, a] * rng.uniform(0.47, 0.96))
        draw.ellipse((a - r, b - 0.47 * r, a + r, b + 0.58 * r), fill=(51, 42, 31))
        draw.ellipse((a - r, b - 0.55 * r, a + r, b + 0.15 * r), fill=col)
    for j in range(63):
        u = rng.uniform(0, W - 1)
        if y[int(u)] < 1:
            continue
        roots = [(u, 0)]
        for i in range(rng.integers(3, 9)):
            roots.append(
                (roots[-1][0] + rng.uniform(-8, 7), roots[-1][1] + rng.uniform(1.5, 5))
            )
        draw.line(roots, fill=(50, 38, 27), width=3)
        draw.line(roots, fill=(146, 110, 72), width=1)
    return np.asarray(face, float)


def dirt(folder, date, light):
    rng = np.random.default_rng(7635)
    shape = H, W
    y, x = np.indices(shape, dtype="f")
    x *= X / (W - 1)
    y *= Y / (H - 1)

    def photo(name, size):
        return tile(folder, name, size, shape)

    large = noise(shape, 120, rng)
    stain = noise(shape, 36, rng)
    grain = noise(shape, 4, rng)
    grit = noise(shape, 1, rng)
    wear = 0.052 * stain + 0.025 * grain + 0.018 * grit
    sand = photo("gravelly_sand", 375) * [0.87, 1.04, 1.27]
    ground = photo("brown_mud_dry", 473) * [1, 1.07, 1.17]
    road = photo("asphalt_02", 529) * [0.82, 0.78, 0.73]
    margin = smooth((y - 0.64 + wear * 0.34) * 43)
    if date in ("mar", "jul"):
        slab = photo("rough_concrete", 428) * [0.89, 0.85, 0.78]
        joint = np.minimum(
            abs((x + 0.64) % 3.16 - 1.58), abs((y + 0.88) % 3.41 - 1.705)
        )
        slab *= (1 - 0.49 * smooth((0.018 - joint + wear * 0.037) * 142))[..., None]
        hairline = Image.new("L", (W, H))
        draw = ImageDraw.Draw(hairline)
        for j in range(63):
            u, v = rng.uniform(0, W), rng.uniform(0, H)
            a = rng.uniform(-3.14, 3.14)
            for i in range(rng.integers(8, 38)):
                t = a + rng.uniform(-0.91, 0.91)
                point = (
                    u + rng.uniform(2, 11) * np.sin(t),
                    v + rng.uniform(2, 11) * np.cos(t),
                )
                draw.line(
                    [(u, v), point],
                    int(rng.integers(87, 221)),
                    width=int(rng.integers(1, 3)),
                )
                u, v = point
        slab *= (1 - np.asarray(hairline) / 298)[..., None]
        border = np.minimum.reduce([x - 0.48, 12.54 - x, y - 1.04, 11.49 - y])
        if date == "mar":
            for u, v, w, h in [
                (3.6, 7.54, 2.87, 2.21),
                (5.11, 3.62, 1.83, 0.97),
                (7, 4.4, 0.89, 0.51),
                (6.12, 6.61, 1.13, 1.44),
                (9.78, 7.38, 0.98, 1.5),
                (10.44, 2.44, 0.9, 0.42),
            ]:
                d = (
                    np.hypot((x - u) / w, (y - v) / h)
                    + 0.15 * stain
                    + 0.09 * grain
                    + 0.043 * grit
                )
                slab *= 1 - smooth((1.4 - d) * 1.85)[..., None] * [0.36, 0.45, 0.55]
                slab = mix(
                    slab, ground * [0.39, 0.43, 0.46], smooth((0.91 - d) * 6) * 0.68
                )
            dirt = mix(
                sand, photo("forest_ground_04", 386), smooth(0.47 + stain * 0.52)
            )
            c = mix(dirt, slab, smooth((border + wear * 0.69) * 18))
        else:
            broken = smooth((1.6 - border + large + 0.45 * stain + 1.1 * grain) * 0.49)
            patch = mix(ground, sand, smooth(0.46 + large * 0.31 + wear))
            c = mix(slab, patch, broken)
            # Pairs of wheel tracks from the demolition skip.
            wheel = np.abs(np.abs(x - 8.86 - 0.65 * np.sin(0.6 * y)) - 1.1)
            tread = smooth((0.206 - wheel + wear * 0.47) * 36) * smooth((8.9 - y) * 2)
            c *= (
                1
                - tread[..., None]
                * (0.18 + 0.11 * np.cos(y * 58 + wheel * 16))[..., None]
            )
        c = mix(road, c, margin)
        lit = c * (light + 0.06) * [1.15, 1.15, 1.13]
    else:
        low = photo("leafy_grass", 433) * [0.63, 0.84, 0.61]
        cover = mix(
            low,
            photo("forest_ground_04", 361) * [0.87, 1.04, 0.72],
            0.47 * smooth(0.16 + 0.34 * large + 0.28 * stain),
        )
        d = path(x, y)
        mown = smooth((1.35 - d + wear * 1.96 + 0.129 * large) * 1.18)
        track = smooth((0.66 - d + 0.16 * stain + 0.11 * large) * 1.3)
        c = mix(cover, ground * 0.43 + low * 0.57, mown)
        c = mix(c, sand * 0.57 + ground * 0.43, track * 0.77)
        c = mix(road, mix(sand, c, smooth((y - 0.663 + wear * 1.9) * 3.2)), margin)
        c *= 1 + (0.091 * large + 0.047 * grain + 0.048 * grit)[..., None]
        lit = (
            c
            * (light + 0.143)
            * ([1.44, 1.46, 1.32] if date != "eve" else [1.18, 1.16, 1.31])
        )
    return np.minimum(lit, 192) + 53 * (1 - np.exp(-np.maximum(0, lit - 192) / 53))


def finish(folder, date):
    def scan(asset):
        t = tile(folder, asset, 512, (512, 512)).mean(axis=2)
        return np.clip(t / t.mean(), 0.44, 1.72)

    rust = scan("rusty_metal_sheet")
    oak = scan("jolcham_oak_bark_01")
    concrete = scan("rough_concrete")

    def local(c, x, y, source):
        h, w = c.shape[1:3]
        v, u = np.indices((h, w))
        return (
            source[(y[:, None, None] + v) % 512, (x[:, None, None] + u) % 512],
            u / w,
            v / h,
        )

    def oxidize(c, x, y):
        g, _u, _v = local(c, x, y, rust)
        streak = local(c, x, y, concrete)[0]
        base = c * np.clip(0.28 + 0.74 * g, 0.46, 1.35)[..., None]
        return mix(
            base,
            base * [1.28, 0.64, 0.37],
            smooth((0.91 - g + 0.4 * (streak - 0.93)) * 4),
        )

    def shell(c, x, y):
        g, u, v = local(c, x, y, rust)
        rng = np.random.default_rng(174)
        bands = noise(g.shape[1:], 19, rng)
        runs = noise((52, 490), 2, rng)[(v * 51).astype(int), (u * 489).astype(int)]
        seam = np.minimum((4 * v) % 1, 1 - (4 * v) % 1)
        patina = 0.63 * (g - 1) + 0.229 * bands + 0.085 * runs
        attack = smooth(
            0.39
            + patina
            + 0.86 * smooth((0.088 - seam) * 9)
            + 0.56 * smooth((0.34 - v) * 4)
        )
        under = c * [0.84, 1.11, 1.16]
        metal = c * [1.17, 0.652, 0.37]
        return (
            mix(under, metal, attack)
            * np.clip(0.82 * g + 0.18 + 0.11 * runs, 0.47, 1.49)[..., None]
        )

    def sheet(c, x, y):
        g, u, v = local(c, x, y, concrete)
        return c * (0.77 + 0.24 * g + 0.074 * np.sin(u * 313 + v * 11))[..., None]

    def bark(c, x, y):
        return c * local(c, x, y, oak)[0][..., None]

    grain = []
    for t in [scan("forest_ground_04"), oak, concrete, rust]:
        a = t[51:123, 91:163]
        grain.append(np.clip(128 + (a - a.mean()) * 35 / a.std(), 12, 243))
    return {"grain": grain, "tank": shell, "rust": oxidize, "sheet": sheet, "oak": bark}
