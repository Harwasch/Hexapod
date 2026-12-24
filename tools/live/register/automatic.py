"""Single-frame camera localization against the place's metric T2 phone keyframes."""

import cv2
import numpy as np

from buildup.geometry import Frame
from register.mesh import axes
from register.solve import Estimate, fit, gray, interior, lift

# Rectified C210 prior shared with sim/tapo. Also try square-pixel lenses.
SIZE = (640, 360)
FX, FY = np.array(SIZE) / (2 * np.tan(np.deg2rad([83.0, 45.0]) / 2))


def lens(fx: float, fy: float) -> np.ndarray:
    return np.array([[fx, 0, 319.5], [0, fy, 179.5], [0, 0, 1]])


def features(rgb: np.ndarray, mask: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    sift = cv2.SIFT.create(nfeatures=1800, contrastThreshold=0.018)
    keys, desc = sift.detectAndCompute(gray(rgb), mask)
    return np.array([p.pt for p in keys]), desc


def reference(frame: Frame) -> tuple[np.ndarray, np.ndarray] | None:
    h, w = frame.rgb.shape[:2]
    depth = cv2.resize(
        frame.depth.astype(np.float32) * 0.001, (w, h), interpolation=cv2.INTER_NEAREST_EXACT
    )
    fx, fy, cx, cy = frame.k * [w, h, w, h]
    k = np.array([[fx, 0, cx - 0.5], [0, fy, cy - 0.5], [0, 0, 1]])
    xy, desc = features(frame.rgb, interior(depth))
    if len(xy) < 12:
        return None
    return lift(xy, depth, frame.pose, k), desc


def residual(xyz: np.ndarray, xy: np.ndarray, pose: np.ndarray, k: np.ndarray) -> np.ndarray:
    projected = ((xyz - pose[:3]) @ axes(pose)) @ k.T
    return np.linalg.norm(projected[:, :2] / np.maximum(0.01, projected[:, 2:]) - xy, axis=1)


def locate(
    views: list[tuple[np.ndarray, np.ndarray]], image: np.ndarray, prior: dict | None = None
) -> dict:
    current, desc = features(cv2.resize(image, SIZE, interpolation=cv2.INTER_AREA))
    best: Estimate | None = None
    camera = lens(FX, FY)
    score = 0.0
    changed = False
    if len(current) >= 12:
        for world, descriptors in views:
            pairs = cv2.BFMatcher().knnMatch(descriptors, desc, k=2)
            matches = {m.trainIdx: m.queryIdx for m, n in pairs if m.distance < 0.75 * n.distance}
            if len(matches) < 12:
                continue
            xyz = world[list(matches.values())]
            xy = current[list(matches)]
            for k in (lens(FX, FY), *(lens(f, f) for f in (320, 360, 400, 450, 500))):
                trial = fit(xyz, xy, k)
                if not trial:
                    continue
                mask = residual(xyz, xy, trial.pose, k) < 2
                count = int(mask.sum())
                if count < 16 or count < 0.4 * len(xy) or trial.residual > 1.5:
                    continue
                # Reject features confined to a line, corner or single plane.
                area = cv2.contourArea(cv2.convexHull(xy[mask].astype(np.float32)))
                if (
                    area < 0.04 * np.prod(SIZE)
                    or np.linalg.eigvalsh(np.cov(xyz[mask].T))[0] < 0.0025
                ):
                    continue
                quality = count / len(xy) / (1 + trial.residual)
                if best is None or count * quality > score * best.inliers:
                    best, camera, score = trial, k, quality
                    if prior and prior["registration"] == "registered":
                        old = lens(*prior["intrinsics"][:2])
                        changed = bool(
                            np.median(residual(xyz[mask], xy[mask], np.array(prior["pose"]), old))
                            > 2
                        )
    return {
        "pose": best.pose.tolist() if best else [0, 0, 0, 0, 0, 0, 1],
        "resolution": list(SIZE),
        "intrinsics": [camera[0, 0], camera[1, 1], 319.5, 179.5],
        "registration": "registered" if best else "lost",
        "quality": score,
        "inliers": best.inliers if best else 0,
        "residualPx": best.residual if best else None,
        "method": "T2/SIFT/PnP-RANSAC/LM" + ("/drift" if changed else ""),
    }
