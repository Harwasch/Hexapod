"""Metric geometry in v1 scene coordinates. Images are RGB, depths are axial mm."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from protocol import Packet

cv2.setNumThreads(1)
CORNERS = np.array([[x, y, z] for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)])
FACES = np.array(
    [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]
)


def rgb(color: int) -> np.ndarray:
    return np.array([color >> 16, color >> 8 & 255, color & 255], float)


def packed(color: np.ndarray) -> int:
    return int(np.clip(color, 0, 255).round() @ [65536, 256, 1])


@dataclass
class Frame:
    ref: str
    pose: tuple[float, ...]
    k: tuple[float, ...]
    image: np.ndarray
    depth: np.ndarray | None = None
    simulated: bool = False
    created_at: str = ""
    #: SHA-256 of the API's stored keyframe bytes (`held_split.HEADER`), which decides
    #: the held-out side. None only for frames that never came from the API.
    stored_digest: bytes | None = None

    @property
    def rotation(self) -> np.ndarray:
        return Rotation.from_quat(self.pose[3:]).as_matrix() * [1, -1, -1]

    def project(self, vertices: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        local = (vertices - self.pose[:3]) @ self.rotation
        return local[..., :2] / np.maximum(local[..., 2:], 0.001) * self.k[:2] + self.k[2:], local[
            ..., 2
        ]

    def rays(self, xy: np.ndarray) -> np.ndarray:
        uv = (xy - self.k[2:]) / self.k[:2]
        return np.column_stack([uv, np.ones(len(uv))]) @ self.rotation.T

    def points(self) -> np.ndarray:
        if self.depth is None:
            return np.empty((0, 3))
        y, x = np.nonzero(self.depth)
        xy = (np.column_stack([x, y]) + 0.5) * np.divide(
            self.image.shape[1::-1], self.depth.shape[::-1]
        )
        return self.rays(xy) * (self.depth[y, x, None] / 1000) + self.pose[:3]


@dataclass
class Part:
    center: np.ndarray
    size: np.ndarray
    rotation: np.ndarray
    color: int

    @property
    def vertices(self) -> np.ndarray:
        return (CORNERS * self.size) @ self.rotation.T + self.center

    def faces(self) -> list[np.ndarray]:
        return list(self.vertices[FACES])

    @property
    def pose(self) -> list[float]:
        return [*self.center.tolist(), *Rotation.from_matrix(self.rotation).as_quat().tolist()]

    def data(self) -> dict[str, Any]:
        return {"pose": self.pose, "size": self.size.tolist(), "color": self.color}

    @classmethod
    def load(cls, data: dict[str, Any]) -> Part:
        pose = data["pose"]
        return cls(
            np.array(pose[:3]),
            np.array(data["size"]),
            Rotation.from_quat(pose[3:]).as_matrix(),
            data["color"],
        )


def fit(points: np.ndarray, color: int) -> Part:
    """Minimum horizontal rectangle, with its long side along local X."""
    _, (w, d), angle = cv2.minAreaRect(points[:, [0, 2]].astype("f"))
    yaw = -angle - (90 if d > w else 0)
    basis = Rotation.from_euler("y", (yaw + 90) % 180 - 90, degrees=True).as_matrix()
    local = points @ basis
    return Part(
        (local.min(0) + local.max(0)) / 2 @ basis.T,
        np.maximum(np.ptp(local, 0), 0.01),
        basis,
        color,
    )


def sample(mesh: list[Packet], frames: list[Frame]) -> np.ndarray:
    """Area-weighted samples avoid bias towards tessellated furniture."""
    triangles = [
        np.array(p.values).reshape(-1, 3)[np.array(p.indices).reshape(-1, 3)]
        for p in mesh
        if p.indices
    ]
    cloud = [f.points() for f in frames]
    rng = np.random.default_rng(23)
    if triangles:
        faces = np.concatenate(triangles)
        a, b, c = faces.transpose(1, 0, 2)
        weights = np.linalg.norm(np.cross(b - a, c - a), axis=1)
        if weights.sum():
            picked = faces[rng.choice(len(faces), 16000, p=weights / weights.sum())]
            cloud.append((rng.dirichlet([1, 1, 1], len(picked))[:, :, None] * picked).sum(1))
    return np.concatenate(cloud) if cloud else np.empty((0, 3))
