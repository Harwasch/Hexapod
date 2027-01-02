"""Planar evidence from staged training depth and scan only, in world metres."""

import io
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import trimesh
from agent.geometry import Frame
from numpy.typing import NDArray
from scipy.ndimage import label as components
from scipy.spatial import cKDTree

from .model import Row, header
from .views import local, manifest, read_frames

if TYPE_CHECKING:
    from .solid import Limits, Result

F = NDArray[np.float64]
Mask = NDArray[np.bool_]


def _training(folder: Path) -> Iterator[Frame]:
    for row in manifest(folder):
        try:
            yield read_frames(folder, [row])[0]
        except Exception:  # noqa: BLE001, S112 - A missing or damaged staged view supplies no evidence.
            continue


class Depth:
    """Stream one image at a time. Retain at most 96 x 96 probes per view."""

    def __init__(self, frames: Iterable[Frame]):
        self.scan: Scan | None = None
        observations = []
        eyes: list[F] = []
        for frame in frames:
            depth = frame.depth
            grid = np.zeros((*depth.shape, 3))
            grid[depth > 0] = frame.points()
            step = max(1, int(np.ceil(max(depth.shape) / 96)))
            grid = grid[::step, ::step]
            good = depth[::step, ::step] > 0
            # A four-pixel baseline reduces the angular error from differencing
            # noisy ranges. Require both endpoints and suppress step edges.
            a, b = grid[2:-2, 4:], grid[2:-2, :-4]
            c, d = grid[4:, 2:-2], grid[:-4, 2:-2]
            p = grid[2:-2, 2:-2]
            n = np.cross(a - b, c - d)
            lengths = np.linalg.norm(n, axis=2)
            ok = (
                good[2:-2, 2:-2]
                & good[2:-2, 4:]
                & good[2:-2, :-4]
                & good[4:, 2:-2]
                & good[:-4, 2:-2]
                & (lengths > 0)
            )
            eye = np.array(frame.pose[:3])
            ray = eye - p
            distance = np.linalg.norm(ray, axis=2)
            ok &= abs((ray * n).sum(2)) > 0.4 * distance * lengths
            ok &= np.linalg.norm((a + b + c + d) / 4 - p, axis=2) < 0.06
            if ok.any():
                observations.append(
                    np.column_stack(
                        [
                            p[ok],
                            n[ok] / lengths[ok, None],
                            distance[ok, None],
                            np.full((int(ok.sum()), 1), len(eyes)),
                        ]
                    )
                )
                eyes.append(eye)
        data = np.vstack(observations) if observations else np.empty((0, 8))
        self.points = data[:, :3].copy()
        self.normals = data[:, 3:6].copy()
        self.range = data[:, 6].copy()
        self.view = data[:, 7].astype(int)
        self.eyes = np.array(eyes)

    @classmethod
    def load(cls, folder: Path) -> "Depth":
        depth = cls(_training(folder))
        depth.scan = Scan.load(folder)
        return depth


@dataclass
class Face:
    owner: str
    normal: F
    origin: F
    basis: F
    size: F
    area: float
    rim: F | None
    reflective: str
    mask: Mask | None = None
    family: object | None = None

    def probes(self) -> F:
        # Equal area samples in the submitted footprint, including cutouts.
        uv = (np.indices((64, 64)).reshape(2, -1).T + 0.5) / 64
        return uv[self.contains(uv)]

    def corners(self) -> F:
        return np.asarray(
            self.origin + (np.array([[0, 0], [1, 0], [0, 1], [1, 1]]) * self.size) @ self.basis.T
        )

    def is_part(self, faces: list["Face"], limits: "Limits") -> bool:
        if self.mask is not None or self.family is not None:
            return True
        for other in faces:
            if other.owner != self.owner or other is self or other.reflective != self.reflective:
                continue
            if other.normal @ self.normal < np.cos(np.deg2rad(limits.plane_tilt)):
                continue
            separation = abs((other.origin - self.origin) @ self.normal)
            if not limits.plane_band < separation <= limits.plane_range:
                continue
            xy = other.uv(self.corners()) * other.size
            if (xy.max(0) >= -limits.plane_seam).all() and (
                xy.min(0) <= other.size + limits.plane_seam
            ).all():
                return True
        return False

    def location(self) -> Row:
        corners = self.corners()
        return {
            "centreM": corners.mean(0).round(3).tolist(),
            "sizeM": np.ptp(corners, axis=0).round(3).tolist(),
        }

    def uv(self, p: F) -> F:
        return np.asarray(((p - self.origin) @ self.basis) / self.size)

    def contains(self, uv: F) -> Mask:
        inside = ((uv >= 0) & (uv <= 1)).all(1)
        if self.rim is not None and inside.any():
            # Odd crossings of the patch boundary exclude openings and concavities.
            x, y = uv[inside].T
            # Search only the points in each edge's half-open y interval.
            # Chunk long outlines to bound memory on dense shells.
            order = np.argsort(y)
            sorted_y = y[order]
            hit = np.zeros(len(x), bool)
            edges = self.rim[self.rim[:, 0, 1] != self.rim[:, 1, 1]]
            batch_size = max(1, 500000 // max(1, len(x)))
            for start in range(0, len(edges), batch_size):
                batch = edges[start : start + batch_size]
                first, last = np.searchsorted(sorted_y, np.sort(batch[:, :, 1], axis=1)).T
                idx, k = _ranges(first, last)
                (a, b), (c, d) = batch.transpose(1, 2, 0)
                pt = order[k]
                crosses = x[pt] < a[idx] + (y[pt] - b[idx]) * (c[idx] - a[idx]) / (d[idx] - b[idx])
                hit ^= np.bincount(pt[crosses], minlength=len(x)) % 2 == 1
            inside[inside] = hit
        if self.mask is not None:
            shape = np.array(self.mask.shape)
            inside[inside] = self.mask[
                tuple(np.minimum((uv[inside] * shape).astype(int), shape - 1).T)
            ]
        return inside


def _ranges(first: np.ndarray, last: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Expand half-open integer intervals into interval and element indices."""
    lengths = last - first
    ids = np.repeat(np.arange(len(first)), lengths)
    return ids, np.arange(len(ids)) + (first + lengths - lengths.cumsum())[ids]


class Scan:
    """World triangles only. Test probe rays along the proposed plane normal."""

    def __init__(self, triangles: NDArray[np.float32]):
        self.triangles = triangles

    @classmethod
    def load(cls, folder: Path) -> "Scan | None":
        try:
            data = local(folder, "scan.glb").read_bytes()
            header(data)  # reject external resources before invoking a decoder
            scene = trimesh.load_scene(
                io.BytesIO(data), file_type="glb", process=False, skip_materials=True
            )
            parts = []
            for name in scene.graph.nodes_geometry:
                pose, key = scene.graph[name]
                mesh = scene.geometry[key]
                vertices = trimesh.transform_points(mesh.vertices, pose).astype("f4")
                parts.append(vertices[mesh.faces])
            triangles = parts[0] if len(parts) == 1 else np.concatenate(parts)
            if np.isfinite(triangles).all():
                return cls(triangles)
        except Exception:  # noqa: BLE001 - A damaged optional scan supplies no evidence.
            return None
        return None

    def support(self, face: Face, limits: "Limits") -> float | None:
        # Orthographic z buffer at exactly the footprint probes. Keep the
        # closest matching layer per ray, regardless of tessellation or repeats.
        n = face.normal
        limit = limits.plane_error / 2
        z = np.full(64 * 64, np.inf)
        for start in range(0, len(self.triangles), 32768):
            tri = self.triangles[start : start + 32768]
            h = tri @ n - face.origin @ n
            keep = (h.min(1) <= limit) & (h.max(1) >= -limit)
            if not keep.any():
                continue
            tri, h = tri[keep], h[keep]
            normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
            facing = normal @ n > limits.plane_parallel * np.linalg.norm(normal, axis=1)
            if not facing.any():
                continue
            uv = face.uv(tri[facing]) * 64 - 0.5
            h = h[facing]
            lo = np.clip(np.ceil(uv.min(1)), 0, 64).astype(int)
            hi = np.clip(np.floor(uv.max(1)) + 1, 0, 64).astype(int)
            width, height = (hi - lo).T
            counts = width * height
            # Bound temporary arrays even with many large duplicate triangles.
            for group in np.split(
                np.arange(len(counts)), np.flatnonzero(np.diff(counts.cumsum() // 200000)) + 1
            ):
                ids, k = _ranges(np.zeros(len(group), int), counts[group])
                if not len(ids):
                    continue
                ids = group[ids]
                x = lo[ids, 0] + k % width[ids]
                y = lo[ids, 1] + k // width[ids]
                a, b, c = uv[ids].transpose(1, 0, 2)
                u, v = b - a, c - a
                p = np.column_stack((x, y)) - a
                det = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
                s = (p[:, 0] * v[:, 1] - p[:, 1] * v[:, 0]) / det
                t = (u[:, 0] * p[:, 1] - u[:, 1] * p[:, 0]) / det
                inside = (s >= -1e-7) & (t >= -1e-7) & (s + t <= 1 + 1e-7)
                depth = (1 - s - t) * h[ids, 0] + s * h[ids, 1] + t * h[ids, 2]
                np.minimum.at(z, (64 * x + y)[inside], abs(depth[inside]))
        uv = face.probes()
        dist = z[(uv * 64).astype(int) @ np.array([64, 1])]
        ok = dist <= limit
        if len(dist) and ok.mean() >= limits.scan_coverage:
            return float(np.median(dist[ok]))
        return None


def _reflective(text: str) -> str:
    match = re.search(r"\b(glass|mirror)\b", text.lower().replace("_", " "))
    return match[0] if match else ""


def materials(doc: Row, node: Row, shell: bool) -> np.ndarray | None:
    """Map triangle runs in merged GLB primitive order to surface exceptions."""
    parts = doc["meshes"][node["mesh"]]["primitives"]
    labels = []
    counts = []
    for part in parts:
        if part.get("mode", 4) != 4:
            return None
        mat = doc["materials"][part["material"]] if "material" in part else {}
        label = _reflective(mat.get("name", ""))
        if (
            mat.get("extensions", {})
            .get("KHR_materials_transmission", {})
            .get("transmissionFactor", 0)
            > 0
        ):
            label = "glass"
        labels.append(label)
        idx = part.get("indices", part["attributes"]["POSITION"])
        counts.append(doc["accessors"][idx]["count"] // 3)
    # A room-wide label gives no information about individual windows.
    if shell and all(labels):
        return None
    return np.repeat(labels, counts) if any(labels) else None


def _partition(low: F, high: F, area: F, width: float, bisect: bool) -> np.ndarray:
    """Keep the most area that fits in a sliding interval of the given width."""
    # A patch fits for interval starts in [high - width, low]. Sweep
    # those endpoints once, counting both ends of the closed intervals.
    fits = high - low <= width
    if fits.any() and not bisect:
        start = high[fits] - width
        end = low[fits]
        weights = area[fits]
        a, b = np.argsort(start), np.argsort(end)
        removed = np.r_[0, weights[b].cumsum()][np.searchsorted(end[b], start[a])]
        best = start[a][(weights[a].cumsum() - removed).argmax()]
        keep = fits & (high - width <= best) & (low >= best)
        if keep.any() and not keep.all():
            return np.asarray(keep)
    # Equal projections or a long run of changing normals can defeat
    # the sweep. Bound the number of rounds by bisecting in geometric order.
    order = np.argsort(low + high, kind="stable")
    keep = np.zeros(len(low), bool)
    keep[order[: len(low) // 2]] = True
    return keep


def _stitch(
    mesh: trimesh.Trimesh, flat: np.ndarray, labels: np.ndarray | None, limits: "Limits"
) -> list[tuple[np.ndarray, object | None]]:
    """Bridge nearby boundary vertices to edges, including staggered seams.

    Local links only nominate a group. Accept the join only if *all* its
    triangles fit one slab and face within the common normal cone. Split a
    failed group along the offending dimension and reconnect each side
    separately. Keep every piece, including small occluders.
    """
    count = len(mesh.faces)
    patch = trimesh.graph.connected_component_labels(flat, node_count=count)  # type: ignore[no-untyped-call]
    areas = np.bincount(patch, weights=mesh.area_faces)
    sizes = np.bincount(patch)
    # Skip isolated tiny triangles on densely tessellated curved objects.
    usable = (sizes > 1) | (areas >= 0.01)
    ids = np.flatnonzero(usable[patch])
    # Canonical face and patch order for equal-area ties and reductions.
    ids = ids[np.lexsort((*mesh.faces[ids].T, patch[ids]))]
    if not len(ids):
        return []
    groups = np.split(ids, sizes[usable].cumsum()[:-1])
    groups.sort(key=lambda g: tuple(mesh.faces[g[0]]))
    singles: list[tuple[np.ndarray, object | None]] = [(g, None) for g in groups]
    if len(groups) < 2:
        return singles
    cos = np.cos(np.deg2rad(limits.plane_tilt))
    normals = mesh.face_normals
    if len(groups) < 32:
        ns = normals[[g[0] for g in groups]]
        if not (np.triu(ns @ ns.T, 1) >= cos).any():
            return singles
    # Only index boundary edges. A dense single wall has few of these.
    keys = mesh.edges_unique_inverse
    external = np.bincount(keys) != 2
    side = patch.repeat(3)
    last = np.empty(len(external), int)
    last[keys] = side
    external[keys[last[keys] != side]] = True
    edge_ids = np.flatnonzero(external[keys] & usable[side])
    if not len(edge_ids):
        return singles
    a, b = mesh.vertices[mesh.edges[edge_ids]].transpose(1, 0, 2)
    vec = b - a
    length = np.linalg.norm(vec, axis=1)
    # Opposite oriented edges are neighbours if an endpoint projects
    # onto the other edge within both the lateral and normal tolerances.
    seam = limits.plane_seam
    band = limits.plane_band
    radius = length / 2 + np.hypot(seam, band)
    midpoint = (a + b) / 2
    face = edge_ids // 3
    dense = len(a) > 4096
    if dense:
        # On dense curved meshes a spatial ball contains thousands of
        # unrelated edges. Index both direction tests as well. Each unit
        # vector can differ by at most sqrt(2-2*cos) in the matching cone.
        # Enlarge the query ball by both chord bounds to keep every match.
        chord = np.sqrt(2 - 2 * cos)
        reach = float(np.median(radius))
        unit = vec / np.maximum(length[:, None], 1e-15)
        features = np.column_stack((normals[face], unit)) * (reach / chord)
        a_index = np.column_stack((a, features))
        features[:, 3:] *= -1
        midpoint = np.column_stack((midpoint, features))
        radius = np.sqrt(radius**2 + 2 * reach**2)
    else:
        a_index = a
    near = cKDTree(a_index).query_ball_point(midpoint, radius)
    i = np.repeat(np.arange(len(a)), [len(row) for row in near])
    j = np.concatenate(near).astype(int)
    left, right = face[i], face[j]
    match = (patch[left] != patch[right]) & ((normals[left] * normals[right]).sum(1) >= cos)
    if dense:
        spatial = (a[i] + b[i]) / 2 - a[j]
        match &= np.linalg.norm(spatial, axis=1) <= length[i] / 2 + np.hypot(seam, band)
    if labels is not None:
        match &= labels[left] == labels[right]
    i, j = i[match], j[match]
    if not len(i):
        return singles
    good = (length[i] > 0) & (length[j] > 0)
    i, j = i[good], j[good]
    v = vec[i] / length[i, None]
    delta = a[j] - a[i]
    along = (delta * v).sum(1)
    height = (delta * normals[face[i]]).sum(1)
    across = (delta * np.cross(normals[face[i]], v)).sum(1)
    match = (
        (abs(height) <= band)
        & (abs(across) <= seam)
        & (along > 0)
        & (along <= length[i] + seam)
        & (along < length[i] + length[j])
        & ((v * vec[j]).sum(1) < -cos * length[j])
    )
    if not match.any():
        return singles
    links = np.column_stack((patch[face[i[match]]], patch[face[j[match]]]))
    return _split(mesh, groups, patch, links, limits)


def _split(
    mesh: trimesh.Trimesh,
    groups: list[np.ndarray],
    patch: np.ndarray,
    links: np.ndarray,
    limits: "Limits",
) -> list[tuple[np.ndarray, object | None]]:
    sizes = np.bincount(patch)
    normals = mesh.face_normals
    cos = np.cos(np.deg2rad(limits.plane_tilt))
    result: list[tuple[np.ndarray, object | None]] = []
    families: dict[int, object] = {}
    # The first component identifies siblings for reporting. Each cut
    # removes links permanently. Refit both sides, including outliers.
    first = trimesh.graph.connected_component_labels(links, node_count=len(sizes))  # type: ignore[no-untyped-call]
    merged = first
    cuts = np.zeros(len(sizes), bool)
    budget = len(groups).bit_length()
    while groups:
        candidates: dict[int, list[np.ndarray]] = {}
        for g in groups:
            candidates.setdefault(merged[patch[g[0]]], []).append(g)
        groups = []
        for group in candidates.values():
            root = first[patch[group[0][0]]]
            if len(group) == 1:
                result.append((group[0], families.get(root)))
                continue
            joined = np.concatenate(group)
            n = mesh.area_faces[joined] @ normals[joined]
            n /= max(np.linalg.norm(n), 1e-15)
            tilt = normals[joined] @ n
            width: float
            if tilt.min() < cos:
                # Project normals onto the direction of greatest dissent.
                axis = normals[joined[tilt.argmin()]] - n
                axis /= np.linalg.norm(axis)
                values = normals[joined] @ axis
                width = np.sqrt(2 - 2 * cos)
            else:
                values = (mesh.triangles[joined] @ n).ravel()
                width = limits.plane_band
                if np.ptp(values) <= width:
                    result.append((joined, families.get(root)))
                    continue
            ids = np.array([patch[g[0]] for g in group])
            starts = np.r_[0, sizes[ids].cumsum()[:-1]]
            weights = np.add.reduceat(mesh.area_faces[joined], starts)
            starts *= len(values) // len(joined)
            low = np.minimum.reduceat(values, starts)
            high = np.maximum.reduceat(values, starts)
            cuts[ids] = _partition(low, high, weights, width, budget <= 0)
            families.setdefault(root, object())
            groups.extend(group)
        if groups:
            links = links[cuts[links[:, 0]] == cuts[links[:, 1]]]
            merged = trimesh.graph.connected_component_labels(links, node_count=len(sizes))  # type: ignore[no-untyped-call]
            budget -= 1
    return result


def _faces(
    owner: str,
    mesh: trimesh.Trimesh,
    limits: "Limits",
    labels: np.ndarray | None = None,
    fallback: str = "",
) -> Iterator[Face]:
    # Include smaller planes as possible explanations (e.g. pictures).
    # Weld exact seam duplicates on a private copy for disconnected triangles.
    if not mesh.is_watertight:
        mesh = trimesh.Trimesh(mesh.vertices, mesh.faces, process=False)
        mesh.merge_vertices()
    areas = mesh.area_faces
    normals = mesh.face_normals
    adjacent = mesh.face_adjacency
    flat = (normals[adjacent[:, 0]] * normals[adjacent[:, 1]]).sum(1) > 0.99999
    if labels is not None:
        flat &= labels[adjacent[:, 0]] == labels[adjacent[:, 1]]
    groups = _stitch(mesh, adjacent[flat], labels, limits)
    for ids, family in groups:
        area = float(areas[ids].sum())
        if area < 0.01:
            continue
        n = areas[ids] @ normals[ids]
        if np.linalg.norm(n) < 0.999 * area:
            continue
        n /= np.linalg.norm(n)
        vertices = mesh.vertices[np.unique(mesh.faces[ids])]
        h = vertices @ n
        if (
            np.ptp(h) > limits.plane_band
            or (normals[ids] @ n < np.cos(np.deg2rad(limits.plane_tilt))).any()
        ):
            continue
        # Align the footprint grid to a long edge for rotated panels.
        triangle = mesh.triangles[ids[areas[ids].argmax()]]
        edges = np.roll(triangle, 1, axis=0) - triangle
        u = edges[np.argsort(np.linalg.norm(edges, axis=1))[-2]]
        u = u - n * (u @ n)
        u /= np.linalg.norm(u)
        basis = np.column_stack([u, np.cross(n, u)])
        xy = vertices @ basis
        low = xy.min(0)
        size = np.ptp(xy, axis=0)
        origin = basis @ low + n * h.mean()
        rim = None
        if area < 0.9999 * size.prod():
            edges = mesh.edges_unique_inverse.reshape(-1, 3)[ids]
            keys, counts = np.unique(edges, return_counts=True)
            boundary = mesh.vertices[mesh.edges_unique[keys[counts == 1]]]
            rim = (boundary @ basis - low) / size
        yield Face(
            owner,
            n,
            origin,
            basis,
            size,
            area,
            rim,
            fallback if labels is None else str(labels[ids[0]]),
            family=family,
        )


def _name(face: Face, shell: str, n: F) -> str:
    if face.owner != shell:
        return face.owner
    axis = abs(n).argmax()
    if axis == 1:
        return "floor" if n[1] > 0 else "ceiling"
    return f"wall facing {'+' if n[axis] > 0 else '-'}{'xyz'[axis]}"


def _explained(
    face: Face, others: list[Face], points: F, eyes: F, tolerance: F, limits: "Limits"
) -> tuple[Mask, bool]:
    backing = False
    blocked = np.zeros(len(points), bool)
    ray = points - eyes
    # Extend the sight line to the submitted plane if it lies beyond the
    # return. Another panel can hide either end of the proposed move.
    slope = ray @ face.normal
    offset = (points - face.origin) @ face.normal
    start = np.minimum(
        0, np.divide(offset, slope, out=np.zeros_like(offset), where=abs(slope) > 1e-8)
    )
    # Intersect the finite footprint of each possible blocker.
    for other in others:
        if other is face:
            continue
        n = other.normal
        # An opaque raised panel sometimes retains a hidden backing in
        # the very same mesh. That backing cannot explain a return through
        # the panel. Still test oblique rays for occlusion by the surround.
        behind = (
            other.owner == face.owner
            and other.area > face.area
            and n @ face.normal >= np.cos(np.deg2rad(limits.plane_tilt))
            and (other.origin - face.origin) @ face.normal < -limits.plane_band
        )
        delta = (points - other.origin) @ n
        near = abs(delta) <= tolerance
        if not behind and near.any():
            matched = other.contains(other.uv(points[near]))
            blocked[near] |= matched
            # Where a single parallel plane explains most returns (e.g.
            # floor under a rug), even broadly distributed residuals can
            # just be the tails of its range noise.
            if abs(
                n @ face.normal
            ) >= limits.plane_parallel and matched.sum() >= limits.plane_majority * len(points):
                backing = True
        slope = ray @ n
        t = np.divide(delta, slope, out=np.ones_like(delta), where=abs(slope) > 1e-8)
        between = ((slope < 0) | (face.owner != other.owner)) & (t > start) & (t < 1) & ~near
        if between.any():
            hit = points[between] - ray[between] * t[between, None]
            blocked[between] |= other.contains(other.uv(hit))
    return blocked, backing


def _recesses(face: Face, uv: F, d: F, side: F, limits: "Limits") -> Iterator[Face]:
    """Find coherent returns behind a mostly fitting face.

    A return *in front* of an otherwise correct backing can just be an
    unmodelled object. A return through an opaque panel contradicts it.
    Only nominate patches here. The usual independent views, occlusion
    and coverage checks must still pass inside each patch.
    """
    through = d * np.sign(side) < -limits.plane_error
    if through.sum() < limits.plane_points or face.area < limits.plane_area:
        return
    # At most 128 cells per axis. Aim for several samples across the
    # smallest qualifying panel, even allowing for noisy boundaries.
    shape = np.clip(np.ceil(face.size / 0.1).astype(int), 1, 128)
    cell = np.minimum((uv * shape).astype(int), shape - 1) @ np.array([shape[1], 1])
    counts = np.bincount(cell, minlength=shape.prod())
    votes = np.bincount(cell[through], minlength=len(counts))
    regions, _ = components(
        ((votes >= 3) & (votes >= counts * limits.plane_majority)).reshape(shape)
    )
    step = face.size / shape
    for i in np.flatnonzero(np.bincount(regions.ravel()) * step.prod() >= limits.plane_area - 1e-6):
        if i == 0:
            continue
        hit = regions == i
        indices = np.argwhere(hit)
        lo = indices.min(0)
        hi = indices.max(0) + 1
        size = (hi - lo) * step
        origin = face.origin + face.basis @ (lo * step)
        rim = None if face.rim is None else (face.rim * face.size - lo * step) / size
        part = Face(
            face.owner,
            face.normal,
            origin,
            face.basis,
            size,
            float(hit.sum() * step.prod()),
            rim,
            face.reflective,
            hit[lo[0] : hi[0], lo[1] : hi[1]],
        )
        part.area = float(size.prod() * len(part.probes()) / 4096)
        if part.area >= limits.plane_area - 1e-6:
            yield part


def compare(
    result: "Result",
    depth: Depth,
    meshes: dict[str, trimesh.Trimesh],
    meta: dict[str, Row],
    shell: str,
    limits: "Limits",
    labels: dict[str, np.ndarray | None] | None = None,
) -> None:
    from .solid import _direction

    if not len(depth.eyes):
        return
    faces: list[Face] = []
    for name, mesh in meshes.items():
        fallback = (
            "" if name == shell else _reflective(meta[name]["material"] + " " + meta[name]["class"])
        )
        faces.extend(_faces(name, mesh, limits, (labels or {}).get(name), fallback))
    # Local patches are candidates only. Keep the original finite
    # surfaces for every occlusion test, excluding the patch's own parent.
    # For split surfaces prefer the largest piece when several independently
    # give the same advice within the view error. Keep distinct moves and
    # warning reasons, including any disagreement with the scan.
    reported: dict[tuple[object, str, str], list[F]] = {}
    pending = [(f, f) for f in sorted(faces, key=lambda f: -f.area if f.family else 0)]
    for face, parent in pending:
        if face.area < limits.plane_area - 1e-6:
            continue
        owner = face.owner
        n = face.normal
        offset = depth.points @ n - face.origin @ n
        ids = np.flatnonzero(
            (abs(offset) <= limits.plane_range) & (abs(depth.normals @ n) >= limits.plane_parallel)
        )
        if not len(ids):
            continue
        uv = face.uv(depth.points[ids])
        inside = face.contains(uv)
        ids = ids[inside]
        uv = uv[inside]
        if len(ids) < 3:
            continue
        d = offset[ids]
        r = depth.range[ids]
        sigma = 0.006 + 0.0005 * r * r
        error = limits.plane_pose + np.sin(np.radians(limits.plane_turn)) * r + sigma
        view = depth.view[ids]
        # Fast path for faces that fit. A small minority of outliers
        # is common around occlusion boundaries and unmodelled clutter.
        near = abs(d) <= error
        if (
            face.mask is None
            and np.mean(abs(d) < error / 2) > 1 - limits.plane_majority
            and np.count_nonzero(~near) >= limits.plane_points
        ):
            parts = list(_recesses(face, uv, d, (depth.eyes[view] - face.origin) @ n, limits))
            if parts:
                pending.extend((p, face) for p in parts)
                continue
        if near.mean() > limits.plane_majority:
            # A single close-up can dominate the pixel count.
            counts = np.bincount(view)
            fitting = np.bincount(view[abs(d) <= limits.plane_error], minlength=len(counts))
            if (fitting >= counts / 2).all():
                continue
        eyes = depth.eyes[view]
        side = (eyes - face.origin) @ n
        if (side <= 0).all() and meshes[owner].is_volume:
            # A closed room box can have outward winding with the cameras
            # inside it. Ordinary solid objects only expose their front faces.
            lo, hi = meshes[owner].bounds
            if owner != shell or not ((eyes > lo) & (eyes < hi)).all():
                continue
        blocked, explained = _explained(parent, faces, depth.points[ids], eyes, error, limits)
        valid = ~blocked
        values = []
        votes = []
        positions: list[F] = []
        # Depth preserves frame order. Take one vote per independent
        # position and count mixed returns as dissent, not a veto.
        for use in np.split(np.flatnonzero(valid), np.flatnonzero(np.diff(view[valid])) + 1):
            if len(use) < limits.plane_points:
                continue
            eye = eyes[use[0]]
            if any(np.linalg.norm(eye - other) <= 2 * limits.plane_pose for other in positions):
                continue
            positions.append(eye)
            median = float(np.median(d[use]))
            inliers = use[abs(d[use] - median) < 3 * sigma[use]]
            if len(inliers) >= limits.plane_majority * len(use):
                values.append(median)
                votes.append(inliers)
        weak = not values
        if weak:
            # Sparse or internally conflicting views can warn only. A
            # handful of hits still permits a median once normals exist.
            if valid.sum() < 3:
                continue
            values.append(float(np.median(d[valid])))
            votes.append(np.flatnonzero(valid))
        offsets = np.array(values)
        distance = float(np.median(abs(offsets)))
        if distance <= limits.plane_error:
            continue
        move = float(np.median(offsets))
        agree = [
            v
            for value, v in zip(values, votes, strict=True)
            if abs(value) > limits.plane_error
            and value * move > 0
            and abs(value - move) <= np.median(error[v])
        ]
        support = np.concatenate(agree or votes)
        sign = np.sign(side[support[0]])
        label = _name(face, shell, n * sign)
        if owner in result.scanReasons and (owner != shell or label in result.scanReasons[owner]):
            continue
        title = f"{shell} {label}" if owner == shell else owner
        location = {}
        if face.is_part(faces, limits):
            location = face.location()
            title += f" part (XYZ centre {location['centreM']} m, size {location['sizeM']} m)"
        cells = np.minimum((uv[support] * 8).astype(int), 7) @ np.array([1, 8])
        occupied = np.bincount(cells, minlength=64) >= 3
        coverage = float(occupied.mean())
        if face.rim is not None or face.mask is not None:
            grid = (face.probes() * 8).astype(int) @ np.array([1, 8])
            coverage = float(occupied[grid].mean()) if len(grid) else 0.0
        # When a foreground return suggests pulling the plane forward,
        # even a narrow strip of true backing beside it can reveal a
        # missing object. Ignore noise tails and isolated dissenting views.
        backing = valid & near
        visible = (
            sign * move > 0
            and backing.sum() >= limits.plane_points
            and len(np.unique(view[backing])) >= 2
            and np.median(abs(d[backing]) / error[backing]) < 0.5
        )
        why = face.reflective
        if not why:
            if explained:
                why = "another surface fits most returns"
            elif weak:
                why = "conflicting evidence" if positions else "sparse evidence"
            elif len(positions) < limits.plane_views:
                why = "too few independent views"
            elif (
                len(agree) < limits.plane_views
                or len(agree) < limits.plane_majority * len(positions)
                or abs(move) <= limits.plane_error
                or np.ptp(np.sign(side[support]))
                or visible
            ):
                why = "conflicting evidence"
            elif coverage < limits.plane_coverage:
                why = "sparse coverage"
        scan = depth.scan.support(face, limits) if depth.scan is not None and not why else None
        if face.family is not None:
            moves = reported.setdefault(
                (face.family, label, "scan" if scan is not None else why), []
            )
            uncertainty = np.median(error[support])
            if any(np.linalg.norm(n * move - m) <= uncertainty for m in moves):
                continue
            moves.append(n * move)
        if why:
            result.issue(
                "placement",
                [owner],
                f"{title} may be off by {distance * 1000:.1f} mm ({why})",
                distance / limits.plane_error,
                warning=True,
                surface=label,
                mm=distance * 1000,
                views=len(values),
                **location,
            )
            continue
        if scan is not None:
            result.issue(
                "placement",
                [owner],
                f"{title} scan and depth disagree, {abs(move) * 1000:.1f} mm from depth and {scan * 1000:.1f} mm from scan",
                abs(move) / limits.plane_error,
                warning=True,
                surface=label,
                views=len(agree),
                mm=abs(move) * 1000,
                scanMm=scan * 1000,
                **location,
            )
            continue
        direction = _direction(n * move)
        alternative = " or add the object that stands there" if sign * move > 0 else ""
        result.issue(
            "misplaced",
            [owner],
            f"{title} is misplaced in {len(agree)} training views, move it {direction['mm']:.1f} mm {direction['direction']}{alternative}",
            abs(move) / limits.plane_error,
            surface=label,
            views=len(agree),
            **direction,
            **location,
        )
