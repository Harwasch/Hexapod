"""Bounded RGB-D keyframe selection and scene-space SPZ construction."""

from __future__ import annotations

import math
import struct
import sys
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

# Same repository packer as the training console. No CUDA or trainer imports.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "captures"))
import splat_tiles  # type: ignore[import-not-found]

# Readers find this JPEG comment in keyframes whose pixels are sensor-oriented
# full-range colour. Older video keyframes lack it (see `apps/api` keyframes.py).
SENSOR_MARK = b"T2KF sensor full-range"


def inverted(width: int, height: int, k: np.ndarray) -> bool:
    """The image is turned 90 degrees from the camera its intrinsics describe.

    `k` is normalized, so square pixels give width / height = fy / fx. Only a
    clearly non-square camera can tell portrait from landscape.
    """
    expected = math.log(k[1] / k[0])
    actual = math.log(width / height)
    return abs(expected) > 0.15 and abs(actual + expected) < abs(actual - expected)


def upright(pose: np.ndarray, turned: bool) -> int:
    """The phone's clockwise video rotation (`PreviewRotation.degrees`) from gravity.

    `turned` (the image is portrait against landscape intrinsics) leaves only
    90 or 270, chosen by the sign of world up along the image's +X. Otherwise
    0 or 180. Ties keep the phone's defaults.
    """
    m = Rotation.from_quat(pose[3:]).as_matrix()
    up_x, up_y = m[1, 0], m[1, 1]
    if turned:
        return 270 if up_x > 0 else 90
    return 180 if up_y < -abs(up_x) else 0


def to_sensor(
    rgb: np.ndarray, k: np.ndarray, pose: np.ndarray, degrees: int | None = None
) -> np.ndarray:
    """Undo a clockwise display rotation so pixels match `k` and the depth grid again.

    `degrees` is the rotation applied to these pixels, when known. One that
    disagrees with the image's shape is ignored in favour of the pose.
    """
    h, w = rgb.shape[:2]
    turned = inverted(w, h, k)
    # A square sensor provides no aspect evidence against an explicit turn.
    directional = abs(math.log(k[1] / k[0])) > 0.15 and w != h
    if degrees not in (0, 90, 180, 270) or (directional and (degrees % 180 == 90) != turned):
        degrees = upright(pose, turned)
    # np.rot90 turns counter-clockwise, undoing a clockwise turn.
    return np.ascontiguousarray(np.rot90(rgb, degrees // 90)) if degrees else rgb


def full_range_rgb(y: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    """BT.601 full-range YCbCr (ARKit's 420f) to RGB. Chroma planes at half size."""
    h, w = y.shape
    cb = cv2.resize(u, (w, h), interpolation=cv2.INTER_LINEAR)
    cr = cv2.resize(v, (w, h), interpolation=cv2.INTER_LINEAR)
    return cv2.cvtColor(np.dstack((y, cr, cb)), cv2.COLOR_YCrCb2RGB)


#: What a browser's encoder made of its canvas (the notice's `color`): Kr, Kb, video range.
COLORS = {"bt709-full": (0.2126, 0.0722, False), "bt601-video": (0.299, 0.114, True)}


def decoded_rgb(planes: tuple[np.ndarray, np.ndarray, np.ndarray], color: str) -> np.ndarray:
    """I420 planes to RGB by the matrix and range the sender's notice names. LiveKit's own
    conversion always assumes video-range BT.601, which is wrong for Chromium."""
    kr, kb, video = COLORS[color]
    y, u, v = planes
    size = (y.shape[1], y.shape[0])
    luma = y.astype(np.float32)
    cb = cv2.resize(u, size, interpolation=cv2.INTER_LINEAR).astype(np.float32) - 128
    cr = cv2.resize(v, size, interpolation=cv2.INTER_LINEAR).astype(np.float32) - 128
    if video:
        luma, cb, cr = (luma - 16) * (255 / 219), cb * (255 / 224), cr * (255 / 224)
    r = luma + 2 * (1 - kr) * cr
    b = luma + 2 * (1 - kb) * cb
    g = (luma - kr * r - kb * b) / (1 - kr - kb)
    return np.clip(np.dstack((r, g, b)).round(), 0, 255).astype(np.uint8)


def mark(jpeg: bytes) -> bytes:
    """Insert the sensor comment right after SOI. Decoders skip COM segments."""
    segment = b"\xff\xfe" + struct.pack(">H", len(SENSOR_MARK) + 2) + SENSOR_MARK
    return jpeg[:2] + segment + jpeg[2:]


@dataclass
class Frame:
    sensor: str
    ms: int
    pose: np.ndarray
    k: np.ndarray
    depth: np.ndarray
    rgb: np.ndarray
    # Server-clock ms when the worker received the frame, 0 if unknown.
    received: int = 0
    estimated: bool = False

    @property
    def id(self) -> str:
        return f"kf:{self.sensor}:{self.ms}"

    def patch(self) -> bytes:
        h, w = self.depth.shape
        if inverted(self.rgb.shape[1], self.rgb.shape[0], self.k):
            raise ValueError("Keyframe image is turned from its intrinsics")
        header = struct.pack("<4sHH4f", b"T2KF", w, h, *self.k)
        ok, jpg = cv2.imencode(
            ".jpg", cv2.cvtColor(self.rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 88]
        )
        if not ok:
            raise ValueError("JPEG encoding failed")
        return header + self.depth.astype("<u2").tobytes() + mark(jpg.tobytes())

    def world_to_camera(self) -> np.ndarray:
        # ARKit right/up/back to gsplat right/down/forward.
        view = np.eye(4)
        view[:3, :3] = np.diag([1, -1, -1]) @ Rotation.from_quat(self.pose[3:]).as_matrix().T
        view[:3, 3] = -view[:3, :3] @ self.pose[:3]
        return view

    def samples(self) -> np.ndarray:
        h, w = self.depth.shape
        z = self.depth.astype(float) * 0.001
        y, x = np.nonzero((z >= 0.15) & (z <= 10))
        d = z[y, x]
        fx, fy, cx, cy = self.k
        u, v = (x + 0.5) / w, (y + 0.5) / h
        local = np.column_stack(((u - cx) * d / fx, (cy - v) * d / fy, -d))
        centres = Rotation.from_quat(self.pose[3:]).apply(local) + self.pose[:3]
        # Each ray takes the 3 x 3 mean at its centre, not one pixel: video noise
        # and codec blocks otherwise speckle a splat. A mean over the whole
        # footprint bled colour across edges (worse p90 on held-out sim frames).
        image = cv2.blur(self.rgb, (3, 3))
        colors = image[(v * image.shape[0]).astype(int), (u * image.shape[1]).astype(int)] / 255.0
        footprint = d / min(w * fx, h * fy)
        # V1 depth has no confidence plane. Use support from the four adjacent rays.
        neighbours = np.pad(z, 1)
        support = sum(
            (np.abs(neighbours[y + j, x + i] - d) < 2 * footprint).astype(float)
            for i, j in ((1, 0), (0, 1), (1, 2), (2, 1))
        )
        confidence = (1 + support) / 5
        return np.column_stack((centres, colors, footprint, confidence))


class Selector:
    """A scan may revisit the same patch many times. Keep a bounded pose history."""

    def __init__(self) -> None:
        self.poses: deque[np.ndarray] = deque(maxlen=512)
        self.last = -1000

    def candidate(self, ms: int, pose: np.ndarray) -> bool:
        if ms - self.last < 350:
            return False
        # q and -q are the same camera. Require 18 cm translation or 8° rotation.
        if self.poses:
            prev = np.array(self.poses)
            close = np.linalg.norm(prev[:, :3] - pose[:3], axis=1) < 0.18
            aligned = np.abs(prev[:, 3:] @ pose[3:]) > math.cos(math.radians(4))
            if (close & aligned).any():
                return False
        return True

    def accept(self, frame: Frame) -> bool:
        gray = cv2.cvtColor(frame.rgb, cv2.COLOR_RGB2GRAY)
        if cv2.Laplacian(gray, cv2.CV_32F).var() < 12:
            return False
        self.last = frame.ms
        self.poses.append(frame.pose)
        return True


@dataclass
class Cloud:
    means: np.ndarray
    rgb: np.ndarray
    scales: np.ndarray
    opacity: np.ndarray

    def spz(self) -> bytes:
        if not all(np.isfinite(a).all() for a in vars(self).values()):
            raise ValueError("Non-finite preview")
        return splat_tiles.pack_spz(
            self.means,
            (self.rgb - 0.5) / splat_tiles.SH_C0,
            np.log(self.opacity / (1 - self.opacity)),
            np.log(self.scales),
            np.tile([0, 0, 0, 1], (len(self.means), 1)),
        )


CELL = 0.04  # metres


def fit(samples: list[np.ndarray]) -> Cloud:
    """Two robust least-squares sweeps in 4 cm cells. No global scene re-fit."""
    rows = np.concatenate(samples)
    _, ids = np.unique(np.floor(rows[:, :3] / CELL), axis=0, return_inverse=True)
    ids = ids.reshape(-1)
    weight = rows[:, 7]
    for _ in range(2):
        total = np.bincount(ids, weight)
        estimate = np.column_stack([np.bincount(ids, weight * col) / total for col in rows.T])
        residual = rows[:, :6] - estimate[ids, :6]
        # Robustify mixed depth edges and colour occlusions independently of cell occupancy.
        error = ((residual / [0.02, 0.02, 0.02, 0.12, 0.12, 0.12]) ** 2).sum(axis=1)
        weight = rows[:, 7] / (1 + error)
    # One splat per cell: never narrower than the cell, or a surface becomes a dot grid.
    size = np.clip(0.58 * np.maximum(estimate[:, 6:7], CELL), 0.006, 0.08)
    return Cloud(
        estimate[:, :3], estimate[:, 3:6], np.repeat(size, 3, axis=1), 0.22 + 0.7 * estimate[:, 7]
    )


def supported_depth(mm: np.ndarray) -> np.ndarray:
    """Require adjacent rays on the same surface. Never fill across a silhouette."""
    z = mm.astype(np.float32)
    valid = (z >= 150) & (z <= 10000)
    if min(z.shape) >= 3:
        padded = np.pad(z, 1, mode="edge")
        neighbours = np.lib.stride_tricks.sliding_window_view(padded, (3, 3))
        delta = abs(neighbours - z[..., None, None])
        local = delta < np.maximum(45, z * 0.045)[..., None, None]
        # Require support on opposing sides to reject mixed foreground/background returns.
        valid &= (local.sum((2, 3)) >= 5) & (
            (local[:, :, 0, 1] & local[:, :, 2, 1]) | (local[:, :, 1, 0] & local[:, :, 1, 2])
        )
        valid &= ~((neighbours > 0) & (delta > np.maximum(100, 0.09 * z)[..., None, None])).any(
            (2, 3)
        )
    return np.where(valid, mm, 0)


def grid(frame: Frame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Shared RGB-D mesh for registration and spatial updates."""
    h, w = frame.depth.shape
    y, x = np.indices((h, w))
    uv = np.column_stack(((x.ravel() + 0.5) / w, (y.ravel() + 0.5) / h))
    z = frame.depth.ravel() * 0.001
    rays = (uv - frame.k[2:]) / frame.k[:2]
    xyz = np.column_stack((rays, np.ones(len(z)))) * z[:, None]
    view = frame.world_to_camera()
    xyz = xyz @ view[:3, :3] + frame.pose[:3]
    a = np.arange(w * h).reshape(h, w)[:-1, :-1].ravel()[:, None]
    faces = np.vstack([a + [0, w, 1], a + [1, w, w + 1]])
    depths = z[faces]
    return xyz, uv, faces[(depths.min(1) > 0.15) & (np.ptp(depths, axis=1) < 0.065 * depths.min(1))]
