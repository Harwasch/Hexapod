"""Recover an estimated window in the original world from a recognized camera."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import cv2
import numpy as np

from vision.track import gl_from_w2c


@dataclass
class Features:
    xy: np.ndarray
    descriptors: np.ndarray
    lens: np.ndarray
    z: np.ndarray

    @classmethod
    def read(cls, jpeg: bytes, depth: np.ndarray, k: np.ndarray) -> Features | None:
        gray = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
        if gray is None:
            return None
        points, descriptors = cv2.SIFT.create(nfeatures=600).detectAndCompute(gray, None)
        if descriptors is None or len(points) < 16:
            return None
        xy = np.array([p.pt for p in points])
        # RootSIFT keeps matching robust to contrast changes across a return.
        descriptors = np.sqrt(descriptors / np.maximum(descriptors.sum(axis=1, keepdims=True), 1))
        ratio = np.array(gray.shape[::-1]) / depth.shape[::-1]
        u, v = (xy / ratio).astype(int).T
        z = depth[v, u]
        good = np.isfinite(z) & (z >= 0.15) & (z <= 10)
        if good.sum() < 16:
            return None
        return cls(xy[good], descriptors[good], np.diag([*ratio, 1]) @ k, z[good])


@dataclass
class Anchor:
    descriptors: np.ndarray
    xyz: np.ndarray

    @classmethod
    def make(cls, f: Features, pose: np.ndarray) -> Anchor:
        rays = (f.xy - f.lens[:2, 2]) / f.lens.diagonal()[:2]
        local = np.column_stack((rays, np.ones(len(rays)))) * f.z[:, None] * [1, -1, -1]
        return cls(f.descriptors, local @ pose[:3, :3].T + pose[:3, 3])


def recognize(anchors: deque[Anchor], f: Features, up: np.ndarray | None) -> np.ndarray | None:
    """Require distinctive distributed matches, geometric inliers and agreeing depths."""
    best = None
    support = 15
    matcher = cv2.BFMatcher(cv2.NORM_L2)
    for old in reversed(anchors):
        pairs = matcher.knnMatch(f.descriptors, old.descriptors, k=2)
        matches = [a for a, b in pairs if a.distance < 0.75 * b.distance]
        if len(matches) <= support:
            continue
        src = np.array([m.trainIdx for m in matches])
        dst = np.array([m.queryIdx for m in matches])
        xyz, xy = old.xyz[src], f.xy[dst]
        ok, r, t, indices = cv2.solvePnPRansac(
            xyz, xy, f.lens, None, iterationsCount=150, reprojectionError=3.0
        )
        if not ok or len(indices) <= support or len(indices) < len(matches) * 0.5:
            continue
        idx = indices.ravel().astype(int)
        if np.min(np.ptp(xy[idx], axis=0)) < 0.15 * f.lens[0, 0]:
            continue
        rot = cv2.Rodrigues(r)[0]
        predicted = xyz[idx] @ rot[2] + t[2, 0]
        measured = f.z[dst[idx]]
        # A monocular window can disagree in absolute metres while its shape
        # agrees. Check relative depth residuals after one robust scale fit.
        ratio = predicted / measured
        scale = np.median(ratio)
        if not 0.5 < scale < 2:
            continue
        good = np.abs(ratio - scale) < 0.2 * scale
        if good.sum() <= support or good.mean() < 0.75:
            continue
        pose = gl_from_w2c(np.column_stack((rot, t)))
        if up is not None and pose[1, :3] @ up < np.cos(np.deg2rad(25)):
            continue
        best, support = pose, int(good.sum())
    return best
