"""Grass level of detail from the film's own cameras.

The grass is scattered once over the terrain at a *base* density: for every spot, the most any
camera in the whole film ever needs there (near the chase path it is dense, far from every camera
it is sparse, never seen it is empty). Each frame then keeps only what its own camera needs, by
comparing a stable per-tuft random number with (this frame's density / base density), and grows
tufts in by scale near that threshold. So the scatter never changes from frame to frame (no
popping, no flicker), and render memory only holds what one frame can see.

Density falls off as a power of the pixel-corrected distance; far tufts are drawn wider so their
coverage holds. The same constants drive the per-frame half in geometry nodes (grass.py).
"""

from __future__ import annotations

import math

import numpy as np

# Tufts per square metre within R0 of the camera (each tuft is 6 to 16 blades and stems).
D0 = 130.0
R0 = 4.0
EXPONENT = 1.15
# Beyond this (pixel-corrected) distance the terrain shader alone draws the grass; tufts fade out
# from FADE * DMAX. Farther out a tuft is under a pixel: at preview samples it only adds noise the
# denoiser smears into blotches, and the terrain's own grass texture reads better there.
DMAX = 220.0
FADE = 0.55
# Around the camera, in every direction, so grass behind it still casts its shadows.
RING = 5.0
# Extra half-angle around each camera's view cone (degrees), for motion blur and shadows.
CONE_MARGIN = 7.0
# Base density over the per-frame need, to cover interpolation across terrain faces.
SAFETY = 1.25
REF_PIXEL = 2 * math.tan(math.radians(20)) / 1080  # a 40-degree wide crop's pixel


def density(d_eff: np.ndarray) -> np.ndarray:
    d = np.maximum(d_eff, 1e-3)
    out = D0 * np.minimum(1.0, (R0 / d) ** EXPONENT)
    t = np.clip((DMAX - d) / (DMAX - FADE * DMAX), 0, 1)
    return out * t * t * (3 - 2 * t)


def camera_samples(frames: list[dict], step: int = 1) -> list[dict]:
    """Every camera (both crops) of every `step`-th frame as position, forward, cone and zoom."""
    out = []
    for f in frames[::step] + (
        [frames[-1]] if frames and (len(frames) - 1) % step else []
    ):
        for crop, aspect, hpx in (("wide", 16 / 9, 1080), ("tall", 9 / 16, 1920)):
            c = f[crop]
            vfov = math.radians(c.get("fov", 40.0))
            pos = np.array(c["pos"], dtype=np.float64)
            fwd = np.array(c["look"], dtype=np.float64) - pos
            fwd /= max(np.linalg.norm(fwd), 1e-9)
            half = math.atan(math.tan(vfov / 2) * math.sqrt(1 + aspect * aspect))
            pixel = 2 * math.tan(vfov / 2) / hpx
            out.append(
                {
                    "pos": pos,
                    "fwd": fwd,
                    "cos": math.cos(
                        min(math.pi * 0.95, half + math.radians(CONE_MARGIN))
                    ),
                    "zoom": pixel / REF_PIXEL,
                }
            )
    return out


def base_density(verts: np.ndarray, samples: list[dict]) -> np.ndarray:
    """Per-vertex base density (tufts per m2): the most any sampled camera needs there."""
    base = np.zeros(len(verts), dtype=np.float64)
    for s in samples:
        reach = DMAX / max(s["zoom"], 1e-3)
        lo = s["pos"] - reach
        hi = s["pos"] + reach
        idx = np.nonzero(
            (verts[:, 0] > lo[0])
            & (verts[:, 0] < hi[0])
            & (verts[:, 1] > lo[1])
            & (verts[:, 1] < hi[1])
        )[0]
        if not len(idx):
            continue
        v = verts[idx] - s["pos"]
        d = np.linalg.norm(v, axis=1)
        cos = (v @ s["fwd"]) / np.maximum(d, 1e-6)
        seen = (cos > s["cos"]) | (d < RING * 1.5)
        need = np.where(seen, density(d * s["zoom"]), 0.0)
        base[idx] = np.maximum(base[idx], need)
    return base * SAFETY


def max_cone_cos(samples: list[dict]) -> float:
    return min((s["cos"] for s in samples), default=0.5)


def report(
    verts: np.ndarray, faces_area_per_vertex: np.ndarray, base: np.ndarray
) -> float:
    """Expected scatter size (tufts) for the whole film."""
    return float(np.sum(base * faces_area_per_vertex))
