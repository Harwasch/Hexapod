"""Calibrated observation, cached expected view and residual in the same pixel frame."""

from dataclasses import dataclass

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from change.geometry import render
from change.tiles import Tiles


@dataclass(frozen=True)
class Camera:
    pose: tuple[float, ...]
    intrinsics: tuple[float, ...]

    def ray(self, u: float, v: float) -> np.ndarray:
        fx, fy, cx, cy = self.intrinsics
        return Rotation.from_quat(self.pose[3:]).apply([(u - cx) / fx, (cy - v) / fy, -1])

    def project(self, xyz: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        fx, fy, cx, cy = self.intrinsics
        x, y, z = ((xyz - self.pose[:3]) @ Rotation.from_quat(self.pose[3:]).as_matrix()).T
        d = np.maximum(0.001, -z)
        return np.rint(cx + fx * x / d).astype(int), np.rint(cy - fy * y / d).astype(int), -z


@dataclass
class Frame:
    sensor: str
    ms: int
    camera: Camera
    rgb: np.ndarray
    depth: np.ndarray | None = None

    @property
    def ref(self) -> str:
        return f"{self.sensor}:{self.ms}"


@dataclass
class View:
    frame: Frame
    ids: np.ndarray
    changed: np.ndarray
    nearer: np.ndarray
    movers: np.ndarray


class Renderer:
    def __init__(self, tiles: Tiles):
        self.tiles = tiles
        self.cache: dict[str, tuple[tuple, np.ndarray, np.ndarray, np.ndarray]] = {}

    def compare(self, frame: Frame) -> View:
        h, w = frame.rgb.shape[:2]
        key = (frame.camera, h, self.tiles.generation)
        cached = self.cache.get(frame.sensor)
        if not cached or cached[0] != key:
            ids = np.zeros((h, w), np.int32)
            rgb, depth = render(
                self.tiles.boxes, frame.camera.pose, h, intrinsics=frame.camera.intrinsics, ids=ids
            )
            cached = (key, rgb, depth, ids)
            self.cache[frame.sensor] = cached
        _, expected, mm, ids = cached
        # Remove a global exposure shift before comparing colour and local contrast.
        residual = frame.rgb.astype(np.int16) - expected
        residual -= np.median(residual[::8, ::8], axis=(0, 1)).astype(np.int16)
        gray = cv2.cvtColor(residual.astype(np.float32), cv2.COLOR_RGB2GRAY)
        contrast = abs(gray - cv2.blur(gray, (9, 9)))
        mask = (abs(residual).max(2) > 38) | (contrast > 30)
        nearer = np.zeros_like(mask)
        if frame.depth is not None:
            z = cv2.resize(frame.depth, (80, 60), interpolation=cv2.INTER_NEAREST)
            valid = (z > 0) & (mm > 0)

            def expand(raw: np.ndarray) -> np.ndarray:
                return cv2.resize(raw.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST) > 0

            dz = z.astype(np.int32) - mm
            nearer = expand(valid & (dz < -130))
            mask |= expand(valid & (abs(dz) > 130))
        kernel = np.ones((3, 3), np.uint8)
        mask = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, kernel)
        return View(frame, ids, mask.astype(bool), nearer, np.zeros_like(mask, dtype=np.uint8))
