"""Stand-in world and timeline data, used until tools/film/timeline/out/*.json exist.

A numpy port of the real-time engine's hillside (apps/web/src/lab/world/terrain.ts and noise.ts),
so look-dev frames show the same slope, spurs and far ridges the timeline exporter will write.
Everything is returned already in Blender coordinates: engine (x, y, z) -> Blender (x, -z, y).
"""

from __future__ import annotations

import math

import numpy as np

M32 = np.uint64(0xFFFFFFFF)

# The swath in engine coordinates (terrain.ts SWATH): rows along x.
SWATH_ENGINE = {"x0": -60.0, "x1": 60.0, "z0": -54.0, "z1": 54.0}
ROW_SPACING = 2.7
# Engine SUN_DIR (-0.92, 0.285, -0.27) -> Blender (x, -z, y): west-north-west, 16.5 degrees up.
SUN_DIR = (-0.92, 0.27, 0.285)


def _u32(a: np.ndarray) -> np.ndarray:
    return (a.astype(np.int64) % (1 << 32)).astype(np.uint64)


def _hash(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    h = (_u32(x) * np.uint64(374761393) + _u32(y) * np.uint64(668265263)) & M32
    h = ((h ^ (h >> np.uint64(13))) * np.uint64(1274126177)) & M32
    return (h ^ (h >> np.uint64(16))).astype(np.float64) / 4294967296.0


def _fade(t):
    return t * t * t * (t * (t * 6 - 15) + 10)


def noise(x, y):
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    xi = np.floor(x)
    yi = np.floor(y)
    u = _fade(x - xi)
    v = _fade(y - yi)
    a = _hash(xi, yi)
    b = _hash(xi + 1, yi)
    c = _hash(xi, yi + 1)
    d = _hash(xi + 1, yi + 1)
    return (a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v) * 2 - 1


def fbm(x, y, octaves: int = 4):
    s = 0.0
    amp = 0.5
    freq = 1.0
    for i in range(octaves):
        s = s + amp * noise(
            np.asarray(x) * freq + i * 17.3, np.asarray(y) * freq - i * 9.1
        )
        freq *= 2.03
        amp *= 0.5
    return s * 1.07


def smooth(a, b, v):
    t = np.clip((np.asarray(v, dtype=np.float64) - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def _in_swath(x, z, margin=18.0):
    s = SWATH_ENGINE
    dx = np.maximum(np.maximum(s["x0"] - x, x - s["x1"]), 0)
    dz = np.maximum(np.maximum(s["z0"] - z, z - s["z1"]), 0)
    return 1 - smooth(0, margin, np.hypot(dx, dz))


def engine_height(x, z):
    """terrain.ts heightAt, engine coordinates."""
    x = np.asarray(x, dtype=np.float64)
    z = np.asarray(z, dtype=np.float64)
    calm = 1 - 0.8 * _in_swath(x, z, 90)
    slope = 36 * smooth(80, -95, z)
    far = (
        120 * smooth(-160, -520, z)
        + 80 * smooth(200, 560, np.abs(x))
        + 26 * smooth(150, 420, z)
    )
    spurs = (
        np.sin(x * 0.026 + 0.6 + fbm(z * 0.004, 3.1) * 2.4)
        * 6
        * smooth(95, 20, z)
        * calm
    )
    big = fbm(x * 0.005, z * 0.005) * 18 * (0.35 + 0.65 * smooth(-40, -220, z)) * calm
    mid = fbm(x * 0.022 + 4, z * 0.022) * 2.4
    return slope + far + spurs + big + mid


def engine_wetness(x, z):
    x = np.asarray(x, dtype=np.float64)
    z = np.asarray(z, dtype=np.float64)
    gully = -np.sin(x * 0.026 + 0.6 + fbm(z * 0.004, 3.1) * 2.4) * smooth(95, 20, z)
    creek = 1 - smooth(4, 26, np.abs(z - 92 - np.sin(x * 0.02) * 10))
    warp = fbm(x * 0.011 + 7, z * 0.011 - 3) * 0.32
    around = 1 - smooth(0.75, 1.55, np.hypot(x / 92, (z - 2) / 84) + warp)
    return np.maximum(np.maximum(0, gully * 0.9), creek) * (1 - around)


def height_blender(x, y):
    """Ground height at Blender (x, y)."""
    return engine_height(x, -np.asarray(y))


def heightfield(spacing: float = 4.0, half: float = 1300.0) -> dict:
    n = round(2 * half / spacing) + 1
    xs = -half + np.arange(n) * spacing
    gx, gy = np.meshgrid(xs, xs)
    h = height_blender(gx, gy).astype(np.float32)
    return {
        "grids": [
            {
                "x0": -half,
                "y0": -half,
                "spacing": spacing,
                "nx": n,
                "ny": n,
                "heights": h,
            }
        ]
    }


def _rng(seed: int):
    return np.random.default_rng(seed)


def oaks() -> list[dict]:
    """Groves along the gullies and creek, small blue oaks along the swath's lower edge."""
    rng = _rng(31)
    sites: list[dict] = []
    radius_of = {"valley": 7.6, "blue": 4.7, "wide": 8.8}
    s = SWATH_ENGINE

    def to_swath(x, z):
        return math.hypot(
            max(s["x0"] - x, x - s["x1"], 0), max(s["z0"] - z, z - s["z1"], 0)
        )

    def fits(x, z, r, edge=False):
        if not edge and to_swath(x, z) < r + 3:
            return False
        if edge and z < s["z1"] + r * 0.85:
            return False
        return all(
            math.hypot(o["_x"] - x, o["_z"] - z) > (o["_r"] + r) * 0.72 for o in sites
        )

    def add(x, z, species, scale):
        sites.append(
            {
                "_x": x,
                "_z": z,
                "_r": radius_of[species] * scale,
                "pos": [x, -z, float(engine_height(x, z)) - 0.3],
                "scale": scale,
                "yaw": float(rng.uniform(0, 2 * math.pi)),
                "species": species,
            }
        )

    for ex in (-82, -57, -31, 2, 27, 51, 76):
        sc = 0.72 + rng.random() * 0.22
        x = ex + (rng.random() - 0.5) * 8
        z = 59 + rng.random() * 9
        if fits(x, z, 4.7 * sc, True):
            add(x, z, "blue", sc)
    guard = 0
    while len(sites) < 150 and guard < 40000:
        guard += 1
        x = -460 + rng.random() * 920
        z = -340 + rng.random() * 600
        near = 0.5 + 0.5 * (1 - float(smooth(140, 520, math.hypot(x, z - 20))))
        w = (0.06 + 1.6 * float(engine_wetness(x, z))) * near
        if rng.random() * 1.7 > w:
            continue
        for i in range(1 + int(rng.random() * 4)):
            roll = rng.random()
            sp = "valley" if roll < 0.45 else "blue" if roll < 0.82 else "wide"
            sc = 0.75 + rng.random() * 0.45
            a = rng.random() * 2 * math.pi
            d = 0 if i == 0 else 6 + rng.random() * 14
            tx, tz = x + math.cos(a) * d, z + math.sin(a) * d
            if fits(tx, tz, radius_of[sp] * sc):
                add(tx, tz, sp, sc)
    near_n = len(sites)
    guard = 0
    while len(sites) < near_n + 420 and guard < 60000:
        guard += 1
        x = -1250 + rng.random() * 2500
        z = -1250 + rng.random() * 1400
        if math.hypot(x, z - 20) < 470:
            continue
        draw = float(smooth(-0.2, 0.5, fbm(x * 0.006 - 2, z * 0.006 + 5)))
        if rng.random() > 0.12 + 0.88 * draw:
            continue
        for i in range(1 + int(rng.random() * 5)):
            roll = rng.random()
            sp = "valley" if roll < 0.5 else "blue" if roll < 0.85 else "wide"
            sc = 0.8 + rng.random() * 0.5
            a = rng.random() * 2 * math.pi
            d = 0 if i == 0 else 7 + rng.random() * 16
            tx, tz = x + math.cos(a) * d, z + math.sin(a) * d
            if fits(tx, tz, radius_of[sp] * sc):
                add(tx, tz, sp, sc)
    for o in sites:
        for k in ("_x", "_z", "_r"):
            o.pop(k)
    return sites


def row_y(k: int) -> float:
    """Blender y of row k's centre line (engine rowZ, negated)."""
    return -(SWATH_ENGINE["z1"] - ROW_SPACING / 2 - ROW_SPACING * k)


def broom() -> list[dict]:
    """Clusters along row 0 (the one the camera rides) and patches over the rest of the swath."""
    rng = _rng(11)
    s = SWATH_ENGINE
    pts: list[tuple[float, float]] = []

    def add(x, z):
        x = min(max(x, s["x0"] + 1), s["x1"] - 1)
        z = min(max(z, s["z0"] + 0.4), s["z1"] - 0.4)
        k = min(max(int((s["z1"] - z) // ROW_SPACING), 0), 39)
        line = -row_y(k)
        if abs(z - line) < 0.7:
            z = line + (0.7 if z >= line else -0.7)
        if all(math.hypot(px - x, pz - z) > 0.75 for px, pz in pts):
            pts.append((x, z))

    for cx, n in ((-52, 6), (-41, 5), (-27, 7), (-12, 5), (6, 4), (24, 5)):
        for _ in range(n):
            add(cx + rng.random() * 6 - 2, -row_y(0) + (rng.random() * 2 - 1) * 1.1)
    patches = [
        (
            s["x0"] + rng.random() * 120,
            s["z0"] + rng.random() * 104,
            3 + rng.random() * 8,
        )
        for _ in range(30)
    ]
    guard = 0
    while len(pts) < 412 and guard < 20000:
        guard += 1
        px, pz, r = patches[int(rng.random() * len(patches))]
        add(px + rng.normal() * r, pz + rng.normal() * r)
    out = []
    for i, (x, z) in enumerate(pts[:412]):
        out.append(
            {
                "id": i,
                "pos": [x, -z, float(engine_height(x, z))],
                "scale": float(0.75 + rng.random() * 0.5),
                "yaw": float(rng.random() * 2 * math.pi),
            }
        )
    return out


def world() -> dict:
    s = SWATH_ENGINE
    return {
        "standin": True,
        "terrain": heightfield(),
        "oaks": oaks(),
        "broom": broom(),
        "swath": {"x0": s["x0"], "x1": s["x1"], "y0": -s["z1"], "y1": -s["z0"]},
        "rows": [row_y(k) for k in range(40)],
    }


def _cam(pos, look, fov_deg):
    return {
        "pos": list(map(float, pos)),
        "look": list(map(float, look)),
        "fov": fov_deg,
    }


def lookdev_shots() -> dict[str, dict]:
    """The three look-dev views, one frame each, both crops (wide 16:9, tall 9:16)."""
    y0 = row_y(0)
    hx = -20.0
    hz = float(height_blender(hx, y0))
    sx = 6.0
    sh = float(height_blender(0, 0))
    shots = {
        # Opening aerial: 150 m up, south-east of the swath, looking up the slope along the rows;
        # the sun comes in from the left (west-north-west), raking across the grass.
        "aerial": {
            "wide": _cam((95, -235, sh + 150), (-5, 5, sh + 4), 38),
            "tall": _cam((95, -235, sh + 150), (-5, 5, sh + 4), 58),
            "robot": None,
            "focus": None,
        },
        # Chase close-up: camera about 3 m east of the robot, low, looking west into the sun.
        "chase": {
            "wide": _cam(
                (hx + 3.0, y0 - 0.9, hz + 0.75), (hx - 1.0, y0 + 0.2, hz + 0.45), 34
            ),
            "tall": _cam(
                (hx + 3.0, y0 - 0.9, hz + 0.75), (hx - 1.0, y0 + 0.2, hz + 0.45), 54
            ),
            "robot": [hx, y0, hz],
            "focus": 3.2,
        },
        # Mid-height overview over the swath.
        "overview": {
            "wide": _cam((sx + 25, -95, sh + 38), (sx - 5, -20, sh + 2), 40),
            "tall": _cam((sx + 25, -95, sh + 38), (sx - 5, -20, sh + 2), 60),
            "robot": [sx - 8, row_y(3), float(height_blender(sx - 8, row_y(3)))],
            "focus": None,
        },
    }
    return shots


def timeline() -> dict:
    """A stand-in timeline: one look-dev frame per shot, cameras for both crops."""
    shots = lookdev_shots()
    frames = []
    for i, (name, sh) in enumerate(shots.items()):
        frames.append(
            {
                "f": i + 1,
                "chapter": name,
                "camera": {"wide": sh["wide"], "tall": sh["tall"]},
                "robot": sh["robot"],
                "focus": sh["focus"],
            }
        )
    n = math.sqrt(sum(c * c for c in SUN_DIR))
    return {
        "standin": True,
        "fps": 24,
        "sun": {"toSun": [c / n for c in SUN_DIR]},
        "frames": frames,
        "pulls": [],
    }
