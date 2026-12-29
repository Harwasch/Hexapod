"""Offline solve through the placement worker, in-memory T2KF responses."""

import argparse
import asyncio
import json
import resource
import sys
import time
from typing import Any
from unittest.mock import MagicMock

import cv2
import numpy as np

from register import worker
from register.solve import errors
from sim.place_cost import DATA, Replay, payload
from sim.placement import final_cases


class Scan(Replay):
    def __init__(self, name: str, queries: list[str]):
        self.http = self
        self.reads = self.reports = 0
        self.roster = [{"id": f"p{i}", "kind": "phone"} for i in range(3)]
        self.samples = {}
        self.truth = {}
        self.writes: dict[str, dict] = {}
        with np.load(DATA / f"{name}.npz") as scan:
            self.rows = [
                {
                    "class": "keyframe",
                    "layer": "photo",
                    "pose": pose,
                    "version": i,
                    "evidenceRefs": [f"p{int(i >= 30) + int(i >= 61)}"],
                }
                for i, pose in enumerate(scan["poses"])
            ]
            self.blobs = [scan[str(i)].tobytes() for i in range(len(self.rows))]
        for sid in queries:
            self.roster.append({"id": sid, "kind": "tapo"})
            with np.load(DATA / (sid.split("!")[-1] + ".npz")) as sample:
                self.samples[sid] = sample["samples"]
                self.truth[sid] = sample["truth"]

    async def request(self, path: str, body: Any = None, method: str = "POST") -> Any:
        if method == "GET":
            assert path == "/elements"
            return self.rows
        assert method == "PUT"
        self.writes[path.split("/")[2]] = body


async def measure(names: list[str], warm: bool = False) -> None:
    s = Scan(names[0].split("!")[0].split("-")[0], names)
    placement = worker.Placement()
    for sid, (mean, first, last) in s.samples.items():
        b = MagicMock(monochrome=sid.endswith("-ir"))
        b.take.return_value = (mean, 30)
        b.endpoints.return_value = (first, last)
        placement.latest[sid] = b
    for phase in ["cold", "warm"] if warm else ["cold"]:
        s.writes.clear()
        s.reads = 0
        started = time.perf_counter()
        cpu = time.process_time()
        ticks = 0
        while not s.writes:
            ticks += 1
            assert ticks <= 10
            await placement.tick(s, s.roster)  # type: ignore[arg-type]
        wall = time.perf_counter() - started
        processor = time.process_time() - cpu
        assert len(s.writes) == len(names)
        for sid, result in s.writes.items():
            cm, deg = errors(np.asarray(result["pose"]), s.truth[sid])
            state = (
                "lost"
                if result["registration"] == "lost"
                else ("correct" if "!" not in sid and cm <= 2 and deg <= 0.5 else "wrong")
            )
            print(
                json.dumps(
                    {
                        "case": sid,
                        "phase": phase,
                        "state": state,
                        "reason": result["reason"],
                        "pose": result["pose"],
                        "cm": cm,
                        "deg": deg,
                        "wall": wall,
                        "cpu": processor,
                        "ticks": ticks,
                        "reads": s.reads,
                        "peak": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
                        "cache": payload(getattr(placement, "photos", {})) / 2**20,
                    }
                ),
                flush=True,
            )
        placement.forced.update(names)
        if hasattr(placement, "attempts"):
            while not placement.attempts.empty():
                sid, tr = placement.attempts.get_nowait()
                if phase == "cold":
                    print(
                        json.dumps({"trace": sid, "gates": tr["steps"]}),
                        file=sys.stderr,
                        flush=True,
                    )


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("visits", "regression", "cases"))
    parser.add_argument("names", nargs="*")
    args = parser.parse_args()
    mode = args.mode
    cv2.setNumThreads(1)
    if mode == "cases":
        for name in args.names:
            await measure([name])
    elif mode == "visits":
        await measure([f"visits7093-{i}" for i in range(1, 4)], True)
    else:
        for name in final_cases():
            await measure([name])


if __name__ == "__main__":
    asyncio.run(main())
