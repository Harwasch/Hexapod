"""Segment uncoloured triangle soup across anchor boundaries."""

import numpy as np
from scipy.sparse.csgraph import connected_components  # type: ignore[import-untyped]
from scipy.spatial import cKDTree  # type: ignore[import-untyped]

from agent.geometry import Frame, Part, fit, packed
from agent.shell import Surface
from protocol import Packet


def appearance(points: np.ndarray, views: list[Frame]) -> int:
    samples = []
    for f in views:
        uv, z = f.project(points)
        h, w = f.image.shape[:2]
        visible = (z > 0.1) & (uv >= 0).all(1) & (uv < [w, h]).all(1)
        if f.depth is not None:
            d = f.depth
            x, y = (
                np.clip(uv / [w, h] * d.shape[::-1], 0, np.array(d.shape[::-1]) - 1).astype(int).T
            )
            visible &= abs(d[y, x] * 0.001 - z) < 0.16
        if visible.any():
            x, y = uv[visible].astype(int).T
            samples.append(f.image[y, x])
    return packed(np.median(np.concatenate(samples), axis=0)) if samples else 0x9CABBC


def spatial(mesh: list[Packet], shell: list[Surface], views: list[Frame]) -> list[list[Part]]:
    groups = []
    regions = [
        np.array(p.values).reshape(-1, 3)[np.array(p.indices).reshape(-1, 3)]
        for p in mesh
        if p.indices
    ]
    if not regions:
        return []
    triangles = np.concatenate(regions)
    points = triangles.mean(1)
    keep = np.ones(len(points), bool)
    for s in shell:
        if s.name == "opening":
            continue
        n = s.part.rotation[:, 2 if s.name == "wall" else 1]
        keep &= abs((points - s.part.center) @ n) > 0.08
    points = points[keep]
    if not len(points):
        return []
    tree = cKDTree(points)
    graph = tree.sparse_distance_matrix(tree, 0.085, output_type="coo_matrix")
    count, labels = connected_components(graph, directed=False)
    for i in np.flatnonzero(np.bincount(labels, minlength=count) >= 14):
        cluster = points[labels == i]
        # Thin layers above the main horizontal support are separate candidates.
        levels, edges = np.histogram(cluster[:, 1], bins=np.arange(-1, 5, 0.05))
        top = edges[levels.argmax() + 1]
        upper = cluster[cluster[:, 1] > top + 0.06]
        parts = [cluster]
        if len(upper) > 15 and np.ptp(cluster[:, 1]) > 0.4 and levels.max() > len(cluster) * 0.25:
            parts = [cluster[cluster[:, 1] <= top + 0.06], upper]
        fitted = [fit(p, appearance(p, views)) for p in parts]
        if len(fitted) == 2 and fitted[1].size.max() < 0.55:
            groups.extend([[p] for p in fitted])
        else:
            groups.append(fitted)
    return assemble(groups)


def assemble(groups: list[list[Part]]) -> list[list[Part]]:
    """Join a seat to a similarly wide upright along its edge, across LiDAR holes."""
    used = set()
    for cluster in groups:
        seat = cluster[0]
        w, h, d = seat.size
        if not (0.32 < seat.center[1] < 0.62 and 0.45 < w < 1.15 and d > 0.32 and h < 0.55):
            continue
        for i, other in enumerate(groups):
            if other is cluster or i in used:
                continue
            back = other[0]
            x, y, z = abs((back.center - seat.center) @ seat.rotation)
            if (
                0.2 < y < 0.7
                and back.center[1] > seat.center[1]
                and 0.4 < back.size[0] < 1.25
                and back.size[1] > 0.35
                and back.size[2] < 0.32
                and x <= w / 2 + 0.3
                and z <= d / 2 + 0.3
                and max(x, z) > 0.22
            ):
                cluster.extend(other)
                used.add(i)
    return [g for i, g in enumerate(groups) if i not in used]
