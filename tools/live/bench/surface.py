"""Final, area-weighted comparisons in capture coordinates, and matching views."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy.sparse import coo_matrix  # type: ignore[import-untyped]
from scipy.sparse.csgraph import connected_components  # type: ignore[import-untyped]
from scipy.spatial import cKDTree  # type: ignore[import-untyped]
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from bench.scan import Frame, Geometry


def join(parts: Iterable[Geometry]) -> Geometry:
    vertices, faces = [], []
    offset = 0
    for v, f in parts:
        vertices.append(v)
        faces.append(f.astype(np.int32) + offset)
        offset += len(v)
    if not vertices:
        return np.empty((0, 3), "f"), np.empty((0, 3), "i")
    return np.concatenate(vertices), np.concatenate(faces)


def areas(xyz: np.ndarray) -> np.ndarray:
    cross = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
    return np.linalg.norm(cross, axis=1) * 0.5


def loose(mesh: Geometry) -> tuple[int, float]:
    """Count components outside the largest after welding coincident seams."""
    v, f = mesh
    if not len(f):
        return 0, 0.0
    _, ids = np.unique(np.rint(v * 10000).astype(np.int32), axis=0, return_inverse=True)
    a, b, c = ids.ravel()[f].T
    graph = coo_matrix(
        (np.ones(2 * len(f), np.uint8), (np.r_[a, b], np.r_[b, c])), shape=(len(v), len(v))
    )
    _, labels = connected_components(graph, directed=False)
    sizes = np.bincount(labels[a], weights=areas(v[f]))
    return max(0, int(np.count_nonzero(sizes)) - 1), float(sizes.sum() - sizes.max())


def samples(mesh: Geometry) -> np.ndarray:
    """Deterministic stratified area sampling. Never weight a tessellation by vertex count."""
    v, f = mesh
    cumulative = areas(v[f]).cumsum(dtype=float)
    if not len(f) or cumulative[-1] == 0:
        return np.empty((0, 3))
    n = min(2_000_000, max(1000, int(cumulative[-1] * 10_000)))
    rng = np.random.default_rng(17)
    ids = cumulative.searchsorted((np.arange(n) + 0.5) * cumulative[-1] / n)
    uv = rng.random((n, 2), dtype=np.float32)
    flip = uv.sum(axis=1) > 1
    uv[flip] = 1 - uv[flip]
    points = v[f[ids]]
    return points[:, 0] + np.einsum("ij,ijk->ik", uv, points[:, 1:] - points[:, :1])


def compare(reference: cKDTree, mesh: Geometry) -> tuple[float, float, float]:
    return compare_with_p90(reference, mesh)[:3]


def compare_with_p90(reference: cKDTree, mesh: Geometry) -> tuple[float, float, float, float]:
    shown = samples(mesh)
    if len(shown) == 0:
        return 0.0, np.nan, np.nan, np.nan
    covered = cKDTree(shown).query(reference.data, distance_upper_bound=np.nextafter(0.05, np.inf))[
        0
    ]
    errors = reference.query(shown)[0]
    median, p90 = np.percentile(errors * 1000, [50, 90])
    return (
        float(np.mean(covered <= 0.05)),
        float(np.mean(errors > 0.05)),
        float(median),
        float(p90),
    )


def render(mesh: Geometry, frame: Frame, path: Path) -> None:
    """Depth-sorted, two-sided flat shading with the recorded intrinsics."""
    w, h = 480, 360
    canvas = Image.new("RGB", (w, h), (24, 30, 38))
    draw = ImageDraw.Draw(canvas)
    v, f = mesh
    xyz = ((v - frame.pose[:3]) @ Rotation.from_quat(frame.pose[3:]).as_matrix()) * [1, -1, -1]
    fx, fy, cx, cy = frame.k
    uv = (xyz[:, :2] / np.maximum(xyz[:, 2:], 0.02) * [fx, fy] + [cx, cy]) * [w, h]
    xy = uv[f]
    visible = (
        (xyz[f, 2].min(axis=1) > 0.02)
        & (xy.max(axis=1) >= 0).all(axis=1)
        & (xy.min(axis=1) < [w, h]).all(axis=1)
    )
    p = xyz[f[visible]]
    cross = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    normal = cross / np.maximum(np.linalg.norm(cross, axis=1, keepdims=True), 1e-12)
    light = 0.25 + 0.75 * abs(normal @ np.array([0.36, -0.48, 0.8]))
    colors = (light[:, None] * [192, 225, 245]).astype("u1")
    order = p[:, :, 2].mean(axis=1).argsort()[::-1]
    for coords, color in zip(
        xy[visible][order].reshape(-1, 6).tolist(), colors[order].tolist(), strict=True
    ):
        draw.polygon(coords, tuple(color))
    canvas.save(path)


def render_points(points: np.ndarray, frame: Frame, path: Path) -> None:
    """Range-shaded reference points with a 3×3 pixel footprint, nearest first."""
    import cv2

    from bench.agreement import project

    z: np.ndarray = np.full((360, 480), np.inf, np.float32)
    _, v, u, d = project(points, frame, z.shape)
    np.minimum.at(z, (v, u), d)
    z = cv2.erode(z, np.ones((3, 3), np.uint8))
    color = (1 / (1 + z[:, :, None] * 0.24) * [192, 225, 245]).astype("u1")
    color[~np.isfinite(z)] = [24, 30, 38]
    Image.fromarray(color).save(path)
