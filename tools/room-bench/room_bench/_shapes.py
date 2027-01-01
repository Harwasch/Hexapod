"""Local-space solid validation, sampled fit and isolated decomposition."""

import hashlib
import io
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

import manifold3d as mf  # type: ignore[import-not-found]
import numpy as np
import trimesh
from numpy.typing import NDArray
from scipy import ndimage
from scipy.spatial import cKDTree

from ._repair import ShapeError, validate

if TYPE_CHECKING:
    from .solid import Limits

F = NDArray[np.float64]
I = NDArray[np.int64]
Mesh = trimesh.Trimesh


def samples(mesh: Mesh, limits: "Limits") -> F:
    # Include every extremum, small contact patch and short edge, even on
    # meshes whose large faces would dominate an area-weighted draw.
    count = min(limits.samples, math.ceil(mesh.area / limits.shape_gap**2))
    surface, _ = trimesh.sample.sample_surface(mesh, count, seed=limits.seed)
    return np.vstack(
        (mesh.vertices, mesh.triangles_center, mesh.vertices[mesh.edges_unique].mean(1), surface)
    )


def _outside(mesh: Mesh, points: F) -> NDArray[np.bool_]:
    # Interior cut faces can be far from every visible triangle.
    solid = _manifold(mesh)
    if solid.is_empty():
        return ~mesh.contains(points)
    if len(points) > 100000:
        # Voxelise *bounds*, not surfaces. Every connected set of untouched
        # cells is wholly inside or wholly outside: one parity ray suffices.
        lo = mesh.bounds[0]
        step = mesh.extents.max() / 96
        shape = (mesh.extents / step).astype(int) + 2
        grid = np.zeros(shape, np.int32)
        corners = ((mesh.triangles - lo) / step).astype(int)
        bounds = np.stack([corners.min(1), corners.max(1) + 1])
        for i, j, k in np.ndindex(2, 2, 2):
            np.add.at(
                grid, (bounds[i, :, 0], bounds[j, :, 1], bounds[k, :, 2]), (-1) ** (i + j + k)
            )
        cells, count = ndimage.label(grid.cumsum(0).cumsum(1).cumsum(2) == 0)
        labels = cells[tuple(np.clip(((points - lo) / step).astype(int), 0, shape - 1).T)]
        outside = np.ones(len(points), bool)
        if count:
            reps = ndimage.minimum_position(np.zeros_like(cells), cells, np.arange(1, count + 1))
            known = _outside_solid(solid, lo + (np.array(reps) + 0.5) * step, mesh.extents[0])
            outside = known[labels - 1]
        unknown = labels == 0
        outside[unknown] = _outside_solid(solid, points[unknown], mesh.extents[0])
        return outside
    return _outside_solid(solid, points, mesh.extents[0])


def _outside_solid(solid: mf.Manifold, points: F, width: float) -> NDArray[np.bool_]:
    ends = points + [width + 1, 1.357e-5, 2.139e-5]
    return np.fromiter(
        (len(solid.ray_cast(a, b)) % 2 == 0 for a, b in zip(points, ends, strict=True)),
        bool,
        len(points),
    )


def _manifold(mesh: Mesh) -> mf.Manifold:
    return mf.Manifold(mf.Mesh64(np.array(mesh.vertices), np.array(mesh.faces, "u8")))


def fit(visible: list[Mesh], pieces: list[Mesh], limits: "Limits") -> tuple[float, str, F]:
    """Largest distance outside the other union, in either direction."""
    worst = 0.0
    kind = ""
    point = np.zeros(3)
    a = np.vstack([samples(p, limits) for p in visible])
    b = np.vstack([samples(p, limits) for p in pieces])
    for source, target, meshes, label in ((a, b, pieces, "missing"), (b, a, visible, "excess")):
        # Cull large sets of interior cut faces early. For thin shells
        # proximity usually resolves the sample without a parity ray.
        culled = (
            label == "excess"
            and len(source) > limits.samples
            and any(m.volume > limits.shape_gap * m.area for m in meshes)
        )
        if culled:
            for m in sorted(meshes, key=lambda x: -len(x.faces)):
                use = ((source > m.bounds[0]) & (source < m.bounds[1])).all(1)
                if use.any():
                    keep = ~use
                    keep[use] = _outside(m, source[use])
                    source = source[keep]
        if not len(source):
            continue
        # The tree only proves proximity. Subsampling this index leaves
        # every source sample and every target triangle in the fit test.
        index = target[:: 1 + len(target) // limits.triangle_budget]
        gap = cKDTree(index).query(source)[0]
        for mesh in meshes:
            ids = np.flatnonzero(gap > limits.shape_gap)
            if not len(ids):
                break
            pts = source[ids]
            lower = np.maximum(0, np.maximum(mesh.bounds[0] - pts, pts - mesh.bounds[1]))
            ids = ids[np.linalg.norm(lower, axis=1) < gap[ids]]
            if not len(ids):
                continue
            if label == "missing":
                # Cheap half-space rejection before querying the triangles.
                normals = mesh.face_normals.T
                offset = np.sum(mesh.face_normals * mesh.triangles[:, 0], axis=1)
                step = max(1, limits.triangle_budget // len(offset))
                depth = np.concatenate(
                    [
                        (source[ids[j : j + step]] @ normals - offset).max(1)
                        for j in range(0, len(ids), step)
                    ]
                )
                gap[ids[depth <= 0]] = 0
                ids = ids[(depth > 0) & (depth < gap[ids])]
            # The nearest target sample bounds the search much more
            # tightly than the nearest vertex on long, skinny triangles.
            for start in range(0, len(ids), limits.batch):
                use = ids[start : start + limits.batch]
                pts = source[use]
                radius = gap[use, None]
                faces, counts = mesh.triangles_tree.intersection_v(pts - radius, pts + radius)
                rows = np.repeat(use, counts.astype(int))
                for j in range(0, len(faces), limits.triangle_budget):
                    batch = slice(j, j + limits.triangle_budget)
                    points = source[rows[batch]]
                    triangles = mesh.triangles[faces[batch]]
                    closest = trimesh.triangles.closest_point(triangles, points)  # type: ignore[no-untyped-call]
                    np.minimum.at(gap, rows[batch], np.linalg.norm(closest - points, axis=1))
            if label == "excess" and not culled:
                far = ids[gap[ids] > limits.shape_gap]
                if len(far):
                    gap[far[~_outside(mesh, source[far])]] = 0
        i = gap.argmax()
        if gap[i] > worst:
            worst, kind, point = float(gap[i]), label, source[i]
    return worst, kind, point


Gap = tuple[float, str, F]
_RECORD = struct.Struct("<d8s3d")


def pack(parts: list[Mesh], gap: Gap | None = None) -> bytes:
    stream = io.BytesIO()
    np.savez(stream, *(a for p in parts for a in (p.vertices.astype("<f4"), p.faces.astype("<u4"))))
    error, kind, point = gap or (0.0, "", np.zeros(3))
    return _RECORD.pack(error, kind.encode(), *point) + stream.getvalue()


def unpack(data: bytes) -> tuple[list[Mesh], Gap]:
    error, kind, *point = _RECORD.unpack_from(data)
    with np.load(io.BytesIO(data[_RECORD.size :]), allow_pickle=False) as arrays:
        return [
            Mesh(arrays[f"arr_{i}"], arrays[f"arr_{i + 1}"], process=False)
            for i in range(0, len(arrays.files), 2)
        ], (error, kind.rstrip(b"\0").decode(), np.array(point))


def _hull(points: F) -> Mesh:
    # Re-hull *after* float32 storage, so skinny cut faces stay convex in the GLB.
    q = mf.Manifold.hull_points(points.astype("f4").astype(float)).to_mesh64()
    # Keep even a cut that collapsed on export, so its vertices can be
    # incorporated into the nearest neighbour before measuring the union.
    return Mesh(q.vert_properties if len(q.tri_verts) else points, q.tri_verts, process=False)


def _patches(mesh: Mesh, limits: "Limits") -> list[Mesh]:
    """For a star-shaped solid each surface triangle and the centre span
    a solid tetrahedron. Split sets of these, allowing the hulls to overlap.
    This avoids cutting the opposite side at every small dent.
    """
    center = mesh.bounds.mean(0)
    f = np.asarray(mesh.faces)
    centers = np.asarray(mesh.triangles_center)
    margin = limits.shape_gap
    # Offset according to the volume bridged per square metre. Keep the
    # bearing surface intact. All faces participate, even on deep folds.
    inset = min(0.96 * margin, max(0.0, (mesh.convex_hull.volume - mesh.volume) / mesh.area))
    v = np.asarray(mesh.vertices) - inset * mesh.vertex_normals
    v[mesh.vertices[:, 1] <= mesh.bounds[0, 1] + margin] = mesh.vertices[
        mesh.vertices[:, 1] <= mesh.bounds[0, 1] + margin
    ]
    probes = np.vstack(
        [
            mesh.vertices + 0.6 * margin * mesh.vertex_normals,
            centers + 0.6 * margin * mesh.face_normals,
        ]
    )

    def points(g: I) -> F:
        return np.vstack([v[np.unique(f[g])], center])

    def dent(g: I) -> tuple[float, F, F]:
        hull = mf.Manifold.hull_points(points(g)).to_mesh64()
        w = np.asarray(hull.vert_properties)
        lo, hi = w.min(0), w.max(0)
        x, y, z = probes.T
        p = probes[
            (x >= lo[0]) & (x <= hi[0]) & (y >= lo[1]) & (y <= hi[1]) & (z >= lo[2]) & (z <= hi[2])
        ]
        a, b, c = w[hull.tri_verts.T]
        ns = np.cross(b - a, c - a)
        ns /= np.linalg.norm(ns, axis=1)[:, None]
        offset = (ns * a).sum(1)
        # A probe outside the original but inside the hull is a bridge.
        # Cull against a few hull planes before taking the deepest one.
        for count in (10, 80):
            if not len(p):
                return 0, center, center
            ids = np.linspace(0, len(a) - 1, min(count, len(a)), dtype=int)
            p = p[(p @ ns[ids].T < offset[ids]).all(1)]
            if len(p) * len(a) <= limits.triangle_budget:
                break
        if not len(p):
            return 0, center, center
        p = p[:: 1 + len(p) * len(a) // (8 * limits.triangle_budget)]
        d = offset[:, None] - ns @ p.T
        j = d.min(0).argmax()
        i = d[:, j].argmin()
        edge = max((a[i] - b[i], b[i] - c[i], c[i] - a[i]), key=lambda n: n @ n)
        normal = p[j] - center
        return d[i, j], edge - normal * (normal @ edge) / (normal @ normal), p[j]

    start = np.arange(len(f))
    work = [(*dent(start), start)]
    groups = []
    while work:
        index = max(range(len(work)), key=lambda j: work[j][0])
        depth, n, s, g = work.pop(index)
        if depth <= 0 or len(g) == 1:
            groups.append(g)
            continue
        side = (centers[g] - s) @ n > 0
        if side.all() or not side.any():
            side = centers[g] @ n > np.median(centers[g] @ n)
        if side.all() or not side.any():
            groups.append(g)
            continue
        for part in (g[side], g[~side]):
            work.append((*dent(part), part))

    # Fold small patches into nearby ones. On deeply corrugated objects
    # opposite patches can also share an interior without filling a dent.
    groups.sort(key=len, reverse=True)
    locations = np.array([centers[g].mean(0) for g in groups])
    keep = np.ones(len(groups), bool)
    for i in range(len(groups) - 1, 0, -1):
        for j in np.argsort(((locations[:i] - locations[i]) ** 2).sum(1))[:5]:
            joint = np.r_[groups[i], groups[j]]
            if dent(joint)[0] <= 0:
                groups[j] = joint
                keep[i] = False
                break
    bins: list[list[I]] = []
    places: list[F] = []
    for g in sorted((groups[i] for i in np.flatnonzero(keep)), key=len, reverse=True):
        loc = (centers[g].mean(0) - center) / mesh.extents
        if len(bins) >= 40:
            ds = np.linalg.norm(np.array(places) - loc, axis=1)
            starts = np.cumsum([0] + [len(b) for b in bins[:-1]])
            ds = np.minimum.reduceat(ds, starts)
            for k in np.argsort(-ds)[:8]:
                if dent(np.concatenate([*bins[k], g]))[0] <= 0:
                    places.insert(starts[k], loc)
                    bins[k].append(g)
                    break
            else:
                places.append(loc)
                bins.append([g])
        else:
            places.append(loc)
            bins.append([g])
    return [_hull(points(np.concatenate(group))) for group in bins]


def _rings(mesh: Mesh, solid: mf.Manifold, limits: "Limits", budget: int) -> list[Mesh]:
    """Cut regular rings at the profile bends, then along meridians.
    Bound the sagitta of each inner chord instead of filling the opening.
    """
    for axis in range(3):
        levels = np.unique(mesh.vertices[:, axis].round(limits.precision))
        if not 2 <= len(levels) <= 10:
            continue
        plane = np.eye(3)[np.arange(3) != axis]
        center = mesh.vertices.mean(0)
        xy = (mesh.vertices - center) @ plane.T
        radius = np.linalg.norm(xy, axis=1)
        rim = xy[radius > radius.max() - limits.radius * 10]
        if len(rim) < 24:
            continue
        angles = np.unique(np.arctan2(rim[:, 1], rim[:, 0]).round(4))
        if len(angles) < 12:
            continue
        step = 2 * np.pi / len(angles)
        if np.max(abs(np.diff(angles) - step)) > step * 0.1:
            continue
        layers = []
        rest = solid
        for y in levels[1:-1]:
            height = mesh.vertices[np.argmin(abs(mesh.vertices[:, axis] - y)), axis]
            rest, layer = rest.split_by_plane(np.eye(3)[axis], height + limits.radius)
            layers.append(layer)
        layers.append(rest)
        pieces = []
        for layer in layers:
            v = np.asarray(layer.to_mesh64().vert_properties)
            if not len(v):
                return []
            xy = (v - center) @ plane.T
            radii = np.linalg.norm(xy, axis=1)
            if radii.min() < limits.radius * 10:
                pieces.append(_hull(v))
                continue
            # Include the shared meridian in both neighbouring hulls.
            width = 2 * math.acos(1 - min(1.0, limits.shape_gap * 0.75 / radii.max()))
            stride = max(1, int(width / step))
            theta = np.arctan2(xy[:, 1], xy[:, 0])
            ids = np.rint((theta - angles[0]) / step).astype(int) % len(angles)
            for i in range(0, len(angles), stride):
                use = (ids - i) % len(angles) <= min(stride, len(angles) - i)
                if use.sum() < 4:
                    return []
                pieces.append(_hull(v[use]))
        if len(pieces) <= budget and all(p.is_volume and p.is_convex for p in pieces):
            return pieces
    return []


def _split(mesh: Mesh, limits: "Limits", budget: int) -> list[Mesh]:
    if mesh.is_convex:
        return [mesh]
    if np.all(((mesh.triangles_center - mesh.bounds.mean(0)) * mesh.face_normals).sum(1) > 0):
        return _patches(mesh, limits)
    original = _manifold(mesh)
    if original.is_empty():
        return [_hull(mesh.vertices)]
    rings = _rings(mesh, original, limits, budget)
    if rings:
        return rings
    original = original.simplify(limits.shape_gap / 20)
    simple = original.to_mesh64()
    mesh = Mesh(simple.vert_properties, simple.tri_verts, process=False)
    tol = limits.shape_gap * 0.65
    tree = cKDTree(samples(mesh, limits))

    def score(hull: mf.Manifold) -> tuple[float, F, F]:
        data = hull.to_mesh64()
        v = np.asarray(data.vert_properties)
        a, b, c = v[data.tri_verts.T]
        edge = np.vstack([a - b, b - c, c - a])
        mid = np.vstack([a + b, b + c, c + a]) * 0.5
        s = np.vstack(
            [
                mid,
                mid + edge * 0.25,
                mid - edge * 0.25,
                (a + b + c) / 3,
                (a + b + 2 * c) * 0.25,
                (a + c + 2 * b) * 0.25,
                (b + c + 2 * a) * 0.25,
            ]
        )
        far = s[tree.query(s)[0] > tol]
        if len(far):
            far = far[_outside_solid(original, far, mesh.extents[0])]
        if not len(far):
            return 0, v[0], v[0]
        # Keep the search bounded on dense scans. Final fit still tests all samples.
        far = far[:: 1 + len(far) // limits.batch]
        d = trimesh.proximity.closest_point(mesh, far)[1]  # type: ignore[no-untyped-call]
        point = far[d.argmax()]
        n = edge[np.argmin(((mid - point) ** 2).sum(1))]
        return float(d.max()), point, n / np.linalg.norm(n)

    def rated(p: mf.Manifold) -> tuple[float, F, F, mf.Manifold, mf.Manifold]:
        h = p.hull()
        return *score(h), p, h

    work = [rated(original)]
    while len(work) < budget:
        i = max(range(len(work)), key=lambda i: work[i][0])
        if work[i][0] <= tol:
            break
        _, point, normal, p, h = work.pop(i)
        vertices = np.asarray(p.to_mesh64().vert_properties)
        best = math.inf
        children = None
        for axis in [normal, *np.eye(3)]:
            z = vertices @ axis
            lo, hi = z.min(), z.max()
            levels, counts = np.unique(z, return_counts=True)
            rings = levels[counts >= max(4, counts.max() * 0.6)]
            for offset in [(lo + hi) * 0.5, point @ axis, *rings[:6]]:
                if min(offset - lo, hi - offset) < limits.radius:
                    continue
                lft, rgt = p.split_by_plane(axis, offset)
                if min(lft.volume(), rgt.volume()) < max(
                    0.01 * p.volume(), limits.shape_gap**3 / 10
                ):
                    continue
                cost = lft.hull().volume() + rgt.hull().volume()
                cost += 0.02 * abs(lft.volume() - rgt.volume())
                if cost < best:
                    best, children = cost, (lft, rgt)
        if children is None:
            work.append((0, point, normal, p, h))
        else:
            work.extend(rated(child) for child in children)
    hulls = [h for *_, h in work]
    hulls.sort(key=lambda h: -h.volume())
    for i in range(len(hulls) - 1, 0, -1):
        bounds = np.array([h.bounding_box() for h in hulls[: i + 1]]).reshape(-1, 2, 3)
        dist = np.maximum(bounds[:i, 0] - bounds[i, 1], bounds[i, 0] - bounds[:i, 1]).max(1)
        for j in np.argsort(dist)[:4]:
            if dist[j] > tol:
                break
            joint = mf.Manifold.batch_hull([hulls[i], hulls[j]])
            if score(joint)[0] <= tol:
                hulls[j] = joint
                hulls.pop(i)
                break
    return [_hull(np.asarray(h.to_mesh64().vert_properties)) for h in hulls]


def _sheet_hulls(mesh: Mesh, limits: "Limits", budget: int) -> list[Mesh]:
    """Split across the bends, keeping corresponding front and back vertices together."""
    n = len(mesh.vertices) // 2
    faces = mesh.faces[(mesh.faces < n).all(1)]
    normals = mesh.face_normals[: len(faces)]
    centers = mesh.triangles_center[: len(faces)]
    work = [np.arange(len(faces))]
    pieces = []
    while work:
        group = work.pop()
        ids = np.unique(faces[group])
        front = mesh.vertices[ids]
        # A narrow slab bounds the error from bridging a fold. Final
        # fit also checks the outline, cut edges and float32 rounding.
        points = front - front.mean(0)
        _, axes = np.linalg.eigh(points.T @ points)
        if np.ptp(points @ axes[:, 0]) <= limits.shape_gap - limits.sheet or len(group) == 1:
            pieces.append(_hull(np.vstack([front, mesh.vertices[ids + n]])))
            continue
        if len(pieces) + len(work) + 2 > budget:
            return []
        variation = normals[group] - normals[group].mean(0)
        _, axes = np.linalg.eigh(variation.T @ variation)
        axis = axes[:, -1]
        t = centers[group] @ axis
        levels = front @ axis
        # Snap to a vertex row to avoid cutting down a strip's diagonal.
        side = t > levels[np.argmin(abs(levels - np.median(t)))]
        if side.all() or not side.any():
            side = t > np.median(t)
        if side.all() or not side.any():
            return []
        work.extend([group[side], group[~side]])
    return pieces if len(pieces) > 1 else []


def decompose() -> None:
    from .solid import Limits

    limits = Limits(**json.loads(sys.argv[3]))
    sheets = json.loads(sys.argv[4])
    path = Path(sys.argv[1])
    parts, _ = unpack(path.read_bytes())
    scale = np.fromstring(sys.argv[2], sep=",").reshape(3, 3)
    inverse = np.linalg.inv(scale)
    pieces: list[Mesh] = []

    for i, p in enumerate(parts):
        if p.is_convex:
            pieces.append(p)
            continue
        metric = Mesh(p.vertices @ scale.T, p.faces, process=False)
        budget = limits.pieces - len(pieces) - (len(parts) - i - 1)
        result = _sheet_hulls(metric, limits, budget) if i in sheets else []
        if not result:
            result = _split(metric, limits, budget)
        if len(result) > budget:
            result[budget - 1 :] = [_hull(np.vstack([h.vertices for h in result[budget - 1 :]]))]
        if not np.array_equal(scale, np.eye(3)):
            result = [_hull(h.vertices @ inverse.T) for h in result]
        for j in reversed(range(len(result))):
            if result[j].is_volume and result[j].is_convex:
                continue
            sliver = result.pop(j).vertices
            if not result:
                result = [_hull(p.vertices)]
                break
            k = min(
                range(len(result)),
                key=lambda k: np.linalg.norm(result[k].vertices.mean(0) - sliver.mean(0)),
            )
            result[k] = _hull(np.vstack([result[k].vertices, sliver]))
        pieces.extend(result)
    # Measure the float32 geometry inside the worker's time budget.
    pieces, _ = unpack(pack(pieces))
    gap = measured(parts, pieces, scale, limits)
    path.with_suffix(".out").write_bytes(pack(pieces, gap))


def measured(parts: list[Mesh], pieces: list[Mesh], scale: F, limits: "Limits") -> Gap:
    if len(parts) == len(pieces) and all(
        np.array_equal(a.vertices, b.vertices) and np.array_equal(a.faces, b.faces)
        for a, b in zip(parts, pieces, strict=True)
    ):
        return 0.0, "", np.zeros(3)

    def scaled(group: list[Mesh]) -> list[Mesh]:
        return [Mesh(m.vertices @ scale.T, m.faces, process=False) for m in group]

    gap, kind, point = fit(scaled(parts), scaled(pieces), limits)
    return gap, kind, np.linalg.solve(scale, point)


def _run(parts: list[Mesh], tmp: Path, scale: F, limits: "Limits", deadline: float) -> bytes:
    if len(parts) > limits.pieces:
        raise ShapeError(
            f"{len(parts)} closed parts, split into objects with at most {limits.pieces} collision pieces"
        )
    if all(p.is_convex for p in parts):
        return pack(parts)
    tmp.write_bytes(pack(parts))
    try:
        job = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "from pathlib import Path; Path('/proc/self/oom_score_adj').write_text('800'); "
                    "from room_bench._shapes import decompose; decompose()"
                ),
                str(tmp.absolute()),
                ",".join(map(str, scale.ravel())),
                json.dumps(asdict(limits)),
                json.dumps([i for i, p in enumerate(parts) if p.metadata.get("sheet")]),
            ],
            check=False,
            cwd=Path(__file__).resolve().parents[1],
            env={
                **os.environ,
                "OMP_NUM_THREADS": "1",
                "OPENBLAS_NUM_THREADS": "1",
                "MKL_NUM_THREADS": "1",
            },
            timeout=deadline - perf_counter(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise ShapeError(
            f"exceeded {limits.seconds_per_object:g} s building collision, split into closed convex parts"
        ) from None
    output = tmp.with_suffix(".out")
    if job.returncode or not output.is_file():
        raise ShapeError(
            f"collision decomposition failed (exit {job.returncode}), split into closed convex parts"
        )
    data = output.read_bytes()
    pieces, _ = unpack(data)
    if not all(h.is_volume and h.is_convex for h in pieces):
        raise ShapeError("flat collision piece, split the thinnest region into closed parts")
    return data


def build(
    mesh: Mesh, cache: Path, scale: F, limits: "Limits", down: F | None = None
) -> tuple[list[Mesh], Gap]:
    deadline = perf_counter() + limits.seconds_per_object
    # Bucket by topology, then verify *all* relative coordinates. Two
    # float32 exports can straddle a rounding boundary at any vertex.
    vertices = np.asarray(mesh.vertices)
    if not len(vertices) or not np.isfinite(vertices).all():
        validate(mesh, limits, scale, down)
    relative = (vertices - vertices[0]) @ scale.T
    digest = hashlib.sha256(
        repr(limits).encode() + scale.tobytes() + str(len(vertices)).encode() + mesh.faces.tobytes()
    )
    if not mesh.is_watertight:
        if down is None:
            down = np.array([0.0, -1.0, 0.0])
        # Even a sub-micron change can move a seam across the weld threshold.
        digest.update(relative.tobytes())
        digest.update((down + 0.0).tobytes())  # canonicalize signed zero
    prefix = digest.hexdigest()
    key = hashlib.sha256(relative.round(limits.precision - 1).tobytes()).hexdigest()
    path = cache / (prefix + key)
    for entry in [path] if path.is_file() else cache.glob(prefix + "*"):
        data = entry.read_bytes()
        if data[:32] != hashlib.sha256(digest.digest() + data[32:]).digest():
            continue
        old = (
            np.frombuffer(data, dtype="<f4", count=vertices.size, offset=32)
            .reshape(-1, 3)
            .astype(float)
        )
        delta = vertices[0] - old[0]
        if np.max(abs((vertices - old - delta) @ scale.T)) > 10 ** (1 - limits.precision):
            continue
        # Quantisation must not turn a torn seam into a valid solid, or
        # repeat a diagnostic at a stale coordinate after a move.
        if not np.array_equal(vertices, old):
            validate(mesh, limits, scale, down)
        payload = data[32 + vertices.size * 4 :]
        if payload.startswith(b"!failed:"):
            raise ShapeError(payload[8:].decode())
        pieces, (depth, kind, point) = unpack(payload)
        if delta.any():
            for piece in pieces:
                piece.apply_translation(delta)
                piece.metadata["cache_shift"] = delta
        return pieces, (depth, kind, point + delta)

    with tempfile.TemporaryDirectory(dir=cache) as folder:
        tmp = Path(folder) / "parts"
        try:
            payload = _run(validate(mesh, limits, scale, down), tmp, scale, limits, deadline)
        except ShapeError as exc:
            payload = b"!failed:" + str(exc).encode()
        data = vertices.astype("<f4").tobytes() + payload
        tmp.write_bytes(hashlib.sha256(digest.digest() + data).digest() + data)
        tmp.replace(path)
    if payload.startswith(b"!failed:"):
        raise ShapeError(payload[8:].decode())
    return unpack(payload)
