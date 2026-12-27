"""Deterministic CPU trials. RGB enters the normal fixed-camera path, truth stays here."""

import math
from dataclasses import dataclass

import cv2
import numpy as np

from change.floor_pose import solve, wrap, yaw
from change.geometry import Box, render
from change.tiles import Tile
from movers.single import Mount
from sim.room import look


@dataclass
class Trial:
    surfaces: list[Box]
    calibration: dict
    model: dict
    before: np.ndarray
    after: np.ndarray
    truth: list[float]


def trial(seed: int, index: int) -> Trial:
    rng = np.random.default_rng(seed + index)
    u = rng.uniform
    length, depth = u(6, 9), u(6, 9)
    surfaces = [
        Box(
            "floor",
            (0, -0.06, 0),
            (length, 0.12, depth),
            int(rng.choice([0xACA896, 0x78756B, 0xB99371])),
        ),
        Box("wall", (0, 1.5, -depth / 2), (length, 3, 0.05), 0xDBD9D0),
        Box("wall", (-length / 2, 1.5, 0), (0.05, 3, depth), 0xD1D8DB),
        Box("shelf", (-1.95, 0.65, -1.2), (0.8, 1.3, 0.5), 0x786444),
    ]
    camera = look((u(-1.6, 1.6), u(1.85, 2.55), u(2.9, 3.7)), (0.0, 0.55, 0.0))
    f = u(408, 480)
    cal = {
        "pose": camera,
        "intrinsics": [f, f, 319.5, 179.5],
        "resolution": [640, 360],
        "quality": 1,
        "registration": "registered",
        "version": 1,
    }
    w, d, h = u(0.47, 0.86), u(0.45, 0.73), u(0.78, 1.17)
    if index % 4 == 0:
        w = d * 1.01
    if index % 4 == 1:
        w *= 1.65
    color = int(rng.choice([0xB43825, 0x286599, 0x238564, 0x914788])) + int(rng.integers(12))
    key = f"seat_{index}"

    def parts(x: float, z: float, a: float) -> list[Box]:
        def piece(i: float, j: float, k: float, size: tuple[float, float, float]) -> Box:
            return Box(
                key,
                (x + i * math.cos(a) + k * math.sin(a), j, z + k * math.cos(a) - i * math.sin(a)),
                size,
                color,
                a,
            )

        return [
            piece(0, 0.40, 0, (w, 0.14, d)),
            piece(0, (h + 0.47) / 2, -d / 2 + 0.06, (w, h - 0.47, 0.12)),
            *(
                piece(i * (w / 2 - 0.06), 0.165, j * (d / 2 - 0.06), (0.09, 0.33, 0.09))
                for i in (-1, 1)
                for j in (-1, 1)
            ),
        ]

    def pose(x: float, z: float, a: float) -> list[float]:
        return [x, h / 2, z, 0, math.sin(a / 2), 0, math.cos(a / 2)]

    x, z, a = u(-0.75, -0.26), u(-0.4, 0.3), u(-1.0, 1.0)
    built = parts(x, z, a)
    obj = Tile("agent:model:" + key, tuple(built)).element([])
    obj.update(
        layer="agent/small",
        version=1,
        movable=True,
        box={"center": [x, h / 2, z], "size": [w, h, d], "rotation": pose(x, z, a)[3:]},
        footprint=[[p[0], p[2]] for p in built[0].vertices()[[0, 4, 5, 1]]],
    )

    def draw(items: list[Box]) -> np.ndarray:
        return render(surfaces + items, camera, 360, intrinsics=(f, f, 320, 180))[0]

    if index % 5 == 0:
        dest = (x, z, wrap(a + math.pi / 2))
    elif index % 5 == 1:
        dest = (x + 0.13, z, a)
    else:
        dest = (u(0.3, 0.96), u(-0.6, 0.6), wrap(a + u(-2.65, 2.65)))
    return Trial(surfaces, cal, obj, draw(built), draw(parts(*dest)), pose(*dest))


def development() -> None:
    for i in range(20):
        case = trial(811, i)
        mount = Mount.read(case.calibration)
        assert mount
        box = case.model["box"]
        fit = solve(
            case.model,
            box["center"] + box["rotation"],
            mount,
            case.surfaces,
            case.before,
            case.after,
        )
        print(
            i,
            (
                round(fit.score, 3),
                round(float(np.linalg.norm(np.subtract(case.truth[:3], fit.pose[:3]))) * 100, 2),
                round(math.degrees(wrap(yaw(fit.pose) - yaw(case.truth))), 2),
            )
            if fit
            else "abstain",
        )


if __name__ == "__main__":
    cv2.setNumThreads(1)
    development()
