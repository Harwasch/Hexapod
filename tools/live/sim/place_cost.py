"""Offline placement CPU replay for three stationary development cameras.

Run this file with tools/live on PYTHONPATH at the revision under test.
Only scheduler sleeps advance virtually. Each scheduled tick actually runs.
"""

import argparse
import asyncio
import json
import resource
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

import cv2
import numpy as np

from register import worker
from register.burst import WINDOW, Burst

DATA = Path.home() / ".cache/tapo-bridge-tools/place-data"


class Replay:
    scene = "development"

    def __init__(self) -> None:
        self.http = self
        self.reads = self.reports = 0
        self.roster: list[dict[str, Any]] = [{"id": "phone", "kind": "phone"}]
        self.samples = {}
        with np.load(DATA / "desk.npz") as scan:
            self.rows = [
                {
                    "version": i,
                    "class": "keyframe",
                    "layer": "photo",
                    "provenance": "observed",
                    "pose": pose,
                    "evidenceRefs": ["phone"],
                }
                for i, pose in enumerate(scan["poses"])
            ]
            self.blobs = [scan[str(i)].tobytes() for i in range(len(self.rows))]
        for i in (146, 358, 477):
            self.roster.append({"id": str(i), "kind": "tapo"})
            with np.load(DATA / f"desk-{i}.npz") as sample:
                self.samples[str(i)] = sample["samples"]

    @asynccontextmanager
    async def get(self, path: str):
        self.reads += 1
        blob = self.blobs[int(path.split("/")[-1])]

        class Reply:
            def raise_for_status(self) -> None:
                pass

            async def read(self) -> bytes:
                return blob

        yield Reply()

    async def elements(self) -> list[dict]:
        return self.rows

    async def request(self, path: str, body: Any = None, method: str = "POST") -> Any:
        if method == "PUT":
            assert body["registration"] == "lost"
            for sensor in self.roster:
                if sensor["id"] == path.split("/")[2]:
                    sensor["calibration"] = dict(body, version=1)
        else:
            assert path.endswith("/placement-attempts")
            self.reports += 1

    def refresh(self, placement: worker.Placement) -> None:
        # Repeat the analysis mean between the original noisy endpoints.
        for sid, (mean, first, last) in self.samples.items():
            burst = placement.latest.setdefault(sid, Burst())
            if not burst.frames:
                burst.add(mean, worker.ms())
            burst.frames.clear()
            burst.frames.extend((worker.ms(), f) for f in [first, *([mean] * (WINDOW - 2)), last])
            burst.dirty = True


def payload(value: Any) -> int:
    """Count cached photo buffers, including bases retained through slices."""
    if isinstance(value, np.ndarray):
        while isinstance(value.base, np.ndarray):
            value = value.base
        return value.nbytes
    if isinstance(value, bytes):
        return len(value)
    if isinstance(value, tuple):
        return sum(map(payload, value))
    if isinstance(value, dict):
        return sum(map(payload, value.values()))
    if hasattr(value, "__dict__"):
        return payload(vars(value))
    return 0


async def measure(seconds: int, warm: bool) -> None:
    cv2.setNumThreads(1)
    replay = Replay()
    placement = worker.Placement()
    loop = asyncio.get_running_loop()
    original = loop.time
    skipped = 0.0
    ticks = attempts = 0
    active_cpu = idle_cpu = 0.0
    first_cpu = 0.0
    with patch.object(loop, "time", lambda: original() + skipped):
        start = loop.time()
        while loop.time() - start < seconds:
            replay.refresh(placement)
            cpu = time.process_time()
            await placement.tick(replay, replay.roster)  # type: ignore[arg-type]
            count = placement.attempts.qsize()
            while not placement.attempts.empty():
                await placement.send_attempt(replay, worker.REPORT_S)  # type: ignore[arg-type]
            elapsed = time.process_time() - cpu
            if warm and not ticks:
                # Release only. Each independent continuation starts with a warm cache.
                assert count == 3
                warm = False
                replay.reads = replay.reports = 0
                skipped += 4
                start = loop.time()
                continue
            if count:
                attempts += count
                active_cpu += elapsed
                if attempts == count:
                    first_cpu = elapsed
            else:
                idle_cpu += elapsed
            ticks += 1
            skipped += 4
    print(
        json.dumps(
            {
                "seconds": seconds,
                "ticks": ticks,
                "attempts": attempts,
                "active_cpu": active_cpu,
                "first_cpu": first_cpu,
                "idle_cpu": idle_cpu,
                "reads": replay.reads,
                "reports": replay.reports,
                "cache_bytes": sum(
                    payload(getattr(placement, key, {}))
                    for key in ("index", "wide", "refs", "photos")
                ),
                "peak_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=3600)
    parser.add_argument("--warm", action="store_true")
    options = parser.parse_args()
    asyncio.run(measure(options.seconds, options.warm))
