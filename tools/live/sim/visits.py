"""Offline three-visit development walk. No device data or ground truth at solve time."""

import cv2
import numpy as np

from buildup.geometry import Frame
from register.automatic import lens
from sim.lidar import LENS, reported, returns
from sim.placement import capture, room, save, video, wide
from sim.room import look

VISITS = (30, 31, 31)


def build(seed: int = 7093) -> None:
    rng = np.random.default_rng(seed)
    frames: list[Frame] = []
    k = lens(691.2, 691.2, (960, 540))
    for visit, n in enumerate(VISITS):
        source = room(seed, visit == 1)
        offset = [[0, 0, 0], [0.019, -0.009, 0.013], [-0.024, 0.009, -0.015]][visit]
        light = [[1.15, 0.99, 0.78], [0.78, 0.75, 0.70], [1.19, 1.08, 0.98]][visit]
        for i in range(n):
            x = 2.6 * np.sin(2 * np.pi * i / n + 0.15 * visit)
            eye = (x, 1.52 + 0.16 * np.sin(i + visit), 2.18 + 0.12 * visit)
            # Short passes across the front wall between the uniform sample positions.
            if i in (10, 11, 12, 13, 17, 18, 19, 20) and len(frames) not in np.linspace(
                0, 91, 12, dtype=int
            ):
                target = (0.25 * x, 1.14, -1.6)
            elif len(frames) in (33, 82, 91):
                target = (3.2, 1.2, -0.45)
            else:
                target = (np.copysign(3.45, x), 1.4, 1.3)
            pose = look(eye, target)
            rgb, z = source.render(np.array(pose), k, (960, 540))
            depth, _ = returns(
                cv2.resize(z, (160, 120), interpolation=cv2.INTER_NEAREST_EXACT) * 1000, rgb, rng
            )
            depth[50:62, 74:84] = 0
            depth[:, -4:] = 0
            rgb = np.clip(rgb * light + 4, 0, 255).astype(np.uint8)
            measured = np.array(reported(pose, i * 0.5))
            measured[:3] += offset
            frames.append(Frame(str(visit), i, measured, LENS, depth, rgb))
    save(f"visits{seed}", frames)
    mesh = room(seed, True)
    cameras = [
        ((-1.45, 2.7, -2.45), (-0.8, 0.9, 1.45)),
        ((1.91, 2.7, 2.55), (0.08, 1.0, -1.2)),
        ((1.7, 2.8, -2.42), (1.05, 1.05, 1.23)),
    ]
    for number, (eye, target) in enumerate(cameras, 1):
        mount = np.array(look(eye, target))
        rgb = wide(mesh, mount, 1 if number == 2 else -1, False)
        capture(f"visits{seed}-{number}", mount, video(rgb, seed + number, "day"))


if __name__ == "__main__":
    build()
