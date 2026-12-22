"""Render textured T2 keyframe meshes. No scene primitives or synthetic material IDs."""

import cv2
import numpy as np

from buildup.geometry import Frame, grid
from register.mesh import Mesh, axes


class Scan(Mesh):
    def __init__(self, frames: list[Frame]):
        self.views = []
        for frame in frames:
            xyz, uv, faces = grid(frame)
            tex = uv * frame.rgb.shape[1::-1] - 0.5
            self.views.append((frame.pose, Mesh(xyz[faces], tex[faces], frame.rgb)))

    def render(
        self, pose: np.ndarray, k: np.ndarray, size: tuple[int, int]
    ) -> tuple[np.ndarray, np.ndarray]:
        _, source = min(
            self.views,
            key=lambda v: (
                np.linalg.norm(pose[:3] - v[0][:3])
                + 2 * np.linalg.norm(axes(pose)[:, 2] - axes(v[0])[:, 2])
            ),
        )
        # Vectorized perspective-correct rasterization over triangle bounding boxes.
        w, h = size
        p = ((source.triangles - pose[:3]) @ axes(pose)) @ k.T
        xy = p[:, :, :2] / np.maximum(0.01, p[:, :, 2:])
        lo = np.maximum(0, np.ceil(xy.min(1))).astype(int)
        hi = np.minimum(size, np.floor(xy.max(1)) + 1).astype(int)
        span = hi - lo
        valid = (span > 0).all(1) & (p[:, :, 2].min(1) > 0.1) & (abs(np.linalg.det(p)) > 1e-8)
        width, height = span[valid].T
        count = width * height
        ids = np.repeat(np.flatnonzero(valid), count)
        offset = np.arange(len(ids)) - np.repeat(count.cumsum() - count, count)
        x = lo[ids, 0] + offset % span[ids, 0]
        y = lo[ids, 1] + offset // span[ids, 0]
        coeff = np.linalg.inv(p[valid])
        rays = np.column_stack([x, y, np.ones(len(x))])
        weights = np.einsum("ij,ijk->ik", rays, np.repeat(coeff, count, axis=0))
        mask = (weights >= 0).all(1)
        weights = weights[mask]
        ix = y[mask] * w + x[mask]
        inv = weights.sum(1)
        z = np.zeros(w * h)
        np.maximum.at(z, ix, inv)
        front = inv == z[ix]
        tex = np.full((w * h, 2), -1, np.float32)
        tex[ix[front]] = (
            np.einsum("ij,ijk->ik", weights[front], source.uv[ids[mask][front]]) / inv[front, None]
        )
        depth = np.divide(1, z, out=np.zeros_like(z), where=z > 0).reshape(h, w).astype(np.float32)
        return cv2.remap(source.texture, tex.reshape(h, w, 2), None, cv2.INTER_LINEAR), depth
