"""Oxides and concrete dust on the works, meadow over gravel and old fill."""

from functools import partial

import numpy as np
from grade import NURSERY, WELL, path
from PIL import Image, ImageDraw
from shared.atlas import H, W, mix, noise, tile
from shared.geometry import X, Y
from shared.ground import smooth


def pavement(restored, strip, cut, depth, p, gravel, horizon):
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
    # Show the change of fill in section. The clay remains below the
    # excavation and the asphalt stays on its original base by the road.
    street = smooth((y - 0.65 + 1.08 * horizon) * 9)
    fill = mix(stone * 0.83, clay * [1.18, 1.03, 0.86], smooth((seam - 0.42) * 7))
    if restored:
        top = strip * [0.71, 0.79, 0.73] + gravel * 0.132
        fill = mix(fill, top, smooth((0.496 - seam) * 38))
        marker = smooth((0.019 - abs(seam - 0.49 - 0.13 * horizon)) * 102)
        fill = mix(fill, np.array([211, 172, 91]), 0.83 * marker)
    else:
        fill = mix(fill, gravel * [0.77, 0.67, 0.59], smooth((0.55 - seam) * 6))
        cap = (1 + 0.104 * fine)[..., None] * [136, 132, 123]
        fill = mix(fill, cap, smooth((0.166 - depth + 0.11 * horizon) * 82))
        fill *= (
            1
            - 0.33
            * smooth((0.019 - abs(depth - 0.162 + 0.109 * horizon)) * 83)[..., None]
        )
    c = mix(c, fill, street)
    face = Image.fromarray(np.uint8(np.clip(c * (1 + 0.092 * fine[..., None]), 0, 250)))
    draw = ImageDraw.Draw(face)
    for j in range(314):
        a, b = rng.integers([0, 6], [W, 109])
        r = rng.uniform(1.2, 7)
        col = tuple(int(v) for v in gravel[b, a] * rng.uniform(0.47, 0.96))
        draw.ellipse((a - r, b - 0.47 * r, a + r, b + 0.58 * r), fill=(51, 42, 31))
        draw.ellipse((a - r, b - 0.55 * r, a + r, b + 0.15 * r), fill=col)
    if not restored:
        for _ in range(162):
            a, b = rng.integers([0, 18], [W, 56])
            if y[a] < 0.78:
                continue
            w = rng.uniform(4, 16)
            v = rng.uniform(-0.61, 0.61) * w
            pts = [
                (a - w, b - v),
                (a + 0.69 * w, b + v - 3),
                (a + w, b + v),
                (a + 0.43 * w, b + v + 5),
                (a - w, b - v + 4),
            ]
            draw.polygon(
                pts,
                tuple(
                    rng.choice(
                        [(119, 69, 48), (137, 94, 68), (101, 53, 36), (133, 125, 112)]
                    )
                ),
                outline=(63, 45, 36),
            )
            draw.line(pts[:2], (164, 128, 99))
    for j in range(63 if restored else 0):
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
            water = (
                np.hypot((x - 8.21) * 0.644, (y - 4.43) * 2.04)
                + 0.28 * stain
                + 0.07 * grain
            )
            reflection = (
                74 + 27 * np.sin(0.73 * x + 1.74 * y) + 14 * np.sin(x * 7.13 + 0.74 * y)
            )
            slab = mix(
                slab,
                reflection[..., None] * [0.89, 0.96, 0.99],
                0.8 * smooth((1.32 - water) * 6),
            )
            slab *= 1 - 0.23 * smooth((1.7 - water) * 2.6)[..., None]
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
        lit = c * (light + 0.06) * [1.034, 1.036, 1.048]
    else:
        low = photo("leafy_grass", 433) * [0.56, 0.74, 0.53]
        cover = mix(
            low,
            photo("forest_ground_04", 361) * [0.87, 1.04, 0.72],
            0.47 * smooth(0.16 + 0.34 * large + 0.28 * stain),
        )
        d = path(x, y)
        d = np.minimum(d, np.hypot((x - 8.19) * 0.73, y - 5.72) - 0.86)
        mown = smooth((0.796 - d + wear * 1.26 + 0.134 * large) * 2.04)
        track = smooth((0.529 - d + 0.155 * stain + 0.11 * large) * 1.3)
        c = mix(cover, ground * 0.43 + low * 0.57, mown)
        c = mix(c, sand * 0.57 + ground * 0.43, track * 0.77)
        # Follow the path centreline right through the cut at the west.
        west = smooth((3.73 - x) * 0.48)
        track = smooth((0.562 - d + 0.036 * stain) * 5)
        c = mix(c, low * 0.84, west * 0.57 * (1 - track))
        c = mix(c, ground * 0.36 + sand * 0.57 + low * 0.07, west * track * 0.84)
        chips = photo("wood_chips", 288) * [0.83, 0.81, 0.76]
        for a, b, *_ in NURSERY:
            ring = smooth(
                (0.56 - np.hypot(x - a, y - b) + 0.056 * grain + 0.07 * stain) * 19
            )
            c = mix(c, chips, ring)
        c = mix(road, mix(sand, c, smooth((y - 0.663 + wear * 1.9) * 3.2)), margin)
        c *= 1 + (0.091 * large + 0.047 * grain + 0.048 * grit)[..., None]
        lit = (
            c
            * (light + 0.143)
            * ([1.51, 1.565, 1.436] if date != "eve" else [1.49, 1.43, 1.57])
        )
    # Lost aggregate and vegetation breaking through the old street lip.
    joints = abs(np.sin(1.89 * x + 0.84 * np.sin(3 * y) + 0.036 * grain))
    if date not in ("mar", "jul"):
        seams = smooth((0.155 - joints + wear) * 14) * smooth((0.64 - y) * 18)
        lit = mix(lit, low * light, seams * 0.93)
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

    def plate(c, x, y, base=False, roof=False):
        # Singly seeded patches across a whole plate. Some welds are intact,
        # others have a blister or a trail beneath an exposed rivet.
        g, u, v = local(c, x, y, rust)
        scar = local(c, x, y, concrete)[0]
        idx = (x + 3 * y)[:, None, None]
        r = np.random.default_rng(735 + 91 * base + 4 * roof)

        def states():
            return r.random((len(x), 1, 1))

        joint = np.zeros_like(g)
        for dist, t in [(u, v), (1 - u, v), (v, u), (1 - v, u)]:
            wet = (
                0.36
                + 0.34 * np.sin(7 * t + idx * 1.14)
                + 0.29 * np.cos(16 * t + idx * 0.34)
                + 0.29 * scar
            )
            joint += smooth((0.084 - dist) * 16) * wet * (0.12 + 1.12 * states())
        for _ in range(5):
            centre = states()
            width = 0.005 + 0.026 * states()
            run = np.exp(-(((u - centre - 0.0019 * np.sin(v * 22 + idx)) / width) ** 2))
            joint += (
                run * smooth((v - 0.28 - 0.6 * states()) * 3) * (0.25 + 0.55 * states())
            )
        blisters = (
            0.43
            + 0.31 * np.cos(6.2 * u + idx * 1.13)
            + 0.19 * np.sin(10 * u + 4 * v + idx * 0.56)
            + 0.19 * np.cos(14 * v + idx * 1.34)
        )
        joint += blisters * (
            0.28 + 0.32 * states() + 0.78 * base * (1 - v) + 0.55 * roof * v
        )
        wear = joint + 0.61 * (g - 1) + 0.37 * (scar - 1)
        pitting = smooth((wear - 0.47) * 3.83)
        bloom = smooth((wear - 0.26) * 2.36)
        faded = c * [0.97, 0.982, 0.94]
        oxide = c * [0.874, 0.452, 0.244]
        coat = mix(faded, faded * [1, 0.851, 0.746], bloom)
        return (
            mix(coat, oxide, pitting)
            * np.clip(0.86 + 0.34 * (g - 1) + 0.13 * scar, 0.58, 1.34)[..., None]
        )

    def coping(c, x, y):
        g, _u, v = local(c, x, y, concrete)
        # Stone of the same quarry. Dust and ingrained dirt mostly at
        # the bottom edge. Back off the red reflection from the wall.
        l = c.mean(axis=-1)
        return np.minimum(
            196,
            (0.29 * 140 + 0.71 * l)
            * (0.932 + 0.068 * g - 0.123 * smooth((0.29 - v) * 7)),
        )[..., None] * [1.07, 1.01, 0.912]

    def drum(c, x, y):
        g, _u, v = local(c, x, y, rust)
        patina = local(c, x, y, concrete)[0]
        grime = smooth(
            (0.78 - g + 0.47 * (patina - 1) + 0.39 * smooth((0.21 - v) * 5)) * 4
        )
        return (
            mix(c, np.array([102, 61, 41]), grime * 0.89)
            * np.clip(0.78 * g + 0.22 * patina, 0.5, 1.31)[..., None]
        )

    def polymer(c, x, y):
        # Moulded plastic, with grit at the skirt and fine scuffs in
        # several directions. No metallic rust or grain on the cooler.
        g, u, v = local(c, x, y, concrete)
        rng = np.random.default_rng(722)
        dust = smooth((0.217 - v + 0.051 * g) * 7)
        tone = np.clip(0.963 + 0.037 * g - 0.18 * dust, 0.71, 1.08)
        for _ in range(12):
            a, b, k = rng.random((3, len(x), 1, 1))
            d = v - b - (u - a) * (k - 0.5) * 1.8
            tone += (
                0.196
                * smooth((0.014 - abs(d)) * 120)
                * smooth((0.072 - abs(u - a)) * 28)
            )
        return c * tone[..., None]

    def painted(c, x, y):
        g, u, v = local(c, x, y, rust)
        grit = local(c, x, y, concrete)[0]
        rng = np.random.default_rng(811)
        # Corner folds of a square sleeve share a quarter of the chart.
        edge = np.minimum(np.minimum(v, 1 - v), abs(u * 4 - np.rint(4 * u)) * 0.24)
        chips = 0.34 * smooth((0.021 - edge) * 76) + 0.46 * smooth((0.19 - v) * 7)
        chips = (
            chips + 0.55 * (1 - g) + 0.21 * (grit - 1) + rng.normal(0, 0.097, g.shape)
        )
        rusted = smooth((chips - 0.65) * 12)
        steel = mix(c, c * [0.68, 0.64, 0.62], 0.61 * smooth((chips - 0.47) * 9))
        return (
            mix(steel, np.array([87, 57, 34]), rusted) * (0.91 + 0.09 * grit)[..., None]
        )

    def sheet(c, x, y):
        g, u, v = local(c, x, y, concrete)
        tension = u + 0.04 * np.sin(23 * v + 6 * u) + 0.012 * np.cos(41 * v + 11 * u)
        creases = np.sin(64 * tension - 12 * v) * np.cos(8 * v + 17 * u)
        return c * (0.73 + 0.269 * g + 0.047 * creases + 0.055 * creases**7)[..., None]

    def sacking(c, x, y):
        g, u, v = local(c, x, y, concrete)
        weft = 0.083 * np.sin(72 * u + 13 * v)
        dart = 1 - 0.31 * np.exp(-abs(0.31 + 0.108 * np.sin(12 * u) - v) * 49)
        return c * (dart * (0.68 + 0.32 * g + weft))[..., None]

    def bark(c, x, y):
        return c * local(c, x, y, oak)[0][..., None]

    grain = []
    for t in [scan("forest_ground_04"), oak, concrete, rust]:
        a = t[51:123, 91:163]
        grain.append(np.clip(128 + (a - a.mean()) * 35 / a.std(), 12, 243))
    return {
        "grain": grain,
        "section": partial(pavement, date not in ("mar", "jul")),
        "contacts": contacts,
        "tank": plate,
        "roofline": partial(plate, roof=True),
        "coping": coping,
        "polymer": polymer,
        "tankbase": partial(plate, base=True),
        "drum": drum,
        "coating": painted,
        "rust": oxidize,
        "sheet": sheet,
        "sacking": sacking,
        "oak": bark,
    }


def contacts(ground, m, date):
    # Tight occlusion under posts, leaf crowns and the edges of pads.
    def shade(x, y, w, h, d, box=False):
        sx, sy = (W - 1) / X, (H - 1) / Y
        i, j = max(0, int((x - w * 1.82) * sx)), max(0, int((y - h * 1.82) * sy))
        v, u = np.ogrid[
            j : min(H, int((y + h * 1.82) * sy) + 1),
            i : min(W, int((x + w * 1.82) * sx) + 1),
        ]
        a, b = (u / sx - x) / w, (v / sy - y) / h
        f = np.maximum(abs(a), abs(b)) if box else np.hypot(a, b)
        region = ground[j : j + len(v), i : i + u.shape[1]]
        region *= (1 - d * np.exp(-2.64 * np.maximum(f - 0.72, 0) ** 2))[..., None]

    if date == "mar":
        shade(3.24, 2.98, 1.93, 1.04, 0.68, True)
        shade(3.17, 7.43, 1.99, 1.99, 0.51)
        for x in [5.89, 9.92]:
            for y in [6.62, 8.24]:
                shade(x, y, 0.291, 0.303, 0.56, True)
        shade(10.53, 2.84, 0.51, 0.58, 0.65, True)
    elif date == "jul":
        for x, y in [(8.62, 8.12), (9.93, 8.17), (11.34, 8.01), (9.61, 6.38)]:
            shade(x, y, 0.49, 0.6, 0.56, True)
        shade(10.12, 1.076, 1.98, 0.67, 0.49, True)
        for x in [9.05, 11.34]:
            shade(x, 3.33, 0.162, 1.193, 0.6, True)
    else:
        shade(*WELL, 0.485, 0.485, 0.53, True)
        for x, y in [(0.567, 0.578), (0.567, -0.578), (-0.567, 0.578)]:
            shade(WELL[0] + x, WELL[1] + y, 0.114, 0.118, 0.78)
    v = np.array(m.verts)
    for n in ("cooler", "case", "pail", "enclosure", "sampler", "sheet"):
        if n not in m.parts or date == "sim":
            continue
        pts = v[np.unique(m.parts[n])]
        if n in ("cooler", "case", "pail"):
            x, y = np.mean(pts[:, :2], axis=0)
            w, h = np.ptp(pts[:, :2], axis=0) * 0.54
            shade(x, y, w, h, 0.65, n != "pail")
        else:
            for x, y, z in pts[pts[:, 2] < 0.025][::3]:
                shade(x, y, 0.09, 0.086, 0.24)
    for n, t, (x, y, z) in m.sites:
        if t in ("oak", "cottonwood", "willow"):
            shade(x, y, 0.28, 0.28, 0.61)
        if t in ["clump", "joint", "bunch", "deer grass"]:
            shade(x, y, 0.104, 0.098, 0.23)
