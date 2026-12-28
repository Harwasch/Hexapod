"""How much a scan's camera path is short (or long) against the phone's LiDAR.

ARKit's positions carry the scale of everything built from them, and that scale is a few
percent off when the phone hardly moved. LiDAR depth is metric on its own, so two separate
comparisons say by how much:

- `points`: depth of the points matched between photos, over the LiDAR in the same pixels.
  This is what the mesh is built from, so its inverse is the mesh's own size error;
- `path`: the factor the movement between two cameras needs for their LiDAR surfaces to lie
  on each other, point to plane. No photo depth is involved.

The scale is measured only when both can be and agree within `AGREE`. When they disagree
but both say too small, or both too large, the mesh is corrected by the smaller of the two:
closer than no correction wherever between them the truth lies. That is not a measured
scale, so `reason` stays and the depth step does not judge frames by it. Otherwise the mesh
keeps the phone's scale and the metrics say why.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

import fill_depth
import sfm

F64 = npt.NDArray[np.float64]
Lidar = Mapping[str, npt.NDArray[Any]]

#: Points whose widest pair of rays is narrower than this have no reliable depth.
MIN_ANGLE_DEG = 3.0
MIN_POINTS = 500
MIN_PAIRS = 50
#: The two comparisons must give the same factor to within this.
AGREE = 0.015
#: Further off than this is a failed solve, not a short path.
MAX_CORRECTION = 0.1
#: Camera pairs whose LiDAR is compared: apart enough to feel the scale, near enough to
#: see the same surfaces.
NEAR_M, FAR_M, FACING = 0.15, 1.5, 0.7
PAIRS = 1500
#: Successive limits (m) on how far apart two LiDAR surfaces may be and still be matched.
REACH = (0.3, 0.2, 0.12, 0.08, 0.06, 0.06, 0.06)


@dataclass(frozen=True)
class View:
    """One frame's LiDAR as camera-space points and unit normals, and its camera."""

    points: F64
    normals: F64
    good: npt.NDArray[np.bool_]
    focal: F64
    middle: F64
    rotation: F64
    shift: F64

    @property
    def centre(self) -> F64:
        return np.asarray(-self.rotation.T @ self.shift)


def _view(image: sfm.Image, camera: sfm.Camera, lidar: Lidar) -> View:
    stem = Path(image.name).stem
    depth = lidar[f"{stem}.depth"].astype(np.float32)
    good = fill_depth.trusted(depth, lidar[f"{stem}.confidence"])
    height, width = depth.shape
    p = dict(zip(camera.param_names, camera.params, strict=True))
    size = np.array([width / camera.width, height / camera.height])
    focal = np.array([p.get("fx", p.get("f", 0.0)), p.get("fy", p.get("f", 0.0))]) * size
    middle = np.array([p["cx"], p["cy"]]) * size
    # The lens's curve is left out: it moves a LiDAR pixel by less than its own size.
    x, y = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    points = np.dstack(
        [(x - middle[0]) / focal[0] * depth, (y - middle[1]) / focal[1] * depth, depth]
    ).astype(np.float64)
    normals = np.cross(
        np.roll(points, -2, 1) - np.roll(points, 2, 1),
        np.roll(points, -2, 0) - np.roll(points, 2, 0),
    )
    length = np.linalg.norm(normals, axis=2)
    good[:2] = good[-2:] = False
    good[:, :2] = good[:, -2:] = False
    good &= length > 0
    normals /= np.maximum(length, 1e-12)[..., None]
    return View(points, normals, good, focal, middle, image.rotation, np.asarray(image.tvec))


def path_factor(views: list[View]) -> tuple[float, int] | None:
    """The factor the camera path needs, and how many camera pairs it came from."""
    if len(views) < 2:
        return None
    centres = np.array([v.centre for v in views])
    forward = np.array([v.rotation[2] for v in views])
    apart = np.linalg.norm(centres[:, None] - centres[None], axis=2)
    pairs = np.argwhere((apart > NEAR_M) & (apart < FAR_M) & (forward @ forward.T > FACING))
    pairs = pairs[:: max(1, len(pairs) // PAIRS)]
    factor, used = 1.0, 0
    for reach in REACH:
        top = bottom = 0.0
        used = 0
        for a, b in pairs:
            one, two = views[a], views[b]
            turn = two.rotation @ one.rotation.T
            move = two.shift - turn @ one.shift
            p = one.points[one.good][::23] @ turn.T
            p = p[(p + factor * move)[:, 2] > 0.1]
            q = p + factor * move
            u, v = np.floor(q[:, :2] / q[:, 2:] * two.focal + two.middle).astype(int).T
            height, width = two.good.shape
            on = (u >= 0) & (v >= 0) & (u < width) & (v < height)
            on[on] = two.good[v[on], u[on]]
            p, q, normal, target = p[on], q[on], two.normals[v[on], u[on]], two.points[v[on], u[on]]
            near = np.abs(((q - target) * normal).sum(1)) < reach
            if np.count_nonzero(near) < 60:
                continue
            lever = (normal @ move)[near]
            top += float((lever * ((target - p) * normal).sum(1)[near]).sum())
            bottom += float((lever * lever).sum())
            used += 1
        if not bottom:
            return None
        factor = top / bottom
    return factor, used


def _widest(points: sfm.Points3D, centres: Mapping[int, F64]) -> F64:
    """Each point's widest angle between two of its rays, in degrees."""
    out = np.zeros(len(points))
    for index in range(len(points)):
        seen = [centres[i] for i in points.track_of(index)[:, 0].tolist() if i in centres]
        if len(seen) > 1:
            rays = np.array(seen) - points.xyz[index]
            rays /= np.linalg.norm(rays, axis=1)[:, None]
            out[index] = np.degrees(np.arccos(np.clip((rays @ rays.T).min(), -1, 1)))
    return out


def observed(
    points: sfm.Points3D, images: list[sfm.Image], cameras: Mapping[int, sfm.Camera], lidar: Lidar
) -> tuple[F64, npt.NDArray[np.int64], npt.NDArray[np.int64]]:
    """(photo depth, LiDAR depth) rows, with each row's point and image index."""
    point_of = np.repeat(np.arange(len(points)), np.diff(points.track_offsets))
    rows, which, whose = [], [], []
    for number, image in enumerate(images):
        stem = Path(image.name).stem
        if f"{stem}.depth" not in lidar:
            continue
        mine = np.unique(point_of[points.track[:, 0] == image.id])
        local = points.xyz[mine] @ image.rotation.T + np.asarray(image.tvec)
        mine, local = mine[local[:, 2] > 0.1], local[local[:, 2] > 0.1]
        camera = cameras[image.camera_id]
        depth = lidar[f"{stem}.depth"].astype(np.float32)
        good = fill_depth.trusted(depth, lidar[f"{stem}.confidence"])
        x, y = fill_depth._distort(camera, local[:, 0] / local[:, 2], local[:, 1] / local[:, 2])
        u = np.floor(x * depth.shape[1] / camera.width).astype(int)
        v = np.floor(y * depth.shape[0] / camera.height).astype(int)
        on = (u >= 0) & (v >= 0) & (u < depth.shape[1]) & (v < depth.shape[0])
        on[on] = good[v[on], u[on]]
        rows.append(np.stack([local[on, 2], depth[v[on], u[on]]], 1))
        which.append(mine[on])
        whose.append(np.full(np.count_nonzero(on), number))
    if not rows:
        return np.zeros((0, 2)), np.zeros(0, np.int64), np.zeros(0, np.int64)
    return np.concatenate(rows), np.concatenate(which), np.concatenate(whose)


def measure(poses: Path, lidar: Lidar) -> dict[str, Any]:
    """`factor` to grow the mesh by about `centre`, and the evidence for it."""
    model = sfm.read_model(poses)
    images = list(model.images)
    cameras = {c.id: c for c in model.cameras}
    centre = np.median(model.centres(), axis=0) if images else np.zeros(3)
    report: dict[str, Any] = {"factor": 1.0, "centre": centre.tolist(), "reason": None}
    views = [
        _view(i, cameras[i.camera_id], lidar)
        for i in images
        if f"{Path(i.name).stem}.depth" in lidar
    ]
    path = path_factor(views)
    if path is not None and path[1] >= MIN_PAIRS:
        report["path"], report["pairs"] = round(path[0], 4), path[1]
    points = sfm.read_points3d(poses / "points3D.bin")
    if len(points) == 0:
        # Cameras straight from the phone's tracking come without points.
        return {**report, "pointCount": 0, "reason": "too few matched points with LiDAR"}
    rows, which, whose = observed(points, images, cameras, lidar)
    wide = _widest(points, {i.id: i.centre for i in images})[which] >= MIN_ANGLE_DEG
    rows, whose = rows[wide], whose[wide]
    report["pointCount"] = len(rows)
    if len(rows) < MIN_POINTS:
        return {**report, "reason": "too few matched points with LiDAR"}
    ratio = rows[:, 1] / rows[:, 0]
    by_points = float(np.median(ratio))
    report["points"] = round(by_points, 4)
    half = whose < np.median(whose)
    if half.any() and not half.all():
        report["halves"] = [round(float(np.median(ratio[h])), 4) for h in (half, ~half)]
    if path is None or path[1] < MIN_PAIRS:
        return {**report, "reason": "the phone moved too little to check its path"}
    if abs(by_points - path[0]) > AGREE:
        both = (by_points, path[0])
        least = min(both, key=lambda f: abs(f - 1))
        same_way = (by_points - 1) * (path[0] - 1) > 0
        near = max(abs(f - 1) for f in both) <= MAX_CORRECTION
        return {
            **report,
            "factor": round(least, 5) if same_way and near else 1.0,
            "reason": "the two LiDAR comparisons disagree",
        }
    if abs(by_points - 1) > MAX_CORRECTION:
        return {**report, "reason": "more than 10% off"}
    return {**report, "factor": round(by_points, 5)}


def for_lidar_surface(report: dict[str, Any]) -> dict[str, Any]:
    """`measure`'s answer for a surface made of the LiDAR itself.

    Such a surface has the LiDAR's size whatever the photo points say. What it needs is the
    `path` factor, which lays one frame's LiDAR on the next; ignoring a 7% short path
    because the points disagreed doubled edges and tore holes in a real scan.
    """
    path = report.get("path")
    if path is None or abs(path - 1) > MAX_CORRECTION:
        return report
    return {**report, "factor": path, "reason": None}


def scale_obj(obj: Path, factor: float, centre: list[float]) -> None:
    """Grow the vertices of `obj` in place about `centre`."""
    middle = np.asarray(centre)
    target = obj.with_suffix(".scaled")
    with obj.open() as handle, target.open("w") as out:
        for line in handle:
            if line.startswith("v "):
                parts = line.split()
                xyz = middle + factor * (np.array(parts[1:4], dtype=np.float64) - middle)
                line = " ".join(["v", *(f"{v:.6f}" for v in xyz), *parts[4:]]) + "\n"
            out.write(line)
    target.replace(obj)


def summary(report: dict[str, Any]) -> str:
    return "true scale: " + json.dumps(report)
