"""Planar evidence from staged training depth only, in world metres."""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import trimesh
from agent.geometry import Frame
from numpy.typing import NDArray

from .model import Row
from .views import manifest, read_frames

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
        return cls(_training(folder))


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

    def uv(self, p: F) -> F:
        return np.asarray(((p - self.origin) @ self.basis) / self.size)

    def contains(self, uv: F) -> Mask:
        inside = ((uv >= 0) & (uv <= 1)).all(1)
        if self.rim is not None:
            # Odd crossings of the patch boundary exclude openings and concavities.
            x, y = uv[inside].T
            hit = np.zeros(len(x), bool)
            for (a, b), (c, d) in self.rim:
                if b != d:
                    hit ^= ((b > y) != (d > y)) & (x < a + (y - b) * (c - a) / (d - b))
            inside[inside] = hit
        return inside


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
    groups = trimesh.graph.connected_components(
        adjacent[flat], nodes=np.arange(len(normals)), min_len=2
    )
    used = np.zeros(len(normals), bool)
    for group in groups:
        used[group] = True
    groups.extend([np.array([i]) for i in np.flatnonzero(~used & (mesh.area_faces > 0.01))])
    for ids in groups:
        area = float(areas[ids].sum())
        if area < 0.01:
            continue
        n = areas[ids] @ normals[ids]
        if np.linalg.norm(n) < 0.999 * area:
            continue
        n /= np.linalg.norm(n)
        vertices = mesh.vertices[np.unique(mesh.faces[ids])]
        h = vertices @ n
        if np.ptp(h) > limits.shape_gap:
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
        delta = (points - other.origin) @ n
        near = abs(delta) <= tolerance
        if near.any():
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
    for face in faces:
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
        blocked, explained = _explained(face, faces, depth.points[ids], eyes, error, limits)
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
        cells = np.minimum((uv[support] * 8).astype(int), 7) @ np.array([1, 8])
        occupied = np.count_nonzero(np.bincount(cells) >= 3)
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
            elif occupied / 64 < limits.plane_coverage:
                why = "sparse coverage"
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
        )
