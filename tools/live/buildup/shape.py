"""One surface per sensor, made of all depth so far, for viewers and for the stored place.

The phone's own mesh reaches a viewer in batches cut by triangle index, so a revised one is
another piece of the room, and one depth picture alone is rough. Here every measured depth goes
into one volume (buildup/fusion.py). What changed is sent as whole blocks of space, on topic
`shape.v1`, and the same bytes are stored as `mesh:<sensor>:<block>`: a reloaded place shows
exactly what the live view showed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

import numpy as np

from link import ms
from protocol import Packet

if TYPE_CHECKING:
    from buildup.mesh import MeshArchive
    from buildup.worker import Camera

logger = logging.getLogger(__name__)

TOPIC = "shape.v1"
#: Between two looks at what changed, seconds.
TICK = 0.15
#: A block on screen may change again after this long, seconds, and each time after a longer
#: wait: quick while it is new, calm once it is good.
AGAIN = 0.4
SLOWER = 1.6
LONGEST = 4.0
#: Blocks sent at once: about 200 KB, well inside a second of a slow link.
BLOCKS = 24
#: A pose travels on the lossy lane: how long its depth waits for it, ms.
PATIENCE = 250
#: Depths waiting while the fusion is busy. Older ones go: the next look shows the same.
WAITING = 6
#: How much an estimated depth counts beside a measured one.
ESTIMATED = 0.3
#: A phone that dropped out mid-scan finds its volume again for this long, seconds. A new one
#: would send half-seen blocks over whole ones.
RETURN = 120.0

Coords = tuple[int, int, int]
Mesh = tuple[np.ndarray, np.ndarray]


class Volume(Protocol):
    def integrate(
        self, pose: np.ndarray, k: np.ndarray, depth_mm: np.ndarray, weight: float = 1.0
    ) -> None: ...

    def dirty(self, limit: int) -> Sequence[tuple[Coords, np.ndarray, np.ndarray]]: ...


def anchor(block: Coords) -> int:
    """A block's place in space as the packet's u32: 11, 10 and 11 bits, y in the middle.

    Counted from the far corner, so it never meets the phone's own small serial numbers.
    """
    x, y, z = block[0] + 1024, block[1] + 512, block[2] + 1024
    if not (0 <= x < 2048 and 0 <= y < 1024 and 0 <= z < 2048):
        raise ValueError("Outside the place")
    return x << 21 | y << 11 | z


def envelope(sensor: str, data: bytes) -> bytes:
    """Viewers take it from a worker only, for the sensor it names."""
    name = sensor.encode()
    return bytes([len(name)]) + name + data


@dataclass
class Subject:
    volume: Volume
    waiting: deque[tuple[Packet, np.ndarray, int]] = field(
        default_factory=lambda: deque(maxlen=WAITING)
    )
    last: int = 0
    # Changed blocks not sent yet, oldest change first, and when and how often each was sent.
    changed: OrderedDict[Coords, Mesh] = field(default_factory=OrderedDict)
    sent: dict[Coords, tuple[float, int]] = field(default_factory=dict)
    # Blocks that hold surface on screen now.
    shown: set[Coords] = field(default_factory=set)
    frames: int = 0
    spent: float = 0.0
    # When its phone dropped out, monotonic.
    gone: float | None = None


@dataclass
class Shapes:
    make: Callable[[], Volume]
    archive: MeshArchive
    send: Callable[[bytes], Awaitable[None]]
    subjects: dict[str, Subject] = field(default_factory=dict)
    # The phone's own batches stored in this scan before its first depth.
    early: dict[str, set[int]] = field(default_factory=dict)
    offered: asyncio.Event = field(default_factory=asyncio.Event)

    def fuses(self, sensor: str) -> bool:
        """Whether this sensor's surface comes from here rather than from its own mesh."""
        return sensor in self.subjects

    def raw(self, sensor: str, anchor: int) -> None:
        """A batch of the phone's own mesh that came before the first depth, and was stored."""
        self.early.setdefault(sensor, set()).add(anchor)

    def replace(self, sensor: str) -> None:
        for key in self.early.pop(sensor, ()):
            self.archive.offer(sensor, Packet("remove", ms(), anchor=key).encode())

    def depth(self, sensor: str, camera: Camera, packet: Packet) -> None:
        """A depth of a scan that is recording. Its pose may still be on the way."""
        if not camera.scanning or camera.fixed or camera.k is None or not packet.width:
            return
        subject = self.subjects.get(sensor)
        if subject is None:
            subject = self.subjects[sensor] = Subject(self.make())
            self.replace(sensor)
        if packet.ms <= subject.last and subject.last - packet.ms < 10_000:
            return  # The same exposure on a second topic.
        subject.last = packet.ms
        k = next((n[1] for n in reversed(camera.notices) if n[0] == packet.ms), camera.k)
        subject.waiting.append((packet, k, ms()))
        self.offered.set()

    def ready(self, subject: Subject, camera: Camera | None) -> list[tuple]:
        """Depths whose moment is known, out of the queue."""
        frames = []
        for _ in range(len(subject.waiting)):
            packet, k, came = subject.waiting.popleft()
            pose = self.pose(camera, packet.ms) if camera else None
            if pose is not None:
                grid = np.array(packet.indices, dtype=np.uint16)
                weight = ESTIMATED if packet.estimated else 1.0
                frames.append((pose, k, grid.reshape(packet.height, packet.width), weight))
            elif camera and ms() - came < PATIENCE:
                subject.waiting.append((packet, k, came))
        return frames

    @staticmethod
    def pose(camera: Camera, stamp: int) -> np.ndarray | None:
        exact = next((p for p in reversed(camera.poses) if p.ms == stamp), None)
        if exact is not None:
            values = np.array(exact.values)
        elif any(p.ms > stamp for p in camera.poses) and any(p.ms < stamp for p in camera.poses):
            nearest = min(camera.poses, key=lambda p: abs(p.ms - stamp))
            values, _ = camera.between(stamp, nearest)
            # `between` gives the nearest one across a long gap: too far off for surface.
            if values is not None and np.array_equal(values, np.array(nearest.values)):
                return None
        else:
            return None
        norm = np.linalg.norm(values[3:])
        if not np.isfinite(values).all() or not 0.9 < norm < 1.1:
            return None
        return np.concatenate((values[:3], values[3:] / norm))

    def work(self, subject: Subject, frames: list[tuple], final: bool) -> list[tuple[Coords, Mesh]]:
        """Off the loop: it also carries the phones."""
        began = time.perf_counter()
        for frame in frames:
            subject.volume.integrate(*frame)
        found: list[tuple[Coords, Mesh]] = []
        while more := subject.volume.dirty(4 * BLOCKS):
            found += [(b, (v, t)) for b, v, t in more]
            if not final:
                break
        subject.frames += len(frames)
        subject.spent += time.perf_counter() - began
        return found

    async def step(self, sensor: str, camera: Camera | None, final: bool = False) -> None:
        subject = self.subjects[sensor]
        frames = self.ready(subject, camera)
        for block, mesh in await asyncio.to_thread(self.work, subject, frames, final):
            subject.changed[block] = mesh  # Keeps its turn when it changed before.
        now = time.monotonic()
        due = [block for block in subject.changed if final or self.rested(subject, block, now)]
        # What is not on screen yet comes first.
        due.sort(key=lambda block: block in subject.shown)
        for block in due if final else due[:BLOCKS]:
            vertices, triangles = subject.changed.pop(block)
            data = self.packet(subject, block, vertices, triangles)
            if data is None:
                continue
            subject.sent[block] = (now, subject.sent.get(block, (now, 0))[1] + 1)
            self.archive.offer(sensor, data)
            await self.send(envelope(sensor, data))

    @staticmethod
    def rested(subject: Subject, block: Coords, now: float) -> bool:
        if block not in subject.sent:
            return True
        last, times = subject.sent[block]
        return now - last >= min(LONGEST, AGAIN * SLOWER ** (times - 1))

    @staticmethod
    def packet(
        subject: Subject, block: Coords, vertices: np.ndarray, triangles: np.ndarray
    ) -> bytes | None:
        try:
            key = anchor(block)
        except ValueError:
            return None
        if not len(triangles):
            if block not in subject.shown:
                return None
            subject.shown.discard(block)
            return Packet("remove", ms(), anchor=key).encode()
        kind = "update" if block in subject.shown else "add"
        subject.shown.add(block)
        values = tuple(np.asarray(vertices, dtype=np.float32).ravel().tolist())
        indices = tuple(np.asarray(triangles).ravel().tolist())
        return Packet(kind, ms(), values=values, anchor=key, indices=indices).encode()

    async def finish(self, sensor: str, camera: Camera | None) -> None:
        """Send what still waits. A stopped scan lets its volume go, a lost phone's stays a while."""
        subject = self.subjects[sensor]
        now = time.monotonic()
        if camera is None and subject.gone is not None:
            if now - subject.gone < RETURN:
                return
        else:
            await self.step(sensor, camera, final=True)
            if camera is None:
                subject.gone = now
                return
        self.subjects.pop(sensor, None)
        line = {
            "event": "shape",
            "sensor": sensor,
            "frames": subject.frames,
            "blocks": len(subject.shown),
            "msPerFrame": round(1000 * subject.spent / max(1, subject.frames), 1),
        }
        print(json.dumps(line), flush=True)

    async def run(self, cameras: dict[str, Camera]) -> None:
        while True:
            if not self.subjects:
                self.offered.clear()
                await self.offered.wait()
            await asyncio.sleep(TICK)
            for sensor in list(self.subjects):
                camera = cameras.get(sensor)
                try:
                    if camera is None or not camera.scanning:
                        await self.finish(sensor, camera)
                    else:
                        self.subjects[sensor].gone = None
                        await self.step(sensor, camera)
                except Exception:
                    logger.warning("Shape unavailable", exc_info=True)
                    self.subjects.pop(sensor, None)
