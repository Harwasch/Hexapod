"""One surface per sensor, made of all depth so far, for viewers and for the stored place.

The phone's own mesh reaches a viewer in batches cut by triangle index, so a revised one is
another piece of the room, and one depth picture alone is rough. Here every measured depth goes
into one volume (buildup/fusion.py). Repeated phone faces can fill gaps in that same field.
What changed is sent as whole blocks of space, on topic
`shape.v1`, and the same bytes are stored as `mesh:<sensor>:<block>`: a reloaded place shows
exactly what the live view showed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import struct
import time
import zlib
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
#: Finer depth with its own pose and lens, and what the LiDAR is sure of (LiveLink FineDepth.swift).
FINE = "depth.fine.v1"
#: While these come, the 80 x 60 preview depths of the same phone are not needed, ms.
FRESH = 2000
#: Between two looks at what changed, seconds.
TICK = 0.15
#: A block on screen may change again after this long, seconds, and each time after a longer
#: wait: quick while it is new, calm once it is good.
AGAIN = 0.4
SLOWER = 1.6
LONGEST = 4.0
#: The volume's own blocks per side of one sent block: 36 cm at 3 cm voxels. Fewer things to
#: draw and to store. One with too much in it goes as its parts.
SIDE = 2
#: LiveKit's reliable lane carries 15 KiB, envelope included.
MOST = 15 * 1024 - 256
#: Blocks sent at once: about 100 KB, well inside a second of a slow link.
BLOCKS = 24
#: A pose travels on the lossy lane: how long its depth waits for it, ms.
PATIENCE = 250
#: Depths waiting while the fusion is busy. Older ones go: the next look shows the same.
WAITING = 6
#: A phone that dropped out mid-scan finds its volume again for this long, seconds. A new one
#: would send half-seen blocks over whole ones.
RETURN = 120.0

#: Version, exposure ms, width, height, pose, lens.
HEAD = "<BQHH11f"

Coords = tuple[int, int, int]
Mesh = tuple[np.ndarray, np.ndarray]


class Volume(Protocol):
    def integrate(
        self,
        pose: np.ndarray,
        k: np.ndarray,
        depth_mm: np.ndarray,
        weight: float = 1.0,
        sure: np.ndarray | None = None,
    ) -> None: ...

    def fill(self, data: bytes) -> None: ...

    def dirty(self, limit: int) -> Sequence[tuple[Coords, np.ndarray, np.ndarray]]: ...


def anchor(block: Coords) -> int:
    """A block's place in space as the packet's u32: 11, 10 and 11 bits, y in the middle.

    Counted from the far corner, so it never meets the phone's own small serial numbers.
    """
    x, y, z = block[0] + 1024, block[1] + 512, block[2] + 1024
    if not (0 <= x < 2048 and 0 <= y < 1024 and 0 <= z < 2048):
        raise ValueError("Outside the place")
    return x << 21 | y << 11 | z


def fine(data: bytes) -> Look | None:
    """A `depth.fine.v1` message, or None for one that makes no sense."""
    head = struct.calcsize(HEAD)
    if len(data) <= head:
        return None
    version, stamp, width, height, *values = struct.unpack_from(HEAD, data)
    pose, k = np.array(values[:7]), np.array(values[7:])
    norm = np.linalg.norm(pose[3:])
    if (
        version != 1
        or not (64 <= width <= 256 and 48 <= height <= 192)
        or not np.isfinite(values).all()
        or not 0.9 < norm < 1.1
        or not (np.all((k[:2] >= 0.1) & (k[:2] <= 10)) and np.all((k[2:] >= 0) & (k[2:] <= 1)))
    ):
        return None
    size = 2 * width * height + (width * height + 7) // 8
    try:
        body = zlib.decompressobj(-15).decompress(data[head:], size + 1)
    except zlib.error:
        return None
    if len(body) != size:
        return None
    pose[3:] /= norm
    depth, sure = unpacked(body, width, height)
    return Look(stamp, k, depth, 1.0, ms(), pose, sure)


def unpacked(body: bytes, width: int, height: int) -> tuple[np.ndarray, np.ndarray]:
    """2 mm steps from the last known depth in the row, 0 for unknown, low bytes then high.

    Then one bit for each depth: whether the LiDAR is sure of it.
    """
    count = width * height
    raw = np.frombuffer(body, np.uint8)
    planes = raw[: 2 * count].reshape(2, height, width).astype(np.int64)
    sure = np.unpackbits(raw[2 * count :], count=count, bitorder="little")
    code = planes[0] + (planes[1] << 8)
    known = code > 0
    folded = np.maximum(code - 1, 0)
    step = np.where(folded & 1, -(folded + 1) // 2, folded // 2)
    value = np.cumsum(np.where(known, step, 0), axis=1)
    # A row starts from the first known depth of the last row that had one.
    start = 0
    for y in range(height):
        value[y] += start
        if known[y].any():
            start = int(value[y, known[y].argmax()])
    depth = np.where(known & (value > 0) & (value < 1 << 15), 2 * value, 0).astype(np.uint16)
    return depth, sure.reshape(height, width).astype(bool)


def joined(meshes: list[Mesh]) -> Mesh:
    """One mesh of several that share the vertices along their seams."""
    if not meshes:
        return np.zeros((0, 3), np.float32), np.zeros((0, 3), np.int64)
    vertices = np.concatenate([v for v, _ in meshes])
    starts = np.cumsum([0, *(len(v) for v, _ in meshes[:-1])])
    triangles = np.concatenate(
        [
            np.asarray(t, dtype=np.int64) + start
            for (_, t), start in zip(meshes, starts, strict=True)
        ]
    )
    _, first, back = np.unique(
        np.round(vertices * 1e4).astype(np.int64), axis=0, return_index=True, return_inverse=True
    )
    return vertices[first], back.reshape(-1)[triangles]


def envelope(sensor: str, data: bytes) -> bytes:
    """Viewers take it from a worker only, for the sensor it names."""
    name = sensor.encode()
    return bytes([len(name)]) + name + data


@dataclass
class Look:
    """One depth picture, with its pose if that is known yet."""

    ms: int
    k: np.ndarray
    depth: np.ndarray
    weight: float
    came: int
    pose: np.ndarray | None = None
    # Where the LiDAR is sure of itself. None: it did not say.
    sure: np.ndarray | None = None


@dataclass
class Subject:
    volume: Volume
    waiting: deque[Look] = field(default_factory=lambda: deque(maxlen=WAITING))
    # Keep order, including batches arriving while work runs on the other thread.
    batches: deque[bytes] = field(default_factory=lambda: deque(maxlen=512))
    # Worker ms of the last finer depth.
    fine: int = -FRESH
    last: int = 0
    # What the volume holds now, by sent block and then by its own block.
    parts: dict[Coords, dict[Coords, Mesh]] = field(default_factory=dict)
    # Sent blocks with changes, oldest first, and when and how often each was sent.
    changed: OrderedDict[Coords, None] = field(default_factory=OrderedDict)
    sent: dict[Coords, tuple[float, int]] = field(default_factory=dict)
    # The anchors on screen now, by sent block.
    shown: dict[Coords, set[int]] = field(default_factory=dict)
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

    def mesh(self, sensor: str, camera: Camera, data: bytes) -> None:
        """Keep the existing raw path until depth starts. Never publish both cuts."""
        if not self.fuses(sensor):
            self.archive.offer(sensor, data, scanning=camera.mesh_scanning)
            if camera.scanning:
                self.raw(sensor, Packet.decode(data).anchor)
        if camera.scanning and not camera.fixed and len(data) < 15 * 1024:
            if self.fuses(sensor):
                self.subjects[sensor].batches.append(data)
            else:
                camera.early_mesh.append(data)

    def raw(self, sensor: str, anchor: int) -> None:
        """A batch of the phone's own mesh that came before the first depth, and was stored."""
        self.early.setdefault(sensor, set()).add(anchor)

    def replace(self, sensor: str) -> None:
        for key in self.early.pop(sensor, ()):
            self.archive.offer(sensor, Packet("remove", ms(), anchor=key).encode())

    def depth(self, sensor: str, camera: Camera, packet: Packet) -> None:
        """A depth of a scan that is recording. Its pose may still be on the way."""
        if not camera.scanning or camera.fixed or camera.k is None:
            return
        # Estimated depth (browser cameras) fuses into much less surface than its own pictures
        # show, 27 % against 64 % of a real room: those scans keep the pictures for now.
        if packet.estimated or not (64 <= packet.width <= 256 and 48 <= packet.height <= 192):
            return
        subject = self.subject(sensor, camera)
        if ms() - subject.fine < FRESH:
            return
        k = next((n[1] for n in reversed(camera.notices) if n[0] == packet.ms), camera.k)
        grid = np.array(packet.indices, dtype=np.uint16).reshape(packet.height, packet.width)
        self.take(subject, Look(packet.ms, k, grid, 1.0, ms()))

    def fine(self, sensor: str, camera: Camera, data: bytes) -> None:
        look = fine(data)
        if look is None or not camera.scanning or camera.fixed:
            return
        subject = self.subject(sensor, camera)
        subject.fine = ms()
        self.take(subject, look)

    def subject(self, sensor: str, camera: Camera | None = None) -> Subject:
        subject = self.subjects.get(sensor)
        if subject is None:
            subject = self.subjects[sensor] = Subject(self.make())
            self.replace(sensor)
            if camera:
                subject.batches.extend(camera.early_mesh)
                camera.early_mesh.clear()
        return subject

    def take(self, subject: Subject, look: Look) -> None:
        if look.ms <= subject.last and subject.last - look.ms < 10_000:
            return  # The same exposure on a second topic.
        subject.last = look.ms
        subject.waiting.append(look)
        self.offered.set()

    def ready(self, subject: Subject, camera: Camera | None) -> list[tuple]:
        """Depths whose moment is known, out of the queue."""
        frames = []
        for _ in range(len(subject.waiting)):
            look = subject.waiting.popleft()
            pose = look.pose
            if pose is None and camera:
                pose = self.pose(camera, look.ms)
            if pose is not None:
                frames.append((pose, look.k, look.depth, look.weight, look.sure))
            elif camera and ms() - look.came < PATIENCE:
                subject.waiting.append(look)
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

    def work(
        self, subject: Subject, frames: list[tuple], final: bool, batches: list[bytes]
    ) -> list[tuple[Coords, Mesh]]:
        """Off the loop: it also carries the phones."""
        began = time.perf_counter()
        for frame in frames:
            subject.volume.integrate(*frame)
        for batch in batches:
            subject.volume.fill(batch)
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
        batches = list(subject.batches)
        subject.batches.clear()
        for block, mesh in await asyncio.to_thread(self.work, subject, frames, final, batches):
            whole = (block[0] // SIDE, block[1] // SIDE, block[2] // SIDE)
            parts = subject.parts.setdefault(whole, {})
            if len(mesh[1]):
                parts[block] = mesh
            else:
                parts.pop(block, None)
            subject.changed.setdefault(whole)  # Keeps its turn when it changed before.
        now = time.monotonic()
        due = [block for block in subject.changed if final or self.rested(subject, block, now)]
        # What is not on screen yet comes first.
        due.sort(key=lambda block: block in subject.shown)
        for block in due if final else due[:BLOCKS]:
            subject.changed.pop(block)
            packets = self.packets(subject, block)
            if packets:
                subject.sent[block] = (now, subject.sent.get(block, (now, 0))[1] + 1)
            for packet in packets:
                data = packet.encode()
                self.archive.offer(sensor, data)
                await self.send(envelope(sensor, data))

    @staticmethod
    def rested(subject: Subject, block: Coords, now: float) -> bool:
        if block not in subject.sent:
            return True
        last, times = subject.sent[block]
        return now - last >= min(LONGEST, AGAIN * SLOWER ** (times - 1))

    @staticmethod
    def packets(subject: Subject, block: Coords) -> list[Packet]:
        """The block as it is now, whole or in parts, and what it no longer holds."""
        parts = subject.parts.get(block, {})
        try:
            first = anchor((block[0] * SIDE, block[1] * SIDE, block[2] * SIDE))
            own = {anchor(part): mesh for part, mesh in parts.items()}
        except ValueError:
            return []
        before = subject.shown.get(block, set())
        vertices, triangles = joined(list(parts.values()))
        if 22 + 12 * len(vertices) + 6 * len(triangles) <= MOST:
            own = {first: (vertices, triangles)} if parts else {}
        out = [
            Packet(
                "update" if key in before else "add",
                ms(),
                values=tuple(np.asarray(v, dtype=np.float32).ravel().tolist()),
                anchor=key,
                indices=tuple(np.asarray(t).ravel().tolist()),
            )
            for key, (v, t) in own.items()
        ]
        out += [Packet("remove", ms(), anchor=key) for key in sorted(before - own.keys())]
        if own:
            subject.shown[block] = set(own)
        else:
            subject.shown.pop(block, None)
            subject.parts.pop(block, None)
        return out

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
            "blocks": sum(map(len, subject.shown.values())),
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
