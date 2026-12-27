"""Metric RGB-D registration. This module also runs standalone in the live simulator."""

import io
import struct
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from PIL import Image

Array = np.ndarray[Any, Any]
#: The longest keyframe edge any reader accepts (keyframes.MAX_EDGE).
MAX_EDGE = 2048
cv2.setNumThreads(1)


# scipy is imported where it is used: ~0.16 s of every API and worker start otherwise.


def matrix(pose: list[float]) -> Array:
    from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

    transform = np.eye(4)
    transform[:3, :3] = Rotation.from_quat(pose[3:]).as_matrix()
    transform[:3, 3] = pose[:3]
    return transform


def pose_of(transform: Array) -> list[float]:
    from scipy.spatial.transform import Rotation

    return [*transform[:3, 3].tolist(), *Rotation.from_matrix(transform[:3, :3]).as_quat().tolist()]


def apply(transform: Array, points: Array) -> Array:
    return np.asarray(points @ transform[:3, :3].T + transform[:3, 3])


@dataclass
class View:
    pose: list[float]
    patch: bytes
    xyz: Array
    descriptors: Array
    surface: Array

    @classmethod
    def read(cls, pose: list[float], patch: bytes) -> "View":
        if (
            len(patch) < 24
            or max(map(abs, pose)) > 2000
            or not 0.9 < np.linalg.norm(pose[3:]) < 1.1
        ):
            raise ValueError("Invalid pose or patch")
        tag, w, h, fx, fy, cx, cy = struct.unpack_from("<4sHH4f", patch)
        if (
            tag != b"T2KF"
            or not 0 < w <= 160
            or not 0 < h <= 120
            or not 0.1 <= fx <= 10
            or not 0.1 <= fy <= 10
            or not 0 <= cx <= 1
            or not 0 <= cy <= 1
        ):
            raise ValueError("Invalid intrinsics")
        depth = (
            np.frombuffer(patch, dtype="<u2", count=w * h, offset=24)
            .reshape(h, w)
            .astype(np.float32)
            * 0.001
        )
        jpeg = patch[24 + 2 * w * h :]
        with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as image:
            if max(image.size) > MAX_EDGE:
                raise ValueError("Oversized keyframe")
            # Full-resolution keyframes (Quality Fast, up to MAX_EDGE) match at the
            # 1024 px the live ones were tuned at. Intrinsics are normalized.
            gray_image = image.convert("L")
            if max(gray_image.size) > 1024:
                gray_image.thumbnail((1024, 1024))
            gray = np.asarray(gray_image)
        transform = matrix(pose)

        def lift(uv: Array, z: Array) -> Array:
            local = np.column_stack(((uv[:, 0] - cx) * z / fx, (cy - uv[:, 1]) * z / fy, -z))
            return apply(transform, local)

        y, x = np.nonzero((depth >= 0.15) & (depth <= 10))
        if not len(x):
            raise ValueError("Empty depth")
        surface = lift((np.column_stack((x, y)) + 0.5) / [w, h], depth[y, x])
        # Same SIFT, ratio and depth-edge checks as tools/live/register.
        points, desc = cv2.SIFT.create(nfeatures=900, contrastThreshold=0.018).detectAndCompute(
            gray, None
        )
        if not points:
            return cls(pose, patch, np.empty((0, 3)), np.empty((0, 128), np.float32), surface)
        uv = (np.array([p.pt for p in points]) + 0.5) / gray.shape[::-1]
        xy = uv * [w, h] - 0.5
        ij = np.floor(xy).astype(int)
        i, j = ij.T
        valid = (i >= 0) & (j >= 0) & (i < w - 1) & (j < h - 1)
        corners = np.array(
            [depth[(j + b) % h, (i + a) % w] for a, b in ((0, 0), (1, 0), (0, 1), (1, 1))]
        )
        z = cv2.remap(
            depth, xy.astype(np.float32).reshape(-1, 1, 2), None, cv2.INTER_LINEAR
        ).ravel()
        valid &= (z >= 0.15) & (z <= 10) & (np.ptp(corners, axis=0) < 0.05 * z)
        return cls(pose, patch, lift(uv[valid], z[valid]), desc[valid], surface)


def tilt_deg(transform: Array) -> float:
    """Angle the fit turns +Y (gravity up) by. ARKit worlds are both gravity aligned."""
    up = transform[:3, :3] @ np.array([0.0, 1.0, 0.0])
    return float(np.degrees(np.arccos(np.clip(up[1] / np.linalg.norm(up), -1, 1))))


@dataclass
class Fit:
    transform: Array
    stats: dict[str, float]

    def __post_init__(self) -> None:
        self.stats.setdefault("tiltDeg", tilt_deg(self.transform))

    @property
    def candidate(self) -> bool:
        """Enough support to ask the person, never enough to merge on its own."""
        return (
            self.stats["spreadM"] >= 0.5
            and self.stats["tiltDeg"] <= 5
            and (self.stats["fraction"] >= 0.46 or self.stats["inliers"] >= 210)
        )

    @property
    def automatic(self) -> bool:
        # R13 raised the R12 operating point (210 inliers, fraction 0.46) after a
        # phone revisit auto-joined the wrong frame. Same-room sim revisits score
        # 830-1060 inliers at fraction >= 0.70 and a lookalike room 33-49 at <= 0.21
        # (tools/live sim.places), so the margin on both sides is still wide.
        return (
            self.stats["inliers"] >= 300
            and self.stats["fraction"] >= 0.5
            and self.stats["rmsM"] <= 0.0175
            and self.stats["spreadM"] >= 0.5
            and self.stats["tiltDeg"] <= 2
        )

    @property
    def confidence(self) -> float:
        """A 0-1 display score for the prompt. A heuristic, not a probability."""
        terms = (
            self.stats["inliers"] / 600,
            self.stats["fraction"] / 0.7,
            (0.03 - self.stats["rmsM"]) / 0.0125,
            self.stats["spreadM"] / 0.5,
            (5 - self.stats["tiltDeg"]) / 5,
        )
        return float(np.prod(np.clip(terms, 0, 1)))


def rigid(a: Array, b: Array) -> Array:
    # Orthogonal Procrustes, disallowing reflections and scale changes.
    u, _, vt = np.linalg.svd((b - b.mean(0)).T @ (a - a.mean(0)))
    r = u @ np.diag([1, 1, np.linalg.det(u @ vt)]) @ vt
    t = np.eye(4)
    t[:3, :3] = r
    t[:3, 3] = b.mean(0) - r @ a.mean(0)
    return t


def solve(live: list[View], baseline: list[View], seed: list[float] | None = None) -> Fit | None:
    from scipy.spatial import cKDTree  # type: ignore[import-untyped]

    pairs: list[tuple[Array, Array]] = []
    matcher = cv2.BFMatcher()
    for frame in live:
        if len(frame.xyz) < 2:
            continue
        for ref in baseline:
            if len(ref.xyz) < 2:
                continue
            matches = matcher.knnMatch(frame.descriptors, ref.descriptors, k=2)
            pairs.extend(
                (frame.xyz[m.queryIdx], ref.xyz[m.trainIdx])
                for m, n in matches
                if m.distance < 0.75 * n.distance
            )
    if len(pairs) < 12:
        return None
    a, b = np.array(pairs).transpose(1, 0, 2)
    # Generate seeds from paired metre coordinates. Both cameras have depth.
    rng = np.random.default_rng(2718)
    best = np.zeros(len(a), bool)
    if seed is not None:
        best = np.linalg.norm(apply(matrix(seed), a) - b, axis=1) < 0.06
    for _ in range(256):
        idx = rng.choice(len(a), 3, replace=False)
        trial = rigid(a[idx], b[idx])
        mask = np.linalg.norm(apply(trial, a) - b, axis=1) < 0.06
        if mask.sum() > best.sum():
            best = mask
            if best.mean() > 0.75:
                break
    for radius in (0.06, 0.04, 0.03):
        if best.sum() < 12:
            return None
        trial = rigid(a[best], b[best])
        error = np.linalg.norm(apply(trial, a) - b, axis=1)
        best = error < radius
    if best.sum() < 12:
        return None
    trial = rigid(a[best], b[best])
    # Point-to-point ICP on the feature-supported surfaces. Do not let
    # overlap on a blank wall count as additional visual support.
    supported = a[best]
    tree = cKDTree(b[best])
    for _ in range(3):
        distance, index = tree.query(apply(trial, supported))
        keep = distance < 0.03
        if keep.sum() < 12:
            return None
        trial = rigid(supported[keep], b[best][index[keep]])
    error = np.linalg.norm(apply(trial, a[best]) - b[best], axis=1)
    return Fit(
        trial,
        dict(
            inliers=int(best.sum()),
            fraction=float(best.mean()),
            rmsM=float(np.sqrt(np.mean(error**2))),
            spreadM=float(
                np.linalg.svd(a[best] - a[best].mean(0), compute_uv=False)[1] / np.sqrt(best.sum())
            ),
        ),
    )
