"""Register undistorted video against textured geometry. No camera truth is consumed."""

from dataclasses import dataclass

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from register.mesh import Mesh, axes


def errors(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    angle = Rotation.from_matrix(axes(a).T @ axes(b)).magnitude()
    return float(np.linalg.norm(a[:3] - b[:3]) * 100), float(np.rad2deg(angle))


@dataclass
class Estimate:
    pose: np.ndarray
    residual: float
    inliers: int


def lift(xy: np.ndarray, depth: np.ndarray, pose: np.ndarray, k: np.ndarray) -> np.ndarray:
    z = cv2.remap(depth, xy.astype(np.float32).reshape(-1, 1, 2), None, cv2.INTER_LINEAR)
    rays = np.column_stack((xy, np.ones(len(xy)))) @ np.linalg.inv(k).T
    return (rays * z) @ axes(pose).T + pose[:3]


def fit(xyz: np.ndarray, xy: np.ndarray, k: np.ndarray) -> Estimate | None:
    if len(xy) < 12:
        return None
    ok, r, t, indices = cv2.solvePnPRansac(
        xyz,
        xy,
        k,
        None,
        iterationsCount=500,
        reprojectionError=2.0,
        confidence=0.999,
        flags=cv2.SOLVEPNP_EPNP,
    )
    if not ok or indices is None or len(indices) < 12:
        return None
    world = xyz[indices.ravel().astype(int)]
    image = xy[indices.ravel().astype(int)]
    if np.min(np.ptp(image, axis=0)) < 50:
        return None
    r, t = cv2.solvePnPRefineLM(world, image, k, None, r, t)
    rotation = cv2.Rodrigues(r)[0].T
    if np.any((world @ rotation + t.ravel())[:, 2] <= 0):
        return None
    projected = cv2.projectPoints(world, r, t, k, None)[0].reshape(-1, 2)
    rms = float(np.sqrt(np.mean(np.sum((projected - image) ** 2, axis=1))))
    q = Rotation.from_matrix(rotation * [1, -1, -1]).as_quat()
    return Estimate(np.r_[-rotation @ t.ravel(), q], rms, len(world))


def gray(frame: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)


def interior(depth: np.ndarray) -> np.ndarray:
    # No interpolating a 3D point across a foreground silhouette.
    kernel = np.ones((3, 3), np.uint8)
    return (
        (depth > 0) & (cv2.dilate(depth, kernel) - cv2.erode(depth, kernel) < 0.05 * depth)
    ).astype(np.uint8) * 255


def register(
    mesh: Mesh,
    frames: list[np.ndarray],
    candidates: list[np.ndarray],
    k: np.ndarray,
    distortion: np.ndarray | None = None,
) -> Estimate | None:
    if len(frames) < 3 or any(f.shape != frames[0].shape for f in frames):
        raise ValueError("need three or more frames at one resolution")
    images = [gray(f) for f in frames]
    if distortion is not None:
        images = [cv2.undistort(i, k, distortion) for i in images]
    size = (images[0].shape[1], images[0].shape[0])
    sift = cv2.SIFT.create(nfeatures=1800, contrastThreshold=0.018)
    current, desc = sift.detectAndCompute(np.median(images, axis=0).astype(np.uint8), None)
    if len(current) < 12:
        return None
    best = None
    support = None
    for seed in candidates:
        color, depth = mesh.render(seed, k, size)
        ref, descriptors = sift.detectAndCompute(gray(color), interior(depth))
        if len(ref) < 12:
            continue
        pairs = cv2.BFMatcher().knnMatch(descriptors, desc, k=2)
        matches = [m for m, n in pairs if m.distance < 0.75 * n.distance]
        if len(matches) < 12:
            continue
        src = np.array([ref[m.queryIdx].pt for m in matches])
        dst = np.array([current[m.trainIdx].pt for m in matches])
        xyz = lift(src, depth, seed, k)
        trial = fit(xyz, dst, k)
        if trial and (not best or trial.inliers > best.inliers):
            best = trial
            support = (xyz, dst)
    if not best or support is None:
        return None
    # Re-render and solve jointly on independent subpixel tracks in each frame.
    for _ in range(2):
        rgb, depth = mesh.render(best.pose, k, size)
        reference = gray(rgb)
        overlap = depth > 0
        support_mask = cv2.erode(interior(depth), np.ones((13, 13), np.uint8))
        corners = cv2.goodFeaturesToTrack(reference, 700, 0.01, 8, mask=support_mask)
        if corners is None or len(corners) < 12:
            return None
        points = lift(corners[:, 0], depth, best.pose, k)
        # Keep the initial, wide-baseline constraints in each optimization.
        # Exposure changes can leave LK with only a small coplanar patch.
        world, image = [support[0]], [support[1]]
        tracked = 0
        for frame in images:
            normalized = cv2.convertScaleAbs(
                frame, alpha=reference[overlap].mean() / max(1, frame[overlap].mean())
            )
            dest, status, err = cv2.calcOpticalFlowPyrLK(
                reference, normalized, corners, None, winSize=(15, 15), maxLevel=1
            )
            valid = (status.ravel() > 0) & (err.ravel() < 20)
            if valid.sum() >= 12:
                tracked += 1
            world.append(points[valid])
            image.append(dest[valid, 0].astype(float))
        if tracked < 3:
            return None
        result = fit(np.concatenate(world), np.concatenate(image), k)
        if not result or result.inliers < 0.5 * sum(map(len, image)):
            return None
        best = result
    return best
