"""The surface of a scan from the phone's LiDAR alone, in seconds and without a GPU.

Photo depth and the surface step are 60 of the 75 minutes of a big scan's build. The phone
already measured the shape of everything within about 5 m. This fuses those depth images
with the solved cameras into one surface, which `TextureMesh` then paints with the sharp
photos. Thin things and anything far away wait for the photo depth of the full build.

A truncated signed distance is averaged on a grid of `voxel` metres, kept only near what
the LiDAR saw, and its zero crossing is meshed by surface nets: one vertex per cell the
surface passes through, one quad per grid edge it crosses.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

import fill_depth
import sfm

F32 = npt.NDArray[np.float32]
F64 = npt.NDArray[np.float64]
I64 = npt.NDArray[np.int64]

#: The LiDAR has a sample about every 1.5 cm at 2 m.
VOXEL_M = 0.02
#: Voxels along one side of a block, the unit that is stored or not.
SIDE = 8
#: How far from the measured surface a distance is kept, in voxels.
BAND = 3.0
#: Frames that must have seen a grid point. One alone may be a flying pixel.
MIN_FRAMES = 2.0
#: Blocks per batch when the grid is read.
BATCH = 4096

_RANGE = 1 << 20
_AXIS = np.arange(SIDE)
#: Offset of each voxel of a block, in the order it is stored.
_INSIDE = np.stack(np.meshgrid(_AXIS, _AXIS, _AXIS, indexing="ij"), -1).reshape(-1, 3)
_CORNERS = np.array([[i >> 2 & 1, i >> 1 & 1, i & 1] for i in range(8)])
_EDGES = [(a, a | 1 << bit) for bit in range(3) for a in range(8) if not a & 1 << bit]


#: What a reading of ARKit's middle confidence counts against a sure one. Dark, shiny and
#: far things only ever get the middle one; where both exist the sure one decides.
UNSURE = 0.15
#: A pixel that lies this far off the plane through its neighbours, as a share of its depth,
#: is between two things. A slanted surface is a plane too and stays, however steep.
OFF_PLANE = 0.015


class NoSurfaceError(ValueError):
    """The scan has no usable LiDAR near its cameras."""


def _key(at: npt.NDArray[Any]) -> I64:
    shifted = at.astype(np.int64) + _RANGE
    if shifted.size and (shifted.min() < 0 or shifted.max() >= 2 * _RANGE):
        raise NoSurfaceError("scan is too large for its grid")
    return np.asarray(((shifted[..., 0] << 42) | (shifted[..., 1] << 21)) | shifted[..., 2])


def _unkey(key: I64) -> I64:
    mask = 2 * _RANGE - 1
    return np.stack([key >> 42, key >> 21 & mask, key & mask], -1) - _RANGE


def _find(sorted_keys: I64, wanted: I64) -> I64:
    """Row of each wanted key, or -1."""
    at = np.minimum(np.searchsorted(sorted_keys, wanted), len(sorted_keys) - 1)
    return np.where(sorted_keys[at] == wanted, at, -1)


def _rays(camera: sfm.Camera, width: int, height: int) -> F64:
    """The direction (x, y, 1) of each LiDAR pixel, through the photo's own lens."""
    p = dict(zip(camera.param_names, camera.params, strict=True))
    fx, fy = p.get("fx", p.get("f", 0.0)), p.get("fy", p.get("f", 0.0))
    u, v = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    u, v = u * camera.width / width, v * camera.height / height
    goal_x, goal_y = (u - p["cx"]) / fx, (v - p["cy"]) / fy
    x, y = goal_x.copy(), goal_y.copy()
    for _ in range(5):  # The lens bends a pixel by a few thousandths: this converges at once.
        seen_x, seen_y = fill_depth._distort(camera, x, y)
        x += goal_x - (seen_x - p["cx"]) / fx
        y += goal_y - (seen_y - p["cy"]) / fy
    return np.dstack([x, y, np.ones_like(x)])


def trust(depth: F32, confidence: npt.NDArray[np.uint8]) -> F32:
    """How much each LiDAR pixel counts, 0 where it is not used."""
    weight = np.select([confidence >= 2, confidence == 1], [1.0, UNSURE], 0.0)
    weight[(depth < fill_depth.NEAR_M) | (depth > fill_depth.FAR_M)] = 0
    # The inverse depth of a plane is linear across the image, at any slant.
    inverse = 1 / np.maximum(depth, 0.01)
    bend = np.zeros_like(depth)
    for axis in (0, 1):
        row = np.moveaxis(inverse, axis, 0)
        off = np.zeros_like(row)
        off[1:-1] = np.abs(row[:-2] + row[2:] - 2 * row[1:-1]) / 2
        bend = np.maximum(bend, np.moveaxis(off, 0, axis))
    weight[bend * depth > OFF_PLANE] = 0
    return weight.astype(np.float32)


@dataclasses.dataclass(frozen=True)
class View:
    rotation: F64
    tvec: F64
    camera: sfm.Camera
    depth: F32
    trust: F32


def views(model: sfm.Model, lidar: Mapping[str, npt.NDArray[Any]], scale: float) -> Iterator[View]:
    """Every LiDAR frame whose camera is known: the solved ones, and those between them,
    moved along by the phone's own tracking from the nearest solved one."""
    cameras = {c.id: c for c in model.cameras}
    solved = {Path(image.name).stem: image for image in model.images}
    for key in lidar:
        if not key.endswith(".depth"):
            continue
        stem = key.removesuffix(".depth")
        near, move = stem, np.eye(3, 4)
        if stem.startswith("~"):
            near, move = str(lidar[f"{stem}.near"]), lidar[f"{stem}.move"].astype(np.float64)
        if near not in solved:
            continue
        image = solved[near]
        raw = lidar[key].astype(np.float32)
        weight = trust(raw, lidar[f"{stem}.confidence"])
        yield View(
            move[:, :3] @ image.rotation,
            move[:, :3] @ np.asarray(image.tvec) + scale * move[:, 3],
            cameras[image.camera_id],
            np.where(weight > 0, raw * scale, 0).astype(np.float32),
            weight,
        )


class Grid:
    def __init__(self, blocks: I64, voxel: float) -> None:
        self.voxel = voxel
        self.keys = blocks
        self.at = _unkey(blocks)
        self.value = np.zeros((len(blocks), SIDE**3), np.float32)
        self.weight = np.zeros((len(blocks), SIDE**3), np.float32)

    def add(self, rows: I64, view: View) -> None:
        """Average one frame into the blocks `rows`."""
        camera, depth = view.camera, view.depth
        height, width = depth.shape
        corner = (self.at[rows] * SIDE * self.voxel) @ view.rotation.T + view.tvec
        points = (corner[:, None] + (_INSIDE * self.voxel) @ view.rotation.T).astype(np.float32)
        z = points[..., 2]
        front = z > fill_depth.NEAR_M / 2
        safe = np.where(front, z, 1)
        u, v = fill_depth._distort(camera, points[..., 0] / safe, points[..., 1] / safe)
        col = np.floor(u * width / camera.width)
        row = np.floor(v * height / camera.height)
        front &= (col >= 0) & (row >= 0) & (col < width) & (row < height)
        real, sure = np.zeros_like(z), np.zeros_like(z)
        pixel = row[front].astype(np.int64), col[front].astype(np.int64)
        real[front], sure[front] = depth[pixel], view.trust[pixel]
        band = BAND * self.voxel
        gap = real - z
        # Behind the surface by more than the band: hidden, so nothing is known.
        use = (real > 0) & (gap > -band)
        # Near readings are better: LiDAR noise grows with distance.
        gain = np.where(use, sure / np.maximum(real, 0.5) ** 2, 0)
        weight = self.weight[rows]
        total = weight + gain
        self.value[rows] = np.where(
            use,
            (self.value[rows] * weight + np.minimum(gap, band) * gain) / np.maximum(total, 1e-9),
            self.value[rows],
        )
        self.weight[rows] = total


def fuse(
    model: sfm.Model,
    lidar: Mapping[str, npt.NDArray[Any]],
    *,
    voxel: float = VOXEL_M,
    scale: float = 1.0,
) -> tuple[F32, npt.NDArray[np.int32]]:
    """Vertices (metres in the solved frame) and triangles. `scale`: that frame's size over
    the LiDAR's."""
    rays: dict[tuple[int, int, int], F64] = {}
    frames = []
    counts: dict[int, int] = {}
    block = SIDE * voxel
    for view in views(model, lidar, scale):
        height, width = view.depth.shape
        look = (view.camera.id, width, height)
        if look not in rays:
            rays[look] = _rays(view.camera, width, height)
        some = view.depth > 0
        some[1::2] = False  # Every other row and column still lands in every block.
        some[:, 1::2] = False
        if not some.any():
            continue
        ray, z = rays[look][some], view.depth[some]
        touched = []
        for shift in (-BAND * voxel, 0.0, BAND * voxel):
            world = (ray * (z + shift)[:, None] - view.tvec) @ view.rotation
            # A point near a side of its block also needs the neighbour: surface nets reads
            # one voxel further, and the band spreads sideways on a slanted wall.
            touched.append(np.floor((world + voxel) / block))
            touched.append(np.floor((world - voxel) / block))
        keys = np.unique(_key(np.concatenate(touched)))
        for key in keys.tolist():
            counts[key] = counts.get(key, 0) + 1
        frames.append((view, keys))
    blocks = np.array(sorted(k for k, n in counts.items() if n >= MIN_FRAMES), np.int64)
    if not len(blocks):
        raise NoSurfaceError("no LiDAR surface was seen twice")
    grid = Grid(blocks, voxel)
    for view, keys in frames:
        rows = _find(grid.keys, keys)
        rows = rows[rows >= 0]
        grid.add(rows, view)
    return _mesh(grid)


def _mesh(grid: Grid) -> tuple[F32, npt.NDArray[np.int32]]:
    """Surface nets over the stored blocks."""
    known = grid.weight > 0

    def corner_values(at: I64) -> tuple[F32, npt.NDArray[np.bool_]]:
        """Distance and whether it is known, at grid points (any shape, 3)."""
        rows = _find(grid.keys, _key(np.floor_divide(at, SIDE)))
        inside = at % SIDE
        cell = (inside[..., 0] * SIDE + inside[..., 1]) * SIDE + inside[..., 2]
        return grid.value[rows, cell], (rows >= 0) & known[rows, cell]

    cells, vertices, crossings = [], [], []
    for start in range(0, len(grid.keys), BATCH):
        rows = slice(start, start + BATCH)
        # Most stored voxels are not next to the surface: skip those the value rules out.
        near = known[rows] & (np.abs(grid.value[rows]) < 2 * grid.voxel)
        which, inside = np.nonzero(near)
        at = grid.at[rows][which] * SIDE + _INSIDE[inside]
        if not len(at):
            continue
        value, valid = corner_values(at[:, None] + _CORNERS)
        below = value < 0
        for axis, corner in enumerate((4, 2, 1)):
            crossed = valid[:, 0] & valid[:, corner] & (below[:, 0] != below[:, corner])
            crossings.append((axis, at[crossed], below[crossed, 0]))
        mixed = valid.all(1) & below.any(1) & ~below.all(1)
        at, value, below = at[mixed], value[mixed], below[mixed]
        total = np.zeros((len(at), 3), np.float32)
        count = np.zeros((len(at), 1), np.float32)
        for a, b in _EDGES:
            cut = below[:, a] != below[:, b]
            step = value[:, a] / np.where(cut, value[:, a] - value[:, b], 1)
            point = _CORNERS[a] + step[:, None] * (_CORNERS[b] - _CORNERS[a])
            total += np.where(cut[:, None], point, 0)
            count += cut[:, None]
        cells.append(_key(at))
        vertices.append((at + total / count) * grid.voxel)
    if not cells or not sum(map(len, cells)):
        raise NoSurfaceError("the LiDAR never crosses a surface")
    keys = np.concatenate(cells)
    order = np.argsort(keys)
    keys, points = keys[order], np.concatenate(vertices)[order]
    faces = []
    for axis, at, inside_first in crossings:
        one, two = np.eye(3, dtype=np.int64)[[(axis + 1) % 3, (axis + 2) % 3]]
        around = np.stack([at, at - one, at - one - two, at - two], 1)
        quad = _find(keys, _key(around))
        whole = (quad >= 0).all(1)
        quad, flip = quad[whole], inside_first[whole]
        # Seen from the free side, counter-clockwise. Free space has positive distance.
        quad[flip] = quad[flip][:, ::-1]
        faces.append(quad[:, [0, 2, 1]])
        faces.append(quad[:, [0, 3, 2]])
    triangles = np.concatenate(faces)
    used, compact = np.unique(triangles, return_inverse=True)
    return points[used].astype(np.float32), compact.reshape(-1, 3).astype(np.int32)


def drop_specks(
    vertices: F32, faces: npt.NDArray[np.int32], smallest: int = 200
) -> tuple[F32, npt.NDArray[np.int32]]:
    """Without the loose pieces of fewer than `smallest` triangles."""
    label = np.arange(len(vertices))
    while True:  # Each round every triangle takes its lowest label, then labels jump ahead.
        low = label[faces].min(1)
        before = label.copy()
        for corner in range(3):
            np.minimum.at(label, faces[:, corner], low)
        label = label[label]
        if np.array_equal(label, before):
            break
    owner = label[faces[:, 0]]
    kept = faces[np.bincount(owner, minlength=len(vertices))[owner] >= smallest]
    if not len(kept):
        raise NoSurfaceError("the LiDAR surface is only specks")
    used, compact = np.unique(kept, return_inverse=True)
    return vertices[used], compact.reshape(-1, 3).astype(np.int32)


def _merge(size: int, one: I64, two: I64) -> I64:
    """Component of each of `size` things, given the pairs that belong together."""
    label = np.arange(size)
    while True:
        low = np.minimum(label[one], label[two])
        before = label.copy()
        np.minimum.at(label, label[one], low)
        np.minimum.at(label, label[two], low)
        label = label[label]
        if np.array_equal(label, before):
            return label


def _crowded(faces: npt.NDArray[np.int32]) -> tuple[I64, npt.NDArray[np.bool_], I64]:
    """The half edges in order of their edge, which of them are not one clean pair or a lone
    border, and the first half edge of every clean pair (its partner is the next one)."""
    start, end = faces.ravel().astype(np.int64), np.roll(faces, -1, 1).ravel().astype(np.int64)
    size = int(faces.max()) + 1
    edge = np.minimum(start, end) * size + np.maximum(start, end)
    order = np.argsort(edge, kind="stable")
    _, first, count = np.unique(edge[order], return_index=True, return_counts=True)
    pair = first[count == 2]
    facing = start[order[pair]] == end[order[pair + 1]]
    bad = np.repeat(count > 2, count)
    bad[pair[~facing]] = bad[pair[~facing] + 1] = True
    return order, bad, pair[facing]


def separate(vertices: F32, faces: npt.NDArray[np.int32]) -> tuple[F32, npt.NDArray[np.int32]]:
    """The same surface with every corner belonging to one sheet.

    Surface nets joins sheets that pass through one cell: at an edge with four triangles, or
    at a single point. `TextureMesh` finds colour seams from triangle to triangle and aborts
    ("unordered_map::at") at a point it cannot walk around. Such points become two, in place.
    """
    for _ in range(4):
        order, _, pair = _crowded(faces)
        one, two = order[pair], order[pair + 1]
        # Half edge h starts at corner h of the flat face list and ends at the next corner.
        after = np.arange(faces.size).reshape(-1, 3)[:, [1, 2, 0]].ravel()
        label = _merge(
            faces.size, np.concatenate([one, after[one]]), np.concatenate([after[two], two])
        )
        used, compact = np.unique(label, return_inverse=True)
        vertices = vertices[faces.ravel()[used]]
        faces = compact.reshape(-1, 3).astype(np.int32)
        order, bad, _ = _crowded(faces)
        if not bad.any():
            return vertices, faces
        # A sheet that still meets itself along an edge: open it there.
        faces = np.delete(faces, np.unique(order[bad] // 3), axis=0)
    raise NoSurfaceError("the LiDAR surface folds onto itself")


def write_ply(path: Path, vertices: F32, faces: npt.NDArray[np.int32]) -> None:
    head = (
        "ply\nformat binary_little_endian 1.0\n"
        f"element vertex {len(vertices)}\n"
        "property float x\nproperty float y\nproperty float z\n"
        f"element face {len(faces)}\n"
        "property list uchar int vertex_indices\nend_header\n"
    )
    rows = np.empty(len(faces), np.dtype([("n", "u1"), ("v", "<i4", (3,))]))
    rows["n"], rows["v"] = 3, faces
    with path.open("wb") as handle:
        handle.write(head.encode())
        handle.write(vertices.astype("<f4").tobytes())
        handle.write(rows.tobytes())


def build(poses: Path, lidar: Path, target: Path, *, voxel: float, scale: float) -> dict[str, int]:
    with np.load(lidar) as planes:
        vertices, faces = fuse(sfm.read_model(poses), planes, voxel=voxel, scale=scale)
    vertices, faces = separate(*drop_specks(vertices, faces))
    write_ply(target, vertices, faces)
    return {"vertices": len(vertices), "faces": len(faces)}
