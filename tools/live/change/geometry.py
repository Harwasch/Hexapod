"""CPU box tile renderer shared by the baseline and the test cameras."""

from dataclasses import dataclass
from math import cos, sin

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from protocol import Packet

# x right, y up, z toward the open wall
FACES = np.array(
    [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]
)
TRIANGLES = tuple(int(i) for i in FACES[:, [0, 1, 2, 0, 2, 3]].flat)
CORNERS = np.array([[x, y, z] for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)])


@dataclass(frozen=True)
class Box:
    name: str
    center: tuple[float, float, float]
    size: tuple[float, float, float]
    color: int
    yaw: float = 0

    def vertices(self) -> np.ndarray:
        c, s = cos(self.yaw), sin(self.yaw)
        return (CORNERS * self.size) @ np.array([[c, 0, -s], [0, 1, 0], [s, 0, c]]) + self.center

    def mesh(self, index: int, ms: int, kind: str) -> Packet:
        return Packet(kind, ms, tuple(self.vertices().ravel()), index, self.color, TRIANGLES)


def render(
    boxes: list[Box],
    pose: tuple[float, ...],
    height: int,
    *,
    intrinsics: tuple[float, ...] | None = None,
    ids: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Back-to-front clipped faces. Evaluate their plane equations at depth pixel centres."""
    w = height * 16 // 9
    fx, fy, cx, cy = intrinsics or (w * 0.72, w * 0.72, w / 2, height / 2)
    rgb = np.empty((height, w, 3), np.uint8)
    cv2.rectangle(rgb, (0, 0), (w - 1, height - 1), (32, 42, 58), cv2.FILLED)
    labels = np.zeros((60, 80), np.int32)
    vertices = np.array([b.vertices() for b in boxes])
    cam = (vertices - pose[:3]) @ Rotation.from_quat(pose[3:]).as_matrix() * [1, -1, -1]
    faces = cam[:, FACES].reshape(-1, 4, 3)
    normals = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
    distances = (normals * faces[:, 0]).sum(axis=1)
    visible = (distances < 0) & (faces[:, :, 2].max(axis=1) > 0.05)
    projected = faces[:, :, :2] / np.maximum(0.001, faces[:, :, 2:]) * [fx, fy] + [cx, cy]
    visible &= ((projected.max(axis=1) > 0) & (projected.min(axis=1) < [w, height])).all(axis=1)
    order = faces[:, :, 2].mean(axis=1)
    bias = {"wall": 22, "floor": 20, "rug": 18}
    order += np.repeat([bias.get(b.name, 0) for b in boxes], 6)
    for i in order.argsort()[::-1]:
        if not visible[i]:
            continue
        poly = projected[i]
        if faces[i, :, 2].min() < 0.05:
            clipped = []
            for j, b in enumerate(faces[i]):
                a = faces[i, j - 1]
                if (a[2] < 0.05) != (b[2] < 0.05):
                    clipped.append(a + (b - a) * (0.05 - a[2]) / (b[2] - a[2]))
                if b[2] >= 0.05:
                    clipped.append(b)
            points = np.array(clipped)
            poly = points[:, :2] / points[:, 2:] * [fx, fy] + [cx, cy]
        c = boxes[i // 6].color
        shade = (0.69, 0.84, 0.55, 1, 0.67, 0.9)[i % 6]
        color = tuple(int(((c >> s) & 255) * shade) for s in (16, 8, 0))
        if ids is not None:
            cv2.fillConvexPoly(ids, np.rint(poly).astype(np.int32), int(i // 6 + 1))
        cv2.fillConvexPoly(rgb, np.rint(poly).astype(np.int32), color)
        cv2.fillConvexPoly(
            labels, np.rint(poly * [80 / w, 60 / height]).astype(np.int32), int(i + 1)
        )
    y, x = np.indices((60, 80))
    rays = np.stack(
        [
            ((x + 0.5) * w / 80 - cx) / fx,
            ((y + 0.5) * height / 60 - cy) / fy,
            np.ones_like(x),
        ],
        -1,
    )
    den = (normals[labels - 1] * rays).sum(axis=-1)
    mm = np.divide(
        1000 * distances[labels - 1], den, out=np.zeros_like(den), where=(labels > 0) & (den != 0)
    )
    return rgb, np.clip(mm, 0, 65535).astype("<u2")
