"""python -m vision.bench <frames dir>: the vision worker's track on recorded frames, scored.

The folder holds `<ms>.jpg` frames (any size) and, for a score, `truth.json`:
{"<ms>": [16 floats, row-major camera to world, OpenGL axes, metres]}, such as ARKit
poses from an iPhone scan. Frames go through the same keyframe spacing, windows,
Modal class and placement as a live browser camera, with gravity taken from the truth
(a phone's DeviceMotion). It prints one JSON line: windows, GPU seconds and their L4
cost, the window wait (p50/p95), cameras placed, and against the truth the trajectory
error after a similarity fit, the scale error of the live metric guess, and the error of
the last 10 cameras (drift). Spends GPU: the deployed `worldops-live-vision` app.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import time
from pathlib import Path

import cv2
import numpy as np

from protocol import Packet
from vision.track import camera_up, umeyama
from vision.worker import KEY_MS, MODEL_SIDE, STEP, Browser, Key, Remote, Vision, jpeg

L4_DOLLARS_PER_S = 0.000222  # Modal list price, as .github/workflows/modal.yml


class Sink:
    """The room the worker publishes into: keeps every placed pose."""

    def __init__(self) -> None:
        self.local_participant = self
        self.poses: dict[int, np.ndarray] = {}

    async def publish_data(self, data: bytes, *, topic: str, reliable: bool = True) -> None:
        p = Packet.decode(base64.b64decode(json.loads(data)["packet"]))
        if p.kind == "pose":
            self.poses[p.ms] = np.array(p.values[:3])


def gravity_up(c2w: np.ndarray) -> np.ndarray:
    """World +Y in camera axes, as a phone's still accelerometer reports it (screen 0)."""
    up = c2w[:3, :3].T @ np.array([0.0, 1.0, 0.0])
    return camera_up(up, 0)


async def bench(folder: Path, remote: Remote, limit: int) -> dict[str, object]:
    frames = sorted(folder.glob("*.jpg"), key=lambda p: int(p.stem))
    truth_file = folder / "truth.json"
    truth = (
        {
            int(k): np.array(v, float).reshape(4, 4)
            for k, v in json.loads(truth_file.read_text()).items()
        }
        if truth_file.exists()
        else {}
    )
    sink = Sink()
    waits: list[float] = []

    async def timed(jpegs: list[bytes], metric: bool) -> bytes:
        began = time.monotonic()
        try:
            return await remote(jpegs, metric)
        finally:
            waits.append(time.monotonic() - began)

    vision = Vision(sink, timed)  # type: ignore[arg-type]
    b = Browser()
    last = -KEY_MS
    for path in frames:
        ms = int(path.stem)
        if ms - last < KEY_MS:
            continue
        last = ms
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            continue
        rgb = image[:, :, ::-1]
        up = gravity_up(truth[ms]) if ms in truth else None
        b.keys.append(Key(ms, jpeg(rgb, MODEL_SIDE), rgb.shape[0] > rgb.shape[1], up))
        b.fresh += 1
        if b.fresh >= STEP:
            await vision.window("bench", b, list(b.keys))  # in order: the live worker waits too
            if len(waits) >= limit:
                break
    out: dict[str, object] = {
        "keyframes": len(sink.poses),
        "windows": len(waits),
        "gpu_s": round(sum(waits), 1),
        "dollars": round(sum(waits) * L4_DOLLARS_PER_S, 3),
        "wait_p50_s": round(float(np.percentile(waits, 50)), 2) if waits else None,
        "wait_p95_s": round(float(np.percentile(waits, 95)), 2) if waits else None,
    }
    shared = sorted(ms for ms in sink.poses if ms in truth)
    if len(shared) >= 3:
        est = np.array([sink.poses[ms] for ms in shared])
        real = np.array([truth[ms][:3, 3] for ms in shared])
        sim = umeyama(est, real)
        fitted = (sim.scale * (sim.rotation @ est.T)).T + sim.translation
        errors = np.linalg.norm(fitted - real, axis=1)
        walked = float(np.sum(np.linalg.norm(np.diff(real, axis=0), axis=1)))
        out |= {
            "walk_m": round(walked, 2),
            "ate_rmse_cm": round(float(np.sqrt(np.mean(errors**2))) * 100, 1),
            "last10_cm": round(float(np.mean(errors[-10:])) * 100, 1),
            # The live guess is metres already: a perfect guess needs no scale.
            "scale_error_pct": round((sim.scale - 1) * 100, 1),
        }
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("frames", type=Path)
    parser.add_argument("--windows", type=int, default=60, help="stop after this many")
    args = parser.parse_args()

    async def run() -> None:
        import modal

        cls = modal.Cls.from_name("worldops-live-vision", "Vision")()

        async def remote(jpegs: list[bytes], metric: bool) -> bytes:
            result: bytes = await cls.window.remote.aio(jpegs, metric)
            return result

        print(json.dumps(await bench(args.frames, remote, args.windows)))

    asyncio.run(run())


if __name__ == "__main__":
    main()
