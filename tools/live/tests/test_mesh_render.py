"""Compare the native rasterizer with the former NumPy implementation."""

import cv2
import numpy as np
import pytest

from register.mesh import Mesh, axes, raster_batch


class Reference(Mesh):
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


def test_projection_matches_numpy():
    rng = np.random.default_rng(82)
    tex = rng.integers(256, size=(64, 80, 3), dtype=np.uint8)
    k = np.array([[42, 0, 26.3], [0, 40, 19.2], [0, 0, 1.0]])
    for i in range(100):
        pose = rng.normal(size=7)
        t = rng.uniform(-2, 2, (35, 3, 3))
        t[0] = 0
        t[1, 0] = t[1, 1]
        t[2] = [[0, 0, 0], [1, 1, 1], [2, 2, 2]]
        if i % 2:
            t = t.astype("f")
        uv = rng.uniform(0, 60, (35, 3, 2))
        mesh = Mesh(t, uv, tex)
        args = (pose, k, (55, 40))
        expected, z = Reference(t, uv, tex).render(*args)
        actual, d = mesh.render(*args)
        np.testing.assert_array_equal(d, mesh.depth(*args))
        measured = np.indices(z.shape).sum(0) % 3
        np.testing.assert_array_equal(mesh.depth(*args, measured), np.where(measured, 0, z))
        np.testing.assert_array_equal(d, z)
        np.testing.assert_array_equal(actual, expected)


def test_invalid_buffers():
    m = Mesh(np.zeros((1, 3, 3)), np.zeros((1, 3, 2)), np.zeros((2, 2, 3), np.uint8))
    pose = np.array([0, 0, 0, 0, 0, 0, 1])
    for p, k, size in [
        (pose[:6], np.eye(3), (8, 8)),
        (pose, np.eye(2), (8, 8)),
        (pose, np.eye(3), (2**32, 1)),
    ]:
        with pytest.raises(ValueError):
            m.render(p, k, size)
    m.uv = m.uv[:0]
    with pytest.raises(ValueError):
        m.render(pose, np.eye(3), (8, 8))
