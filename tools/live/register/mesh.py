"""CPU rasterizer for a baseline triangle mesh with per-corner texture coordinates."""

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]


def axes(pose: np.ndarray) -> np.ndarray:
    """Camera to scene, mapping OpenCV +Y down, +Z forward to the room convention."""
    return Rotation.from_quat(pose[3:]).as_matrix() * [1, -1, -1]


@dataclass
class Mesh:
    triangles: np.ndarray  # N x 3 x 3, metres
    uv: np.ndarray  # N x 3 x 2, texture pixel centres
    texture: np.ndarray  # RGB8

    @classmethod
    def load(cls, path: Path) -> "Mesh":
        with np.load(path, allow_pickle=False) as data:
            return cls(data["triangles"], data["uv"], data["texture"])

    def render(
        self, pose: np.ndarray, k: np.ndarray, size: tuple[int, int]
    ) -> tuple[np.ndarray, np.ndarray]:
        width, height = size
        cam = (self.triangles - pose[:3]) @ axes(pose)
        projection = cam @ k.T
        pixels = projection[:, :, :2] / np.maximum(0.001, projection[:, :, 2:])
        lo = np.maximum(0, np.ceil(pixels.min(1))).astype(int)
        hi = np.minimum(size, np.floor(pixels.max(1)) + 1).astype(int)
        span = hi - lo
        possible = (span > 0).all(1) & (cam[:, :, 2].max(1) > 0.05)
        # The coarse photo mesh has many subpixel faces in coverage views.
        # Use the scan rasterizer for small boxes and clip near or large faces
        # individually, keeping the batch's temporary rays bounded.
        small = possible & (cam[:, :, 2].min(1) >= 0.05) & (span.prod(1) <= 64)
        small &= abs(np.linalg.det(projection)) >= 1e-9
        if span[small].prod(1).sum() > 1_000_000:
            small[:] = False
        z, coords = raster_batch(projection, self.uv, size, lo, span, small)
        inv_z = z.reshape(height, width).astype(np.float32)
        tex = coords.reshape(height, width, 2)
        possible &= ~small
        for index in np.flatnonzero(possible):
            vertices = np.column_stack((cam[index], self.uv[index]))
            if np.min(vertices[:, 2]) < 0.05:
                clipped = []
                for j, b in enumerate(vertices):
                    a = vertices[j - 1]
                    if (a[2] < 0.05) != (b[2] < 0.05):
                        clipped.append(a + (b - a) * ((0.05 - a[2]) / (b[2] - a[2])))
                    if b[2] >= 0.05:
                        clipped.append(b)
                vertices = np.array(clipped)
            for i in range(2, len(vertices)):
                raster(vertices[[0, i - 1, i]], k, inv_z, tex)
        depth = np.divide(1, inv_z, out=np.zeros_like(inv_z), where=inv_z > 0)
        return cv2.remap(self.texture, tex, None, cv2.INTER_LINEAR, borderValue=(32, 42, 58)), depth


def raster_batch(
    p: np.ndarray,
    uv: np.ndarray,
    size: tuple[int, int],
    lo: np.ndarray,
    span: np.ndarray,
    valid: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Perspective-correct rasterization over the selected triangle bounding boxes."""
    w, h = size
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
        np.einsum("ij,ijk->ik", weights[front], uv[ids[mask][front]]) / inv[front, None]
    )
    return z, tex


def raster(v: np.ndarray, k: np.ndarray, inv_z: np.ndarray, tex: np.ndarray) -> None:
    # Invert the projective triangle once. Each pixel ray gives three barycentric
    # weights divided by axial depth, including on slanted surfaces.
    p = v[:, :3] @ k.T
    xy = p[:, :2] / p[:, 2:]
    x0, y0 = np.maximum(0, np.ceil(xy.min(0)).astype(int))
    x1, y1 = np.minimum(inv_z.shape[::-1], np.floor(xy.max(0)).astype(int) + 1)
    if x1 <= x0 or y1 <= y0 or abs(np.linalg.det(p)) < 1e-9:
        return
    y, x = np.ogrid[y0:y1, x0:x1]
    try:
        coeff = np.linalg.inv(p.T)
    except np.linalg.LinAlgError:
        # An edge-on triangle has no image area even if det(p) rounded up.
        return
    a, b, c = (r[0] * x + r[1] * y + r[2] for r in coeff)
    d = a + b + c
    z = inv_z[y0:y1, x0:x1]
    valid = (a >= 0) & (b >= 0) & (c >= 0) & (d > z)
    if valid.any():
        z[valid] = d[valid]
        weights = np.stack([a[valid], b[valid], c[valid]], axis=1)
        tex[y0:y1, x0:x1][valid] = (weights @ v[:, 3:]) / d[valid, None]
