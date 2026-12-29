"""Experimental high wall proposals. Never use virtual cameras for confirmation."""

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from buildup.geometry import Frame, grid
from register.automatic import View, allowed_pixels, lens, sift
from register.mesh import Mesh, axes
from register.scan import Scan
from register.solve import gray, interior, lift


def mounts(frames: list[Frame]) -> list[np.ndarray]:
    cloud = np.concatenate([grid(f)[0][f.depth.ravel() > 0][::12] for f in frames])
    if len(cloud) < 100:
        return []
    low, high = np.percentile(cloud, [3, 97], axis=0)
    centre = (low + high) / 2
    centre[1] = low[1] + 1
    result = []
    for u, v in ((0, 0), (0, 0.5), (0, 1), (0.5, 1), (1, 1), (1, 0.5), (1, 0), (0.5, 0)):
        eye = low + (high - low) * [u, 0, v] + [0, 2.65, 0]
        back = eye - centre
        back /= np.linalg.norm(back)
        right = np.cross([0, 1, 0], back)
        if np.linalg.norm(right) < 0.1:
            continue
        right /= np.linalg.norm(right)
        rotation = np.column_stack((right, np.cross(back, right), back))
        result.append(np.r_[eye, Rotation.from_matrix(rotation).as_quat()])
    return result


def renders(frames: list[Frame]) -> list[View]:
    if not frames:
        return []
    scan = Scan(frames)
    refs = []
    k = lens(250.0, 250.0, (640, 360))
    for pose in mounts(frames):
        # Pick the most aligned phone photo. Discard near-plane triangles before
        # rasterization so a single clipped edge cannot span the whole viewport.
        camera, mesh = min(
            scan.views,
            key=lambda v: (
                np.linalg.norm(v[0][:3] - pose[:3])
                + 3 * np.linalg.norm(axes(v[0])[:, 2] - axes(pose)[:, 2])
            ),
        )
        uvw = (mesh.triangles - pose[:3]) @ axes(pose) @ k.T
        uv = uvw[:, :, :2] / np.maximum(uvw[:, :, 2:], 0.5)
        keep = (uvw[:, :, 2].min(1) > 0.5) & (np.ptp(uv, axis=1).max(1) < 32)
        if not keep.any():
            continue
        tile = Scan([])
        tile.views = [(camera, Mesh(mesh.triangles[keep], mesh.uv[keep], mesh.texture))]
        image, depth = tile.render(pose, k, (640, 360))
        luma = gray(image)
        mask = cv2.erode(interior(depth), np.ones((5, 5), np.uint8))
        allowed = allowed_pixels(luma)
        if allowed is not None:
            mask = cv2.bitwise_and(mask, allowed)
        xy, desc = sift(luma, mask)
        if len(xy) >= 12:
            refs.append(View(lift(xy, depth, pose, k), desc))
    return refs
