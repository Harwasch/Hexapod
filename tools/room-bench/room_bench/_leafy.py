"""Private collision geometry for marked plants.

Weld seams and inspect connected components in metres, ignoring all names.
An open blade is a disk of sheet material with coherent area normals. It can
bend but must not wrap around a volume or have right-angle panel joints.
Closed blades need a small volume per unit area and no thick interior under
their faces. Compare thickness to effective width (area over long span) to
exclude sticks. Keep level feet, panel-sized sheets and doubtful parts strict.

Follow bends and holes by splitting groups of leaves across empty chords.
The last collision children are inset convex hulls of those groups, in
deterministic order so the embedded check can repeat the partition.
"""

from typing import TYPE_CHECKING

import numpy as np
import trimesh
from scipy.spatial import cKDTree

from ._repair import ShapeError
from ._shapes import F, Mesh, samples

if TYPE_CHECKING:
    from .solid import Limits


def _blade(part: Mesh, limits: "Limits") -> bool:
    closed = part.is_volume
    area = part.area / (2 if closed else 1)
    if area > limits.leaf_area or not part.is_winding_consistent:
        return False
    width = area / np.linalg.norm(part.extents)
    thin = min(limits.shape_gap, width / 10)
    if not closed:
        if not part.is_watertight and part.euler_number == 1 and thin >= limits.sheet:
            normal = part.area_faces @ part.face_normals
            return bool(
                np.linalg.norm(normal) > 0.5 * area
                and (part.face_adjacency_angles < np.pi / 2).all()
            )
        return False
    if part.euler_number != 2 or part.volume > thin * area:
        return False
    # A thin-walled vessel wraps its normals around the container. A
    # blade has two dominant opposing sides even when the midrib bends.
    normals = part.face_normals
    moment = normals.T @ (part.area_faces[:, None] * normals)
    if np.linalg.eigvalsh(moment)[-1] <= area:
        return False
    # A rim can have a long inward ray even on a thin blade. Test clearance
    # from *all* faces half a thickness below each triangle instead.
    probes = part.triangles_center - part.face_normals * (thin / 2)
    inside = probes[part.contains(probes)]
    if not len(inside):
        return True
    distances = trimesh.proximity.closest_point(part, inside)[1]  # type: ignore[no-untyped-call]
    return bool((distances < thin / 2 - 1e-9).all())


def _groups(mesh: Mesh) -> list[np.ndarray]:
    return trimesh.graph.connected_components(mesh.face_adjacency, nodes=np.arange(len(mesh.faces)))  # type: ignore[no-any-return]


def split(mesh: Mesh, scale: F, down: F, limits: "Limits") -> tuple[Mesh | None, Mesh]:
    plain = Mesh(mesh.vertices, mesh.faces, process=False)
    plain.merge_vertices()
    plain.update_faces(plain.unique_faces() & (plain.area_faces > 0))
    metric = Mesh(plain.vertices @ scale.T, plain.faces, process=False)
    cards = np.zeros(len(plain.faces), bool)
    count = 0
    heights = metric.vertices @ down
    bottom = heights.max()
    has_height = np.ptp(heights) > limits.shape_gap
    for ids in _groups(metric):
        vertices, indices = np.unique(metric.faces[ids], return_inverse=True)
        if has_height and heights[vertices].min() >= bottom - limits.shape_gap:
            continue
        if _blade(Mesh(metric.vertices[vertices], indices.reshape(-1, 3), process=False), limits):
            cards[ids] = True
            count += 1
    if (
        count < limits.leaf_cards
        or metric.area_faces[cards].sum() < limits.leaf_share * metric.area
    ):
        raise ShapeError(
            "too little leaf-like surface for extras.leafy, use ordinary collision for solid bulk"
        )

    def subset(mask: np.ndarray) -> Mesh:
        part = Mesh(plain.vertices, plain.faces[mask], process=False)
        part.remove_unreferenced_vertices()
        return part

    return (None if cards.all() else subset(~cards)), subset(cards)


def _clusters(leaves: Mesh, scale: F, limit: int) -> list[F]:
    points = leaves.vertices @ scale.T
    blades = [points[np.unique(leaves.faces[g])] for g in _groups(leaves)]
    centres = np.array([b.mean(0) for b in blades])
    radii = np.array(
        [np.linalg.norm(b - c, axis=1).max() for b, c in zip(blades, centres, strict=True)]
    )

    def gap(ids: np.ndarray) -> tuple[float, np.ndarray]:
        # Two farthest-point steps approximate the diameter in linear time.
        # Split only if a chord crosses a void larger than a typical leaf.
        p = centres[ids]
        a = p[np.argmax(np.linalg.norm(p - p.mean(0), axis=1))]
        b = p[np.argmax(np.linalg.norm(p - a, axis=1))]
        distances, _ = cKDTree(p).query(np.linspace(a, b, 17))
        return float(distances.max() / np.median(radii[ids])), (p - (a + b) / 2) @ (b - a) > 0

    groups = [np.arange(len(blades))]
    while len(groups) < limit:
        gaps = [gap(ids) for ids in groups]
        i = max(range(len(groups)), key=lambda j: gaps[j][0])
        size, right = gaps[i]
        if size <= 1:
            break
        ids = groups.pop(i)
        groups.extend((ids[~right], ids[right]))
    return [np.vstack([blades[i] for i in group]) for group in groups]


def crowns(
    leaves: Mesh, scale: F, down: F, limits: "Limits", stored: list[Mesh] | None
) -> tuple[list[Mesh], dict[str, float]]:
    groups = _clusters(leaves, scale, limits.leaf_pieces)
    if stored is not None and len(stored) < len(groups):
        raise ShapeError("missing leaf collision children")
    parts = []
    heights = []
    volume = bulk = 0.0
    for i, vertices in enumerate(groups):
        centered = vertices - vertices.mean(0)
        axis = np.linalg.eigh(centered.T @ centered)[1][:, 0]
        # Give coplanar leaves a closed hull. Debit the added half-sheet
        # from the allowed excess on the embedded check as well.
        padding = limits.sheet / 2 if np.ptp(centered @ axis) < limits.sheet else 0.0
        if padding:
            vertices = np.vstack([vertices - axis * padding, vertices + axis * padding])
        hull = trimesh.convex.convex_hull(vertices)
        if stored is None:
            points = hull.center_mass + limits.leaf_scale * (hull.vertices - hull.center_mass)
            child = trimesh.convex.convex_hull((points @ np.linalg.inv(scale).T).astype("f4"))
        else:
            child = stored[i - len(groups)]
        parts.append(child)
        part = Mesh(child.vertices @ scale.T, child.faces, process=False)
        # Distance to a convex set is convex, so the worst excess is at a vertex.
        outside = part.vertices[~hull.contains(part.vertices)]
        if len(outside):
            distance = trimesh.proximity.closest_point(hull, outside)[1]  # type: ignore[no-untyped-call]
            if round(float(distance.max()) + padding, limits.precision) > limits.shape_gap:
                raise ShapeError(
                    f"leaf collision extends {distance.max() * 1000:.2f} mm beyond the foliage hull"
                )
        heights.append(part.vertices @ down)
        volume += hull.volume
        bulk += part.volume
    span = np.ptp(leaves.vertices @ scale.T @ down)
    height = float(np.ptp(np.concatenate(heights)) / span) if span else 1.0
    bulk = float(bulk / volume)
    if height < limits.leaf_height or bulk < limits.leaf_bulk:
        raise ShapeError(
            f"leaf collision covers only {height:.0%} of height and {bulk:.0%} of bulk"
        )
    return parts, {"height": height, "bulk": bulk, "pieces": len(parts)}


def penetrations(
    leaves: Mesh,
    walls: Mesh,
    shell: str,
    solids: dict[str, list[Mesh]],
    name: str,
    limits: "Limits",
) -> dict[str, float]:
    points = samples(leaves, limits)
    depths: dict[str, float] = {}
    for other, parts in solids.items():
        if other == name:
            continue
        for part in parts:
            lo, hi = part.bounds
            if (hi < leaves.bounds[0]).any() or (lo > leaves.bounds[1]).any():
                continue
            inside = points[((points > lo) & (points < hi)).all(1)]
            if not len(inside):
                continue
            ns = part.face_normals
            offsets = (ns * part.triangles[:, 0]).sum(1)
            batch = max(1, limits.triangle_budget // len(ns))
            for i in range(0, len(inside), batch):
                depth = (offsets - inside[i : i + batch] @ ns.T).min(1).max()
                depths[other] = max(depths.get(other, 0.0), float(depth))
    # Restrict nearest-face queries to the crossed part of a dense shell.
    # This also excludes unrelated surfaces beyond a doorway.
    lo, hi = leaves.bounds
    use = ((walls.triangles.min(1) <= hi) & (walls.triangles.max(1) >= lo)).all(1)
    if not use.any():
        return depths
    walls = Mesh(walls.vertices, walls.faces[use], process=False)
    walls.remove_unreferenced_vertices()
    # Choose the inside of the nearest shell face from the foliage as a whole.
    centre = leaves.centroid
    for i in range(0, len(points), limits.batch):
        pts = points[i : i + limits.batch]
        closest, _, ids = trimesh.proximity.closest_point(walls, pts)  # type: ignore[no-untyped-call]
        normals = walls.face_normals[ids]
        side = np.sign(((centre - closest) * normals).sum(1))
        depth = ((closest - pts) * normals).sum(1) * side
        depths[shell] = max(depths.get(shell, 0.0), float(depth.max()))
    return depths
