"""Drop live pixels whose estimated distance cannot be trusted in another view.

Only live photos, their depth and their cameras are used. Never the scan.
"""

from dataclasses import replace

import cv2
import numpy as np

from draw.contract import Camera, ContextPhoto
from register.mesh import checkpoint

STEP = 4  # Grid in pixels. Estimated depth has about 2.5 pixel stairs.
STEEP = 12.0  # Tangent of about 85 degrees between the ray and the surface normal.
TOLERANCE = 0.10  # Relative disagreement expected between two good estimates.


def _samples(depth: np.ndarray) -> np.ndarray:
    return depth[STEP // 2 :: STEP, STEP // 2 :: STEP]


def steep(camera: Camera, depth: np.ndarray) -> np.ndarray:
    """Depth edges, which an estimator draws as a ramp, and surfaces seen edge-on."""
    inv = np.divide(1, depth, out=np.zeros_like(depth), where=depth > 0)
    pad = cv2.copyMakeBorder(inv, 1, 1, 1, 1, cv2.BORDER_REPLICATE)
    du = np.maximum(abs(pad[1:-1, 2:] - inv), abs(inv - pad[1:-1, :-2])) * camera.fx / STEP
    dv = np.maximum(abs(pad[2:, 1:-1] - inv), abs(inv - pad[:-2, 1:-1])) * camera.fy / STEP
    bad = (depth <= 0) | (np.hypot(du, dv) > STEEP * inv)
    return cv2.dilate(bad.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0


def _points(camera: Camera, depth: np.ndarray) -> np.ndarray:
    rows, columns = np.indices(depth.shape)
    x = (columns * STEP + STEP // 2 + 0.5 - camera.cx) / camera.fx
    y = (rows * STEP + STEP // 2 + 0.5 - camera.cy) / camera.fy
    points: np.ndarray = (
        np.stack((x * depth, y * depth, depth), -1) @ camera.c2w[:3, :3].T + camera.c2w[:3, 3]
    )
    return points


def seen_through(
    points: np.ndarray, valid: np.ndarray, camera: Camera, near: np.ndarray, far: np.ndarray
) -> np.ndarray:
    """+1 where this camera sees well past the point, -1 where it sees it, else 0."""
    p = (points - camera.c2w[:3, 3]) @ camera.c2w[:3, :3]
    z = p[..., 2]
    front = valid & (z > 0.05)
    safe = np.where(front, z, 1)
    u = camera.fx * p[..., 0] / safe + camera.cx
    v = camera.fy * p[..., 1] / safe + camera.cy
    front &= (u >= 0) & (u < camera.width) & (v >= 0) & (v < camera.height)
    cell = (
        np.where(front, v, 0).astype(int) // STEP,
        np.where(front, u, 0).astype(int) // STEP,
    )
    low, high = near[cell], far[cell]
    front &= high > 0
    reach = z * (1 + TOLERANCE)
    past = front & (reach < low)
    return past.astype(int) - (front & ~past & (z <= high * (1 + TOLERANCE)))


def reliable(photos: list[ContextPhoto]) -> list[ContextPhoto]:
    """Zero unreliable estimated depth. Sensor depth stays and still gets a vote."""
    window = np.ones((5, 5), np.uint8)
    depths, near, far = [], [], []
    for photo in photos:
        checkpoint()
        depth = _samples(photo.depth)
        if photo.depth_source == "estimated":
            depth = np.where(steep(photo.camera, depth), np.float32(0), depth)
        depths.append(depth)
        # Compare with the most forgiving depth nearby. Zero means unknown.
        far.append(cv2.dilate(depth, window))
        near.append(cv2.erode(np.where(depth > 0, depth, np.float32(np.inf)), window))

    result = []
    for i, photo in enumerate(photos):
        if photo.depth_source != "estimated":
            result.append(photo)
            continue
        points, valid = _points(photo.camera, depths[i]), depths[i] > 0
        votes = np.zeros(valid.shape, int)
        for j, other in enumerate(photos):
            if j != i:
                checkpoint()
                votes += seen_through(points, valid, other.camera, near[j], far[j])
        keep = cv2.resize(
            (valid & (votes <= 0)).astype(np.uint8),
            photo.camera.size,
            interpolation=cv2.INTER_NEAREST,
        )
        result.append(replace(photo, depth=np.where(keep, photo.depth, np.float32(0))))
    return result
