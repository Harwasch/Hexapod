"""Rebuild only the focus area: the photos that see it, and a box around it for OpenMVS.

A focus build publishes one sphere, but used to pay for the whole room's surface and crop
the sphere out at the end. `photos` keeps the photos whose view holds part of the sphere,
by the phone's own LiDAR where a photo has it (a wall between the two then rules the photo
out), and `box` is the region of interest OpenMVS fuses, builds and textures.

Everything here is in the frame of the solved cameras: `mesh_lods.py` resizes the finished
mesh by the LiDAR, so the sphere people drew on the resized model is taken back first
(`unscaled`).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

import arkit_ingest
import sfm

F64 = npt.NDArray[np.float64]
#: Built beyond the sphere, as a share of its radius and at most this far, so the crop
#: never reaches the rough edge of the box.
BORDER, BORDER_MAX_M = 0.25, 0.5
#: LiDAR pixels skipped between samples, and the least confidence that counts as seen.
STRIDE = 4
SURE = 1


def unscaled(focus: arkit_ingest.Focus, size: Mapping[str, Any] | None) -> arkit_ingest.Focus:
    """The sphere before `true_scale.scale_obj(…, factor, centre)`."""
    if size is None or size["factor"] == 1:
        return focus
    middle, factor = np.asarray(size["centre"], np.float64), float(size["factor"])
    return middle + (focus[0] - middle) / factor, focus[1] / factor


def reach(focus: arkit_ingest.Focus) -> float:
    return focus[1] + min(BORDER * focus[1], BORDER_MAX_M)


def _in_view(centre: F64, radius: float, camera: sfm.Camera) -> bool:
    """Whether a sphere in camera space touches the camera's viewing pyramid."""
    x, y, z = centre
    if z + radius <= 0:
        return False
    p = dict(zip(camera.param_names, camera.params, strict=True))
    fx, fy = p.get("fx", p.get("f", 0.0)), p.get("fy", p.get("f", 0.0))
    sides = (
        (fx, x, p["cx"]),
        (-fx, x, camera.width - p["cx"]),
        (fy, y, p["cy"]),
        (-fy, y, camera.height - p["cy"]),
    )
    return all(f * at + edge * z >= -radius * np.hypot(f, edge) for f, at, edge in sides)


def _lidar_points(
    depth: npt.NDArray[Any], confidence: npt.NDArray[np.uint8], camera: sfm.Camera
) -> F64:
    """Camera-space points of a thinned LiDAR frame. The lens's curve is left out."""
    height, width = depth.shape
    p = dict(zip(camera.param_names, camera.params, strict=True))
    v, u = np.mgrid[0:height:STRIDE, 0:width:STRIDE]
    z = depth[::STRIDE, ::STRIDE].astype(np.float64)
    seen = (confidence[::STRIDE, ::STRIDE] >= SURE) & (z > 0)
    x = ((u + 0.5) * camera.width / width - p["cx"]) / p.get("fx", p.get("f", 0.0))
    y = ((v + 0.5) * camera.height / height - p["cy"]) / p.get("fy", p.get("f", 0.0))
    return np.stack([x * z, y * z, z], -1)[seen]


def photos(
    poses: Path,
    focus: arkit_ingest.Focus,
    lidar: Mapping[str, npt.NDArray[Any]],
    measured: float | None = None,
) -> tuple[list[str], list[str]]:
    """(names that see the sphere, the other registered names).

    `measured`: the solved cameras' size over the LiDAR's, where `true_scale` could tell.
    """
    cameras = {c.id: c for c in sfm._read_cameras(poses / "cameras.bin")}
    radius = reach(focus)
    near: list[str] = []
    rest: list[str] = []
    for image in sfm._read_images(poses / "images.bin"):
        camera = cameras[image.camera_id]
        centre = image.rotation @ focus[0] + np.asarray(image.tvec)
        seen = _in_view(centre, radius, camera)
        stem = Path(image.name).stem
        if seen and f"{stem}.depth" in lidar:
            points = _lidar_points(lidar[f"{stem}.depth"], lidar[f"{stem}.confidence"], camera)
            gap = np.linalg.norm(points * (measured or 1.0) - centre, axis=1)
            # A frame the LiDAR measured nothing in says nothing either way.
            seen = not len(gap) or bool(gap.min() <= radius)
        (near if seen else rest).append(image.name)
    return near, rest


def box(focus: arkit_ingest.Focus) -> str:
    """OpenMVS's `--import-roi-file`: rotation, centre, half sizes."""
    rows = [*np.eye(3), focus[0], np.full(3, reach(focus))]
    return "".join(" ".join(f"{v:.9g}" for v in row) + "\n" for row in rows)
