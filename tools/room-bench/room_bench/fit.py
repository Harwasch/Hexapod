"""Depth-only local registration. All points, normals and updates use scan axes."""

from dataclasses import dataclass, replace

import numpy as np
import trimesh
from agent.geometry import Frame
from agent.rendering import Geometry, render
from numpy.typing import NDArray
from scipy.spatial.transform import Rotation

from .model import Row, load_glb, move_node, surface

F = NDArray[np.float64]
Mask = NDArray[np.bool_]
# Reject contacts and ambiguous depth at the background surface. The fit is
# local to a draft, with a capture range of 10 cm plus the sweep of a 10° turn.
CLEARANCE_MM = 10
MIN_MATCHES = 24
AXES = ("x", "y", "z", "rx", "ry", "rz")


@dataclass
class Observation:
    camera: Frame
    eligible: Mask
    points: F
    normals: F
    validation: F


def normals(grid: F, train: Mask, eye: F) -> F:
    """One-sided differences on the shorter edge, without crossing the split."""
    edges = []
    for axis in (1, 0):
        a = np.roll(grid, -1, axis=axis) - grid
        b = grid - np.roll(grid, 1, axis=axis)
        forward = np.roll(train, -1, axis=axis)
        back = np.roll(train, 1, axis=axis)
        forward.swapaxes(0, axis)[-1] = False
        back.swapaxes(0, axis)[0] = False
        use_a = forward & (~back | (np.linalg.norm(a, axis=2) < np.linalg.norm(b, axis=2)))
        diff = np.where(use_a[..., None], a, b)
        diff[~(forward | back)] = 0
        edges.append(diff)
    n = np.cross(edges[0], edges[1])
    n *= np.sign(((eye - grid) * n).sum(2))[..., None]
    n /= np.maximum(np.linalg.norm(n, axis=2, keepdims=True), 1e-12)
    return n


def observe(
    camera: Frame, others: list[Geometry], mesh: trimesh.Trimesh, gap: float
) -> Observation:
    depth = camera.depth
    if depth is None or not camera.simulated:
        raise ValueError("simulated depth required")
    h, w = depth.shape
    scale = np.divide([w, h], camera.image.shape[1::-1])
    small = replace(
        camera, image=np.empty((h, w, 3), np.uint8), k=tuple(camera.k * np.tile(scale, 2))
    )
    # Render *without* the moving object. This keeps initially misaligned legs
    # in play, while masking the shell and every other named object in front.
    _, background = render(others, small)
    eligible = (depth > 0) & ((background == 0) | (depth.astype(float) + CLEARANCE_MM < background))
    grid = np.zeros((h, w, 3))
    grid[depth > 0] = camera.points()
    low, high = mesh.bounds
    eligible &= ((grid >= low - gap) & (grid <= high + gap)).all(2)
    v, u = np.indices((h, w))
    test = (u + 2 * v) % 5 == 0
    train = eligible & ~test
    n = normals(grid, train, np.asarray(camera.pose[:3]))
    train &= np.linalg.norm(n, axis=2) > 0
    return Observation(small, eligible, grid[train], n[train], grid[eligible & test])


@dataclass
class Pose:
    center: F
    turn: F
    shift: F
    scale: float = 1.0

    def matrix(self) -> F:
        out = np.eye(4)
        out[:3, :3] = self.scale * self.turn
        out[:3, 3] = self.center + self.shift - out[:3, :3] @ self.center
        return out

    def nearest(self, mesh: trimesh.Trimesh, points: F) -> tuple[F, F, F]:
        local = (points - self.center - self.shift) @ self.turn / self.scale + self.center
        near, distance, face = trimesh.proximity.closest_point(mesh, local)  # type: ignore[no-untyped-call]
        return (
            (near - self.center) @ self.turn.T * self.scale + self.center + self.shift,
            distance * self.scale,
            mesh.face_normals[face] @ self.turn.T,
        )


def solve(
    mesh: trimesh.Trimesh, points: F, measured: F, gap: float, scale: bool
) -> tuple[Pose, list[str]]:
    """Iteratively reweighted point-to-plane ICP about the object's centre."""
    pose = Pose(np.asarray(mesh.bounds.mean(0)), np.eye(3), np.zeros(3))
    radius = float(np.linalg.norm(mesh.extents) / 2)
    if len(points) < MIN_MATCHES:
        raise ValueError("too few visible depth pixels")
    for _ in range(25):
        near, d, n = pose.nearest(mesh, points)
        ok = (d <= gap) & ((measured * n).sum(1) > np.cos(np.deg2rad(35)))
        if ok.sum() < MIN_MATCHES:
            raise ValueError("insufficient matching surfaces")
        n = n[ok]
        arm = (near[ok] - pose.center - pose.shift) / radius
        residual = ((points[ok] - near[ok]) * n).sum(1)
        # Cauchy weights, tightening down to the millimetre sensor grid.
        width = max(0.002, 2 * float(np.median(np.abs(residual))))
        weight = 1 / np.sqrt(1 + (residual / width) ** 2)
        design = np.column_stack((n, np.cross(arm, n)))
        weighted = design * weight[:, None]
        # Prefer translation if a size change is indistinguishable from it.
        if scale:
            size = (arm * n).sum(1) * weight
            remainder = size - weighted @ np.linalg.lstsq(weighted, size, rcond=None)[0]
            if np.linalg.norm(remainder) > 0.01 * np.sqrt(len(size)):
                weighted = np.column_stack((weighted, size))
        u, s, vt = np.linalg.svd(weighted, full_matrices=False)
        # Drop null directions (including oblique ones). Project total motion,
        # so an early tilted plane cannot leave drift along an unseen axis.
        basis = vt[s > 0.01 * s[0]]
        if len(basis) < 3:
            raise ValueError("insufficient independent constraints")
        delta = basis.T @ ((u[:, : len(basis)].T @ (weight * residual)) / s[: len(basis)])
        projector = basis.T @ basis
        locked = np.diag(projector) < 0.01
        motion = np.r_[pose.shift, Rotation.from_matrix(pose.turn).as_rotvec() * radius]
        if len(delta) == 7:
            motion = np.r_[motion, np.log(pose.scale) * radius]
        update = projector @ (motion + delta)
        update[locked] = 0
        pose.shift = update[:3]
        pose.turn = Rotation.from_rotvec(update[3:6] / radius).as_matrix()
        pose.scale = float(np.exp(update[6] / radius)) if len(update) == 7 else 1.0
        if (
            not np.isfinite(update).all()
            or np.linalg.norm(pose.shift) > gap
            or abs(pose.scale - 1) * radius > gap
        ):
            raise ValueError("fit left the local search region")
        if np.linalg.norm(update - motion) < 1e-6:
            break
    frozen = [axis for axis, lock in zip(AXES, locked[:6], strict=True) if lock]
    if scale and (len(update) == 6 or locked[6]):
        frozen.append("scale")
    return pose, frozen


def coverage(mesh: trimesh.Trimesh, views: list[Observation]) -> dict[str, float]:
    """Area fractions by dominant world normal, sampled on the returned surface."""
    points, face = trimesh.sample.sample_surface(mesh, 12000, seed=0)
    n = mesh.face_normals[face]
    seen = np.zeros(len(points), bool)
    for view in views:
        f = view.camera
        xy, z = f.project(points)
        x, y = np.floor(xy).astype(int).T
        h, w = view.eligible.shape
        rays = f.pose[:3] - points
        facing = (rays * n).sum(1)
        i = np.flatnonzero((z > 0) & (x >= 0) & (x < w) & (y >= 0) & (y < h) & (facing > 0))
        # Compare the actual pixel centre to the sample's tangent plane.
        u, v = x[i], y[i]
        ray = f.rays(np.column_stack((u, v)) + 0.5)
        distance = np.abs(facing[i] + (ray * n[i]).sum(1) * f.depth[v, u] / 1000)
        seen[i] |= view.eligible[v, u] & (distance <= CLEARANCE_MM / 1000)
    axis = np.abs(n).argmax(1)
    result = {}
    for k, label in enumerate("xyz"):
        for sign, prefix in ((1, "+"), (-1, "-")):
            side = (axis == k) & (n[:, k] * sign > 0)
            result[prefix + label] = round(float(seen[side].mean()), 3) if side.any() else 0.0
    return result


def distances_mm(mesh: trimesh.Trimesh, points: F) -> F:
    # Keep candidate triangle arrays bounded for dense depth maps.
    distances = np.empty(len(points))
    for start in range(0, len(points), 1024):
        batch = slice(start, start + 1024)
        distances[batch] = trimesh.proximity.closest_point(mesh, points[batch])[1]  # type: ignore[no-untyped-call]
    return distances * 1000


def scatter_mm(distances: F) -> float:
    """Robust spread of individual residuals in mm (scaled MAD)."""
    return 1.4826 * float(np.median(abs(distances - np.median(distances))))


def fit(data: bytes, cameras: list[Frame], name: str, *, scale: bool = False) -> tuple[bytes, Row]:
    model = load_glb(data)
    row = next((r for r in model.rows if r["name"] == name), None)
    if row is None or not name or row.get("class") == "shell" or name.lower() == "shell":
        raise ValueError("expected a named object, excluding the shell and collision nodes")
    if not cameras:
        raise ValueError("no training views")
    mesh = model.meshes[name]
    if not np.isfinite(mesh.vertices).all() or not mesh.area > 0:
        raise ValueError("invalid target geometry")
    others = [surface(model.meshes[r["name"]]) for r in model.rows if r != row]
    gap = 0.11 + float(np.linalg.norm(mesh.extents)) * np.sin(np.deg2rad(5))
    views = [observe(f, others, mesh, gap) for f in cameras]
    points = np.vstack([v.points for v in views])
    measured = np.vstack([v.normals for v in views])
    validation = np.vstack([v.validation for v in views])
    if len(validation) < 6:
        raise ValueError("too few independent validation pixels")
    # Bound repeated correspondence work without favoring early cameras.
    if len(points) > 6000:
        idx = np.random.default_rng(0).choice(len(points), 6000, replace=False)
        points, measured = points[idx], measured[idx]
    pose, frozen = solve(mesh, points, measured, gap, scale)
    candidate = move_node(data, name, pose.matrix())
    moved = load_glb(candidate).meshes[name]
    # Compare the actual serialized result on exactly the same reserved pixels.
    initial = distances_mm(mesh, validation)
    before = float(np.median(initial))
    residuals = distances_mm(moved, validation)
    after = float(np.median(residuals))
    # Neighbouring pixels share pose error. Treat a gain within the per-point
    # scatter as ambiguous, even with thousands of validation pixels.
    noise = scatter_mm(residuals)
    # A broad face parallel to the shift can dominate the median (e.g. a
    # tabletop). Also accept strong paired gains on at least a quarter of
    # pixels, provided the overall median still improves.
    strong = float(np.mean(initial - residuals > 2 * noise))
    kept = before > after and (before - after > noise or strong >= 0.25)
    result, returned = (candidate, moved) if kept else (data, mesh)
    return result, {
        "kept": kept,
        "beforeMm": before,
        "candidateMm": after,
        "noiseMm": noise,
        "strongGainShare": strong,
        "afterMm": after if kept else before,
        "validationPixels": len(validation),
        "fitPixels": len(points),
        "frozen": frozen,
        "observed": coverage(returned, views),
        "translationM": pose.shift.tolist() if kept else [0.0, 0.0, 0.0],
        "rotationDeg": np.rad2deg(Rotation.from_matrix(pose.turn).as_rotvec()).tolist()
        if kept
        else [0.0, 0.0, 0.0],
        "scale": pose.scale if kept else 1.0,
    }
