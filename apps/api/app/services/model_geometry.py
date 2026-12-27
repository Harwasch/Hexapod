"""Geometry of agent model objects in place metres: triangles, boxes, footprints, overlaps.

The place frame is the scan's ARKit frame: metres, +Y up (against gravity), so anything
expressed in it is already gravity-aligned. An object's shown geometry is its built
geometry (the triangles-v1 or photo-v1 bytes, else its box parts) moved by its owner
`offset`: p' = R p + t.
"""

import base64
import json
import math
import struct
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations

import numpy as np
from numpy.typing import NDArray

from app.schemas import modeling as m
from app.schemas.scene import OrientedBox, TilePart

#: Above this a triangles-v1 answer (48 bytes a triangle) is sent as an indexed GLB.
TRIANGLES_CAP = 1_000_000
#: Overlap reported by the commit check, in metres.
OVERLAP_M = 0.01
#: A footprint with more corners than this is replaced by its oriented box's corners.
FOOTPRINT_MAX = 256

_GREY = 0x9A9A9A
_CORNERS = np.array(
    [[sx, sy, sz] for sx in (-0.5, 0.5) for sy in (-0.5, 0.5) for sz in (-0.5, 0.5)]
)
# Twelve triangles of a unit box, by corner index (outward winding).
_BOX_FACES = [
    (0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
    (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3),
]  # fmt: skip


@dataclass
class Mesh:
    """Indexed triangles: `vertices` (n, 3) float64, `colors` (n, 3) uint8, `faces` (k, 3)."""

    vertices: NDArray[np.float64]
    colors: NDArray[np.uint8]
    faces: NDArray[np.uint32]


def _matrix(q: Sequence[float]) -> NDArray[np.float64]:
    x, y, z, w = (c / math.sqrt(sum(c * c for c in q)) for c in q)
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


def _move(points: NDArray[np.float64], offset: Sequence[float] | None) -> NDArray[np.float64]:
    if offset is None:
        return points
    moved: NDArray[np.float64] = points @ _matrix(offset[3:]).T + np.asarray(offset[:3])
    return moved


def _rgb(color: int) -> tuple[int, int, int]:
    return (color >> 16) & 255, (color >> 8) & 255, color & 255


def box_corners(part: TilePart) -> NDArray[np.float64]:
    """The eight corners of a box part, built frame."""
    local = _CORNERS * np.asarray(part.size)
    return local @ _matrix(part.pose[3:]).T + np.asarray(part.pose[:3])


def _boxes(parts: Sequence[TilePart]) -> Mesh:
    vertices, colors, faces = [], [], []
    for i, part in enumerate(parts):
        vertices.append(box_corners(part))
        colors += [_rgb(part.color)] * 8
        faces += [(a + 8 * i, b + 8 * i, c + 8 * i) for a, b, c in _BOX_FACES]
    return Mesh(
        np.concatenate(vertices),
        np.array(colors, dtype=np.uint8),
        np.array(faces, dtype=np.uint32),
    )


def _triangles(raw: bytes) -> Mesh:
    rows = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 16)
    vertices = rows[:, :12].copy().view("<f4").astype(np.float64)
    return Mesh(
        vertices,
        rows[:, 12:15].copy(),
        np.arange(len(rows), dtype=np.uint32).reshape(-1, 3),
    )


def _photo(raw: bytes) -> Mesh:
    """ATX1, as `apps/web/src/scene/layers/agentPhoto.ts` unprojects it."""
    header = struct.Struct("<4s4H11d")
    _, w, h, width, height, *camera = header.unpack_from(raw)
    depth = np.frombuffer(raw, dtype="<u2", count=w * h, offset=header.size) / 1000.0
    start = header.size + 2 * w * h
    end = start + (w - 1) * (h - 1)
    i = np.arange(w * h)
    u, v = (i % w + 0.5) / w, (i // w + 0.5) / h
    fx, fy, cx, cy = camera[7:11]
    rays = np.stack([(u * width - cx) / fx, (cy - v * height) / fy, -np.ones_like(u)], axis=1)
    vertices = (rays * depth[:, None]) @ _matrix(camera[3:7]).T + np.asarray(camera[:3])
    mask = np.frombuffer(raw, dtype=np.uint8, count=end - start, offset=start)
    cells = np.arange(len(mask))
    a = cells + cells // (w - 1)
    faces = np.concatenate(
        [
            np.stack([a, a + w, a + 1], axis=1)[mask & 1 > 0],
            np.stack([a + 1, a + w, a + w + 1], axis=1)[mask & 2 > 0],
        ]
    ).astype(np.uint32)
    rgb = np.frombuffer(zlib.decompress(raw[end:]), dtype=np.uint8).reshape(height, width, 3)
    px = np.minimum((u * width).astype(int), width - 1)
    py = np.minimum((v * height).astype(int), height - 1)
    return Mesh(vertices, rgb[py, px], faces)


def built(obj: m.ObjectModel) -> Mesh:
    """The object's stored geometry, before its offset."""
    if obj.mesh_base64 is None:
        return _boxes(obj.parts)
    raw = base64.b64decode(obj.mesh_base64)
    return _photo(raw) if obj.mesh_format == "photo-v1" else _triangles(raw)


def shown(obj: m.ObjectModel) -> Mesh:
    """The object's geometry where it is shown: built, then moved by its offset."""
    mesh = built(obj)
    return Mesh(_move(mesh.vertices, obj.offset), mesh.colors, mesh.faces)


def triangles_v1(mesh: Mesh) -> bytes:
    """48 bytes a triangle: per vertex three float32 xyz, then RGB uint8 and a pad byte."""
    corners = mesh.faces.reshape(-1)
    rows = np.zeros((len(corners), 16), dtype=np.uint8)
    rows[:, :12] = mesh.vertices[corners].astype("<f4").view(np.uint8).reshape(-1, 12)
    rows[:, 12:15] = mesh.colors[corners]
    return rows.tobytes()


def glb(mesh: Mesh) -> bytes:
    """A minimal binary glTF 2.0: one indexed primitive with POSITION and COLOR_0."""
    used = np.unique(mesh.faces)
    remap = np.zeros(len(mesh.vertices), dtype=np.uint32)
    remap[used] = np.arange(len(used), dtype=np.uint32)
    positions = mesh.vertices[used].astype("<f4")
    colors = mesh.colors[used].astype(np.uint8)
    colors = np.concatenate([colors, np.full((len(used), 1), 255, np.uint8)], axis=1)
    indices = remap[mesh.faces].astype("<u4").reshape(-1)
    blobs = [positions.tobytes(), colors.tobytes(), indices.tobytes()]
    views, offset = [], 0
    for blob, target in zip(blobs, (34962, 34962, 34963), strict=True):
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(blob), "target": target})
        offset += len(blob)  # Every blob is a multiple of 4 bytes.
    document = {
        "asset": {"version": "2.0", "generator": "twin-api agent model"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "COLOR_0": 1}, "indices": 2}]}],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(used),
                "type": "VEC3",
                "min": positions.min(axis=0).tolist(),
                "max": positions.max(axis=0).tolist(),
            },
            {
                "bufferView": 1,
                "componentType": 5121,
                "normalized": True,
                "count": len(used),
                "type": "VEC4",
            },
            {"bufferView": 2, "componentType": 5125, "count": len(indices), "type": "SCALAR"},
        ],
        "bufferViews": views,
        "buffers": [{"byteLength": offset}],
    }
    text = json.dumps(document, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    body = b"".join(blobs)
    total = 12 + 8 + len(text) + 8 + len(body)
    return b"".join(
        [
            struct.pack("<4sII", b"glTF", 2, total),
            struct.pack("<I4s", len(text), b"JSON"),
            text,
            struct.pack("<I4s", len(body), b"BIN\x00"),
            body,
        ]
    )


def _hull(points: NDArray[np.float64]) -> NDArray[np.float64]:
    """Counter-clockwise convex hull (monotone chain) of 2-D points, no repeated end."""
    unique = np.unique(np.round(points, 4), axis=0)
    if len(unique) < 3:
        return unique

    def chain(rows: NDArray[np.float64]) -> list[NDArray[np.float64]]:
        out: list[NDArray[np.float64]] = []
        for p in rows:
            while len(out) >= 2:
                (ax, ay), (bx, by) = out[-2], out[-1]
                if (bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax) > 1e-12:
                    break
                out.pop()
            out.append(p)
        return out

    lower, upper = chain(unique), chain(unique[::-1])
    return np.array(lower[:-1] + upper[:-1])


def oriented_box(points: NDArray[np.float64]) -> OrientedBox:
    """The smallest-area box about +Y that holds `points` (rotating calipers on the floor
    hull), full height. Rotation is a quaternion about +Y."""
    hull = _hull(points[:, [0, 2]])
    best = (math.inf, 0.0, hull.min(axis=0), hull.max(axis=0))
    for i in range(len(hull) if len(hull) >= 3 else 0):
        edge = hull[(i + 1) % len(hull)] - hull[i]
        theta = math.atan2(edge[1], edge[0])
        c, s = math.cos(theta), math.sin(theta)
        local = hull @ np.array([[c, -s], [s, c]])  # Coordinates along and across the edge.
        lo, hi = local.min(axis=0), local.max(axis=0)
        area = float(np.prod(hi - lo))
        if area < best[0] - 1e-12:
            best = (area, theta, lo, hi)
    _, theta, lo, hi = best
    c, s = math.cos(theta), math.sin(theta)
    mid = (lo + hi) / 2
    # The box's local x runs along (c, s) in (x, z); about +Y that is a turn of -theta.
    center_xz = mid[0] * np.array([c, s]) + mid[1] * np.array([-s, c])
    y0, y1 = float(points[:, 1].min()), float(points[:, 1].max())
    half = -theta / 2
    return OrientedBox(
        center=[float(center_xz[0]), (y0 + y1) / 2, float(center_xz[1])],
        size=[float(hi[0] - lo[0]), y1 - y0, float(hi[1] - lo[1])],
        rotation=[0.0, math.sin(half), 0.0, math.cos(half)],
    )


def footprint(points: NDArray[np.float64], box: OrientedBox) -> list[list[float]]:
    """The floor outline [[x, z], ...]: the convex hull, counter-clockwise in (x, z)."""
    hull = _hull(points[:, [0, 2]])
    if len(hull) > FOOTPRINT_MAX or len(hull) < 3:
        corners = _box_points(box)[[0, 1, 5, 4]][:, [0, 2]]
        hull = _hull(corners)
    return [[round(float(x), 4), round(float(z), 4)] for x, z in hull]


def _box_points(box: OrientedBox) -> NDArray[np.float64]:
    local = _CORNERS * np.asarray(box.size)
    return local @ _matrix(box.rotation).T + np.asarray(box.center)


def summary(obj: m.ObjectModel) -> tuple[OrientedBox, list[list[float]]]:
    mesh = shown(obj)
    points = mesh.vertices[np.unique(mesh.faces)]  # A photo's unused cells have no depth.
    box = oriented_box(points)
    return box, footprint(points, box)


# --- Overlaps: separating-axis tests on the objects' box parts, offsets applied. ---


@dataclass
class _Box:
    center: NDArray[np.float64]
    axes: NDArray[np.float64]  # Rows are the box's unit axes.
    half: NDArray[np.float64]


def _part_boxes(obj: m.ObjectModel) -> list[_Box]:
    out = []
    for part in obj.parts:
        q = part.pose[3:]
        center = np.asarray(part.pose[:3], dtype=float)
        axes = _matrix(q).T
        if obj.offset is not None:
            center = _move(center[None], obj.offset)[0]
            axes = axes @ _matrix(obj.offset[3:]).T
        out.append(_Box(center, axes, np.asarray(part.size) / 2))
    return out


def penetration(a: _Box, b: _Box) -> float:
    """How far two oriented boxes interpenetrate along their least separating axis (m);
    0 when they are apart or only touch."""
    axes = list(a.axes) + list(b.axes)
    for u in a.axes:
        for v in b.axes:
            cross = np.cross(u, v)
            norm = float(np.linalg.norm(cross))
            if norm > 1e-9:
                axes.append(cross / norm)
    d = b.center - a.center
    depth = math.inf
    for axis in axes:
        ra = float(np.sum(a.half * np.abs(a.axes @ axis)))
        rb = float(np.sum(b.half * np.abs(b.axes @ axis)))
        overlap = ra + rb - abs(float(d @ axis))
        if overlap <= 0:
            return 0.0
        depth = min(depth, overlap)
    return depth


def _depth(a: m.ObjectModel, b: m.ObjectModel) -> float:
    return max(
        (penetration(x, y) for x in _part_boxes(a) for y in _part_boxes(b)),
        default=0.0,
    )


def overlaps(objects: Sequence[m.ObjectModel]) -> list[str]:
    """Movable objects that sink into each other, or into the shell, by more than 1 cm.

    Box parts are the objects' collision proxies (the runner's validator makes a mesh
    object's parts its box). The shell is a room of walls, floor and ceiling slabs, so a
    movable object is tested against each slab, not the room's hull. Hidden objects are
    not shown and are skipped.
    """
    shown_objects = [o for o in objects if not o.hidden]
    movers = [o for o in shown_objects if o.movable]
    shells = [o for o in shown_objects if o.stage == "shell" and not o.movable]
    found = []
    for a, b in combinations(movers, 2):
        depth = _depth(a, b)
        if depth > OVERLAP_M:
            found.append(f"Movable {a.key} and {b.key} overlap by {depth * 100:.0f} cm")
    for a in movers:
        for b in shells:
            depth = _depth(a, b)
            if depth > OVERLAP_M:
                found.append(f"Movable {a.key} sinks {depth * 100:.0f} cm into shell {b.key}")
    return found
