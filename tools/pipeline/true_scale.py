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

A phone that only turned on the spot is the exception. It leaves too little path for `path`
to measure, while its points still lie metres away. There `points` alone is the scale, if
both halves of the scan give it and the LiDAR surfaces lie better on each other with it.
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
import true_path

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
#: Cameras within a box of this diagonal (m) moved too little for `path`. Their points may
#: be further off, up to this, and each half of the scan must repeat them this closely.
SPOT_M, SPOT_CORRECTION, SPOT_AGREE = 1.0, 0.4, 0.03
#: Camera pairs whose LiDAR is compared: apart enough to feel the scale, near enough to
#: see the same surfaces.
NEAR_M, FAR_M, FACING = 0.15, 1.5, 0.7
PAIRS = 1500
#: Successive limits (m) on how far apart two LiDAR surfaces may be and still be matched.
REACH = (0.3, 0.2, 0.12, 0.08, 0.06, 0.06, 0.06)


@dataclass(frozen=True)
class View(true_path.Look):
    """One frame's LiDAR as camera-space points and unit normals, and its camera."""

    rotation: F64
    shift: F64

    @property
    def centre(self) -> F64:
        return np.asarray(-self.rotation.T @ self.shift)


def _view(image: sfm.Image, camera: sfm.Camera, lidar: Lidar) -> View:
    stem = Path(image.name).stem
    depth = lidar[f"{stem}.depth"]
    p = dict(zip(camera.param_names, camera.params, strict=True))
    size = np.array([depth.shape[1] / camera.width, depth.shape[0] / camera.height])
    focal = np.array([p.get("fx", p.get("f", 0.0)), p.get("fy", p.get("f", 0.0))]) * size
    seen = true_path.look(
        depth, lidar[f"{stem}.confidence"], focal, np.array([p["cx"], p["cy"]]) * size
    )
    return View(**vars(seen), rotation=image.rotation, shift=np.asarray(image.tvec))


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
    """`factor` to grow the mesh by about `centre`, and the evidence for it.

    `surfaces`: how well the frames' LiDAR lies on each other once grown by it."""
    model = sfm.read_model(poses)
    images = list(model.images)
    cameras = {c.id: c for c in model.cameras}
    views = [
        _view(i, cameras[i.camera_id], lidar)
        for i in images
        if f"{Path(i.name).stem}.depth" in lidar
    ]
    report = _measure(poses, model, views, lidar)
    if len(views) < 2:
        return report
    turns, centres = np.array([v.rotation for v in views]), np.array([v.centre for v in views])
    report["surfaces"] = true_path.surfaces(views, turns, report["factor"] * centres)
    if report["reason"] and _on_the_spot(report, centres):
        fit = true_path.surfaces(views, turns, report["points"] * centres)
        if fit["within2cm"] > report["surfaces"]["within2cm"]:
            report |= {"factor": report["points"], "reason": None, "surfaces": fit, "spot": True}
    return report


def _on_the_spot(report: dict[str, Any], centres: F64) -> bool:
    """Whether the matched points alone can say the scale of a scan that hardly moved."""
    points, halves = report.get("points"), report.get("halves")
    return (
        points is not None
        and halves is not None
        and points * float(np.linalg.norm(np.ptp(centres, axis=0))) < SPOT_M
        and abs(points - 1) <= SPOT_CORRECTION
        and abs(halves[0] - halves[1]) <= SPOT_AGREE
    )


def _measure(poses: Path, model: sfm.Model, views: list[View], lidar: Lidar) -> dict[str, Any]:
    images = list(model.images)
    cameras = {c.id: c for c in model.cameras}
    centre = np.median(model.centres(), axis=0) if images else np.zeros(3)
    report: dict[str, Any] = {"factor": 1.0, "centre": centre.tolist(), "reason": None}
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


#: A LiDAR reading is covered with the surface this close; samples of it lie `CELL_M` apart.
CELL_M = 0.05
#: LiDAR readings and surface samples that are looked at.
READINGS, SAMPLES = 200_000, 4_000_000


def covered(
    poses: Path,
    lidar: Lidar,
    vertices: npt.NDArray[Any],
    faces: npt.NDArray[Any],
    size: dict[str, Any] | None,
) -> float | None:
    """The share of the LiDAR's sure readings, seen from `poses`, that have surface within
    5 to 10 cm. A missing wall, a room of the wrong size and a room built twice all lower it.

    `vertices` are in the units of `poses`; both grow by the `factor` of `size`."""
    model = sfm.read_model(poses)
    cameras = {camera.id: camera for camera in model.cameras}
    factor, middle = (size["factor"], np.array(size["centre"])) if size else (1.0, np.zeros(3))
    seen = []
    for image in model.images:
        if f"{Path(image.name).stem}.depth" not in lidar:
            continue
        view = _view(image, cameras[image.camera_id], lidar)
        centre = middle + factor * (view.centre - middle)
        seen.append(view.points[view.good] @ view.rotation + centre)
    readings = np.concatenate(seen) if seen else np.zeros((0, 3))
    if len(readings) < 1000 or not len(faces):
        return None
    readings = readings[:: len(readings) // READINGS + 1]
    corners = (middle + factor * (np.asarray(vertices, np.float64) - middle))[faces]
    edges = corners[:, 1:] - corners[:, :1]
    area = np.linalg.norm(np.cross(edges[:, 0], edges[:, 1]), axis=1) / 2
    # Two samples a cell, or as many as fit; every face has at least one.
    wanted = 2 * area / CELL_M**2
    counts = np.ceil(wanted * min(1.0, SAMPLES / max(float(wanted.sum()), 1.0))).astype(np.int64)
    which = np.repeat(np.arange(len(faces)), np.maximum(counts, 1))
    u, v = np.random.default_rng(0).random((2, len(which)))
    u, v = np.where(u + v > 1, 1 - u, u), np.where(u + v > 1, 1 - v, v)
    samples = corners[which, 0] + u[:, None] * edges[which, 0] + v[:, None] * edges[which, 1]
    low = np.minimum(samples.min(0), readings.min(0)) - 2 * CELL_M
    span = np.ceil((np.maximum(samples.max(0), readings.max(0)) - low) / CELL_M).astype(int) + 3

    def cells(points: npt.NDArray[np.int64]) -> npt.NDArray[np.int64]:
        return np.asarray((points[:, 0] * span[1] + points[:, 1]) * span[2] + points[:, 2])

    filled = np.unique(cells(((samples - low) / CELL_M).astype(np.int64)))
    at = ((readings - low) / CELL_M).astype(np.int64)
    found = np.zeros(len(at), bool)
    for step in np.ndindex(3, 3, 3):
        key = cells(at + np.array(step) - 1)
        found |= filled[np.minimum(np.searchsorted(filled, key), len(filled) - 1)] == key
    return round(float(found.mean()), 4)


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
