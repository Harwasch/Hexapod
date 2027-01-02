"""A unique scan UV per surface. All colour calculations here are in display space."""

from collections import defaultdict

import numpy as np
from PIL import Image
from scipy.ndimage import zoom
from scipy.spatial import cKDTree

from sprigs import silhouettes
from geometry import X, Y, WATER
from valley import section, smooth, ground

S = 2048
W, H = 1440, 1324


def mix(a, b, f):
    return a + (b - a) * f[..., None]


def noise(shape, step, rng):
    small = tuple(int(n / step) + 2 for n in shape)
    return zoom(
        rng.normal(0, 1, small).astype("f"),
        [a / b for a, b in zip(shape, small)],
        order=3,
    )


def tile(folder, name, side, shape):
    im = Image.open(folder / "maps" / (name + ".jpg")).resize(
        (side, side), Image.Resampling.LANCZOS
    )
    y, x = np.indices(shape)
    return np.asarray(im, dtype="f")[y % side, x % side]


def cobbles(x, y, rng):
    """Several deposits of rounded gravel on sand, not a tiling."""
    colors = np.array(
        [
            [154, 146, 129],
            [94, 90, 78],
            [112, 96, 82],
            [161, 147, 136],
            [93, 99, 100],
            [185, 163, 128],
            [117, 116, 103],
        ]
    )
    c = rng.normal([134, 119, 87], 13, (len(x), 3))
    for radius, count in ((0.034, 55000), (0.078, 9000), (0.15, 1450)):
        seeds = rng.uniform([-0.2, -0.2], [X + 0.2, Y + 0.2], (count, 2))
        dist, j = cKDTree(seeds).query(np.c_[x, y])
        size = rng.uniform(0.28, 1.0, count)[j] * radius
        dx, dy = (x - seeds[j, 0]) / size, (y - seeds[j, 1]) / size
        d = np.hypot(dx, dy * rng.uniform(1.05, 1.72, count)[j])
        rgb = colors[rng.integers(0, len(colors), count)[j]]
        value = (
            1.08 - 0.2 * dx - 0.17 * dy - 0.18 * d**2 + 0.1 * np.sin(118 * x + 192 * y)
        )
        c *= 1 - 0.29 * np.exp(-4 * ((dx - 0.52) ** 2 + (dy - 0.23) ** 2))[:, None]
        c = mix(c, rgb * value[:, None], smooth((1.09 - d) * 5))
    return c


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
    path = np.abs(y - 1.44 - 0.28 * np.sin(x * 1.4))
    worn = smooth(1.25 - path + 0.58 * v) * smooth(x - 1.45)
    grass = smooth(0.62 + v + 0.3 * np.sin(y * 1.5) - worn)
    c = mix(
        tile(folder, "brown_mud_dry", 425, shape),
        tile(folder, "leafy_grass", 564, shape),
        grass,
    )
    c = mix(c, tile(folder, "gravelly_sand", 350, shape) * 1.14, worn * 0.9)
    c = mix(c, tile(folder, "forest_ground_04", 600, shape), smooth(1.85 - d + v))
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
    band = np.sin(58 * s + 3 * v + 1.5 * flicker)
    reflected = smooth((0.5 + 0.35 * band + 0.25 * v) * 1.4)
    sky = [217, 128, 75] if date == "eve" else [151, 185, 196]
    pool = smooth((WATER + 0.01 - z) * 45)
    sky = mix(
        np.asarray(sky),
        np.array([68, 91, 47]),
        smooth(0.44 + 0.49 * s + v + 0.2 * flicker) * 0.72,
    )
    return mix(c * light, sky, (0.09 + 0.18 * reflected) * pool)


def twig_uv(m):
    counts = np.zeros(16, int)
    uv = np.zeros((len(m.verts), 2))
    mask = np.zeros(len(m.verts), bool)
    for i, n, k, mat, v in m.charts:
        if mat != "twig":
            continue
        row, col = divmod(counts[v], 11)
        assert row < 28, (v, row)
        uv[i : i + 6] = [
            [128 * col + 8 * v + u, 1824 + 8 * row + t]
            for t in (1, 4, 7)
            for u in (1, 7)
        ]
        mask[i : i + 6] = True
        counts[v] += 1
    return uv, mask


def atlas(m, folder, date, lighting, shade):
    tex = np.zeros((S, S, 3), dtype="f")
    uv = np.zeros((len(m.verts), 2))
    verts = np.asarray(m.verts)
    colors = np.asarray(m.colors) * shade
    tex[6 : 6 + H, 6 : 6 + W] = dirt(folder, date, lighting)
    tex[:6, : W + 6] = tex[6, : W + 6]
    tex[H + 6 : H + 12, : W + 6] = tex[H + 5, : W + 6]
    tex[: H + 12, :6] = tex[: H + 12, 6:7]
    tex[: H + 12, W + 6 : W + 12] = tex[: H + 12, W + 5 : W + 6]
    rng = np.random.default_rng(39972)
    stored = defaultdict(list)
    cut = 0
    coords, mask = twig_uv(m)
    if mask.any():
        tex[1536:, 1536:] = np.asarray(silhouettes())[..., None]
    # Reserve a strip for each exposed soil edge, stratified along the stream.
    bank = tile(folder, "forest_ground_04", 464, (710, W))
    for i, n, k, mat, size in m.charts:
        sl = slice(i, i + n * k)
        p = verts[sl]
        if mat in ("land", "pool"):
            uv[sl] = p[:, :2] * [(W - 1) / X, (H - 1) / Y] + 6.5
        elif mat == "cut":
            h = 112
            start = H + 16 + cut * (h + 6)
            top = np.interp(np.linspace(0, k - 1, W), np.arange(k), p[k:, 2])
            depth = np.linspace(0, 1, h)[:, None] * (top + 1.24)
            band = noise((h, W), 46, rng) * 0.04
            soil = bank[cut * h : (cut + 1) * h]
            t = 0.38 + 0.51 * np.exp(-depth * 1.6) + 0.06 * np.sin(34 * (depth + band))
            tex[start : start + h, 6 : 6 + W] = soil * t[..., None] * [1.08, 0.97, 0.9]
            uv[sl] = np.stack(
                np.meshgrid(
                    np.linspace(6.5, W + 5.5, k), [start + h - 0.5, start + 0.5]
                ),
                axis=-1,
            ).reshape(-1, 2)
            cut += 1
        elif mat == "twig":
            uv[sl] = coords[sl]
            x, y = (coords[i] - 1).astype(int)
            rgb = colors[sl].reshape(3, 2, 3)
            for j in range(8):
                f = np.clip((j - 0.5) / 3, 0, 2)
                a = min(1, int(f))
                t = rgb[a] * (1 - f + a) + rgb[a + 1] * (f - a)
                tex[y + j, x : x + 8] = np.linspace(*t, 8)
        else:
            dx, dy = (
                size
                or {
                    "leaf": (5, 6),
                    "wood": (6, 9),
                    "stone": (12, 12),
                    "paint": (7, 9),
                    "fiber": (20, 82),
                }[mat]
            )
            stored[(mat, dx, dy, n, k)].append(i)
    left = W + 16
    row = 0
    for (mat, dx, dy, n, k), indices in sorted(stored.items()):
        width = (S - left) // dx
        ind = np.array(indices)
        x = left + (np.arange(len(ind)) % width) * dx
        y = row + (np.arange(len(ind)) // width) * dy
        row = y[-1] + dy
        if row > 1280:
            raise ValueError(f"atlas overflow at {mat} row {row}")

        # Gradient between baked vertices, with two texels of bleed.
        def axis(l, p):
            return np.clip((np.arange(l) - 1.5) / (l - 4), 0, 1) * (p - 1)

        a, b = np.meshgrid(axis(dx, k), axis(dy, n))
        u, v = a.astype(int), b.astype(int)
        f = ind[:, None, None] + u + v * k
        h = (a - u)[..., None]
        j = np.minimum(u + 1, k - 1) - u
        g = (np.minimum(v + 1, n - 1) - v) * k
        c = mix(
            colors[f] * (1 - h) + colors[f + j] * h,
            colors[f + g] * (1 - h) + colors[f + g + j] * h,
            b - v,
        )
        if mat in ("stone", "wood", "fiber"):
            name = {
                "stone": "mossy_rock",
                "wood": "bark_willow_02",
                "fiber": "wood_chips",
            }[mat]
            t = tile(folder, name, 350, (350, 350)).mean(axis=2)
            val = t[
                (y[:, None, None] + np.arange(dy)[None, :, None]) % 350,
                (x[:, None, None] + np.arange(dx)[None, None, :]) % 350,
            ]
            c *= np.clip(val / t.mean(), 0.59, 1.44)[..., None]
        if mat == "stone":
            c = np.clip(c * 0.76, 12, 176)
        tex[
            y[:, None, None] + np.arange(dy)[None, :, None],
            x[:, None, None] + np.arange(dx)[None, None, :],
        ] = c
        coords = np.stack(
            np.meshgrid(np.linspace(2, dx - 2, k), np.linspace(2, dy - 2, n)), axis=-1
        )
        uv[ind[:, None] + np.arange(n * k)] = np.c_[x, y][:, None, :] + coords.reshape(
            -1, 2
        )
    print("atlas height", row, flush=True)
    tex[1280:1536, 1792:2048] = tile(folder, "mossy_rock", 256, (256, 256))
    return uv, Image.fromarray(np.clip(tex, 0, 249).astype("u1"))
