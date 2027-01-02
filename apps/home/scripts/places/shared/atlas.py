"""A unique scan UV per surface. All colour calculations here are in display space."""

from collections import defaultdict

import numpy as np
from PIL import Image
from scipy.ndimage import zoom
from scipy.spatial import cKDTree

from .geometry import X, Y
from .ground import smooth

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
        _dist, j = cKDTree(seeds).query(np.c_[x, y])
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


def atlas(
    m,
    folder,
    date,
    lighting,
    shade,
    dirt,
    silhouettes,
    wakes=None,
    pavement=None,
    finish=None,
):
    tex = np.zeros((S, S, 3), dtype="f")
    uv = np.zeros((len(m.verts), 2))
    verts = np.asarray(m.verts)
    colors = np.asarray(m.colors) * shade
    materials = finish(folder, date) if finish else {}
    pavement = materials.get("section", pavement)
    ground = dirt(folder, date, lighting)
    if "contacts" in materials:
        materials["contacts"](ground, m, date)
    tex[6 : 6 + H, 6 : 6 + W] = ground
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
            x = np.broadcast_to(np.linspace(0, X, W), depth.shape)
            z = top - depth
            horizon = noise((h, W), 9, rng) * 0.02 + band
            t = (
                0.64
                + 0.32 * smooth((depth - 0.14 + horizon) * 7)
                - 0.38 * smooth((-z - 0.61 + horizon) * 2.6)
            )
            matrix = soil * t[..., None] * [1.09, 0.98, 0.84]
            lens = smooth(
                (0.16 - abs(z + 0.76 - 0.074 * np.sin(1.3 * x) + horizon)) * 8
            )
            gravel = cobbles(x.ravel(), (1.68 + z.ravel()) * 1.25, rng).reshape(h, W, 3)
            strip = mix(matrix, gravel * [0.67, 0.60, 0.56], 0.89 * lens)
            if pavement:
                strip = pavement(strip, cut, depth, p, gravel, horizon)
            if date == "eve":
                strip *= [0.63, 0.64, 0.77]
            tex[start - 2 : start + h + 2, 4 : W + 8] = np.pad(
                strip, ((2, 2), (2, 2), (0, 0)), mode="edge"
            )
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
                    "leaf": (5, 5),
                    "wood": (6, 8),
                    "stone": (12, 12),
                    "paint": (7, 9),
                    "fiber": (20, 82),
                }[mat]
            )
            stored[(mat, dx, dy, n, k)].append(i)
    left = W + 16
    row = 0
    used = 0
    last = None
    for (mat, dx, dy, n, k), indices in sorted(
        stored.items(), key=lambda item: item[0][1:3]
    ):
        width = (S - left) // dx
        ind = np.array(indices)
        if (dx, dy) != last:
            used = 0
            last = (dx, dy)
            start = row
        slot = used + np.arange(len(ind))
        used += len(ind)
        x = left + (slot % width) * dx
        y = start + (slot // width) * dy
        row = y[-1] + dy
        if row > (1280 if wakes else 1536):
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
        if mat in materials:
            c = materials[mat](c, x, y)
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
        if mat == "channel":
            # Small pebbles in the bottom band, coloured by the water above.
            v, u = np.indices((dy, dx))
            pebbles = np.sin(
                (y[:, None, None] + v) * 1.95 + (x[:, None, None] + u) * 2.11
            )
            c *= 1 + 0.29 * (pebbles * (v[None] < 8))[..., None]
            if date == "eve":
                c *= [0.79, 0.73, 0.75]
        if mat == "enamel":
            # Dirt in the low parts of the basin and chips along the rolled rim.
            v, u = np.indices((dy, dx))
            wear = noise((dy, dx), 3, rng) + 0.58 * noise((dy, dx), 1.2, rng)
            edge = np.exp(-(((v / dy - 0.43) / 0.095) ** 2))
            rust = smooth(wear - 1.21 + edge * 0.88)
            c = mix(c, np.array([131, 88, 52]), rust)
            c *= (1 - 0.24 * smooth(v / dy * 0.9) + 0.076 * wear)[None, :, :, None]
        if mat == "basket":
            v, u = np.indices((dy, dx))
            weave = np.sin(2.9 * u + np.pi * (v % 2))
            c *= (0.91 + 0.17 * weave + 0.08 * np.cos(1.57 * v))[None, :, :, None]
        if mat == "paint":
            c *= rng.uniform(0.934, 1.066, c.shape[:3])[..., None]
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
    if "grain" in materials:
        # A narrow strip between the section and the cut-out masks.
        for j, tile_data in enumerate(materials["grain"]):
            tex[1540 + j * 80 : 1612 + j * 80, 1460:1532] = tile_data[..., None]
    if wakes:
        tex[1288:1528, 1464:1784] = wakes(m)
        tex[1280:1536, 1792:2048] = tile(folder, "mossy_rock", 256, (256, 256))
    return uv, Image.fromarray(np.clip(tex, 0, 249).astype("u1"))
