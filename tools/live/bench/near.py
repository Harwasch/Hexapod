"""Opt-in replay of provisional evidence for rejected high-confidence near hits."""

from collections import deque

import cv2
import numpy as np

from buildup.fusion import MAX_DEPTH_M, MIN_DEPTH_M, Fusion, _observations

BASELINE_M = 0.02


def _support(depth: np.ndarray, sure: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Separate continuous slopes from steps, including narrow mixtures."""
    valid = sure & (depth >= MIN_DEPTH_M * 1000) & (depth <= MAX_DEPTH_M * 1000)
    kernel = np.ones((3, 3), np.uint8)
    low = cv2.erode(np.where(depth, depth, np.uint16(65535)), kernel)
    high = cv2.dilate(depth, kernel)
    close = (high - depth <= 50) & (depth - low <= 50)

    # A mixed pixel exactly halfway across a jump has zero second
    # difference. Check whether both slopes flatten immediately outside.
    mm = np.where(sure, depth, 0).astype(np.int32)
    mixed = np.zeros_like(sure)
    smooth = mm > 0
    for line, reject, plane in ((mm, mixed, smooth), (mm.T, mixed.T, smooth.T)):
        for width in (1, 2):
            # Look for one or two intermediate samples between flat runs.
            n = line.shape[1] - width - 3
            left = line[:, 1 : 1 + n]
            right = line[:, -n - 1 : -1]
            # Nearest-row resampling alone can double a gradient. Require
            # a threefold contrast to both flanks to call this a jump.
            jump = abs(right - left)
            flank = np.maximum(abs(left - line[:, :n]), abs(right - line[:, -n:]))
            step = (
                (left > 0)
                & (right > 0)
                & (jump >= 80)
                & (flank <= 20)
                & (3 * (width + 1) * flank <= jump)
            )
            for i in range(2, 2 + width):
                middle = line[:, i : i + n]
                reject[:, i : i + n] |= (
                    step
                    & (middle > np.minimum(left, right) + 20)
                    & (middle < np.maximum(left, right) - 20)
                )
        plane[:, 1:-1] &= abs(np.diff(line, n=2, axis=1)) <= 20
        plane[:, [0, -1]] = False
    # Allow a steeper gradient only if it continues on both sides.
    slope = cv2.erode(smooth.astype(np.uint8), kernel).astype(bool)
    return valid & ~mixed & (close | slope), valid & mixed


class NearFusion(Fusion):
    """Use the ordinary provisional TSDF only after three translated high looks."""

    def __init__(self, voxel: float = 0.03, block: int = 16):
        super().__init__(voxel, block)
        self._history: deque[tuple[np.ndarray, np.ndarray]] = deque(maxlen=16)

    def _prepare(self, depth, pixels, sure, camera):
        z, strength = _observations(depth, pixels, sure)
        safe, mixed = _support(depth, sure)
        z[mixed] = 0
        y, x = np.nonzero(safe & (z == 0))
        d = depth[y, x] * 0.001
        fx, fy, cx, cy = pixels
        local = np.column_stack(((x + 0.5 - cx) * d / fx, (y + 0.5 - cy) * d / fy, d))
        world = local @ camera[3:12].reshape(3, 3) + camera[:3]
        with self._lock:
            keep = self._confirmed(camera, world)
            # A stationary pan must not fill the history and evict the
            # earlier translated cameras. Keep measured depths, never repairs.
            if (
                not self._history
                or np.linalg.norm(self._history[-1][0][:3] - camera[:3]) >= BASELINE_M
            ):
                self._history.append((camera, np.where(safe, depth, 0)))
        z[y[keep], x[keep]] = d[keep]
        strength[y[keep], x[keep]] = 0.45
        return z, strength

    def _confirmed(self, camera: np.ndarray, world: np.ndarray) -> np.ndarray:
        confirmed = np.zeros(len(world), bool)
        votes: list[tuple[np.ndarray, np.ndarray]] = []
        for eye, grid in reversed(self._history):
            if np.linalg.norm(camera[:3] - eye[:3]) < BASELINE_M:
                continue
            fx, fy, cx, cy = eye[12:]
            xx, yy, d = ((world - eye[:3]) @ eye[3:12].reshape(3, 3).T).T
            u = cx + fx * xx / np.maximum(d, 0.01)
            v = cy + fy * yy / np.maximum(d, 0.01)
            ids = np.flatnonzero(
                (d > 0) & (u >= 0) & (v >= 0) & (u < grid.shape[1]) & (v < grid.shape[0])
            )
            hit = grid[v[ids].astype(int), u[ids].astype(int)]
            match = np.zeros(len(world), bool)
            match[ids] = (hit > 0) & (abs(hit * 0.001 - d[ids]) <= 0.04)
            # Check the third side too, so A/B/A/B never suffices.
            for other, agrees in votes:
                if np.linalg.norm(eye[:3] - other[:3]) >= BASELINE_M:
                    confirmed |= agrees & match
            votes.append((eye, match))
        return confirmed
