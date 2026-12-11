"""The urban still's set, as numbers: one city greenway edge, metres, Blender axes (Z up).

Pure Python and numpy (no bpy), so the tests check the set without Blender and every bpy module
reads its sizes and positions from here. The street runs along +x. Across it (+y), from the
camera side out:

    sidewalk   y -1.2 .. 0.6    broom-finished concrete slabs, top at z 0
    verge      y  0.6 .. 2.4    planted strip: soil, thin grass, leaf litter, a street tree
    kerb       y  2.4 .. 2.55   top at z 0, face down to the road
    gutter     y  2.55 .. 2.95  concrete pan at road level
    road       y  2.95 .. 11.4  asphalt at z -0.15 (a bike lane, two traffic lanes, parking)
    far side   y  11.4 ..       kerb, sidewalk, a chain-link fence, then a dry-grass greenway

The robot stands on the sidewalk's edge: right legs on the slabs, left legs down in the verge.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

# --- the street section ---------------------------------------------------------------------
SIDEWALK = (-1.2, 0.6)
VERGE = (0.6, 2.4)
KERB = (2.4, 2.55)
GUTTER = (2.55, 2.95)
ROAD = (2.95, 11.4)
FAR_KERB = (11.4, 11.55)
FAR_WALK = (11.55, 13.3)
FENCE_Y = 13.6
ROAD_Z = -0.15
X_RANGE = (-30.0, 30.0)

SLAB = 1.5  # sidewalk slab length along x (a tooled joint every 1.5 m)
SLAB_T = 0.1
VERGE_DROP = 0.035  # the verge soil sits this far below the slab tops at its edge
HEAVE = {
    "slab": 1,
    "rise": 0.016,
    "tilt_deg": 0.9,
}  # one slab lifted by the tree's roots

# --- the robot -------------------------------------------------------------------------------
ROBOT_XY = (0.0, 0.52)  # body centre over the ground
ROBOT_HEADING = math.radians(
    8.0
)  # nose along the street, turned a touch toward the verge
BODY_PITCH = math.radians(
    2.5
)  # nose down a little: the front feet stand lower, in the verge
# Single feet moved off a joint or a lump (index -> body-frame dx, dy); none needed today.
FOOT_NUDGE: dict[int, tuple[float, float]] = {}

# --- litter (world xy; z comes from ground_z) ------------------------------------------------
WRAPPER = (
    0.78,
    0.86,
)  # the next pick: a crumpled snack wrapper in the grass, ahead-left
# In the verge at the slab edge, left of the robot. (The gutter is hidden behind the kerb from a
# 0.55 m camera 4 m away, so nothing in it reads; the can in the gutter is dressing only.)
BOTTLE = (-1.0, 0.74)
CUP = (-3.3, 1.05)  # a paper cup on its side by the bench pad
BUTTS = (
    (1.32, -0.55),
    (1.45, -0.42),
    (0.95, -0.95),
    (-0.6, -0.7),
    (2.15, 0.52),
    (2.35, -0.6),
    (1.9, -0.2),
)
GUTTER_CAN = (-5.6, 2.78)

# Sidewalk wear, world xy: hairline cracks (polylines) and old gum spots.
# Wear sits on the sidewalk the cameras see in sun (x -2.5 to 0, y -0.6 to 0.55 with the tree at
# TREE; nearer slabs fall below the frame's bottom edge), plus one crack in the foreground dapple.
CRACKS = (
    ((-0.15, -0.65), (-0.3, -0.35), (-0.22, -0.05), (-0.45, 0.25), (-0.4, 0.58)),
    ((-1.7, 0.58), (-1.6, 0.2), (-1.75, -0.15), (-1.65, -0.5)),
    ((0.55, -0.7), (0.4, -0.45), (0.5, -0.2)),
)
GUM = (
    (-0.25, -0.45),
    (-0.6, -0.1),
    (-0.95, 0.3),
    (-1.3, -0.35),
    (-1.55, 0.1),
    (-2.0, -0.2),
    (-0.55, 0.35),
    (-1.1, -0.6),
    (-0.12, 0.12),
    (0.25, -0.3),
    (-2.3, 0.35),
    (-0.8, 0.05),
)
# Old stains (drips, a spilled drink): centre, radii (m), darkness 0..1.
STAINS = (
    ((-0.75, -0.3), (0.3, 0.2), 0.4),
    ((-1.45, 0.15), (0.35, 0.22), 0.35),
    ((0.1, -0.55), (0.22, 0.14), 0.5),
    ((-2.1, -0.4), (0.25, 0.18), 0.45),
)

# --- dressing --------------------------------------------------------------------------------
BENCH = {"x": -4.5, "y": 1.55, "yaw": math.pi, "pad": (2.2, 0.9)}
TRASH_CAN = (-6.2, 1.45)
LIGHT_POLE = (-8.3, 2.15)
SIGN = (1.9, 2.2)
# The street tree in its verge (a London plane, the city's common tree), out of frame right. Its
# crown (4 to 10 m up, spreading over the road as street trees do) sits sun-side of the robot, so
# with the sun at SUN_AZIMUTH, 44.5 degrees up, its shadow (shifted 4 to 10 m away from the sun)
# dapples the foreground sidewalk and the robot. At x = 7.3 the shade's edge falls just past the
# wrapper, so the next pick lies in sun beside the shaded foreground.
TREE = (7.3, 2.1)
# Trees across the street stand out of the cameras' view, so the sky over the hedge stays open.
FAR_TREES = ((6.0, 15.2), (13.0, 15.8), (-24.0, 15.6))
# A low hedge (privet-like shrubs) behind the far railing, with a gap a car is parked behind.
HEDGE_Y = 14.4
HEDGE_X = (-40.0, 14.0)
HEDGE_GAP = (-8.2, -5.4)
CARS = (
    # x, y, heading, colour name: one car in a lot behind the hedge, seen through its gap.
    (-6.6, 16.6, 0.25, "blue"),
)

# --- cameras (35-50 mm full-frame lenses, slight depth of field) ------------------------------
# The robot fills about 40 % of the wide frame's width and half of the tall one's; seen from
# 3.6-4 m ahead-right of its nose, 32 degrees off its heading, so it reads three-quarter front.
FOCUS = (0.05, 0.52, 0.3)  # the robot's body, where the lens focuses
CAMERAS = {
    "cam_urban_wide": {
        "pos": (3.05, -1.39, 0.55),
        "look": (0.0, 0.55, 0.37),
        "lens": 50.0,
        "fstop": 2.0,
        "resolution": (1920, 1080),
    },
    "cam_urban_tall": {
        "pos": (3.2, -1.45, 0.6),
        "look": (0.0, 0.6, 0.52),
        "lens": 40.0,
        "fstop": 2.0,
        "resolution": (1080, 1920),
    },
}

# --- light: the HDRI's sun is at 44.5 degrees elevation, late morning -------------------------
HDRI_SUN_U = (
    0.600  # where the sun sits across the equirectangular image (measured, 2048 px)
)
HDRI_SUN_ELEV = 44.5
# Wanted: the sun high to the right and a little behind the robot (102 degrees off the wide
# camera's axis), so the street tree just out of frame right throws its dapple across the
# foreground sidewalk and the verge, and the robot's shadow falls forward-left onto the slabs.
SUN_AZIMUTH = math.radians(46.0)

# What the cameras see behind the set is the HDRI turned on its own (camera rays only; the set is
# lit by the sun-matched turn above): the stretch of the image whose tree line is lowest
# (u ~0.18, trees 11-21 degrees up, measured per 0.5-degree column) put behind the robot, and
# lowered by BG_DROP so open sky shows over the hedge in both crops. The hedge hides the seam.
BG_U = 0.18
BG_AZIMUTH = math.radians(148.0)  # the wide camera's view azimuth
BG_DROP = math.radians(7.0)


def hdri_azimuth(u: float) -> float:
    """World azimuth (radians from +x toward +y) at which Cycles shows column u of an
    equirectangular image under no rotation: u = 0.5 - atan2(d.y, d.x) / 2pi (Cycles'
    direction_to_equirectangular). Checked by render: the sun at u 0.600 casts a pole's shadow
    toward azimuth 148, so the sun stands at -36 degrees."""
    return 2 * math.pi * (0.5 - u)


def hdri_rotation(sun_azimuth: float = SUN_AZIMUTH, sun_u: float = HDRI_SUN_U) -> float:
    """Z rotation of the world mapping that puts the HDRI's column `sun_u` (its sun) at
    `sun_azimuth`. A mapping rotation r looks the image up at Rz(r) d, so content appears at its
    own azimuth minus r."""
    return (hdri_azimuth(sun_u) - sun_azimuth + math.pi) % (2 * math.pi) - math.pi


def sun_direction(
    rotation: float, sun_u: float = HDRI_SUN_U, elev_deg: float = HDRI_SUN_ELEV
):
    """Unit vector toward the HDRI's sun after a mapping rotation (the inverse of hdri_rotation)."""
    az = hdri_azimuth(sun_u) - rotation
    e = math.radians(elev_deg)
    return (math.cos(e) * math.cos(az), math.cos(e) * math.sin(az), math.sin(e))


# --- ground ----------------------------------------------------------------------------------


def _fbm(x, y, seed: int = 3, octaves: int = 4, base: float = 0.9):
    """Smooth value noise in about [-1, 1] (sum of sines with seeded phases; deterministic)."""
    rng = np.random.default_rng(seed)
    out = np.zeros(np.broadcast(x, y).shape)
    amp, f, norm = 1.0, base, 0.0
    for _ in range(octaves):
        for _ in range(3):
            th = rng.uniform(0, 2 * math.pi)
            ph = rng.uniform(0, 2 * math.pi)
            out = out + amp * np.sin(f * (np.cos(th) * x + np.sin(th) * y) + ph)
            norm += amp
        amp *= 0.5
        f *= 2.1
    return out / norm * 1.8


def slab_index(x):
    return np.floor(np.asarray(x, dtype=np.float64) / SLAB).astype(int)


def slab_top(x, y=None):
    """Top of the sidewalk slab at x: z 0, but the heaved slab is lifted and tilted toward the tree."""
    x = np.asarray(x, dtype=np.float64)
    i = slab_index(x)
    z = np.zeros_like(x)
    k = i == HEAVE["slab"]
    x0 = HEAVE["slab"] * SLAB
    t = math.tan(math.radians(HEAVE["tilt_deg"]))
    z = np.where(k, HEAVE["rise"] * 0.4 + t * (x - x0), z)
    return z


def verge_z(x, y):
    """The verge's soil: a little below the slabs, lumpy, mounded round the tree's root flare."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    across = np.clip((y - VERGE[0]) / (VERGE[1] - VERGE[0]), 0, 1)
    base = -VERGE_DROP - 0.012 * np.sin(
        math.pi * across
    )  # a shallow swale down the middle
    lumps = 0.011 * _fbm(x, y, seed=5, base=2.2) + 0.004 * _fbm(x, y, seed=9, base=9.0)
    d = np.hypot(x - TREE[0], y - TREE[1])
    mound = 0.07 * np.exp(-((d / 0.55) ** 2))
    return base + lumps + mound


def ground_z(x, y):
    """Ground height anywhere on the set (the top of whatever is there)."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    z = np.full(np.broadcast(x, y).shape, ROAD_Z)
    z = np.where((y >= SIDEWALK[0]) & (y < SIDEWALK[1]), slab_top(x), z)
    z = np.where((y >= VERGE[0]) & (y < VERGE[1]), verge_z(x, y), z)
    z = np.where((y >= KERB[0]) & (y < KERB[1]), 0.0, z)
    z = np.where((y >= GUTTER[0]) & (y < GUTTER[1]), ROAD_Z + 0.008, z)
    z = np.where((y >= FAR_KERB[0]) & (y < FAR_WALK[1]), 0.0, z)
    z = np.where(y < SIDEWALK[0], -0.02, z)
    z = np.where(y >= FAR_WALK[1], -0.02, z)
    return z


def ground_normal(x: float, y: float, h: float = 0.01) -> tuple[float, float, float]:
    dzx = float(ground_z(x + h, y) - ground_z(x - h, y)) / (2 * h)
    dzy = float(ground_z(x, y + h) - ground_z(x, y - h)) / (2 * h)
    n = np.array([-dzx, -dzy, 1.0])
    n /= np.linalg.norm(n)
    return tuple(float(v) for v in n)


@dataclass
class Stance:
    """Where the robot stands: the body's world pose and each foot's world contact point."""

    body: tuple[float, float, float]
    heading: float
    pitch: float
    feet: list[tuple[float, float, float]]  # ankle centres (contact + pad radius)
    normals: list[tuple[float, float, float]]


def stance(foot_offsets, foot_r: float, centre_height: float, nudge=None) -> Stance:
    """Feet at the robot's nominal stance (body-frame xy offsets), dropped onto the ground.

    `nudge` moves single feet (index -> dx, dy in the body frame) off a joint or a lump.
    """
    c, s = math.cos(ROBOT_HEADING), math.sin(ROBOT_HEADING)
    feet, normals = [], []
    nudge = nudge or {}
    for i, (fx, fy) in enumerate(foot_offsets):
        dx, dy = nudge.get(i, (0.0, 0.0))
        fx, fy = fx + dx, fy + dy
        x = ROBOT_XY[0] + fx * c - fy * s
        y = ROBOT_XY[1] + fx * s + fy * c
        z = float(ground_z(x, y))
        feet.append((x, y, z + foot_r))
        normals.append(ground_normal(x, y))
    zs = [f[2] - foot_r for f in feet]
    body_z = float(np.mean(zs)) + centre_height
    return Stance(
        (ROBOT_XY[0], ROBOT_XY[1], body_z), ROBOT_HEADING, BODY_PITCH, feet, normals
    )


def on_joint(x: float, gap: float = 0.03) -> bool:
    """True when x is within `gap` of a sidewalk joint (a foot should not sit in the crack)."""
    r = x % SLAB
    return r < gap or r > SLAB - gap
