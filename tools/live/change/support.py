"""Floor, walls and ceiling of a real room from its stored mesh chunks.

The change worker needs a floor (the movers' room extent) and the room's large
surfaces (the expected view it compares frames against). Simulated rooms write
them as `tiles`; a phone scan has only ARKit mesh chunks, so they are fitted
here, with the same rules as the viewer's cutaway (apps/web/src/scene/cutaway.ts):
the ceiling is the highest downward plane, a floor must lie a room's height
below it, and walls are the dominant vertical planes on the room's two axes.
A scan that never saw its floor (one corner of a room) gets an inferred floor
at the mesh's lowest point.
"""

from math import atan2, cos, sin

import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from change.geometry import Box
from change.tiles import Tile
from protocol import Packet

BIN = 0.05
PLANE_AREA = 0.5  # m², least support for a floor, ceiling or wall
WALL_SPAN = 1.0  # m, least height a wall's triangles span
ROOM_HEIGHT = 1.8  # m, least floor-to-ceiling height
THICK = 0.025
COLOR = 0xB6CDE0


def placed_chunk(data: bytes, pose: list[float]) -> Packet:
    """Place transfers rebase the pose, leaving the immutable mesh packet local."""
    packet = Packet.decode(data)
    if packet.kind not in ("add", "update") or not packet.indices:
        raise ValueError("Expected a mesh")
    if pose != [0, 0, 0, 0, 0, 0, 1]:
        xyz = np.asarray(packet.values).reshape(-1, 3)
        world = Rotation.from_quat(pose[3:]).apply(xyz) + pose[:3]
        packet.values = tuple(world.ravel())
    return packet


def triangles(packets: list[Packet]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Unit normals, centroids, areas and all vertices."""
    normals, centres, areas, vertices = [], [], [], []
    for p in packets:
        if p.kind not in ("add", "update") or not p.indices:
            continue
        v = np.asarray(p.values, float).reshape(-1, 3)
        if not np.isfinite(v).all() or np.abs(v).max() >= 2000:
            continue
        faces = np.asarray(p.indices).reshape(-1, 3)
        a, b, c = (v[column] for column in faces.T)
        n = np.cross(b - a, c - a)
        area = np.linalg.norm(n, axis=1) / 2
        ok = area > 1e-7
        if not ok.any():
            continue
        vertices.append(v[faces[ok]])
        normals.append(n[ok] / (2 * area[ok, None]))
        centres.append(((a + b + c) / 3)[ok])
        areas.append(area[ok])
    if not vertices:
        empty = np.empty((0, 3))
        return empty, empty, np.empty(0), empty
    return (
        np.concatenate(normals),
        np.concatenate(centres),
        np.concatenate(areas),
        np.concatenate(vertices),
    )


def windows(values: np.ndarray, areas: np.ndarray) -> list[tuple[float, float, np.ndarray]]:
    """(area, mean, members) over 10 cm windows of 5 cm bins, low to high."""
    if not len(values):
        return []
    keys = np.floor(values / BIN).astype(int)
    out = []
    # Contiguous index slices avoid keeping one full-size boolean mask per bin.
    order = np.argsort(keys, kind="stable")
    bins, starts = np.unique(keys[order], return_index=True)
    ends = np.r_[starts[1:], len(order)]
    for i, start in enumerate(starts):
        adjacent = i + 1 < len(bins) and bins[i + 1] == bins[i] + 1
        members = order[start : ends[i + 1 if adjacent else i]]
        area = float(areas[members].sum())
        out.append((area, float((areas[members] * values[members]).sum() / area), members))
    return sorted(out, key=lambda w: w[1])


def support(packets: list[Packet]) -> list[Tile]:
    normals, centres, areas, faces = triangles(packets)
    vertices = faces.reshape(-1, 3)
    if len(vertices) < 3:
        return []
    down = normals[:, 1] < -0.9
    ceilings = [w for w in windows(centres[down, 1], areas[down]) if w[0] >= PLANE_AREA]
    ceiling = ceilings[-1][1] if ceilings else None
    up = normals[:, 1] > 0.9
    floors = [
        w
        for w in windows(centres[up, 1], areas[up])
        if w[0] >= PLANE_AREA and (ceiling is None or ceiling - w[1] >= ROOM_HEIGHT)
    ]
    observed = bool(floors)
    floor = floors[0][1] if floors else float(vertices[:, 1].min())
    top = ceiling if ceiling is not None and ceiling > floor else float(vertices[:, 1].max())

    vertical = np.abs(normals[:, 1]) < 0.3
    angle = 4 * np.arctan2(normals[vertical, 0], normals[vertical, 2])
    yaw = float(np.angle(np.sum(areas[vertical] * np.exp(1j * angle))) / 4)
    total = float(areas[vertical].sum())
    tiles: list[Tile] = []

    def box(
        name: str, center: np.ndarray, size: tuple[float, float, float], heading: float
    ) -> None:
        tiles.append(
            Tile(f"support:{name}:{len(tiles)}", (Box(name, tuple(center), size, COLOR, heading),))
        )

    # Room axes: local x along (cos h, -sin h) in (x, z), local z along (sin h, cos h).
    def extent(h: float, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        x = points[:, 0] * cos(h) - points[:, 2] * sin(h)
        z = points[:, 0] * sin(h) + points[:, 2] * cos(h)
        lo, hi = np.percentile(np.c_[x, z], [1, 99], axis=0)
        return lo, hi

    def place(h: float, x: float, z: float) -> tuple[float, float]:
        return x * cos(h) + z * sin(h), -x * sin(h) + z * cos(h)

    (x0, z0), (x1, z1) = extent(yaw, vertices)
    cx, cz = place(yaw, (x0 + x1) / 2, (z0 + z1) / 2)
    # Engine allocates a dense 10 cm grid, 23 cells high, plus per-camera projections.
    # Stay pending on a line, a tiny fragment or an implausibly large room.
    width, depth = x1 - x0, z1 - z0
    if min(width, depth) < 0.1 or width * depth < PLANE_AREA:
        return []
    if not observed and top - floor < WALL_SPAN:
        return []
    box("floor", np.array([cx, floor - THICK / 2, cz]), (x1 - x0, THICK, z1 - z0), yaw)
    bounds = tiles[0].bounds
    if (bounds[3] - bounds[0]) * (bounds[5] - bounds[2]) * 100 * 23 > 2_000_000:
        return []
    if ceiling is not None and ceiling > floor:
        box("ceiling", np.array([cx, ceiling + THICK / 2, cz]), (x1 - x0, THICK, z1 - z0), yaw)
    for axis in (yaw, yaw + np.pi / 2):
        u = np.array([sin(axis), cos(axis)])
        along = normals[:, [0, 2]] @ u
        on = vertical & (np.abs(along) > 0.85)
        offsets = centres[on][:, [0, 2]] @ u
        on_faces, on_areas, on_along = faces[on], areas[on], along[on]
        kept: list[float] = []
        for area, at, members in sorted(
            windows(offsets, on_areas), key=lambda w: w[0], reverse=True
        ):
            if area < max(PLANE_AREA, 0.05 * total) or any(abs(k - at) < 0.5 for k in kept):
                continue
            # Plane offsets use centroids, but span needs the full triangles.
            points = on_faces[members].reshape(-1, 3)
            if np.ptp(points[:, 1]) < WALL_SPAN:
                continue
            kept.append(at)
            sign = -1.0 if float(on_areas[members] @ on_along[members]) < 0 else 1.0
            n = sign * u
            heading = atan2(n[0], n[1])  # local z along the inward normal
            (lo, _), (hi, _) = extent(heading, points)
            wx, wz = place(heading, (lo + hi) / 2, sign * at)
            box(
                "wall",
                np.array([wx, (floor + top) / 2, wz]),
                (float(hi - lo), top - floor, THICK),
                heading,
            )
    if not observed:
        tiles[0] = Tile("support:floor:inferred", tiles[0].parts)
    return tiles
