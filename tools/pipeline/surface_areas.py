"""The surface step in areas, side by side.

`ReconstructMesh` triangulates every fused point and cuts the result by visibility, on one
core for most of the time: 200 of the 841 seconds a 108-photo scan's mesh took. Here it runs
several times at once, each on its own box of the scan (`areas`), and the pieces are laid
together along the box sides (`join`). On two real scans, with `fill_depth.fill` on every
core, the stage took 519 and 623 seconds where it had taken 841 and 961, with the same
scores for shape and picture. A box reads past its sides, so both sides of a border come
from the same points. Each area is given only those points (`split`): on a 104 second scan
of 42 million that took this step from 750 to 521 seconds, with more of the thin things.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import numpy.typing as npt

import fill_depth
import lidar_surface

F32 = npt.NDArray[np.float32]
F64 = npt.NDArray[np.float64]
I64 = npt.NDArray[np.int64]
Faces = npt.NDArray[np.int32]

#: Photo depth past this is mostly guesses through windows.
FAR_M = 8.0
#: A pixel this far off the plane through its neighbours, as a share of its depth, hangs
#: between two things.
OFF_PLANE = 0.005
#: How far each area also reads past its own box, in metres, so both sides of a border are
#: built from the same points, and how far its surface reaches over the border: two sheets
#: that differ by a millimetre then show no hairline between them.
MARGIN_M, LAP_M = 0.15, 0.002
#: Where a box has no neighbour it ends this far from the scan, past anything a photo sees.
BEYOND_M = 1000.0
#: Side of the cells that measure how much surface an area has.
CELL_M = 0.05
#: A corner this close to a cut is on it, so a cut leaves no slivers.
SNAP_M = 1e-4

#: What the areas may use together.
MEMORY_BYTES = 40 * 2**30
#: What one takes: this for a million points, growing slower than their number, because more
#: of them fall on the same surface. Measured with points 4 px apart: 2.6 million points gave
#: 0.78 million corners, 14.5 gave 2.6 and 17.6 gave 3.1, and a million corners take 3.5 GB.
MILLION_BYTES, GROWTH = 1.32e9, 0.74
#: Points of the cloud looked at in one go.
CHUNK = 1 << 20


def together(counts: Sequence[int], spacing: float = 4.0) -> int:
    """How many areas of `counts` points, `spacing` px apart, may run at once: any that many
    of them fit in memory. One always may: the whole scan in one piece needs more."""
    finer = max(1.0, (4 / spacing) ** 2)
    needs: list[float] = [finer * MILLION_BYTES * (n / 1e6) ** GROWTH for n in counts]
    needs.sort(reverse=True)
    return max(1, sum(sum(needs[: n + 1]) <= MEMORY_BYTES for n in range(len(needs))))


def _record(header: str) -> tuple[int, int]:
    """Bytes before a point's lists, and how many lists it has, in a cloud OpenMVS wrote."""
    sizes = {"float32": 4, "float": 4, "uint32": 4, "uint8": 1, "uchar": 1}
    fixed, lists, names = 0, 0, []
    for line in header.splitlines():
        words = line.split()
        if words[0] != "property":
            continue
        names.append(words[-1])
        if words[1] == "list":
            if words[2] not in ("uint8", "uchar") or sizes[words[3]] != 4:
                raise ValueError("a point cloud with lists of another kind")
            lists += 1
        elif lists:
            raise ValueError("a point cloud with values after its lists")
        else:
            fixed += sizes[words[1]]
    if names[:3] != ["x", "y", "z"] or "view_indices" not in names:
        raise ValueError("a point cloud without the photos that see its points")
    if "format binary_little_endian 1.0" not in header:
        raise ValueError("a point cloud that is not binary")
    return fixed, lists


def split(cloud: Path, boxes: Sequence[F64], targets: Sequence[Path]) -> list[int]:
    """Write each box's own points, margin included, to its own file; how many each got.

    `ReconstructMesh` can leave out what is outside a box itself, but it reads the whole
    cloud first, and for every point it leaves out it adds the cloud's first point once more
    (its index list keeps a zero there), often from a place never filled in. So it never
    gets to see them.
    """
    data = np.memmap(cloud, np.uint8, "r")
    end = bytes(data[:4096]).index(b"end_header\n") + len(b"end_header\n")
    header = bytes(data[:end]).decode()
    fixed, lists = _record(header)
    total = int(header.split("element vertex ")[1].split()[0])
    # A point is as long as the number of photos that see it says: only a walk finds them.
    size, base, each, walk = len(data), fixed + lists, 4 * lists, memoryview(data)
    counts = [0] * len(boxes)
    at, seen = end, 0
    # The number of points in the header has a fixed width, filled in at the end.
    head, tail = header.split(f"element vertex {total}\n")
    files = [path.open("wb") for path in targets]
    try:
        for file in files:
            file.write(f"{head}element vertex {0:>12}\n{tail}".encode())
        while seen < total:
            starts = []
            for _ in range(min(CHUNK, total - seen)):
                starts.append(at)
                at += base + each * walk[at + fixed]
            if at > size:
                raise ValueError("a point cloud that ends early")
            seen += len(starts)
            where = np.array(starts)
            photos = data[where + fixed]
            if lists == 2 and (data[where + fixed + 1 + 4 * photos.astype(int)] != photos).any():
                raise ValueError("a point cloud with lists of different lengths")
            for number in np.unique(photos):
                row = np.dtype((np.void, base + each * int(number)))
                rows = np.ndarray(size - row.itemsize + 1, row, data, strides=(1,))
                records = rows[where[photos == number]]
                shape = np.dtype({"names": ["p"], "formats": ["3<f4"], "itemsize": row.itemsize})
                points = np.ascontiguousarray(records.view(shape)["p"]).T
                for n, box in enumerate(boxes):
                    inside = np.ones(len(records), bool)
                    for axis in range(3):
                        for bound, side in ((0, 1), (1, -1)):
                            if np.isfinite(box[bound, axis]):
                                edge = np.float32(side * box[bound, axis] - MARGIN_M)
                                inside &= side * points[axis] >= edge
                    kept = records[inside]
                    files[n].write(kept.tobytes())
                    counts[n] += len(kept)
        if at != size:
            raise ValueError("a point cloud with more in it than its points")
        for file, count in zip(files, counts, strict=True):
            file.seek(len(head))
            file.write(f"element vertex {count:>12}\n".encode())
    finally:
        for file in files:
            file.close()
    return counts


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
    if len(rows) and (rows["v"].min() < 0 or rows["v"].max() >= len(points)):
        raise ValueError(f"{path.name} has faces of corners it does not have")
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
    """OpenMVS's `--import-roi-file` for one box and its margin: rotation, centre, half sizes.
    Nothing lies outside all of them, however far: `points` leave far things out."""
    low = np.maximum(box[0] - MARGIN_M, points.min(0) - BEYOND_M)
    high = np.minimum(box[1] + MARGIN_M, points.max(0) + BEYOND_M)
    rows = [*np.eye(3), (low + high) / 2, (high - low) / 2]
    return "".join(" ".join(f"{v:.9g}" for v in row) + "\n" for row in rows)


def shares(boxes: Sequence[F64], points: F64) -> list[float]:
    """The part of all triangles each area gets: by the surface it holds, margin included."""
    cells = np.unique(np.floor(points / CELL_M), axis=0) * CELL_M
    held = [
        1 + int(((cells >= box[0] - MARGIN_M) & (cells < box[1] + MARGIN_M)).all(1).sum())
        for box in boxes
    ]
    return [count / sum(held) for count in held]


def cut(points: F64, faces: I64, axis: int, at: float, side: int) -> tuple[F64, I64]:
    """The surface on one side (1 above, -1 below) of a plane across `axis`. A triangle the
    plane crosses is cut along it, and neighbours share the corners the cut makes."""
    gap = side * (points[:, axis] - at)
    gap[np.abs(gap) < SNAP_M] = 0
    signs = np.sign(gap)[faces]
    whole = (signs >= 0).all(1) & (signs > 0).any(1)
    crossed = faces[(signs > 0).any(1) & (signs < 0).any(1)]
    if not len(crossed):
        return points, faces[whole]
    # Every edge that passes the plane between its ends gets one new corner.
    edges = np.sort(np.concatenate([crossed[:, [0, 1]], crossed[:, [1, 2]], crossed[:, [2, 0]]]), 1)
    edges = np.unique(edges[gap[edges[:, 0]] * gap[edges[:, 1]] < 0], axis=0)
    one, two = edges.T
    part = (gap[one] / (gap[one] - gap[two]))[:, None]
    made = points[one] + part * (points[two] - points[one])
    keys = one * len(points) + two

    def between(a: I64, b: I64) -> I64:
        """The new corner of each edge a-b, or b where b itself is on the plane."""
        wanted = np.minimum(a, b) * len(points) + np.maximum(a, b)
        found = np.minimum(np.searchsorted(keys, wanted), len(keys) - 1)
        return np.where(gap[b] == 0, b, len(points) + found)

    parts = [faces[whole]]
    signs = np.sign(gap)[crossed]
    # One corner on the kept side: what is left is a triangle. Two: a four-sided piece.
    for first in range(3):
        a, b, c = (crossed[:, (first + turn) % 3] for turn in range(3))
        above = [signs[:, (first + turn) % 3] > 0 for turn in range(3)]
        lone = above[0] & ~above[1] & ~above[2]
        a1, b1, c1 = a[lone], b[lone], c[lone]
        parts.append(np.stack([a1, between(a1, b1), between(a1, c1)], 1))
        pair = above[0] & above[1] & ~above[2]
        a2, b2, c2 = a[pair], b[pair], c[pair]
        far, near = between(b2, c2), between(a2, c2)
        parts += [np.stack([a2, b2, far], 1), np.stack([a2, far, near], 1)]
    return np.concatenate([points, made]), np.concatenate(parts)


def join(pieces: Sequence[tuple[Path, F64]], target: Path) -> int:
    """One surface from the areas, each cut off at the sides of its box."""
    vertices: list[F64] = []
    faces: list[I64] = []
    start = 0
    for path, box in pieces:
        read, triangles = read_ply(path)
        points, kept = read.astype(np.float64), triangles.astype(np.int64)
        for bound, side in ((0, 1), (1, -1)):
            for axis in range(3):
                if np.isfinite(box[bound, axis]):
                    points, kept = cut(points, kept, axis, box[bound, axis] - side * LAP_M, side)
        if not len(kept):
            raise lidar_surface.NoSurfaceError(f"{path.name} has no surface in its own box")
        used, compact = np.unique(kept, return_inverse=True)
        vertices.append(points[used])
        faces.append(compact.reshape(-1, 3) + start)
        start += len(used)
    whole = np.concatenate(faces).astype(np.int32)
    lidar_surface.write_ply(target, np.concatenate(vertices).astype(np.float32), whole)
    return len(whole)
