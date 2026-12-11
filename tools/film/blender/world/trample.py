"""Where and when the robot has trampled the grass: a map baked from its root path.

The robot walks the swath as a lawnmower (boustrophedon) pattern of straight rows. From 40 to
150 m up the walked rows are the cue that reads as "work done", so the terrain and grass shaders
lay the grass over in a band along each row from the frame the robot passes.

The map covers the swath plus a margin, `TEXEL` metres a texel, with per texel:
  R  the global frame the robot passes that point (rows it never reaches: a frame past the film)
  G  how trampled the band is there (1 on the row line, 0 between rows)
  B  1 on rows walked toward +x, 0 toward -x (the shader lightens one way, darkens the other,
     the way mown stripes alternate)

Timing comes from the timeline's per-frame root: each frame's progress is its nearest row plus
how far along that row it is, made monotonic; a texel's frame is where that progress passes it.
Pure numpy (no bpy), so it is tested outside Blender.
"""

from __future__ import annotations

import numpy as np

TEXEL = 0.25
MARGIN = 3.0
# Half-width of the trampled band: the body is about 0.9 m wide and its feet splay past it.
BAND_IN = 0.4
BAND_OUT = 0.8
NEVER = 1.0e5


def progress(rows: list[dict], roots: np.ndarray) -> np.ndarray:
    """Row index + fraction along it for each root (x, y), non-decreasing over the frames."""
    ys = np.array([r["y"] for r in rows])
    k = np.argmin(np.abs(roots[:, 1][:, None] - ys[None, :]), axis=1)
    fx = np.array([r["from"][0] for r in rows])[k]
    tx = np.array([r["to"][0] for r in rows])[k]
    frac = np.clip((roots[:, 0] - fx) / np.where(tx == fx, 1.0, tx - fx), 0.0, 1.0)
    return np.maximum.accumulate(k + frac)


def walk_map(
    rows: list[dict], frames: list[int], roots: np.ndarray, swath: dict
) -> tuple[np.ndarray, tuple[float, float, float, float]]:
    """(ny, nx, 4) float32 map and its extent (x0, y0, width, height) in metres."""
    x0 = swath["x0"] - MARGIN
    y0 = swath["y0"] - MARGIN
    w = swath["x1"] - swath["x0"] + 2 * MARGIN
    h = swath["y1"] - swath["y0"] + 2 * MARGIN
    nx = round(w / TEXEL)
    ny = round(h / TEXEL)
    xs = x0 + (np.arange(nx) + 0.5) * w / nx
    ys = y0 + (np.arange(ny) + 0.5) * h / ny
    out = np.zeros((ny, nx, 4), dtype=np.float32)
    out[..., 0] = NEVER
    out[..., 3] = 1.0
    if not rows or not len(roots):
        return out, (x0, y0, w, h)

    p = progress(rows, roots)
    f = np.asarray(frames, dtype=np.float64)
    # np.interp needs increasing x: break ties (the robot standing still) by frame order.
    p_inc = p + np.arange(len(p)) * 1e-9
    row_y = np.array([r["y"] for r in rows])
    nearest = np.argmin(np.abs(ys[:, None] - row_y[None, :]), axis=1)
    for j, k in enumerate(nearest):
        r = rows[k]
        dy = abs(ys[j] - r["y"])
        band = np.clip((BAND_OUT - dy) / (BAND_OUT - BAND_IN), 0.0, 1.0)
        band = band * band * (3 - 2 * band)
        fx, tx = r["from"][0], r["to"][0]
        lo, hi = min(fx, tx), max(fx, tx)
        frac = np.clip((xs - fx) / (tx - fx), 0.0, 1.0)
        want = k + frac
        when = np.interp(want, p_inc, f, right=NEVER)
        when = np.where(want > p[-1] + 1e-6, NEVER, when)
        inside = (xs >= lo) & (xs <= hi)
        out[j, :, 0] = when
        out[j, :, 1] = np.where(inside, band, 0.0)
        out[j, :, 2] = 1.0 if tx > fx else 0.0
    return out, (x0, y0, w, h)
