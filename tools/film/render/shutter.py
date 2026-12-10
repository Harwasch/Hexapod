"""Per-frame motion blur shutter, driven by how fast the image moves.

The camera's own speed in metres says little about blur: 60 m/s at 120 m up moves the image less
than 2 m/s orbiting a robot a metre away. So the measure is image motion: a 5 x 5 grid of the
frame's rays is cast onto the terrain, the hit points are projected with the previous and next
frame's cameras, and the median displacement per frame (in frame heights, so it holds at any
resolution) is how far the ground slides. The shutter rule itself lives in settings.py.

Pure numpy, no bpy: scene.py runs it inside Blender, the tests and plots run it outside.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

import numpy as np

Height = Callable[[np.ndarray, np.ndarray], np.ndarray]

GRID = 5
NEAR = 0.5
FAR = 6000.0
GROWTH = 1.06


def _basis(cam: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, float]:
    """Camera position, forward, right, up (Blender Z up) and tan(vertical fov / 2)."""
    p = np.asarray(cam["pos"], dtype=np.float64)
    f = np.asarray(cam["look"], dtype=np.float64) - p
    f /= np.linalg.norm(f)
    r = np.cross(f, (0.0, 0.0, 1.0))
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    return p, f, r, u, math.tan(math.radians(cam["fov"]) / 2)


def ground_hits(cam: dict, aspect: float, height: Height) -> np.ndarray:
    """World points where a GRID x GRID spread of the frame's rays meets the terrain (n, 3)."""
    p, f, r, u, t = _basis(cam)
    s = np.linspace(-0.9, 0.9, GRID)
    sx, sy = np.meshgrid(s * t * aspect, s * t)
    d = f[None, :] + sx.reshape(-1, 1) * r[None, :] + sy.reshape(-1, 1) * u[None, :]
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    # Geometric march, then bisect the first step that goes under the ground.
    lo = np.zeros(len(d))
    hit = np.full(len(d), np.nan)
    dist = NEAR
    while dist < FAR and np.isnan(hit).any():
        q = p[None, :] + d * dist
        under = np.isnan(hit) & (q[:, 2] <= height(q[:, 0], q[:, 1]))
        if under.any():
            a = lo[under].copy()
            b = np.full(under.sum(), dist)
            for _ in range(12):
                m = (a + b) / 2
                qm = p[None, :] + d[under] * m[:, None]
                below = qm[:, 2] <= height(qm[:, 0], qm[:, 1])
                b = np.where(below, m, b)
                a = np.where(below, a, m)
            hit[under] = b
        lo = np.where(np.isnan(hit), dist, lo)
        dist *= GROWTH
    ok = ~np.isnan(hit)
    return p[None, :] + d[ok] * hit[ok, None]


def project(cam: dict, aspect: float, pts: np.ndarray) -> np.ndarray:
    """Image coordinates in frame heights (the frame spans -0.5..0.5 vertically)."""
    p, f, r, u, t = _basis(cam)
    v = pts - p[None, :]
    z = np.maximum(v @ f, 1e-6)
    return np.stack([(v @ r) / z, (v @ u) / z], axis=1) / (2 * t)


def image_motion(cams: Sequence[dict], aspect: float, height: Height) -> list[float]:
    """Median ground displacement per frame, in frame heights, by central difference."""
    out: list[float] = []
    n = len(cams)
    for i, cam in enumerate(cams):
        a, b = cams[max(i - 1, 0)], cams[min(i + 1, n - 1)]
        span = min(i + 1, n - 1) - max(i - 1, 0)
        pts = ground_hits(cam, aspect, height)
        if span == 0 or len(pts) == 0:
            out.append(0.0)
            continue
        dm = np.linalg.norm(project(b, aspect, pts) - project(a, aspect, pts), axis=1)
        out.append(float(np.median(dm)) / span)
    return out


def shutters(
    motion: Sequence[float],
    chapters: Sequence[str],
    rule: Callable[[float, str], float],
    window: int = 9,
) -> list[float]:
    """The rule per frame, smoothed within each chapter (a centred moving average, the chapter's
    ends held) so the blur never pops; a chapter the rule leaves alone keeps its values."""
    raw = np.array([rule(m, c) for m, c in zip(motion, chapters, strict=True)])
    out = raw.copy()
    h = max(window, 1) // 2
    i = 0
    while i < len(raw):
        j = i
        while j < len(raw) and chapters[j] == chapters[i]:
            j += 1
        seg = raw[i:j]
        if h and len(seg) > 1:
            padded = np.concatenate([np.full(h, seg[0]), seg, np.full(h, seg[-1])])
            out[i:j] = np.convolve(
                padded, np.ones(2 * h + 1) / (2 * h + 1), mode="valid"
            )
        i = j
    return [round(float(v), 4) for v in out]
