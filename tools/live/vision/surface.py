"""Score photo or TSDF surface vertices against a fixed LiDAR reference."""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial import cKDTree  # type: ignore[import-untyped]

from buildup.geometry import Frame
from vision.track import pose7


def clockwise(camera: np.ndarray) -> np.ndarray:
    """The image's new right is the old up and new up is the old left."""
    return camera @ np.array([[0, -1, 0, 0], [1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])


def rotated_lens(k: list[float]) -> list[float]:
    fx, fy, cx, cy = k
    return [fy, fx, 1 - cy, cx]


def crop_margin(width: int, height: int) -> int:
    """Round both sides of the centred 9:16 field to native pixel boundaries."""
    # On a half-pixel tie keep both boundary centres (the RGB crop rounds out).
    margin = int(np.ceil((width - height * 9 / 16) / 2 - 0.5))
    if margin < 0 or 2 * margin >= width:
        raise ValueError("Expected a frame wide enough for a 9:16 centre crop")
    return margin


def upright_crop(image: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    left = crop_margin(w, h)
    return image[:, left : w - left]


def cropped_lens(k: list[float], width: int, height: int) -> list[float]:
    """Preserve pixel focal lengths and move the principal point with the crop."""
    left = crop_margin(width, height)
    cols = width - 2 * left
    fx, fy, cx, cy = k
    return [fx * width / cols, fy, (cx * width - left) / cols, cy]


def browser_lens(width: int, height: int) -> np.ndarray:
    """Plain browser's 66 degree default in capture/session.ts. Never feed it truth."""
    focal = max(width, height) / 2 / np.tan(np.deg2rad(33))
    return np.array([focal / width, focal / height, 0.5, 0.5])


def samples(frame: Frame, mesh: bool) -> np.ndarray:
    """Vertices incident to at least one triangle drawn by scene/layers/patch.ts."""
    z = frame.depth.astype(float) / 1000
    h, w = z.shape
    valid = (z >= 0.15) & (z <= 10)
    if mesh:
        a = np.arange(w * h).reshape(h, w)[:-1, :-1].reshape(-1, 1)
        faces = np.vstack([a + [0, w, 1], a + [1, w, w + 1]])
        d = z.ravel()[faces]
        good = valid.ravel()[faces].all(1) & (np.ptp(d, axis=1) < 0.08 * d.min(1))
        valid.fill(False)
        valid.ravel()[faces[good]] = True
    y, x = np.nonzero(valid)
    uv = np.column_stack(((x + 0.5) / w, (y + 0.5) / h))
    rays = (uv - frame.k[2:]) / frame.k[:2]
    local = np.column_stack((rays, np.ones(len(x)))) * z[y, x, None]
    xyz = local @ frame.world_to_camera()[:3, :3] + frame.pose[:3]
    if not mesh:
        return xyz
    rgb = frame.rgb[
        (uv[:, 1] * frame.rgb.shape[0]).astype(int), (uv[:, 0] * frame.rgb.shape[1]).astype(int)
    ]
    return np.column_stack((xyz, rgb))


def voxels(points: np.ndarray) -> np.ndarray:
    """Give repeated views of a surface one vote per 2 cm cube."""
    keys = np.floor(points[:, :3] / 0.02).astype("<i4").view("V12").ravel()
    return points[np.unique(keys, return_index=True)[1]]


def reference(
    folder: Path, truth: dict[int, np.ndarray], portrait: bool, upright: bool = False
) -> np.ndarray:
    k = json.loads((folder / "lens.json").read_text())["k"]
    if portrait:
        k = rotated_lens(k)
    clouds = []
    last = -1000
    for stamp in sorted(truth):
        if stamp - last < 1000:
            continue
        path = folder / f"{stamp}.depth.png"
        if not path.exists():
            continue
        d = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if d is None:
            raise ValueError(f"Missing depth at {stamp}")
        if portrait:
            d = np.rot90(d, -1)
        lens = k
        if upright:
            lens = cropped_lens(k, d.shape[1], d.shape[0])
            d = upright_crop(d)
        frame = Frame("lidar", stamp, np.array(pose7(truth[stamp])), np.array(lens), d, np.empty(0))
        clouds.append(samples(frame, False))
        last = stamp
    return voxels(np.concatenate(clouds))


def render(points: np.ndarray, ref: np.ndarray, path: Path) -> None:
    """Orthographic RGB vertex splats, near wins. Same bounds for every run."""
    lo, hi = np.percentile(ref, [0.5, 99.5], axis=0)
    center = (lo + hi) / 2
    scale = 920 / np.linalg.norm(hi - lo)
    for i, direction in enumerate(([0.35, 1, 0.2], [-0.8, 0.45, 1])):
        z = np.asarray(direction) / np.linalg.norm(direction)
        x = np.cross([0, 1, 0], z)
        x /= np.linalg.norm(x)
        y = np.cross(z, x)
        projected = (points[:, :3] - center) @ np.array([x, -y, z]).T
        pixels = (projected[:, :2] * scale + 480).round().astype(int)
        image = np.full((960, 960, 3), [29, 24, 21], np.uint8)
        colors = points[:, 5:2:-1].astype(np.uint8)
        order = np.argsort(projected[:, 2])
        for j in order:
            cv2.circle(image, tuple(pixels[j]), 2, colors[j].tolist(), -1)
        cv2.imwrite(str(path / f"view{i + 1}.jpg"), image)


def height_colors(points: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """Give each untextured TSDF vertex an RGB color using fixed LiDAR bounds."""
    lo, hi = np.percentile(ref[:, 1], [1, 99])
    height = np.clip((points[:, 1] - lo) / max(hi - lo, 1e-6), 0, 1)
    image = (height * 255).astype(np.uint8).reshape(-1, 1)
    return cv2.applyColorMap(image, cv2.COLORMAP_VIRIDIS).reshape(-1, 3)[:, ::-1]


def distances(points: np.ndarray, ref: np.ndarray) -> dict[str, float]:
    d = cKDTree(ref).query(points)[0]
    back = cKDTree(points).query(ref)[0]
    return {
        "p50_cm": round(float(np.median(d)) * 100, 2),
        "p90_cm": round(float(np.percentile(d, 90)) * 100, 2),
        "covered_pct": round(float(np.mean(back <= 0.10)) * 100, 2),
    }


def surface(
    folder: Path,
    truth: dict[int, np.ndarray],
    poses: dict[int, np.ndarray],
    frames: list[Frame],
    portrait: bool,
    path: Path,
    mesh: np.ndarray | None = None,
    upright: bool = False,
) -> dict[str, object]:
    """Remove only the free yaw and origin using matched camera poses, never ICP."""
    shared = sorted(truth.keys() & poses.keys())
    rotations = np.stack([truth[t][:3, :3] @ poses[t][:3, :3].T for t in shared])
    avg = rotations.mean(0)
    yaw = np.arctan2(avg[0, 2] - avg[2, 0], avg[0, 0] + avg[2, 2])
    c, s = np.cos(yaw), np.sin(yaw)
    rot = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    offset = np.mean([truth[t][:3, 3] - rot @ poses[t][:3, 3] for t in shared], axis=0)
    if mesh is None:
        points = np.concatenate([samples(f, True) for f in frames])
    else:
        points = np.column_stack((mesh, np.zeros_like(mesh)))
    points[:, :3] = points[:, :3] @ rot.T + offset
    points = voxels(points)
    ref = reference(folder, truth, portrait, upright)
    if mesh is not None:
        points[:, 3:] = height_colors(points, ref)
    path.mkdir(parents=True, exist_ok=True)
    render(points, ref, path)
    return {
        **distances(points[:, :3], ref),
        "patches": len(frames),
        "voxels": len(points),
        "tilt_deg": round(
            float(np.degrees(np.median(np.arccos(np.clip(rotations[:, 1, 1], -1, 1))))), 2
        ),
    }
