"""Revisit the textured living room with an independent tracking origin on each walk."""

import base64
import sys
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from buildup.geometry import Frame
from register.mesh import Mesh
from register.solve import errors
from sim.lidar import LENS, reported, returns
from sim.room import look
from sim.tapo import baseline, lighting

K = np.array([[460.8, 0, 319.5], [0, 460.8, 179.5], [0, 0, 1]])
STARTS = (-2.21, -1.53, -0.84, -0.26, 0.4, 1.04, 1.7, 2.25)


def walk(mesh: Mesh, start: float | None, seed: int) -> tuple[list[Frame], np.ndarray]:
    rng = np.random.default_rng(seed)
    poses = (
        [look((x, 1.8, 2.35)) for x in np.linspace(-2.4, 2.4, 7)]
        if start is None
        else [
            look(
                (start + (-1 if start > 0 else 1) * i * 0.21, 1.63 + 0.04 * i, 2.12 + 0.05 * i),
                (0.19 * i - 0.2, 1, -1),
            )
            for i in range(3)
        ]
    )
    # Gravity-aligned local AR frame at the first camera, arbitrary yaw.
    origin = np.zeros(3) if start is None else np.array(poses[0][:3])
    turn = Rotation.from_euler("y", 0 if start is None else rng.uniform(-np.pi, np.pi))
    frames = []
    for i, pose in enumerate(poses):
        rgb, z = mesh.render(np.array(pose), K, (640, 360))
        if start is not None:
            rgb = lighting(rgb)
        rgb = np.clip(rgb * rng.uniform(0.91, 1.09) + rng.normal(0, 3, rgb.shape), 0, 255).astype(
            np.uint8
        )
        depth, _ = returns(
            cv2.resize(z, (80, 60), interpolation=cv2.INTER_NEAREST_EXACT) * 1000, rgb, rng
        )
        measured = reported(pose, i * (0.8 if start is None else 0.22))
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


def measure(starts=STARTS, seed=107):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps/api"))
    from app.services.relocalize import View, pose_of, solve  # type: ignore[import-not-found]

    source = baseline()
    other = baseline(919)
    reference = walk(source, None, 83)[0]
    # The near negative has identical furniture, layout, lens and GPS cell.
    results = []
    for room in (source, other):
        for index, start in enumerate(starts):
            frames, truth = walk(room, start, index + seed)
            observations = evidence(frames)
            t = perf_counter()
            match = solve(
                [View.read(f["pose"], base64.b64decode(f["patch"])) for f in observations],
                [View.read(f.pose.tolist(), f.patch()) for f in reference],
            )
            seconds = perf_counter() - t
            error = errors(np.array(pose_of(match.transform)), truth) if match else (np.inf, np.inf)
            print(
                "same" if room is source else "other",
                start,
                match.stats if match else "-",
                error,
                round(seconds, 3),
                flush=True,
            )
            results.append((room is source, bool(match and match.automatic), *error, seconds))
    print("p50,p95", np.percentile(np.array(results[: len(starts)])[:, 2:], [50, 95], axis=0))
    return results


if __name__ == "__main__":
    if "--calibrate" in sys.argv:
        measure([-1.94, -1.21, -0.54, 0.12, 0.7, 1.35, 2.04], 791)
    else:
        measure()
