"""Which photo depths can tie down a guess, and which guesses survive the other views."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product

import numpy as np
import numpy.typing as npt

from fill_depth import F32, F64, Bool

Packed = npt.NDArray[np.uint16]
Indices = npt.NDArray[np.intp]

# Half maps in 0.2 mm steps, as measured on three scans. Zero means no depth.
STEP_M = 0.0002
# Count adjacent centimetres from 10 cm in front to 60 cm behind the photo depth.
BIN_M, FRONT_M, BINS = 0.01, 0.10, 70
VOTERS = 60  # The photos that see most of this one, with at least 5% overlap.


def pack(metres: F32) -> Packed:
    return np.clip(np.rint(metres / STEP_M), 0, 65535).astype(np.uint16)


@dataclass
class View:
    """Every second pixel. Pose is camera to world in metres."""

    k: F64
    pose: F64
    photo: F32
    finished: Packed
    lidar: Packed | None

    def points(self, rows: Indices, cols: Indices, depth: F32 | F64) -> F32:
        x = (cols - self.k[0, 2]) / self.k[0, 0]
        y = (rows - self.k[1, 2]) / self.k[1, 1]
        rays = np.column_stack([x, y, np.ones_like(x)]) @ self.pose[:3, :3].T
        centre = self.pose[:3, 3]
        if depth.dtype == np.float32:
            # Photo votes use single precision rays. Guesses round only once in world space.
            return np.asarray(
                centre.astype(np.float32) + rays.astype(np.float32) * depth[:, None], np.float32
            )
        return (centre + rays * depth[:, None]).astype(np.float32)

    def project(self, points: F32, near: float) -> tuple[Indices, Indices, F32]:
        """Point indices, flat pixel indices and depth for the part this camera sees."""
        local = (points - self.pose[:3, 3].astype(np.float32)) @ self.pose[:3, :3].astype(
            np.float32
        )
        h, w = self.photo.shape
        x, y, z = _project(local, self.k)
        at = np.flatnonzero((z > near) & (x >= 0) & (x < w) & (y >= 0) & (y < h))
        return at, y[at].astype(np.intp) * w + x[at].astype(np.intp), z[at]


def _project(local: F32, k: F64) -> tuple[F64, F64, F32]:
    """Rounded pixel centres for one photo or a batch of overlap samples."""
    z = local[..., 2]
    safe = np.maximum(z, 1e-6)
    x = np.rint(local[..., 0] / safe * k[..., 0, 0] + k[..., 0, 2])
    y = np.rint(local[..., 1] / safe * k[..., 1, 1] + k[..., 1, 2])
    return x, y, z


def _batch(views: list[View], points: F32) -> tuple[F32, F64, Indices, Indices]:
    """Small sets of world points in every camera at once."""
    poses = np.stack([v.pose for v in views]).astype(np.float32)
    k = np.stack([v.k for v in views])
    h, w = np.array([v.photo.shape for v in views], np.intp).T
    local = (points - poses[:, None, :3, 3]) @ poses[:, :3, :3]
    return np.asarray(local, np.float32), k, h, w


def _voters(views: list[View], index: int, points: F32) -> list[View]:
    """Rank with the full half-map sample, even though only some votes enter the fit."""
    some = points[:: max(1, len(points) // 400)]
    # Project the small sample into all cameras in one batch.
    local, k, h, w = _batch(views, some)
    x, y, z = _project(local, k[:, None])
    seen = ((z > 1e-6) & (x >= 0) & (x < w[:, None]) & (y >= 0) & (y < h[:, None])).sum(1)
    seen[index] = 0
    return [
        views[j] for j in np.argsort(-seen, kind="stable")[:VOTERS] if seen[j] >= 0.05 * len(some)
    ]


def good_depth(views: list[View], index: int) -> Bool:
    """At the solve pixels, does the photo beat the strongest other depth?"""
    view = views[index]
    good = np.zeros_like(view.photo[::2, ::2], dtype=bool)
    rows, cols = np.nonzero(view.photo)
    if not len(rows):
        return good
    points = view.points(rows, cols, view.photo[rows, cols])
    voters = _voters(views, index, points)
    used = ((rows | cols) & 1) == 0
    points = points[used]
    held = np.zeros((len(points), BINS), np.uint8)
    for other in voters:
        at, pixels, z = other.project(points, 1e-6)
        value = other.photo.ravel()[pixels]
        off = value - z
        counted = (value > 0) & (off >= -FRONT_M) & (off < 0.60)
        slot = np.minimum((off[counted] + FRONT_M) / BIN_M, BINS - 1).astype(np.int32)
        held[at[counted], slot] += 1
    middle = round(FRONT_M / BIN_M)
    pairs = held[:, :-1] + held[:, 1:]
    agree = pairs[:, middle - 1] + 1  # Including this photo.
    pairs[:, middle - 2 : middle + 1] = 0
    good[rows[used] // 2, cols[used] // 2] = agree > pairs.max(1)
    return good


def _possible(views: list[View], points: F32) -> Bool:
    """Reject whole cameras only when the points' box misses the image.

    Each frustum plane is linear, so if all eight corners lie outside one plane,
    so does the whole box. Leave a pixel of clearance at the rounded image edge.
    """
    corners = np.array(list(product(*zip(points.min(0), points.max(0), strict=True))), np.float32)
    local, k, h, w = _batch(views, corners)
    z = local[:, :, 2]
    x = local[:, :, 0] * k[:, None, 0, 0] + z * k[:, None, 0, 2]
    y = local[:, :, 1] * k[:, None, 1, 1] + z * k[:, None, 1, 2]
    return np.asarray(
        (z > 0).any(1)
        & (x >= -z).any(1)
        & (x <= z * w[:, None]).any(1)
        & (y >= -z).any(1)
        & (y <= z * h[:, None]).any(1)
    )


def accepted(views: list[View], guesses: list[Packed], index: int) -> tuple[Packed, dict[str, int]]:
    """Project once for placement and the three checks against hanging in free space."""
    guess = guesses[index]
    rows, cols = np.nonzero(guess)
    if not len(rows):
        return guess, {}
    points = views[index].points(rows, cols, guess[rows, cols] * STEP_M)
    # More than 255 photos may see a place. No count can wrap around to zero.
    near, past, beyond, agree, farther, laser = np.zeros((6, len(points)), np.uint16)
    visible = _possible(views, points)
    for j, view in enumerate(views):
        if j == index or not visible[j]:
            continue
        at, pixels, z = view.project(points, 0.1)
        if not len(at):
            continue
        finished = view.finished.ravel()[pixels] * STEP_M
        near[at] += (finished > 0) & (np.abs(finished - z) < np.maximum(0.10, 0.01 * z))
        past[at] += finished > z + 0.15
        beyond[at] += finished > z + 0.05
        depth = np.where(finished > 0, finished, guesses[j].ravel()[pixels] * STEP_M)
        agree[at] += np.abs(depth - z) < 0.03
        farther[at] += depth > z + np.maximum(0.05, 0.02 * z)
        if view.lidar is not None:
            laser[at] += view.lidar.ravel()[pixels] * STEP_M > z + np.maximum(0.08, 0.03 * z)

    placed = (near < 3) & (past < 2)
    keep = placed & (beyond < 2) & (agree > 2 * farther) & (laser == 0)
    out = guess.copy()
    out[rows[~keep], cols[~keep]] = 0
    return out, {
        "already": int((near >= 3).sum()),
        "past": int((past >= 2).sum()),
        "finishedPast": int((placed & (beyond >= 2)).sum()),
        "tooLittleAgreement": int((placed & (agree <= 2 * farther)).sum()),
        "lidarPast": int((placed & (laser > 0)).sum()),
    }
