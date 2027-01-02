"""Tie depth to nearby photo matches without smoothing across depth steps."""

from __future__ import annotations

import numpy as np

from fill_depth import F32, F64, Bool

# Measured on three scans. Solve on every second pixel of the half-size map.
JUMP = 0.01  # Break links across a 1% depth step.
REACH = 24  # Keep this many pixels around a hole in the solve.
MIN_TIES = 50  # A connected surface needs this many ties of its own.
DOUBLE = np.array([[2, 0, 0], [0, 2, 0]], float)


def _join(prior: F32, photo: F32, good: Bool, wanted: Bool) -> F32:
    """Spread the log depth ratio evenly within each connected piece of the prior."""
    import cv2
    from scipy.sparse import coo_matrix, diags
    from scipy.sparse.csgraph import connected_components
    from scipy.sparse.linalg import spsolve

    out = np.zeros_like(prior)
    there = prior > 0
    wanted = wanted & there
    if not wanted.any():
        return out
    near = cv2.dilate(wanted.astype(np.uint8), np.ones((2 * REACH + 1,) * 2, np.uint8))
    domain = (near > 0) & there
    tie = good & domain & (photo > 0)
    if np.count_nonzero(tie) < MIN_TIES:
        return out
    log = np.zeros(prior.shape, np.float64)
    log[there] = np.log(prior[there])
    ratio = np.zeros_like(log)
    ratio[tie] = np.log(photo[tie]) - log[tie]
    tie &= np.abs(ratio - np.median(ratio[tie])) < 0.1
    # A tie beside a step may belong to the other side.
    kernel = np.ones((3, 3), np.uint8)
    low = cv2.erode(np.where(there, log, 1e3).astype(np.float32), kernel)
    high = cv2.dilate(np.where(there, log, -1e3).astype(np.float32), kernel)
    tie &= high - low < 3 * JUMP

    size = int(domain.sum())
    number = np.full(prior.shape, -1, np.int32)
    number[domain] = np.arange(size)
    one, two = [], []
    for a, b in (
        (np.s_[:, :-1], np.s_[:, 1:]),
        (np.s_[:-1, :], np.s_[1:, :]),
    ):
        linked = domain[a] & domain[b] & (np.abs(log[a] - log[b]) < JUMP)
        one.append(number[a][linked])
        two.append(number[b][linked])
    first, second = np.concatenate(one), np.concatenate(two)
    links = coo_matrix((np.ones(len(first)), (first, second)), (size, size)).tocsr()
    links = links + links.T
    _, part = connected_components(links, directed=False)
    weight = tie[domain].astype(np.float64)
    keep = np.flatnonzero(np.bincount(part, weight)[part] >= MIN_TIES)
    if not len(keep):
        return out
    links, weight = links[keep][:, keep], weight[keep]
    degree = np.asarray(links.sum(1)).ravel()
    solved = spsolve(
        (diags(degree + weight) - links).tocsc(), weight * ratio[domain][keep], use_umfpack=False
    )
    values = np.zeros(size)
    values[keep] = np.exp(log[domain][keep] + solved)
    out[domain] = values
    out[~wanted] = 0
    return out


def fit(prior: F32, photo: F32, good: Bool, wanted: Bool) -> F32:
    """Interpolate the correction between solved pixels, keeping the prior's shape."""
    import cv2

    small = prior[::2, ::2]
    fitted = _join(small, photo[::2, ::2], good, wanted[::2, ::2])
    ratio = fitted / np.maximum(small, 1e-6)
    size = prior.shape[::-1]
    weight = cv2.warpAffine((fitted > 0).astype(np.float32), DOUBLE, size)
    spread = cv2.warpAffine(ratio, DOUBLE, size)
    return np.where(
        (weight > 0.25) & (prior > 0) & wanted, prior * spread / np.maximum(weight, 1e-6), 0
    )


def bigger(half: F32, shape: tuple[int, int]) -> F32:
    """Interpolate on one surface, otherwise take the nearest pixel."""
    import cv2

    def up(values: F32) -> F32:
        return np.asarray(
            cv2.warpAffine(values, DOUBLE, shape[::-1], borderMode=cv2.BORDER_REPLICATE)
        )

    h, w = shape
    nearest = half.repeat(2, 0).repeat(2, 1)[:h, :w]
    between = up(half) / np.maximum(up((half > 0).astype(np.float32)), 1e-6)
    return np.where(np.abs(between - nearest) < 0.03 * nearest, between, nearest)


def normals(depth: F32, k: F64) -> F32:
    """Face the camera. At a border or a grazing angle fall back to the viewing ray."""
    import cv2

    valid = (depth > 0).astype(np.float32)
    smooth = cv2.GaussianBlur(depth, (0, 0), 6) / np.maximum(
        cv2.GaussianBlur(valid, (0, 0), 6), 1e-6
    )
    smooth = np.where(np.abs(smooth - depth) < 0.03 * depth, smooth, depth)
    h, w = depth.shape
    x = (np.arange(w) - k[0, 2]) / k[0, 0]
    y = (np.arange(h) - k[1, 2]) / k[1, 1]
    points = np.dstack([x[None] * smooth, y[:, None] * smooth, smooth]).astype(np.float32)
    # Two blur radii each way to keep depth noise out of the slope.
    across, down = np.zeros_like(points), np.zeros_like(points)
    across[:, 12:-12] = points[:, 24:] - points[:, :-24]
    down[12:-12] = points[24:] - points[:-24]
    normal = np.cross(across, down)
    normal /= np.maximum(np.linalg.norm(normal, axis=2, keepdims=True), 1e-12)
    ray = np.ones_like(points)
    ray[..., 0], ray[..., 1] = x, y[:, None]
    length = np.linalg.norm(ray, axis=2)
    dot = (normal * ray).sum(2)
    normal[dot > 0] *= -1
    bad = np.abs(dot) / length < 0.05
    normal[bad] = -ray[bad] / length[bad, None]
    return normal
