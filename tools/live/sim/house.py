"""Walks around a textured house: sides that never overlap, a late revisit, a corner bridge.

Each walk has its own gravity-aligned tracking origin at its first camera with an arbitrary
yaw, the way ARKit (worldAlignment = .gravity) starts every session. The place frame is the
world frame of the founding front walk, so every walk's truth is its tracking-to-world pose.

`lookalike` renders the same house shape with other surface textures: same footprint, same
GPS cell, nothing in common to see. It must never merge.
"""

from __future__ import annotations

import base64
from functools import cache

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from buildup.geometry import Frame
from change.geometry import FACES, Box
from register.mesh import Mesh
from sim.lidar import LENS, reported, returns
from sim.room import look


def lighting(image: np.ndarray) -> np.ndarray:
    """Another time of day (as sim.tapo.lighting, without that module's video imports)."""
    h, w = image.shape[:2]
    y, x = np.ogrid[:h, :w]
    shade = 0.72 + 0.24 * x / w + 0.12 * y / h
    return np.clip(image * shade[:, :, None] * [1.05, 1, 0.95] + 4, 0, 255).astype(np.uint8)


K = np.array([[460.8, 0, 319.5], [0, 460.8, 179.5], [0, 0, 1]])
W, D, H = 8.0, 6.0, 3.0  # house footprint x, z and wall height, metres


def boxes() -> list[Box]:
    items = []
    # Ground in 4 m tiles, so no two sides share one texture.
    for x in np.arange(-10, 10, 4):
        for z in np.arange(-10, 10, 4):
            items.append(Box("ground", (x + 2, -0.05, z + 2), (4, 0.1, 4), 0x7B8A5C))
    # One slab per facade, each its own surface. Inside faces are never seen.
    items += [
        Box("facade", (0, H / 2, D / 2), (W, H, 0.1), 0xD8CBB4),
        Box("facade", (0, H / 2, -D / 2), (W, H, 0.1), 0xC9B79A),
        Box("facade", (W / 2, H / 2, 0), (0.1, H, D), 0xBFC6C2),
        Box("facade", (-W / 2, H / 2, 0), (0.1, H, D), 0xC2B8AE),
    ]
    for side in (1, -1):
        z = side * (D / 2 + 0.06)
        for x in (-2.6, -0.9, 2.4):
            items.append(Box("window", (x, 1.7, z), (1.1, 1.2, 0.06), 0x3D5266))
            items.append(Box("sill", (x, 1.05, z + side * 0.05), (1.3, 0.08, 0.16), 0xEDE6DA))
        items.append(Box("door", (0.8 * side, 1.05, z), (1.0, 2.1, 0.06), 0x7A3B2E))
        items.append(Box("bin", (3.2 * side, 0.5, z + side * 0.6), (0.6, 1.0, 0.6), 0x2F5D3A))
        items.append(Box("planter", (-1.8 * side, 0.3, z + side * 0.5), (1.6, 0.6, 0.5), 0x8C5A3C))
        items.append(Box("bench", (1.9 * side, 0.45, z + side * 1.2), (1.5, 0.12, 0.45), 0x9C7B55))
    for z in (-1.5, 1.2):
        items.append(Box("window", (W / 2 + 0.06, 1.7, z), (0.06, 1.2, 1.1), 0x3D5266))
    items.append(Box("meter", (W / 2 + 0.1, 1.2, 0.0), (0.12, 0.5, 0.35), 0xE4E4E0))
    items.append(Box("hose", (W / 2 + 0.4, 0.35, -0.4), (0.5, 0.7, 0.5), 0x3B6E8F))
    return items


@cache
def house(seed: int = 4021) -> Mesh:
    """Every box gets its own multiscale texture (as sim.tapo.baseline)."""
    rng = np.random.default_rng(seed)
    tris, uv, textures = [], [], []
    corners = np.array([[0, 0], [255, 0], [255, 255], [0, 255]])
    for i, box in enumerate(boxes()):
        rgb = [(box.color >> j) & 255 for j in (16, 8, 0)]
        texture = np.asarray(
            sum(
                cv2.resize(rng.normal(0, 24, (n, n)), (256, 256), interpolation=cv2.INTER_CUBIC)
                for n in (12, 38, 96, 192)
            )
        )
        textures.append(np.clip(rgb + texture[:, :, None], 0, 255).astype(np.uint8))
        for face in FACES:
            for tri in ([0, 1, 2], [0, 2, 3]):
                tris.append(box.vertices()[face[tri]])
                uv.append(corners[tri] + [0, 256 * i])
    return Mesh(np.array(tris), np.array(uv), np.concatenate(textures))


def _front(x: float) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    return (x, 1.55, D / 2 + 3.6), (x * 0.9, 1.3, D / 2)


def _back(x: float) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    return (x, 1.55, -D / 2 - 3.6), (x * 0.9, 1.3, -D / 2)


#: Eye and target per keyframe, in the world (place) frame.
WALKS = {
    "front": [_front(x) for x in np.linspace(-3.0, 3.0, 8)],
    "back": [_back(x) for x in np.linspace(-3.0, 0.6, 8)],
    # A later visit to the back that overlaps `back` on its left half only.
    "back-late": [_back(x) for x in np.linspace(-1.6, 3.0, 8)],
    # Around the right corner: front-right, the side, back-right.
    "corner": [
        _front(2.2),
        _front(2.9),
        ((6.0, 1.55, D / 2 + 2.6), (2.6, 1.3, D / 2)),
        ((W / 2 + 3.2, 1.55, 1.4), (W / 2, 1.3, 0.6)),
        ((W / 2 + 3.4, 1.55, 0.0), (W / 2, 1.3, 0.0)),
        ((W / 2 + 3.2, 1.55, -1.4), (W / 2, 1.3, -0.6)),
        ((6.0, 1.55, -D / 2 - 2.6), (2.6, 1.3, -D / 2)),
        _back(2.9),
        _back(2.2),
    ],
}


def walk(name: str, seed: int, mesh: Mesh | None = None) -> tuple[list[Frame], np.ndarray]:
    """Keyframes in the walk's own tracking frame, and its truth (tracking to place)."""
    rng = np.random.default_rng(seed)
    mesh = mesh or house()
    poses = [look(eye, target) for eye, target in WALKS[name]]
    founding = name == "front" and seed == 0
    origin = np.zeros(3) if founding else np.array(poses[0][:3])
    turn = Rotation.from_euler("y", 0 if founding else rng.uniform(-np.pi, np.pi))
    frames = []
    for i, pose in enumerate(poses):
        rgb, z = mesh.render(np.array(pose), K, (640, 360))
        if not founding:
            rgb = lighting(rgb)
        rgb = np.clip(rgb * rng.uniform(0.91, 1.09) + rng.normal(0, 3, rgb.shape), 0, 255).astype(
            np.uint8
        )
        depth, _ = returns(
            cv2.resize(z, (80, 60), interpolation=cv2.INTER_NEAREST_EXACT) * 1000, rgb, rng
        )
        measured = reported(pose, i * 0.6)
        tracking = np.r_[
            turn.inv().apply(np.subtract(measured[:3], origin)),
            (turn.inv() * Rotation.from_quat(measured[3:])).as_quat(),
        ]
        frames.append(Frame("sim", i * 1300, tracking, LENS, depth, rgb))
    return frames, np.r_[origin, turn.as_quat()]


def evidence(frames: list[Frame]) -> list[dict]:
    return [
        {"pose": f.pose.tolist(), "patch": base64.b64encode(f.patch()).decode()} for f in frames
    ]


def scenario() -> dict[str, tuple[list[Frame], np.ndarray]]:
    """The visits in the order the tests replay them."""
    return {
        "front": walk("front", 0),
        "back": walk("back", 11),
        "back-late": walk("back-late", 12),
        "corner": walk("corner", 13),
        "lookalike": walk("front", 14, house(9187)),
    }
