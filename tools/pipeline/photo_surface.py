"""Two other ways to turn photo depth into a surface, for the bench (`infra/modal/mesh_bench.py`).

Today `ReconstructMesh` triangulates every fused point and cuts the result by visibility, on
one core for most of the time. Compared against it, on the same depth maps:

- `fused`: every depth map is averaged into a grid of `voxel` metres, as `lidar_surface.py`
  does with the phone's own depth. Open3D (MIT licence) keeps the grid;
- areas: `ReconstructMesh` several times side by side, each on its own box of the scan
  (`areas`), and the pieces laid together along the box sides (`join`).

Nothing in production selects either: `surface` and `areas` are not in any recipe.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

import fill_depth
import lidar_surface

F32 = npt.NDArray[np.float32]
F64 = npt.NDArray[np.float64]
Faces = npt.NDArray[np.int32]

#: Photo depth at half resolution has a sample every 3 mm at 2 m, and about as much noise.
VOXEL_M = 0.008
#: Photos that must agree on a grid point.
MIN_PHOTOS = 2
#: Photo depth past this is mostly guesses through windows.
FAR_M = 8.0
#: A pixel this far off the plane through its neighbours, as a share of its depth, hangs
#: between two things.
OFF_PLANE = 0.005
#: How far each area also reads past its own box, in metres, so both sides of a border are
#: built from the same points, and how far its triangles may reach over the border.
MARGIN_M, LAP_M = 0.3, 0.004


def clean(depth: F32) -> F32:
    """Without the pixels on depth edges."""
    inverse = np.where(depth > 0, 1 / np.maximum(depth, 0.01), 0)
    bend = np.zeros_like(depth)
    for axis in (0, 1):
        row = np.moveaxis(inverse, axis, 0)
        off = np.zeros_like(row)
        off[1:-1] = np.abs(row[:-2] + row[2:] - 2 * row[1:-1]) / 2
        bend = np.maximum(bend, np.moveaxis(off, 0, axis))
    keep = (depth > fill_depth.NEAR_M) & (depth < FAR_M) & (bend * depth <= OFF_PLANE)
    return np.where(keep, depth, 0).astype(np.float32)


def _camera(dmap: fill_depth.DepthMap) -> tuple[F64, F64]:
    """The depth map's own pinhole and its world-to-camera matrix."""
    rows, cols = dmap.depth.shape
    k = dmap.k.copy()
    for axis, scale in enumerate((cols / dmap.image_size[0], rows / dmap.image_size[1])):
        # OpenMVS scales cameras about pixel centres.
        k[axis] *= scale
        k[axis, 2] += (scale - 1) / 2
    pose = np.frombuffer(dmap.pose, "<f8")
    turn, centre = pose[:9].reshape(3, 3), pose[9:]
    move = np.eye(4)
    move[:3, :3], move[:3, 3] = turn, -turn @ centre
    return k, move


def fuse(
    directory: Path, *, voxel: float = VOXEL_M, photos: float = MIN_PHOTOS
) -> tuple[F32, Faces]:
    """Vertices and triangles from every `depth*.dmap` in `directory`."""
    import open3d as o3d  # type: ignore[import-not-found]  # only in the bench image

    core = o3d.core
    grid = o3d.t.geometry.VoxelBlockGrid(
        ("tsdf", "weight"), (core.float32, core.float32), ((1), (1)), voxel, 8, 50_000
    )
    paths = [p for p in sorted(directory.glob("depth*.dmap")) if not p.name.endswith(".geo.dmap")]

    def read(path: Path) -> tuple[F32, F64, F64]:
        dmap = fill_depth.read_dmap(path)
        return clean(dmap.depth), *_camera(dmap)

    with ThreadPoolExecutor(4) as pool:
        for depth, k, move in pool.map(read, paths):
            if not (depth > 0).any():
                continue
            image = o3d.t.geometry.Image(np.ascontiguousarray(depth[..., None]))
            lens, pose = core.Tensor(k), core.Tensor(move)
            near = grid.compute_unique_block_coordinates(image, lens, pose, 1.0, FAR_M, 4.0)
            grid.integrate(near, image, lens, pose, 1.0, FAR_M, 4.0)
    mesh = grid.extract_triangle_mesh(float(photos))
    if "indices" not in mesh.triangle or not len(mesh.triangle.indices):
        raise lidar_surface.NoSurfaceError("the photo depth never crosses a surface")
    return mesh.vertex.positions.numpy(), mesh.triangle.indices.numpy().astype(np.int32)


def drop_specks(vertices: F32, faces: Faces, smallest: int = 200) -> tuple[F32, Faces]:
    """`lidar_surface.drop_specks`, which takes a minute on a million triangles."""
    import open3d as o3d

    mesh = o3d.geometry.TriangleMesh(
        o3d.utility.Vector3dVector(vertices.astype(np.float64)), o3d.utility.Vector3iVector(faces)
    )
    owner, size, _ = mesh.cluster_connected_triangles()
    kept = faces[np.asarray(size)[np.asarray(owner)] >= smallest]
    if not len(kept):
        raise lidar_surface.NoSurfaceError("the photo depth is only specks")
    used, compact = np.unique(kept, return_inverse=True)
    return vertices[used], compact.reshape(-1, 3).astype(np.int32)


def build(
    directory: Path, target: Path, *, voxel: float = VOXEL_M, photos: float = MIN_PHOTOS
) -> dict[str, float]:
    began = time.monotonic()
    vertices, faces = drop_specks(*fuse(directory, voxel=voxel, photos=photos))
    lidar_surface.write_ply(target, vertices, faces)
    return {"faces": len(faces), "seconds": round(time.monotonic() - began, 1)}


def tidy(path: Path) -> int:
    """Give every corner of a saved surface to one sheet, or `TextureMesh` aborts on it."""
    vertices, faces = lidar_surface.separate(*read_ply(path))
    lidar_surface.write_ply(path, vertices, faces)
    return len(faces)


def read_ply(path: Path) -> tuple[F32, Faces]:
    """A binary triangle PLY as OpenMVS writes it: x, y, z floats, then counted faces."""
    data = path.read_bytes()
    end = data.index(b"end_header\n") + len(b"end_header\n")
    lines = data[:end].decode().splitlines()
    counts = {ln.split()[1]: int(ln.split()[2]) for ln in lines if ln.startswith("element")}
    names = [ln.split()[-1] for ln in lines if ln.startswith("property float")]
    if names[:3] != ["x", "y", "z"] or "format binary_little_endian 1.0" not in lines:
        raise ValueError(f"{path.name} is not a plain binary mesh")
    count = (
        "u1"
        if any(ln.startswith(("property list uchar", "property list uint8")) for ln in lines)
        else "<u4"
    )
    size = counts["vertex"] * 4 * len(names)
    points = np.frombuffer(data[end : end + size], "<f4").reshape(-1, len(names))
    rows = np.frombuffer(data[end + size :], [("n", count), ("v", "<i4", (3,))], counts["face"])
    if len(rows) and (rows["n"] != 3).any():
        raise ValueError(f"{path.name} has faces that are not triangles")
    return points[:, :3].copy(), rows["v"].copy()


def sample(directory: Path, step: int = 24) -> F64:
    """Points of every depth map, thinned: where the surface step's work is."""
    found = []
    for path in sorted(directory.glob("depth*.dmap")):
        if path.name.endswith(".geo.dmap"):
            continue
        dmap = fill_depth.read_dmap(path)
        k, move = _camera(dmap)
        z = clean(dmap.depth)[::step, ::step].astype(np.float64)
        v, u = np.mgrid[: dmap.depth.shape[0] : step, : dmap.depth.shape[1] : step]
        rays = np.stack([(u - k[0, 2]) / k[0, 0], (v - k[1, 2]) / k[1, 1], np.ones_like(z)], -1)
        seen = (rays * z[..., None])[z > 0]
        found.append((seen - move[:3, 3]) @ move[:3, :3])
    points = np.concatenate([np.empty((0, 3)), *found])
    if len(points) < 1000:
        raise lidar_surface.NoSurfaceError("too little photo depth to split into areas")
    return points


def areas(points: F64, count: int) -> list[F64]:
    """`count` (a power of two) boxes, each (low, high), with about as many points in each.
    The outermost sides are infinite: together the boxes hold everything."""
    boxes = [(np.array([[-np.inf] * 3, [np.inf] * 3]), points)]
    while len(boxes) < count:
        halves = []
        for box, inside in boxes:
            spread = np.subtract(*np.percentile(inside, [95, 5], axis=0))
            axis = int(spread.argmax())
            at = float(np.median(inside[:, axis]))
            low, high = box.copy(), box.copy()
            low[1, axis] = high[0, axis] = at
            left = inside[:, axis] < at
            halves += [(low, inside[left]), (high, inside[~left])]
        boxes = halves
    return [box for box, _ in boxes]


def region(box: F64, points: F64) -> str:
    """OpenMVS's `--import-roi-file` for one box and its margin: rotation, centre, half sizes."""
    low = np.maximum(box[0] - MARGIN_M, points.min(0) - 1)
    high = np.minimum(box[1] + MARGIN_M, points.max(0) + 1)
    rows = [*np.eye(3), (low + high) / 2, (high - low) / 2]
    return "".join(" ".join(f"{v:.9g}" for v in row) + "\n" for row in rows)


def join(pieces: Sequence[tuple[Path, F64]], target: Path) -> int:
    """One surface from the areas: each gives the triangles whose middle lies in its box."""
    vertices: list[F32] = []
    faces: list[Any] = []
    start = 0
    for path, box in pieces:
        points, triangles = read_ply(path)
        middle = points[triangles].mean(1)
        kept = triangles[((middle >= box[0] - LAP_M) & (middle < box[1] + LAP_M)).all(1)]
        used, compact = np.unique(kept, return_inverse=True)
        vertices.append(points[used])
        faces.append(compact.reshape(-1, 3) + start)
        start += len(used)
    whole = np.concatenate(faces).astype(np.int32)
    lidar_surface.write_ply(target, np.concatenate(vertices).astype(np.float32), whole)
    return len(whole)
