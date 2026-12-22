"""Simulated measurements. Geometry consumers only receive the reported pose and returns."""

from math import sin

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from buildup.geometry import Frame, grid
from protocol import Packet

LENS = np.array([0.72, 1.28, 0.5, 0.5])


def reported(pose: tuple[float, ...], metres: float) -> tuple[float, ...]:
    # Correlated drift along the walk and a partial map correction every 4 m.
    segment = metres % 4
    offset = np.array([0.003 * segment, 0.002 * sin(metres), -0.002 * segment])
    turn = Rotation.from_rotvec([0, segment * 0.00045, 0]) * Rotation.from_quat(pose[3:])
    return (*np.add(pose[:3], offset).tolist(), *turn.as_quat().tolist())


def returns(
    mm: np.ndarray, rgb: np.ndarray, rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray]:
    z = mm.astype(np.float32)
    gray = cv2.cvtColor(cv2.resize(rgb, mm.shape[::-1]), cv2.COLOR_RGB2GRAY)
    low = cv2.erode(z, np.ones((3, 3), np.uint8))
    high = cv2.dilate(z, np.ones((3, 3), np.uint8))
    span = high - low
    edge = span > np.maximum(100, 0.08 * z)
    grazing = np.minimum(1, span / np.maximum(1, 0.08 * z))
    sigma = 6 + 0.5 * (z * 0.001) ** 2 + 7 * grazing
    noisy = z + rng.standard_normal(z.shape) * sigma
    mixed = edge & (rng.random(z.shape) < 0.13)
    noisy[mixed] = low[mixed] + span[mixed] * rng.uniform(0.1, 0.9, mixed.sum())
    # Dark, specular and thin silhouettes lose more returns.
    risk = 0.006 + 0.18 * (gray < 65) + 0.12 * (gray > 215) + 0.14 * edge
    holes = (rng.random(z.shape) < risk) | (z < 150) | (z > 6500)
    confidence = np.where(holes | mixed, 0, np.where(edge | (sigma > 19), 1, 2)).astype(np.uint8)
    return np.where(holes, 0, np.clip(noisy, 0, 65535)).astype(np.uint16), confidence


class Chunks:
    """Fuse observations in metre cells, with at most 320 independent faces per packet."""

    def __init__(self) -> None:
        self.cells: dict[int, np.ndarray] = {}
        self.sent: set[int] = set()
        self.cursor = 0

    def integrate(self, frame: Frame, confidence: np.ndarray) -> None:
        xyz, _, faces = grid(frame)
        faces = faces[confidence.ravel()[faces].min(1) > 0]
        triangles = xyz[faces]
        centers = triangles.mean(1)
        keys = (np.floor(centers).astype(int) + 512) @ [1, 1024, 1048576]
        order = keys.argsort()
        ids, starts = np.unique(keys[order], return_index=True)
        for key, indices in zip(ids, np.split(order, starts[1:]), strict=True):
            fresh = triangles[indices]
            if key in self.cells:
                fresh = np.concatenate([fresh, self.cells[key]])
            # Replace older faces in revisited 6 cm bins. Retain unseen coverage.
            _, ix = np.unique(np.floor(fresh.mean(1) / 0.06), axis=0, return_index=True)
            if len(ix) > 320:
                ix = ix[np.linspace(0, len(ix) - 1, 320, dtype=int)]
            self.cells[int(key)] = fresh[ix]

    def packet(self, key: int, stamp: int) -> Packet:
        faces = self.cells[key]
        kind = "update" if key in self.sent else "add"
        self.sent.add(key)
        vertices, indices = np.unique(faces.reshape(-1, 3), axis=0, return_inverse=True)
        return Packet(
            kind, stamp, tuple(vertices.ravel().tolist()), key, 0, tuple(indices.ravel().tolist())
        )

    def next(self, stamp: int) -> Packet | None:
        if not self.cells:
            return None
        keys = list(self.cells)
        key = keys[self.cursor % len(keys)]
        self.cursor += 1
        return self.packet(key, stamp)
