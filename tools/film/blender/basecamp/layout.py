"""Where everything sits in the base-camp still: pure numpy, no bpy, so the tests can read it.

A local patch of oak savanna (not the lidar hillside: Harrison, 2026-12-11, "a believable local
patch is fine"): a levelled gravel pad by the ranch road, the ground rising to rolling hills to the
north, oaks scattered on the slopes. World frame: x east, y north, z up; the hub at the origin.
"""

from __future__ import annotations

import math

import numpy as np

# Golden hour, late summer, at the oak bench's latitude: the sun 7 degrees up in the west-north-west.
SUN_ELEVATION = math.radians(7.0)
SUN_AZIMUTH = math.radians(285.0)  # compass: 0 north, 90 east


def sun_dir() -> tuple[float, float, float]:
    e, a = SUN_ELEVATION, SUN_AZIMUTH
    return (math.cos(e) * math.sin(a), math.cos(e) * math.cos(a), math.sin(e))


# The hub: doors to the south-east, so the camera (south-east, looking north-west) sees the open
# doors, the carrier on the ramp, the lane-side wing lit edge-on and the mast against the hills.
HUB_POS = (0.0, 0.0)
HUB_HEADING = math.radians(-35.0)  # the hub's +x (door end) from east, counter-clockwise
PAD_RADIUS = 8.5  # levelled gravel pad (its x radius is 1.25 times this: world/props.pad_mesh)
FLAT_RADIUS = 16.0  # the ground is exactly level inside this, blending to the land outside it

# The ranch road: a gentle curve south of the pad, east to west.
ROAD = np.array([(-160.0, -30.0), (-60.0, -21.0), (0.0, -17.5), (40.0, -18.5), (110.0, -26.0), (200.0, -40.0)])
ROAD_SPUR = np.array([(9.0, -17.8), (8.0, -10.0), (5.5, -4.0)])  # gravel spur up to the pad
FENCE = np.array([(-170.0, -38.0), (-60.0, -30.0), (30.0, -28.0), (210.0, -48.0)])  # beyond the road

PICKUP = {"pos": (-14.0, -18.2), "yaw": math.radians(178.0)}


_FBM = None


def _noise(x, y):
    """Smooth fractal noise (world/standin.py's fbm), loaded on its own: world/ imports bpy."""
    global _FBM
    if _FBM is None:
        import importlib.util
        from pathlib import Path

        p = Path(__file__).resolve().parents[1] / "world" / "standin.py"
        s = importlib.util.spec_from_file_location("bc_standin", p)
        assert s and s.loader
        m = importlib.util.module_from_spec(s)
        s.loader.exec_module(m)
        _FBM = m.fbm
    return _FBM(x, y)


def _smooth(a, b, v):
    t = np.clip((np.asarray(v, dtype=np.float64) - a) / (b - a), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def height(x, y):
    """Ground height (m). Level inside FLAT_RADIUS of the hub; a gentle fall south to the road;
    rolling hills rising north, 40-90 m up by 600 m out."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    land = -0.03 * np.clip(-y, 0, None)  # falls gently to the road and beyond
    north = np.clip(y - 25.0, 0, None)
    land = land + 0.07 * north + 70.0 * _smooth(80.0, 700.0, y) * (0.7 + 0.6 * (_noise(x / 260.0, y / 260.0) + 0.5))
    land = land + 6.0 * _noise(x / 70.0 + 3.1, y / 70.0 - 1.7) * _smooth(20.0, 120.0, np.hypot(x, y))
    r = np.hypot(x - HUB_POS[0], y - HUB_POS[1])
    w = _smooth(FLAT_RADIUS, FLAT_RADIUS + 22.0, r)
    return land * w


# Oaks: open savanna, scattered on the slopes behind and two near ones framing the shot.
def oaks(seed: int = 7) -> list[dict]:
    rng = np.random.default_rng(seed)
    out = [
        {"pos": (-34.0, 22.0), "species": "valley", "scale": 1.0, "yaw": 0.4},
        {"pos": (48.0, 38.0), "species": "wide", "scale": 0.95, "yaw": 2.2},
    ]
    n = 0
    while n < 90:
        x = rng.uniform(-600, 600)
        y = rng.uniform(60, 850)
        # Clumped: keep more where a slow noise is high (oaks follow the cooler draws).
        if rng.random() > 0.35 + 0.65 * (_noise(np.array([x / 180.0]), np.array([y / 180.0]))[0] + 0.5):
            continue
        sp = "blue" if rng.random() < 0.55 else "valley"
        out.append({"pos": (float(x), float(y)), "species": sp, "scale": float(rng.uniform(0.8, 1.25)),
                    "yaw": float(rng.uniform(0, 2 * math.pi))})
        n += 1
    return out


# The fleet round the hub, in the HUB frame (hub/spec.py): one robot on the outdoor charge mat,
# one walking out from the ramp foot toward the work.
WALKER = {"xy": (6.4, -1.4), "yaw": math.radians(-20.0)}

# Cameras: full-frame (36 mm), eye height; lenses of a stills photographer on the ground.
CAMERAS = {
    "cam_basecamp_wide": {"pos": (8.6, -17.6, 1.7), "look": (0.0, 0.4, 1.6), "lens": 40.0, "fstop": 8.0},
    "cam_basecamp_tall": {"pos": (4.4, -9.6, 1.35), "look": (1.8, -1.2, 2.0), "lens": 21.0, "fstop": 8.0},
}
FOCUS = (0.0, 0.0, 1.5)


def hub_to_world(p) -> tuple[float, float]:
    c, s = math.cos(HUB_HEADING), math.sin(HUB_HEADING)
    return (HUB_POS[0] + c * p[0] - s * p[1], HUB_POS[1] + s * p[0] + c * p[1])
