"""Render a known marker layout for the independent verification path."""

import cv2
import numpy as np

from register.markers import CODES
from register.mesh import axes


def picture(pose: np.ndarray, f: float = 720) -> tuple[np.ndarray, np.ndarray]:
    """Project three 180 mm squares onto image and depth sensors independently."""
    rgb = np.full((540, 960), 240, np.uint8)
    depth = np.zeros((60, 80), np.uint16)
    rotation = axes(pose)
    for i, (x, y, z) in enumerate([(-0.52, 0.18, -1.65), (0.1, -0.25, -1.2), (0.56, 0.3, -2.1)]):
        offsets = np.array([[-1, 1, 0], [1, 1, 0], [1, -1, 0], [-1, -1, 0]])
        world = np.array([x, y, z]) + offsets * 0.09
        cam = (world - pose[:3]) @ rotation
        dst = cam[:, :2] * f / cam[:, 2:] + [479.5, 269.5]
        src = np.array([[0, 0], [360, 0], [360, 360], [0, 360]], dtype=np.float32) - 0.5
        warp = cv2.getPerspectiveTransform(src, dst.astype(np.float32))
        marker = cv2.aruco.generateImageMarker(CODES, i, 360)
        rgb = np.minimum(rgb, cv2.warpPerspective(marker, warp, (960, 540), borderValue=240))
        v, u = np.indices(depth.shape)
        ray = (
            np.stack([(u + 0.5) * 12 - 480, (v + 0.5) * 9 - 270, np.full(v.shape, f)], axis=2)
            / f
            @ rotation.T
        )
        scale = (z - pose[2]) / ray[:, :, 2]
        hit = pose[:3] + ray * scale[:, :, None]
        inside = (abs(hit[:, :, 0] - x) < 0.11) & (abs(hit[:, :, 1] - y) < 0.14)
        depth[inside] = np.rint(scale[inside] * 1000).astype(np.uint16)
    return cv2.cvtColor(rgb, cv2.COLOR_GRAY2RGB), depth
