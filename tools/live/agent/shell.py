"""Dominant support planes, wall voids and outdoor strips."""

import itertools
from dataclasses import dataclass

import cv2
import numpy as np

from agent.geometry import Frame, Part, components, fit, sample
from protocol import Packet


@dataclass
class Surface:
    name: str
    part: Part
    support: int


def planes(points: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
    rng = np.random.default_rng(19)
    result = []
    cloud = points[np.isfinite(points).all(1)]
    if len(cloud) > 24000:
        cloud = cloud[rng.choice(len(cloud), 24000, replace=False)]
    for _ in range(12):
        if len(cloud) < 80:
            break
        a, b, c = cloud[rng.integers(len(cloud), size=(3, 180))]
        normals = np.cross(b - a, c - a)
        valid = np.linalg.norm(normals, axis=1) > 1e-5
        if not valid.any():
            break
        normals = normals[valid]
        normals /= np.linalg.norm(normals, axis=1)[:, None]
        distances = (a[valid] * normals).sum(1)
        # Gravity and axis-aligned room priors supplement random samples.
        anchors = cloud[rng.choice(len(cloud), 48, replace=False)]
        normals = np.vstack([normals, np.tile(np.eye(3), (48, 1))])
        distances = np.r_[distances, anchors.ravel()]
        probe = cloud[rng.choice(len(cloud), min(2400, len(cloud)), replace=False)]
        votes = (np.abs(probe @ normals.T - distances) < 0.025).sum(0)
        best = votes.argmax()
        mask = np.abs(cloud @ normals[best] - distances[best]) < 0.025
        if mask.sum() < 70:
            break
        cluster = cloud[mask]
        normal = np.linalg.eigh(np.cov(cluster.T))[1][:, 0]
        result.append((normal, cluster))
        cloud = cloud[~mask]
    return result


def wall_panels(part: Part, local: np.ndarray) -> list[Surface]:
    # Empty vertical runs with support on both sides and above. A gap at a
    # scan boundary is unknown. Split the wall so its void stays transparent.
    w, h, _ = part.size
    density, _, _ = np.histogram2d(
        local[:, 0],
        local[:, 1],
        bins=(max(1, int(w / 0.2)), max(1, int(h / 0.2))),
        range=[[-w / 2, w / 2], [-h / 2, h / 2]],
    )
    empty = cv2.morphologyEx(
        (density == 0).astype("uint8"), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)
    )
    nx, ny = density.shape
    if np.count_nonzero(density) < density.size * 0.5:
        return []
    voids = []
    for y, x, dy, dx, area in cv2.connectedComponentsWithStats(empty)[2][1:]:
        if x > 0 and x + dx < nx and y + dy < ny and area >= 0.8 * dx * dy:
            voids.append((x, x + dx, y, y + dy))
    if not voids:
        return [Surface("wall", part, len(local))]
    out = []

    def panel(name: str, left: int, right: int, bottom: int, top: int) -> None:
        if left >= right or bottom >= top:
            return
        offset = np.array([((left + right) / nx - 1) * w / 2, ((bottom + top) / ny - 1) * h / 2, 0])
        size = np.array([(right - left) * w / nx, (top - bottom) * h / ny, 0.025])
        out.append(
            Surface(
                name,
                Part(part.center + part.rotation @ offset, size, part.rotation, part.color),
                len(local),
            )
        )

    for gap in voids:
        panel("opening", *gap)
    cuts = sorted({0, nx, *[x for gap in voids for x in gap[:2]]})
    for lft, rgt in itertools.pairwise(cuts):
        low = 0
        for bottom, top in sorted((b, t) for x, r, b, t in voids if x <= lft and r >= rgt):
            panel("wall", lft, rgt, low, bottom)
            low = top
        panel("wall", lft, rgt, low, ny)
    return out


def extract(mesh: list[Packet], frames: list[Frame], outdoors: bool = False) -> list[Surface]:
    raw = planes(sample(mesh, frames))
    if not raw:
        return []
    floor_y = min((float(np.median(p[:, 1])) for n, p in raw if abs(n[1]) > 0.75), default=0)
    result: list[Surface] = []
    for n, points in raw:
        horizontal = abs(n[1]) > 0.75
        if horizontal:
            if n[1] < 0:
                n = -n
            x = np.array([1.0, 0.0, 0.0]) - n * n[0]
            x /= np.linalg.norm(x)
            basis = np.column_stack([x, n, np.cross(x, n)])
        elif abs(n[1]) < 0.12 and not outdoors:
            x = np.cross([0, 1, 0], n)
            x /= np.linalg.norm(x)
            basis = np.column_stack([x, np.cross(n, x), n])
        else:
            continue
        local = points @ basis
        lo, hi = np.percentile(local, [1, 99], axis=0)
        # Extend partial inliers to nearby mesh edges on the same surface.
        axis = 1 if horizontal else 2
        plane = np.median(local[:, axis])
        for packet in mesh:
            vertices = np.array(packet.values).reshape(-1, 3) @ basis
            if len(vertices) and np.max(abs(vertices[:, axis] - plane)) < 0.18:
                lo = np.minimum(lo, vertices.min(0))
                hi = np.maximum(hi, vertices.max(0))
        center = (lo + hi) / 2
        center[axis] = plane
        size = hi - lo
        normal_axis = 1 if horizontal else 2
        size[normal_axis] = 0.025
        part = Part(basis @ center, size, basis, 0xB6CDE0)
        if horizontal:
            if min(size[0], size[2]) < 1.5 or size[0] * size[2] < 6:
                continue
            if outdoors:
                name = "ground" if n[1] > 0.996 else "slope"
            elif part.center[1] - floor_y > 1.9:
                name = "ceiling"
            elif part.center[1] - floor_y < 0.25:
                name = "floor"
            else:
                continue
        elif size[1] >= 1.95 and size[0] >= 1.3:
            name = "wall"
        else:
            continue
        if any(
            s.name == name
            and abs(s.part.rotation[:, normal_axis] @ n) > 0.98
            and abs((s.part.center - part.center) @ n) < 0.18
            for s in result
        ):
            continue
        if name == "wall":
            result.extend(wall_panels(part, local - center))
        else:
            result.append(Surface(name, part, len(points)))
    if outdoors:
        for p in mesh:
            for verts in components(p):
                strip = fit(verts, p.color)
                w, h, d = strip.size
                if w > 2 * d and d > 0.4 and h < 0.15 and any(on_plane(verts, s) for s in result):
                    result.append(Surface("path", strip, len(verts)))
    return result


def on_plane(points: np.ndarray, s: Surface) -> bool:
    axis = 2 if s.name in ("wall", "opening") else 1
    return bool(np.max(np.abs((points - s.part.center) @ s.part.rotation[:, axis])) < 0.16)
