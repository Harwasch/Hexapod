"""Close private collision surfaces in metres, keeping the visible triangles intact."""

from typing import TYPE_CHECKING

import manifold3d as mf  # type: ignore[import-not-found]
import numpy as np
import trimesh
from numpy.typing import NDArray
from scipy.spatial import cKDTree

from .model import RoomError

if TYPE_CHECKING:
    from .solid import Limits

F = NDArray[np.float64]
I = NDArray[np.int64]
Mesh = trimesh.Trimesh


class ShapeError(RoomError):
    """A geometric finding about one object."""


def _patches(mesh: Mesh, edges: I, limits: "Limits") -> list[Mesh]:
    groups = trimesh.graph.connected_components(edges, nodes=np.arange(len(mesh.faces)))
    if len(groups) > limits.pieces:
        where = mesh.triangles_center[groups[limits.pieces][0]].round(4).tolist()
        raise ShapeError(
            f"its open surface has {len(groups)} loose or sharply folded patches (limit {limits.pieces}), one near local {where} m, close the holes, smooth it or split it into several objects"
        )
    if len(groups) == 1:
        return [mesh]
    parts = mesh.submesh(groups, repair=False)
    assert not isinstance(parts, Mesh)
    return list(parts)


def _boundary(mesh: Mesh) -> I:
    # Reverse the exposed edges to give the cap or side walls their winding.
    ids = trimesh.grouping.group_rows(mesh.edges_sorted, require_count=1)  # type: ignore[no-untyped-call]
    return np.asarray(mesh.edges[ids]).reshape(-1, 2)[:, ::-1]


def _near(mesh: Mesh, triangles: F, gap: float, limits: "Limits") -> bool:
    # A triangle within gap of one convex target at all three corners is
    # covered everywhere. Subdivide only where the nearest face changes.
    budget = limits.triangle_budget
    batch = max(1, min(limits.batch, budget // len(mesh.faces)))
    while len(triangles) <= budget:
        budget -= len(triangles)
        nearest = []
        for i in range(0, len(triangles), batch):
            centers = triangles[i : i + batch].mean(1)
            _, distance, ids = trimesh.proximity.closest_point(mesh, centers)  # type: ignore[no-untyped-call]
            if distance.max() > gap:
                return False
            nearest.append(ids)
        points = triangles.reshape(-1, 3)
        target = np.repeat(mesh.triangles[np.concatenate(nearest)], 3, axis=0)
        closest = trimesh.triangles.closest_point(target, points)  # type: ignore[no-untyped-call]
        far = np.linalg.norm(closest - points, axis=1).reshape(-1, 3).max(1) > gap
        if not far.any():
            return True
        points = triangles[far].reshape(-1, 3)
        v, f = trimesh.remesh.subdivide(points, np.arange(len(points)).reshape(-1, 3))  # type: ignore[no-untyped-call]
        triangles = v[f]
    return False


def _cap(mesh: Mesh, down: F, limits: "Limits") -> Mesh:
    edges = _boundary(mesh)
    following = dict(edges.tolist())
    if len(following) != len(edges) or following.keys() != set(edges[:, 1]):
        return mesh
    caps = []
    holes = []
    while following:
        start, end = following.popitem()
        loop = [start]
        while end != start:
            loop.append(end)
            end = following.pop(end)
        rim = mesh.vertices[loop]
        origin = rim.mean(0)
        delta = rim - origin
        normal = np.cross(delta, np.roll(delta, -1, axis=0)).sum(0)
        length = np.linalg.norm(normal)
        if not length:
            continue
        normal /= length
        height = (mesh.vertices - origin) @ normal
        # The outside perimeter of a flat sheet is not a hole.
        if abs(height).max() <= limits.radius and normal @ mesh.face_normals[0] < 0:
            continue
        # A globally reversed shell will be inverted after closing it.
        outward = 1 if height.sum() <= 0 else -1
        bottom = (
            abs(delta @ normal).max() <= limits.shape_gap
            and outward * (normal @ down) >= np.sqrt(0.5)
            and (outward * height).min() < -limits.radius
            and (outward * height).max() <= limits.shape_gap
        )
        # Project to the dominant plane, preserving the directed perimeter.
        axis = int(np.argmax(abs(normal)))
        xy = delta[:, [(axis + 1) % 3, (axis + 2) % 3]]
        xy[:, 1] *= np.sign(normal[axis])
        section = mf.CrossSection([xy])
        if section.num_contour() != 1 or not np.isclose(
            section.area(), length * abs(normal[axis]) / 2, atol=limits.radius**2
        ):
            continue
        faces = np.asarray(loop)[mf.triangulate([xy], allow_convex=False)]
        if len(faces) != len(loop) - 2:
            continue
        triangles = mesh.vertices[faces]
        if (trimesh.triangles.cross(triangles) @ normal <= 0).any():
            continue
        if bottom:
            caps.append(faces)
        elif _near(mesh, triangles, limits.shape_gap, limits):
            holes.append(faces)
    if not caps and not holes:
        return mesh
    capped = Mesh(mesh.vertices, np.vstack([mesh.faces, *caps, *holes]), process=False)
    if not capped.is_watertight and holes:
        # Reserve room for the back of a cap that will itself be thickened.
        safe = [
            f
            for f in holes
            if _near(mesh, mesh.vertices[f], limits.shape_gap - limits.sheet, limits)
        ]
        capped = Mesh(mesh.vertices, np.vstack([mesh.faces, *caps, *safe]), process=False)
    if not capped.is_winding_consistent or (np.bincount(capped.edges_unique_inverse) > 2).any():
        return mesh
    return capped


def _sheet(mesh: Mesh, down: F, limits: "Limits") -> list[Mesh]:
    # Corresponding barycentric points on front and back differ by at
    # most sheet. Every side point is as close to its front edge.
    n = len(mesh.vertices)
    # Keep the centre of a floor covering above its contact surface.
    normals = mesh.face_normals
    mean = mesh.area_faces @ normals
    up = -mean @ down
    upward = up > 0 and 2 * up**2 >= mean @ mean  # within 45 degrees
    offset = limits.sheet if upward else -limits.sheet
    back = mesh.vertices + offset * mesh.vertex_normals
    a, b = _boundary(mesh).T
    sides = np.column_stack([a, b, b + n, b + n, a + n, a]).reshape(-1, 3)
    faces = np.vstack([mesh.faces, mesh.faces[:, ::-1] + n, sides])
    solid = Mesh(np.vstack([mesh.vertices, back]), faces, process=False)
    if upward:
        solid.invert()
    if (
        solid.is_volume
        and (solid.area_faces > 0).all()
        and ((mesh.vertex_normals[mesh.faces] * normals[:, None]).sum(2) > 0).all()
        and ((trimesh.triangles.cross(back[mesh.faces]) * normals).sum(1) > 0).all()
    ):
        solid.metadata["sheet"] = True
        return [solid]
    if len(mesh.faces) == 1:
        where = mesh.vertices[0].round(4).tolist()
        raise ShapeError(f"zero thickness near {where} m, remove the collapsed triangle")
    # If normals cancel or the back folds through itself, keep flat runs
    # together where possible before falling back to individual prisms.
    flat = mesh.face_adjacency[mesh.face_adjacency_angles == 0]
    patches = _patches(mesh, flat, limits)
    if len(patches) == 1:
        patches = _patches(mesh, np.empty((0, 2), int), limits)
    return [p for patch in patches for p in _sheet(patch, down, limits)]


def _close(mesh: Mesh, down: F, limits: "Limits") -> list[Mesh]:
    if not mesh.is_winding_consistent:
        # Give each face two graph nodes, one per orientation. An edge
        # traversed twice in the same direction links opposite orientations.
        pairs = trimesh.grouping.group_rows(mesh.edges_sorted, require_count=2)  # type: ignore[no-untyped-call]
        same = mesh.edges[pairs[:, 0], 0] == mesh.edges[pairs[:, 1], 0]
        links = 2 * (pairs // 3)
        links[:, 1] += same
        labels = trimesh.graph.connected_component_labels(np.vstack([links, links ^ 1]))  # type: ignore[no-untyped-call]
        flip = labels[::2] != labels[0]
        if flip.sum() > len(flip) / 2:
            flip = ~flip
        mesh.faces[flip] = mesh.faces[flip, ::-1]
    if not mesh.is_watertight and mesh.is_winding_consistent:
        mesh = _cap(mesh, down, limits)
    if mesh.is_watertight and mesh.is_winding_consistent:
        if mesh.volume < 0:
            mesh.invert()
        if mesh.is_volume:
            return [mesh]
    # Cut sharp folds before computing vertex normals. In particular the
    # five walls of an open box become five independent thin prisms.
    smooth = mesh.face_adjacency[mesh.face_adjacency_angles < np.pi / 3]
    return [s for part in _patches(mesh, smooth, limits) for s in _sheet(part, down, limits)]


def validate(
    mesh: Mesh, limits: "Limits", scale: F | None = None, down: F | None = None
) -> list[Mesh]:
    bad = np.flatnonzero(~np.isfinite(mesh.vertices).all(axis=1))
    if len(bad):
        raise ShapeError(
            f"{len(bad)} non-finite vertices starting at vertex {bad[0]}, rebuild with finite coordinates"
        )
    if not len(mesh.faces):
        raise ShapeError("zero faces, add triangles to the mesh")
    plain = Mesh(mesh.vertices, mesh.faces, process=False)
    plain.update_faces(plain.area_faces > 0)
    plain.remove_unreferenced_vertices()
    if not len(plain.faces):
        raise ShapeError(
            f"all {len(mesh.faces)} faces have zero area, rebuild with wider triangles"
        )
    if plain.is_watertight and plain.is_winding_consistent:
        # Preserve separately indexed touching solids and their original order.
        if plain.body_count == 1 and plain.euler_number <= 2:
            parts = [plain]
        else:
            parts = list(plain.split(only_watertight=False, repair=False))
        for part in parts:
            if part.volume < 0:
                part.invert()
        if all(part.is_volume for part in parts):
            return parts

    if scale is None:
        scale = np.eye(3)
    if down is None:
        down = np.array([0.0, -1.0, 0.0])
    vertices, indices = np.unique(plain.vertices @ scale.T, axis=0, return_inverse=True)
    # Weld to an original point, never along a chain of near neighbours.
    tree = cKDTree(vertices)
    radius = np.nextafter(1e-6, 0)
    close = tree.query_ball_point(vertices, radius, return_length=True) > 1
    ids = np.arange(len(vertices))
    for i in np.flatnonzero(close):
        if ids[i] == i:
            group = np.asarray(tree.query_ball_point(vertices[i], radius))
            ids[group[ids[group] == group]] = i
    plain = Mesh(vertices, ids[indices.reshape(-1)[plain.faces]], process=False)
    plain.update_faces(plain.unique_faces() & (plain.area_faces > 0))
    plain.remove_unreferenced_vertices()
    if not len(plain.faces):
        raise ShapeError("zero area after welding, rebuild with wider triangles")
    # Face adjacency traverses only edges incident to exactly two faces.
    parts = _patches(plain, plain.face_adjacency, limits)
    result = []
    inverse = np.linalg.inv(scale)
    for part in parts:
        for solid in _close(part, down, limits):
            # Recheck the same float32 coordinates the splitter and GLB use.
            local = (solid.vertices @ inverse.T).astype("f4")
            movement = np.linalg.norm(local @ scale.T - solid.vertices, axis=1)
            if movement.max() + limits.sheet > limits.shape_gap:
                where = solid.vertices[movement.argmax()].round(4).tolist()
                raise ShapeError(
                    f"rounding moves a vertex {movement.max() * 1000:.3f} mm near {where} m, recenter the mesh"
                )
            solid.vertices = local
            if (
                not solid.is_volume
                or not np.isfinite(solid.vertices).all()
                or not (solid.area_faces > 0).all()
            ):
                where = part.vertices[0].round(4).tolist()
                raise ShapeError(
                    f"cannot close {len(part.faces)} faces near {where} m, split the folds into separate panels"
                )
            result.append(solid)
    return result
