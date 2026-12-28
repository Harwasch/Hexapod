"""Linux capacity probe. Run once per size, resolution and thread count (docs/live-people.md)."""

import asyncio
import os
import resource
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch


async def peer(name: str) -> None:
    """The other supervisor processes for a fixed room (no recording or estimates)."""
    from importlib import import_module

    worker = import_module(name if name == "refine" else name + ".worker")
    room = MagicMock()
    room.remote_participants = {}
    room.disconnect = AsyncMock()
    with ExitStack() as stack:
        stack.enter_context(patch.object(worker.rtc, "Room", return_value=room))
        stack.enter_context(patch.object(worker, "post", AsyncMock(return_value={})))
        stack.enter_context(patch.object(worker, "join", AsyncMock()))
        if name == "refine":
            stack.enter_context(patch.object(worker.Scheduler, "refresh", AsyncMock()))
            run = worker.listen("local", Path(":memory:"))
        elif name == "buildup":
            stack.enter_context(patch("buildup.places.follow", lambda _: asyncio.Event().wait()))
            run = worker.run("local")
        else:
            run = worker.run("local", AsyncMock())
        task = asyncio.create_task(run)
        await asyncio.sleep(0.05)
        if task.done():
            await task
            raise RuntimeError(name)
        print("ready", flush=True)
        await task


def peak(pid: int) -> int:
    return int(Path(f"/proc/{pid}/status").read_text().split("VmHWM:")[1].split()[0])


def measure(name: str, height: int, threads: int, peers: list[subprocess.Popen]) -> None:
    import cv2

    from change.__main__ import Receiver
    from change.geometry import render
    from change.worker import ObservationTiles, Reality
    from movers.detector import Detector
    from sim.reality import CAMERAS, baseline

    cv2.setNumThreads(1)
    receiver = Receiver()
    reality = Reality(ObservationTiles(baseline()))
    views = [render(reality.tiles.boxes, c.pose, height)[0] for c in CAMERAS]
    receiver.placement.active = {"0", "1", "2"}
    detector = Detector(name, threads)
    for rgb in views:
        detector(rgb)
    count = 30
    start = time.perf_counter()
    cpu = time.process_time()
    for i in range(count):
        rgb = views[i % 3]
        receiver.receive(str(i % 3), rgb, round(time.perf_counter() * 1000))
        detector(rgb)
    duration = time.perf_counter() - start
    used = time.process_time() - cpu
    rss = peak(os.getpid())
    assert all(p.poll() is None for p in peers)
    total = rss + sum(peak(p.pid) for p in peers)
    print(
        name,
        height,
        threads,
        f"fps {count / duration:.2f} cpu_ms {used * 1000 / count:.1f} "
        f"RSS_MiB {rss / 1024:.1f} sum_peaks_MiB {total / 1024:.1f}",
        flush=True,
    )


def main() -> None:
    # Hard virtual address caps sum to 3968 MiB even without cgroup delegation.
    limit = (640 if len(sys.argv) == 2 else 2048) * 1024**2
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    if len(sys.argv) == 2:
        asyncio.run(peer(sys.argv[1]))
        return
    with ExitStack() as stack:
        peers = []
        for name in ["buildup", "vision", "refine"]:
            p = stack.enter_context(
                subprocess.Popen(
                    [sys.executable, "-m", "sim.people_bench", name], stdout=subprocess.PIPE
                )
            )
            stack.callback(p.kill)
            assert p.stdout and p.stdout.readline() == b"ready\n"
            peers.append(p)
        measure(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), peers)


if __name__ == "__main__":
    main()
