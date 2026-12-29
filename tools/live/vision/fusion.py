"""Bounded projective fusion for inferred browser depth, in metres."""

from __future__ import annotations

from collections import deque

import cv2
import numpy as np

from vision.track import CV_TO_GL


class Fusion:
    def __init__(self) -> None:
        self.history: deque[tuple[np.ndarray, np.ndarray, np.ndarray]] = deque(maxlen=6)

    def add(self, pose: np.ndarray, k: np.ndarray, depth: np.ndarray) -> np.ndarray:
        """Reproject each new ray into recent depth maps. Average only compatible
        surfaces and reject foreground contradicted by two independent views."""
        h, w = depth.shape
        z = np.where(np.isfinite(depth) & (depth >= 0.15) & (depth <= 10), depth, 0).astype(
            np.float32
        )
        # Don't interpolate foreground into background at occlusion boundaries.
        kernel = np.ones((3, 3), np.uint8)
        lo = cv2.erode(z, kernel)
        hi = cv2.dilate(z, kernel)
        z[(hi - lo) > np.maximum(0.1, 0.09 * lo)] = 0
        y, x = np.indices(z.shape, dtype=np.float32)
        rays = np.stack(
            [((x + 0.5) / w - k[2]) / k[0], ((y + 0.5) / h - k[3]) / k[1], np.ones_like(z)], axis=-1
        )
        camera = pose @ CV_TO_GL
        total = z.copy()
        votes = np.zeros_like(z)
        clear = np.zeros_like(z)
        for view, lens, prior in self.history:
            relative = view @ camera
            direction = rays @ relative[:3, :3].T
            points = direction * z[..., None] + relative[:3, 3]
            front = points[:, :, 2]
            uv = points[:, :, :2] / np.maximum(0.01, front[..., None]) * lens[:2] + lens[2:]
            pixels = (uv * prior.shape[::-1] - 0.5).astype(np.float32)
            other = cv2.remap(prior, pixels, None, cv2.INTER_NEAREST)
            valid = (other > 0) & (z > 0) & (front > 0.15) & (direction[:, :, 2] > 0.5)
            delta = other - front
            gate = np.maximum(0.05, 0.08 * front)
            agree = valid & (np.abs(delta) < gate)
            clear += valid & (delta > gate)
            # Bring the other view's axial residual back along this ray.
            total[agree] += z[agree] + delta[agree] / direction[:, :, 2][agree]
            votes += agree
        self.history.append((np.linalg.inv(camera), k, z))
        fused = total / (1 + votes)
        fused[(clear >= 2) & (votes == 0)] = 0
        return fused
