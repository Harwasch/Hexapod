"""Three calibrated test cameras. Only the benchmark reads the trajectory."""

from math import sin
from typing import Any

import numpy as np

from change.geometry import Box, render
from change.tiles import Tile
from change.view import Camera, Frame
from register.mesh import Mesh
from register.scan import Scan
from sim.lidar import reported, returns
from sim.room import BASE, look, world
from sim.stream import Substream

HEIGHT = 216
WIDTH = HEIGHT * 16 // 9
K = (WIDTH * 0.72, WIDTH * 0.72, WIDTH / 2, HEIGHT / 2)
CAMERAS = [
    Camera(look(eye, (0.0, 0.84, -0.3)), K)
    for eye in ((-3.24, 2.4, 2.64), (3.26, 2.46, 2.62), (0.0, 1.64, 2.73))
]
MOVE = 4.0
TIMELINE: list[dict[str, Any]] = [
    {
        "at": 1.0,
        "duration": 8.0,
        "op": "walk",
        "start": [-2.1, 0.0, -0.62],
        "velocity": [0.44, 0.0, 0.0],
    },
    {"at": MOVE, "op": "move", "name": "chair", "delta": [0.4, 0.0, -1.52]},
]


def baseline() -> list[Tile]:
    groups: dict[str, list[Box]] = {}
    for index, b in enumerate(BASE):
        if b.name in ("table", "book") and b.center[2] > -1:
            continue
        key = (
            b.name if b.name in ("chair", "sofa", "shelf", "art", "plant") else f"{b.name}-{index}"
        )
        groups.setdefault(key, []).append(b)
    return [Tile(k, tuple(parts)) for k, parts in groups.items()]


def truth(t: float) -> list[float] | None:
    walk = TIMELINE[0]
    dt = t - float(walk["at"])
    if 0 <= dt < float(walk["duration"]):
        return (np.array(walk["start"]) + np.array(walk["velocity"]) * dt).tolist()
    return None


def capture(
    t: float,
    ms: int,
    sensors: list[str],
    streams: list[Substream] | None = None,
    estimates: list[Camera] | None = None,
) -> list[Frame]:
    boxes = [b for b in world(t, TIMELINE) if b.name not in ("book", "table") or b.center[2] < -1]
    if 2 <= t < 9:
        x = -1.65 + (t - 2) * 0.29
        z = 0.73
        boxes += [
            Box("pet", (x, 0.28, z), (0.56, 0.26, 0.22), 0x5E3927),
            Box("pet", (x + 0.27, 0.43, z), (0.21, 0.21, 0.22), 0x826442),
        ]
        for side in (-1, 1):
            for end in (-1, 1):
                boxes.append(
                    Box(
                        "pet",
                        (x + 0.19 * side + 0.04 * end * sin(8 * t), 0.1, z + 0.065 * end),
                        (0.07, 0.2, 0.07),
                        0x4B2E20,
                    )
                )
    frames = []
    rng = np.random.default_rng(round(t * 1000) + 80)
    for i, (sensor, camera) in enumerate(zip(sensors, CAMERAS, strict=True)):
        rgb, mm = render(boxes, camera.pose, HEIGHT)
        pose = reported(camera.pose, 2.4) if i == 2 else camera.pose
        if i == 2:
            mm, confidence = returns(mm, rgb, rng)
            mm[confidence == 0] = 0
        else:
            stream = streams[i] if streams else Substream(WIDTH, HEIGHT)
            rgb = stream.frame(rgb, rng)
        frames.append(
            Frame(
                sensor,
                ms,
                estimates[i] if estimates else Camera(pose, camera.intrinsics),
                rgb,
                mm if i == 2 else None,
            )
        )
    return frames


def register_rig(source: "Mesh", scan: "Scan") -> tuple[list[Camera], list[dict]]:
    """Solve fixed poses using the measured phone sweep, never the analytic mesh."""
    from register.check import solve
    from sim.tapo import burst, seeds

    estimates = []
    results = []
    rng = np.random.default_rng(84)
    for i, camera in enumerate(CAMERAS):
        result: dict[str, Any]
        if i == 2:
            pose = reported(camera.pose, 2.4)
            result = {
                "intrinsics": camera.intrinsics,
                "pose": pose,
                "quality": 1,
                "method": "Simulated",
            }
        else:
            fx, fy, cx, cy = np.array(camera.intrinsics) * 360 / HEIGHT
            k = np.array([[fx, 0, cx], [0, fy, cy], [0, 0, 1]])
            full = k.copy()
            full[:2] *= 2
            full[:2, 2] += 0.5
            image = source.render(np.array(camera.pose), full, (1280, 720))[0]
            mount = look((-3.05 if i == 0 else 3.05, 2.4, 2.45))
            spec = {
                "intrinsics": [fx, fy, cx, cy],
                "resolution": [640, 360],
                "candidates": [p.tolist() for p in seeds(np.array(mount))],
            }
            result = solve(scan, burst(image, rng, distort=False), spec, None)
            if result["registration"] != "registered":
                raise ValueError("Simulated mount lost")
            pose = tuple(result["pose"])
        results.append(result)
        estimates.append(Camera(pose, camera.intrinsics))
    return estimates, results
