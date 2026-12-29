"""Feed fine depths at capture speed and count actual shape.v1 sends, including stop."""

import asyncio
import struct
import zlib
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field

import numpy as np

from bench import scan
from bench.provisional_bench import message
from buildup.mesh import MeshArchive
from buildup.shape import HEAD, Shapes, Volume
from buildup.worker import Camera


def encode(frame: scan.Frame, elapsed: float) -> bytes:
    """FineDepth row prediction skips unknowns and carries the first known value."""
    mm, sure, *_ = message(frame)
    h, w = mm.shape
    codes = np.zeros_like(mm)
    start = 0
    for row, out in zip(mm, codes, strict=True):
        valid = row > 0
        if valid.any():
            values = row[valid].astype(np.int32) // 2
            delta = np.diff(values, prepend=start)
            out[valid] = 1 + np.where(delta >= 0, 2 * delta, -2 * delta - 1)
            start = int(values[0])
    body = np.stack([codes & 255, codes >> 8]).astype(np.uint8).tobytes()
    body += np.packbits(sure, bitorder="little").tobytes()
    # A zero stamp would be rejected as a duplicate of the empty subject's last stamp.
    head = struct.pack(HEAD, 1, 1 + round(1000 * elapsed), w, h, *frame.pose, *frame.k)
    compressor = zlib.compressobj(wbits=-15)
    return head + compressor.compress(body) + compressor.flush()


@dataclass
class Traffic:
    duration: float
    buckets: Counter[int] = field(default_factory=Counter)
    live: Counter[int] = field(default_factory=Counter)
    late: float = 0.0

    def record(self, elapsed: float, size: int) -> None:
        self.buckets[int(elapsed)] += size
        if elapsed < self.duration:
            self.live[int(elapsed)] += size


async def measure(
    log: list[scan.Frame],
    make: Callable[[], Volume],
    batches: Sequence[tuple[float, bytes]] = (),
    *,
    stop: float = 0,
) -> Traffic:
    """Run Shapes' own tick loop. No network, archive flush, or synthetic clock."""
    times = np.array([f.time for f in log]) - log[0].time
    traffic = Traffic(max(stop, float(times[-1] + np.median(np.diff(times)))))
    frames = [(f.time - log[0].time, encode(f, f.time - log[0].time)) for f in scan.sample(log, 5)]
    events = [(t, True, packet) for t, packet in batches]
    events.extend((t, False, packet) for t, packet in frames)
    events.sort(key=lambda event: event[0])
    camera = Camera(scanning=True)
    loop = asyncio.get_running_loop()

    async def send(data: bytes) -> None:
        traffic.record(loop.time() - start, len(data))

    shapes = Shapes(make, MeshArchive(None), send)
    subject = shapes.subject("phone")  # Build the native volume before starting the clock.
    task = asyncio.create_task(shapes.run({"phone": camera}))
    start = loop.time()
    try:
        for elapsed, mesh, packet in events:
            await asyncio.sleep(start + elapsed - loop.time())
            traffic.late = max(traffic.late, loop.time() - start - elapsed)
            if mesh:
                shapes.mesh("phone", camera, packet)
            else:
                shapes.fine("phone", camera, packet)
        await asyncio.sleep(start + traffic.duration - loop.time())
        camera.scanning = False
        async with asyncio.timeout(10):
            while shapes.fuses("phone"):
                await asyncio.sleep(0.01)
        if (
            subject.frames != len(frames)
            or subject.changed
            or subject.waiting
            or getattr(subject, "batches", None)
        ):
            raise RuntimeError("incomplete builder replay")
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
    return traffic
