"""Simulated acquisition error, applied only after rendering at the true pose."""

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
from agent.geometry import Frame
from numpy.typing import NDArray
from scipy.spatial.transform import Rotation
from sim.lidar import returns
from sim.room import Box, look, render

from room_bench.inputs import frames


def direction(rng: np.random.Generator) -> NDArray[np.float64]:
    v = rng.normal(size=3)
    return v / np.linalg.norm(v)


def noisy(frames: list[Frame], seed: int) -> list[Frame]:
    rng = np.random.default_rng(seed)
    output = []
    for f in frames:
        depth, _ = returns(f.depth, f.image, rng)
        eye = f.pose[:3] + 0.010 * direction(rng)
        turn = Rotation.from_rotvec(np.deg2rad(0.5) * direction(rng))
        quat = (turn * Rotation.from_quat(f.pose[3:])).as_quat()
        output.append(replace(f, pose=(*eye.tolist(), *quat.tolist()), depth=depth))
    return output


def views(boxes: list[Box], center: tuple[float, float, float]) -> list[Frame]:
    frames = []
    k = (92.16, 92.16, 64.0, 36.0)
    for i, delta in enumerate(
        ((1.65, 1.15, 1.6), (-1.65, 1.3, 1.65), (-0.4, 0.45, 2.2), (0.6, 1.8, 1.3))
    ):
        pose = look(tuple(np.add(center, delta).tolist()), center)
        image, depth = render(boxes, pose, 72, intrinsics=k)
        frames.append(Frame(str(i), pose, k, image, depth, simulated=True))
    return frames


def perturb_training(folder: Path) -> None:
    path = folder / "room.json"
    doc = json.loads(path.read_text())
    for row, frame in zip(doc["frames"], noisy(frames(folder), 6500), strict=True):
        h, w = frame.depth.shape
        row.update(pose=frame.pose, depth=frame.ref + ".raw", depthWidth=w, depthHeight=h)
        (folder / row["depth"]).write_bytes(frame.depth.tobytes())
    path.write_text(json.dumps(doc))
