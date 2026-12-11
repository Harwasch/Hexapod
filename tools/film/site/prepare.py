"""Turn the cached DEM and NAIP windows into the film's terrain, ground colour, oaks and shrubs.

Writes ~/.cache/hex-film/assets/site/oak-bench/derived/:

- site.json: heights on the film's nested grids (film frame, metres above the swath centre), the
  oaks segmented from the imagery's tree crowns, the shrubs in its brush, where the two colour
  textures sit, the imagery's own grass colour and the sun it was shot under;
- naip_near.png (+-1000 m at 0.5 m) and naip_far.png (+-3000 m at 4 m): the imagery resampled
  onto the film frame, its midday terrain shading divided out and, near, the tree crowns and their
  shadows filled with the grass round them (the film grows its own oaks there, lit by its own sun).

The film frame: origin at the swath centre, +x along the contour, +y up the slope, +z up;
sources.py has the centre and rotation. The timeline exporter (tools/film/timeline) reads
site.json; Blender reads the PNGs through world.json.

    heavy uv run --with rasterio,numpy,scipy,pillow,scikit-image python -I tools/film/site/prepare.py
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sources

# Film-frame grids, finest first (the timeline writes world.json's terrain from these).
GRIDS = [
    {"name": "near", "x0": -90, "x1": 90, "y0": -100, "y1": 80, "spacing": 0.5},
    {"name": "mid", "x0": -400, "x1": 400, "y0": -440, "y1": 400, "spacing": 2},
    {"name": "far", "x0": -1300, "x1": 1300, "y0": -1300, "y1": 1300, "spacing": 10},
    {"name": "hills", "x0": -3000, "x1": 3000, "y0": -3000, "y1": 3000, "spacing": 25},
    {
        "name": "horizon",
        "x0": -7000,
        "x1": 7000,
        "y0": -7000,
        "y1": 7000,
        "spacing": 50,
    },
]
# The swath (film frame) and the clear margin round it no tree or shrub may reach into.
SWATH = {"x0": -60.0, "x1": 60.0, "y0": -54.0, "y1": 54.0}
SWATH_MARGIN = 3.0
# Colour textures: half-width and pixel size (m).
NEAR_TEX = (1000.0, 0.5)
FAR_TEX = (3000.0, 2.0)
# Cattle terracettes (drawn by the shader along the DEM's contours): the height map they follow
# and where they run, on this half-width and pixel size (m).
TERRACE_TEX = (1000.0, 1.0)
# They start on slopes past TERRACE_SLOPE[0] and are full strength by TERRACE_SLOPE[1].
TERRACE_SLOPE = (0.14, 0.3)
# Swales (ground this far below its 10 m neighbourhood, m) stay grey-green longer into summer.
SWALE_DEPTH = (0.15, 0.9)
SWALE_TINT = (0.86, 0.97, 1.0)
SWALE_MAX = 0.7
# Oaks from the crowns within this half-width (the near texture, where crowns are filled).
OAK_HALF = 1000.0
# Shrubs from the brush within this distance of the swath centre.
SHRUB_RADIUS = 700.0
# Blender's crown half-width per species at scale 1 (blender/world/oaks.py SPECIES).
CROWN_RADIUS = {"valley": 8.0, "blue": 5.0, "valley-wide": 9.5}


# ---- frame -----------------------------------------------------------------------------------


def to_utm(x, y):
    """Film (x, y) to UTM (E, N)."""
    a = math.radians(sources.ROTATION_DEG)
    c, s = math.cos(a), math.sin(a)
    cx, cy = sources.CENTRE
    return cx + c * x - s * y, cy + s * x + c * y


def to_film(e, n):
    """UTM (E, N) to film (x, y)."""
    a = math.radians(sources.ROTATION_DEG)
    c, s = math.cos(a), math.sin(a)
    dx = np.asarray(e) - sources.CENTRE[0]
    dy = np.asarray(n) - sources.CENTRE[1]
    return c * dx + s * dy, -s * dx + c * dy


def axis(lo: float, hi: float, step: float) -> np.ndarray:
    return lo + step * np.arange(round((hi - lo) / step) + 1)


class Raster:
    """A cached GeoTIFF window in memory, sampled at film coordinates."""

    def __init__(self, path: Path, sigma_m: float = 0.0):
        import rasterio

        with rasterio.open(path) as r:
            self.data = r.read().astype(np.float32)
            self.inv = ~r.transform
            self.res = r.res[0]
        if sigma_m > 0:
            s = sigma_m / self.res
            self.data = np.stack([ndi.gaussian_filter(b, s) for b in self.data])

    def at(self, x, y, order: int = 1) -> np.ndarray:
        e, n = to_utm(np.asarray(x, np.float64), np.asarray(y, np.float64))
        col, row = self.inv * (e, n)
        return np.stack(
            [
                ndi.map_coordinates(
                    b, [row - 0.5, col - 0.5], order=order, mode="nearest"
                )
                for b in self.data
            ]
        )


# ---- terrain ---------------------------------------------------------------------------------


def heights(dems: dict[str, Raster]) -> tuple[list[dict], float]:
    """Every grid's heights, metres above the DEM at the swath centre (rounded to 1 mm); each
    grid reads its own DEM (`dems` by grid name), smoothed to its spacing."""
    z0 = float(dems["near"].at(np.array([0.0]), np.array([0.0]))[0, 0])
    out = []
    for g in GRIDS:
        xs = axis(g["x0"], g["x1"], g["spacing"])
        ys = axis(g["y0"], g["y1"], g["spacing"])
        x, y = np.meshgrid(xs, ys)
        src = dems[g["name"]]
        h = src.at(x, y)[0] - z0
        out.append(
            {
                "name": g["name"],
                "x0": g["x0"],
                "y0": g["y0"],
                "spacing": g["spacing"],
                "nx": len(xs),
                "ny": len(ys),
                "heights": [round(float(v), 3) for v in h.ravel()],
            }
        )
        print(
            f"[terrain] {g['name']}: {len(xs)}x{len(ys)}, {h.min():.1f} to {h.max():.1f} m"
        )
    return out, z0


def normals(z: np.ndarray, step: float) -> np.ndarray:
    gy, gx = np.gradient(z, step)
    n = np.stack([-gx, -gy, np.ones_like(z)])
    return n / np.linalg.norm(n, axis=0)


def sun_vec(az_deg: float, el_deg: float, rotation_deg: float) -> np.ndarray:
    """Unit vector toward a sun at a true compass azimuth, in the film frame."""
    a = math.radians(az_deg + rotation_deg)  # film bearing = true bearing + rotation
    e = math.radians(el_deg)
    return np.array([math.sin(a) * math.cos(e), math.cos(a) * math.cos(e), math.sin(e)])


def sun_path(lat_deg: float, day_of_year: int):
    """(azimuth, elevation) in degrees on that day's sun path, 9:00 to 15:00 solar time."""
    lat = math.radians(lat_deg)
    dec = math.radians(23.44) * math.sin(2 * math.pi * (284 + day_of_year) / 365)
    for hour in np.arange(9.0, 15.01, 0.25):
        h = math.radians(15 * (hour - 12))
        el = math.asin(
            math.sin(lat) * math.sin(dec) + math.cos(lat) * math.cos(dec) * math.cos(h)
        )
        az = math.atan2(
            -math.sin(h) * math.cos(dec),
            math.cos(lat) * math.sin(dec) - math.sin(lat) * math.cos(dec) * math.cos(h),
        )
        yield math.degrees(az) % 360, math.degrees(el)


def fit_shading(bright: np.ndarray, n: np.ndarray, grass: np.ndarray):
    """The sun the imagery was shot under: the point on 2018-07-15's sun path whose lambert
    shading best explains the grass's brightness, and the linear fit bright = a + b cos(i)."""
    idx = np.flatnonzero(grass.ravel())[:: max(1, int(grass.sum()) // 200000)]
    b = bright.ravel()[idx]
    nn = n.reshape(3, -1)[:, idx]
    best = None
    for az, el in sun_path(sources.CENTRE_LONLAT[1], 196):
        cos = sun_vec(az, el, sources.ROTATION_DEG) @ nn
        r = np.corrcoef(cos, b)[0, 1]
        if best is None or r > best[0]:
            best = (r, az, el)
    r, az, el = best
    cos = sun_vec(az, el, sources.ROTATION_DEG) @ nn
    slope, icpt = np.polyfit(cos, b, 1)
    sun = {
        "azimuthDeg": round(az, 1),
        "elevationDeg": round(el, 1),
        "r": round(float(r), 3),
    }
    return sun, icpt, slope


def deshade(
    img: np.ndarray, cos_i: np.ndarray, icpt: float, slope: float, k: float = 0.85
):
    """Divide out the imagery's own terrain shading (k of it): flat-lit ground the film relights."""
    mean = icpt + slope * float(np.median(cos_i))
    pred = np.maximum(icpt + slope * cos_i, mean * 0.35)
    gain = (mean / pred) ** k
    return img * gain[None]


# ---- vegetation ------------------------------------------------------------------------------


def masks(img: np.ndarray):
    """Tree crowns, brush and the trees' shadows from four-band imagery (0-255 DN)."""
    r, g, b, nir = img
    ndvi = (nir - r) / (nir + r + 1e-3)
    bright = (r + g + b) / 3
    tree = (ndvi > 0.17) & (bright < 125)
    tree = ndi.binary_opening(tree, iterations=1)
    tree = ndi.binary_fill_holes(ndi.binary_closing(tree, iterations=2))
    # Chaparral and coyote brush read grey (blue over green) and dark against the cured grass.
    grey = ndi.uniform_filter(b / (g + 1e-3), size=21) > 0.93
    open_ground = ~ndi.binary_dilation(tree | grey, iterations=4)
    # The open grass's own brightness round each pixel (normalised blur, 25 m).
    w = open_ground[::8, ::8].astype(np.float32)
    num = ndi.gaussian_filter(np.where(open_ground, bright, 0)[::8, ::8], 12.5)
    level = num / np.maximum(ndi.gaussian_filter(w, 12.5), 1e-3)
    level = np.where(
        ndi.gaussian_filter(w, 12.5) > 0.02, level, float(np.median(bright))
    )
    zoom = (bright.shape[0] / level.shape[0], bright.shape[1] / level.shape[1])
    grass_level = ndi.zoom(level, zoom, order=1)
    dark = bright < 0.8 * grass_level
    brush = ndi.binary_opening(dark & ~tree & (grey | (ndvi > 0.04)), iterations=1)
    near_tree = ndi.binary_dilation(tree, iterations=24)  # 12 m at 0.5 m
    shadow = near_tree & ~tree & (bright < 0.78 * grass_level) & (ndvi < 0.1)
    shadow = ndi.binary_closing(shadow, iterations=1) & ~tree
    return tree, brush, shadow, open_ground, ndvi, bright


def segment_crowns(tree: np.ndarray, step: float, min_sep_m: float = 3.5):
    """Split the crown mask into single trees (distance-transform watershed); per tree: label."""
    from skimage.feature import peak_local_max
    from skimage.segmentation import watershed

    dist = ndi.distance_transform_edt(tree) * step
    dist = ndi.gaussian_filter(dist, 1.0)
    peaks = peak_local_max(
        dist,
        min_distance=max(1, int(min_sep_m / step)),
        threshold_abs=1.2,
        labels=ndi.label(tree)[0],
        exclude_border=False,
    )
    markers = np.zeros(tree.shape, np.int32)
    markers[tuple(peaks.T)] = np.arange(1, len(peaks) + 1)
    return watershed(-dist, markers, mask=tree)


def swath_distance(x, y, sw=SWATH):
    dx = np.maximum(np.maximum(sw["x0"] - x, x - sw["x1"]), 0)
    dy = np.maximum(np.maximum(sw["y0"] - y, y - sw["y1"]), 0)
    return np.hypot(dx, dy)


def oaks_from(
    labels: np.ndarray, img: np.ndarray, xs: np.ndarray, ys: np.ndarray, step: float
):
    """One oak per crown: where, how wide, which species, and its own build (seeded per tree)."""
    _r, g, b, _nir = img
    idx = np.arange(1, labels.max() + 1)
    area = ndi.sum(np.ones_like(labels, np.float32), labels, idx) * step * step
    cy = ndi.mean(
        np.arange(labels.shape[0])[:, None] * np.ones_like(labels), labels, idx
    )
    cx = ndi.mean(
        np.ones_like(labels) * np.arange(labels.shape[1])[None, :], labels, idx
    )
    blue = ndi.mean(b / (g + 1e-3), labels, idx)
    blue_cut = float(np.percentile(blue, 40))
    oaks, small = [], []
    for k, a in enumerate(area):
        d = 2 * math.sqrt(a / math.pi)
        x = float(np.interp(cx[k], np.arange(len(xs)), xs))
        y = float(np.interp(cy[k], np.arange(len(ys)), ys))
        if d < 4.0:
            small.append((x, y, d))
            continue
        if d >= 18.0:
            species = "valley-wide"
        elif blue[k] > blue_cut:
            species = "blue"
        else:
            species = "valley"
        # A crown on the image includes its neighbours' overlap: trim the size a little.
        radius = 0.46 * d
        if swath_distance(x, y) < radius + SWATH_MARGIN:
            continue
        rng = np.random.default_rng(int(abs(x) * 1000 + abs(y) * 7919) % (2**32))
        oaks.append(
            {
                "x": round(x, 2),
                "y": round(y, 2),
                "crown": round(d, 2),
                "species": species,
                "scale": round(min(1.7, max(0.35, radius / CROWN_RADIUS[species])), 4),
                "yaw": round(float(rng.uniform(0, 2 * math.pi)), 4),
                "tall": round(float(rng.uniform(0.86, 1.12)), 4),
                "lean": round(float(rng.uniform(0.02, 0.07)), 4),
                "leanTo": round(float(rng.uniform(0, 2 * math.pi)), 4),
                "tone": round(float(rng.uniform(0.9, 1.08)), 4),
                "warm": round(float(rng.uniform(-1, 1)), 4),
            }
        )
    return oaks, small


def shrubs_from(brush: np.ndarray, small, xs, ys, step: float, oaks):
    """Coyote brush and poison oak as clumps 2-6 m across: one clump per small dark blob and per
    ~25 m2 of the brush patches, each two to five bushes round a centre, all within SHRUB_RADIUS
    and clear of the swath and the oaks. A lone bush reads from the air as a dark dot; a clump has
    a lit side and a shadow side, as the real brush does."""
    rng = np.random.default_rng(1915)
    centres = [(x, y, min(2.8, max(1.0, d / 2))) for x, y, d in small]
    cell = 5.0
    gx = np.arange(-SHRUB_RADIUS, SHRUB_RADIUS, cell)
    X, Y = np.meshgrid(gx, gx)
    X = X + rng.uniform(-0.45, 0.45, X.shape) * cell
    Y = Y + rng.uniform(-0.45, 0.45, Y.shape) * cell
    i = np.clip(np.round((X - xs[0]) / step).astype(int), 0, len(xs) - 1)
    j = np.clip(np.round((Y - ys[0]) / step).astype(int), 0, len(ys) - 1)
    cover = ndi.uniform_filter(brush.astype(np.float32), size=int(cell / step))
    keep = (cover[j, i] > 0.3) & (rng.random(X.shape) < 0.3 + cover[j, i])
    radii = rng.uniform(1.0, 3.0, X.shape)
    centres += [
        (float(x), float(y), float(r)) for x, y, r in zip(X[keep], Y[keep], radii[keep])
    ]
    pts = []
    for cx, cy, r in centres:
        n = int(rng.integers(2, 6))
        ang = rng.uniform(0, 2 * math.pi, n)
        dist = np.sqrt(rng.uniform(0, 1, n)) * r * 0.6
        # The middle bush biggest, the outer ones lower: a mound, not a ring.
        sc = rng.uniform(0.7, 1.1, n) * (1.35 - 0.5 * dist / max(r, 1e-3))
        for a, d, k in zip(ang, dist, sc):
            pts.append((cx + d * math.cos(a), cy + d * math.sin(a), float(k)))
    out = []
    ox = np.array([o["x"] for o in oaks]) if oaks else np.zeros(0)
    oy = np.array([o["y"] for o in oaks]) if oaks else np.zeros(0)
    orad = np.array([o["crown"] * 0.4 for o in oaks]) if oaks else np.zeros(0)
    for x, y, sc in pts:
        if (
            math.hypot(x, y) > SHRUB_RADIUS
            or swath_distance(x, y) < SWATH_MARGIN + 1.5 * sc
        ):
            continue
        if len(ox) and np.any(np.hypot(ox - x, oy - y) < orad):
            continue
        out.append(
            {
                "x": round(x, 2),
                "y": round(y, 2),
                "scale": round(sc, 3),
                "yaw": round(float(rng.uniform(0, 2 * math.pi)), 3),
            }
        )
    return out


def smoothstep(lo: float, hi: float, v):
    t = np.clip((v - lo) / (hi - lo), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def swale_tint(
    rgb: np.ndarray, z: np.ndarray, step: float, reach: float = 10.0
) -> np.ndarray:
    """Grey-green the swales: ground below its neighbourhood (`reach` m) keeps moisture longer."""
    depth = ndi.gaussian_filter(z, reach / step) - z
    w = smoothstep(*SWALE_DEPTH, depth) * SWALE_MAX
    tint = np.array(SWALE_TINT, np.float32)[:, None, None]
    return rgb * (1 + w[None] * (tint - 1))


def terraces(z: np.ndarray, tree: np.ndarray, xs, step: float):
    """Where cattle terracettes run, and the slope there (for their width in the shader).

    Returns (mask, slope): mask 0-1 from the slope (TERRACE_SLOPE), off under and round the oaks
    and off the swath with a 6 m margin."""
    gy, gx = np.gradient(z, step)
    slope = np.hypot(gx, gy)
    x, y = np.meshgrid(xs, xs)
    clear = smoothstep(SWATH_MARGIN + 3.0, SWATH_MARGIN + 8.0, swath_distance(x, y))
    near_tree = ndi.binary_dilation(tree, iterations=max(1, int(3.0 / step)))
    mask = smoothstep(*TERRACE_SLOPE, slope) * clear * ~near_tree
    # Too steep for cattle: the trails fade out past 70 %.
    mask *= 1 - smoothstep(0.6, 0.8, slope)
    return mask.astype(np.float32), slope.astype(np.float32)


def save_png16(path: Path, v: np.ndarray) -> None:
    """(ny, nx) 0-1 as a 16-bit greyscale PNG, north-up."""
    from PIL import Image

    a = np.clip(np.round(v * 65535), 0, 65535).astype(np.uint16)[::-1]
    Image.fromarray(a).save(path)  # uint16: mode I;16


def fill(img: np.ndarray, hole: np.ndarray, step: float) -> np.ndarray:
    """Fill the hole with the surrounding ground (normalised convolution, small scale first)."""
    out = img.copy()
    left = hole.copy()
    w = (~hole).astype(np.float32)
    for sigma_m in (2.0, 6.0, 18.0, 50.0):
        s = sigma_m / step
        den = ndi.gaussian_filter(w, s)
        ok = left & (den > 0.15)
        for c in range(img.shape[0]):
            num = ndi.gaussian_filter(img[c] * w, s)
            out[c][ok] = (num / np.maximum(den, 1e-6))[ok]
        left &= ~ok
        if not left.any():
            break
    return out


# ---- colour ----------------------------------------------------------------------------------


def srgb_to_linear(c: np.ndarray) -> np.ndarray:
    c = np.clip(c, 0, 1)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def save_png(path: Path, rgb: np.ndarray) -> None:
    """(3, ny, nx) 0-255 with row 0 at film y0 (south), written north-up as images are."""
    from PIL import Image

    a = np.clip(np.round(rgb), 0, 255).astype(np.uint8).transpose(1, 2, 0)[::-1]
    Image.fromarray(a, "RGB").save(path, optimize=False, compress_level=6)


def texture(raster: Raster, half: float, step: float):
    xs = axis(-half, half - step, step) + step / 2
    x, y = np.meshgrid(xs, xs)
    return xs, raster.at(x, y, order=1)


def main() -> None:
    raw = sources.RAW
    missing = [w["file"] for w in sources.WINDOWS if not (raw / w["file"]).exists()]
    if missing:
        raise SystemExit(f"missing {missing}: run tools/film/site/sources.py first")
    out = sources.DERIVED
    out.mkdir(parents=True, exist_ok=True)

    dem1 = Raster(raw / "dem_1m.tif")
    grids, z0 = heights(
        {
            "near": dem1,
            "mid": Raster(raw / "dem_1m.tif", sigma_m=0.9),
            "far": Raster(raw / "dem_1m.tif", sigma_m=4.5),
            "hills": Raster(raw / "dem_10m.tif", sigma_m=12.0),
            "horizon": Raster(raw / "dem_30m.tif", sigma_m=25.0),
        }
    )

    # Near colour: the imagery on the film frame at 0.5 m, with the DEM's normals there.
    half, step = NEAR_TEX
    naip = Raster(raw / "naip_06m.tif")
    xs, img = texture(naip, half, step)
    x, y = np.meshgrid(xs, xs)
    print(f"[colour] near {img.shape[2]}x{img.shape[1]} px")
    tree, brush, shadow, open_ground, _ndvi, bright = masks(img)
    z = Raster(raw / "dem_1m.tif", sigma_m=1.5).at(x, y)[0]
    n = normals(z, step)
    sun, icpt, slope = fit_shading(bright, n, open_ground)
    print(f"[colour] imagery sun {sun}, bright = {icpt:.1f} + {slope:.1f} cos i")
    cos_i = np.tensordot(
        sun_vec(sun["azimuthDeg"], sun["elevationDeg"], sources.ROTATION_DEG), n, 1
    )
    del n
    rgb = deshade(img[:3], cos_i, icpt, slope)

    labels = segment_crowns(tree, step)
    oaks, small = oaks_from(labels, img, xs, xs, step)
    shrubs = shrubs_from(brush, small, xs, xs, step, oaks)
    print(f"[veg] {len(oaks)} oaks, {len(shrubs)} shrubs ({len(small)} small blobs)")
    # The film grows its own oaks: fill their crowns and their midday shadows with ground.
    hole = ndi.binary_dilation(tree, iterations=2) | ndi.binary_dilation(
        shadow, iterations=1
    )
    rgb = fill(rgb, hole, step)
    grass = rgb[:, open_ground & ~hole]
    grass_srgb = np.median(grass, axis=1) / 255
    save_png(out / "naip_near.png", swale_tint(rgb, z, step))
    del z

    # Terracettes: the 1 m DEM's heights (the contours they follow) and where they run.
    half_t, step_t = TERRACE_TEX
    xs_t = axis(-half_t, half_t - step_t, step_t) + step_t / 2
    xt, yt = np.meshgrid(xs_t, xs_t)
    zt = Raster(raw / "dem_1m.tif", sigma_m=0.7).at(xt, yt)[0]
    k = round(step_t / step)
    tree_t = (
        tree[: len(xs_t) * k, : len(xs_t) * k].reshape(len(xs_t), k, -1, k).any((1, 3))
    )
    t_mask, t_slope = terraces(zt, tree_t, xs_t, step_t)
    z_min, z_max = float(zt.min()), float(zt.max())
    save_png16(out / "terrace_z.png", (zt - z_min) / (z_max - z_min))
    save_png(
        out / "terrace_mask.png",
        np.stack([t_mask, np.clip(t_slope / 0.8, 0, 1), np.zeros_like(t_mask)]) * 255,
    )
    print(f"[terrace] {float((t_mask > 0.5).mean()) * 100:.0f} % of +-{half_t:.0f} m")

    half_f, step_f = FAR_TEX
    xs_f, img_f = texture(Raster(raw / "naip_24m.tif"), half_f, step_f)
    xf, yf = np.meshgrid(xs_f, xs_f)
    zf = Raster(raw / "dem_10m.tif", sigma_m=10.0).at(xf, yf)[0]
    cos_f = np.tensordot(
        sun_vec(sun["azimuthDeg"], sun["elevationDeg"], sources.ROTATION_DEG),
        normals(zf, step_f),
        1,
    )
    far_rgb = deshade(img_f[:3], cos_f, icpt, slope)
    save_png(out / "naip_far.png", swale_tint(far_rgb, zf, step_f, reach=40.0))

    site = {
        "version": 1,
        "name": sources.NAME,
        "centre": {
            "utm": list(sources.CENTRE),
            "epsg": sources.EPSG,
            "lonlat": list(sources.CENTRE_LONLAT),
        },
        "rotationDeg": sources.ROTATION_DEG,
        "frame": "film: origin at the swath centre, +x along the contour, +y up the slope (true "
        f"bearing {360 - sources.ROTATION_DEG:.0f}), +z up; heights above the DEM there",
        "datumNavd88": round(z0, 3),
        "swath": SWATH,
        "grids": grids,
        "oaks": oaks,
        "shrubs": shrubs,
        "albedo": {
            "near": {
                "file": "site/oak-bench/derived/naip_near.png",
                "half": half,
                "px": step,
            },
            "far": {
                "file": "site/oak-bench/derived/naip_far.png",
                "half": half_f,
                "px": step_f,
            },
            "terrace": {
                "z": "site/oak-bench/derived/terrace_z.png",
                "mask": "site/oak-bench/derived/terrace_mask.png",
                "half": half_t,
                "px": step_t,
                "zMin": round(z_min, 3),
                "zRange": round(z_max - z_min, 3),
                "maxSlope": 0.8,
            },
            "grassSrgb": [round(float(c), 4) for c in grass_srgb],
            "grassLinear": [round(float(c), 4) for c in srgb_to_linear(grass_srgb)],
            "imagerySun": sun,
        },
        "sources": [
            {k: v for k, v in w.items() if k != "origin"} for w in sources.WINDOWS
        ],
    }
    (out / "site.json").write_text(json.dumps(site) + "\n")
    print(f"[site] wrote {out / 'site.json'}")


if __name__ == "__main__":
    main()
