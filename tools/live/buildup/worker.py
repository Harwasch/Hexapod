"""One subscriber per scene. Only the derived previews go through the scene API."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import struct
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import aiohttp
import cv2
import numpy as np
from livekit import rtc
from livekit.rtc.participant import PublishDataError
from PIL import Image

from buildup.geometry import Cloud, Frame, Selector, fit, supported_depth
from buildup.mesh import MeshArchive
from link import ms, post, scene_headers
from protocol import Packet

logger = logging.getLogger(__name__)


def intrinsics(timing: dict[str, Any]) -> np.ndarray:
    k = np.array(timing["k"], dtype=float)
    if (
        k.shape != (4,)
        or not np.all((k[:2] >= 0.1) & (k[:2] <= 10))
        or not np.all((k[2:] >= 0) & (k[2:] <= 1))
    ):
        raise ValueError("Invalid preview intrinsics")
    return k


def valid_pose(values: np.ndarray) -> bool:
    return bool(
        values.shape == (7,)
        and np.isfinite(values).all()
        and np.abs(values).max() < 2000
        and 0.9 < np.linalg.norm(values[3:]) < 1.1
    )


def valid_depth(packet: Packet) -> np.ndarray | None:
    mm = np.array(packet.indices, dtype=np.uint16).reshape(packet.height, packet.width)
    mm = supported_depth(mm)
    return mm if np.any((mm >= 150) & (mm <= 10000)) else None


@dataclass
class Camera:
    poses: deque[Packet] = field(default_factory=lambda: deque(maxlen=60))
    depths: deque[Packet] = field(default_factory=lambda: deque(maxlen=24))
    selector: Selector = field(default_factory=Selector)
    k: np.ndarray | None = None
    last_frame: int = 0
    received: int = 0
    scanning: bool = False

    def update(self, topic: str, data: bytes) -> None:
        if topic in ("pose", "depth"):
            p = Packet.decode(data)
            if topic == "pose" and p.kind == topic:
                if valid_pose(np.array(p.values)):
                    self.poses.append(p)
            elif topic == "depth" and p.kind == topic and p.width and p.height:
                self.depths.append(p)
        elif topic == "frame":
            timing = json.loads(data)
            self.k = intrinsics(timing)
            self.last_frame = int(timing["ms"])
            self.received = ms()
        elif topic == "budget":
            self.scanning = json.loads(data)["level"] == "Scan"

    def match(self, timestamp: int) -> tuple[int, np.ndarray, np.ndarray] | None:
        if not self.scanning or self.k is None or not self.depths or not self.poses:
            return None
        # Video metadata when available. Otherwise use the most recent frame notice
        # on the same sensor clock. Never project stale depth across track switches.
        if ms() - self.received > 500:
            return None
        stamp = timestamp or self.last_frame
        depth = min(self.depths, key=lambda p: abs(p.ms - stamp))
        pose = min(self.poses, key=lambda p: abs(p.ms - depth.ms))
        if abs(depth.ms - stamp) > 100 or abs(pose.ms - depth.ms) > 60:
            return None
        values = np.array(pose.values)
        values[3:] /= np.linalg.norm(values[3:])
        if not self.selector.candidate(stamp, values):
            return None
        mm = valid_depth(depth)
        return (stamp, values, mm) if mm is not None else None

    def still(self, sid: str, data: bytes) -> Frame | None:
        # Scan-only startup JPEG arrives on the same reliable lane as its depth.
        # The first lossy pose or the video keyframe can still be in transit.
        if len(data) >= 15 * 1024:
            return None
        timing = json.loads(data)
        stamp = int(timing["ms"])
        depth = next((d for d in self.depths if d.ms == stamp), None)
        if depth is None:
            return None
        mm = valid_depth(depth)
        pose = np.array(timing["pose"], dtype=float)
        if mm is None or not valid_pose(pose):
            return None
        pose[3:] /= np.linalg.norm(pose[3:])
        if not self.selector.candidate(stamp, pose):
            return None
        with Image.open(
            io.BytesIO(base64.b64decode(timing["jpeg"], validate=True)), formats=["JPEG"]
        ) as image:
            if image.width > 640 or image.height > 640:
                return None
            rgb = np.asarray(image.convert("RGB"))
        return Frame(sid, stamp, pose, intrinsics(timing), mm, rgb, ms())


def bounds(points: np.ndarray) -> list[float]:
    return np.concatenate((points.min(axis=0), points.max(axis=0))).tolist()


class Writer:
    def __init__(self, scene: str, room: rtc.Room):
        self.scene = scene
        self.room = room
        self.lock = asyncio.Lock()
        self.retired: set[str] = set()

    async def commit(self, element: dict[str, Any], blob: bytes, expected: int = 0) -> int:
        async with self.lock:
            if any(
                ref.split(":")[1] in self.retired
                for ref in [element["id"], *element["evidenceRefs"]]
                if ref.startswith("kf:")
            ):
                raise aiohttp.ClientError("Retired scan")
            payload = {
                "op": "upsert",
                "element": element,
                "previewBase64": base64.b64encode(blob).decode(),
                "expectedVersion": expected,
            }
            result = await post(self.scene + "/versions", payload)
            version = result["version"]
            created = result["createdAt"]
            delta = {
                "op": "upsert",
                "version": version,
                "ms": int(datetime.fromisoformat(created).timestamp() * 1000),
                "element": dict(element, version=version, createdAt=created, supersededAt=None),
            }
            await self.room.local_participant.publish_data(
                json.dumps(delta), topic="state", reliable=True
            )
            return version

    async def remove(self, key: str) -> int:
        async with self.lock:
            result = await post(self.scene + "/versions", {"op": "remove", "id": key})
            created = result["createdAt"]
            delta = {
                "op": "remove",
                "id": key,
                "version": result["version"],
                "ms": int(datetime.fromisoformat(created).timestamp() * 1000),
            }
            await self.room.local_participant.publish_data(
                json.dumps(delta), topic="state", reliable=True
            )
            return int(result["version"])

    async def elements(self) -> list[dict[str, Any]]:
        async with (
            aiohttp.ClientSession(headers=scene_headers()) as http,
            http.get(self.scene + "/elements") as response,
        ):
            response.raise_for_status()
            rows: list[dict[str, Any]] = await response.json()
            return rows


@dataclass
class Tile:
    frames: list[Frame]
    cloud: Cloud

    def element(self) -> dict[str, Any]:
        return {
            "id": "tile:" + self.frames[0].id,
            "class": "spz",
            "layer": "photo",
            "pose": [0, 0, 0, 0, 0, 0, 1],
            "bounds": bounds(self.cloud.means),
            "provenance": "inferred",
            "evidenceRefs": [f.id for f in self.frames],
        }


Refine = Callable[[Tile, int, Writer], Awaitable[None]]


class Builder:
    def __init__(self, writer: Writer, refine: Refine | None):
        self.writer = writer
        self.refine = refine
        self.queue: asyncio.Queue[tuple[Tile, int]] = asyncio.Queue(maxsize=2)
        self.available = asyncio.Event()
        self.pending: dict[str, list[tuple[Frame, np.ndarray]]] = {}

    async def add(self, frame: Frame) -> None:
        samples = frame.samples()
        element = {
            "id": frame.id,
            "class": "keyframe",
            "layer": "photo",
            "pose": frame.pose.tolist(),
            "bounds": bounds(samples[:, :3]),
            "provenance": "observed",
            "evidenceRefs": [frame.sensor],
            # Sensor clock, and this worker's receipt on the server clock.
            "deviceMs": frame.ms,
            "receivedMs": frame.received or ms(),
        }
        await self.writer.commit(element, frame.patch())
        batch = self.pending.setdefault(frame.sensor, [])
        batch.append((frame, samples))
        self.available.set()

    async def publish(self) -> None:
        while True:
            await self.available.wait()
            await asyncio.sleep(2)
            self.available.clear()
            batches, self.pending = self.pending, {}
            for batch in batches.values():
                try:
                    tile = Tile(
                        [f for f, _ in batch], await asyncio.to_thread(fit, [s for _, s in batch])
                    )
                    version = await self.writer.commit(
                        tile.element(), await asyncio.to_thread(tile.cloud.spz)
                    )
                    if self.refine:
                        if self.queue.full():
                            self.queue.get_nowait()
                        self.queue.put_nowait((tile, version))
                except (aiohttp.ClientError, PublishDataError, TimeoutError):
                    logger.warning("Tile unavailable, retaining projected photos")

    async def improve(self) -> None:
        if not self.refine:
            return
        while True:
            tile, version = await self.queue.get()
            try:
                await self.refine(tile, version, self.writer)
            except (aiohttp.ClientError, PublishDataError, OSError, ValueError, RuntimeError):
                logger.warning("Refinement unavailable or superseded, keeping local preview")


async def run(scene: str, ready: Path | None = None, refine: Refine | None = None) -> None:
    from buildup.places import follow

    cv2.setNumThreads(1)
    grant = await post(scene + "/token", {"role": "worker"})
    room = rtc.Room()
    builder = Builder(Writer(scene, room), refine)
    archive = MeshArchive(builder.writer)
    cameras: dict[str, Camera] = {}
    tasks: set[asyncio.Future[None]] = set()

    async def add(frame: Frame) -> None:
        try:
            await builder.add(frame)
        except (aiohttp.ClientError, PublishDataError, TimeoutError):
            logger.warning("Keyframe unavailable")

    def schedule(job: Awaitable[None]) -> None:
        task = asyncio.ensure_future(job)
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    def packet(p: rtc.DataPacket) -> None:
        if not p.participant or not p.participant.identity.startswith("sensor:") or not p.topic:
            return
        sid = p.participant.identity[7:]
        if sid in builder.writer.retired:
            return
        try:
            if sid not in cameras:
                cameras[sid] = Camera()
            camera = cameras[sid]
            if p.topic == "mesh":
                archive.offer(sid, p.data)
                return
            if p.topic == "still":
                still = camera.still(sid, p.data)
                if still and camera.selector.accept(still):
                    schedule(add(still))
            else:
                camera.update(p.topic, p.data)
                # Fixed RGB-only feeds cannot contribute to RGB-D fusion.
                if p.topic in ("frame", "budget"):
                    for pub in p.participant.track_publications.values():
                        wanted = camera.scanning and camera.k is not None
                        if pub.subscribed != wanted:
                            pub.set_subscribed(wanted)
        except (
            KeyError,
            ValueError,
            TypeError,
            OverflowError,
            struct.error,
            OSError,
            Image.DecompressionBombError,
        ):
            return

    async def video(track: rtc.Track, sid: str, camera: Camera) -> None:
        stream = rtc.VideoStream(track, capacity=1)
        try:
            async for event in stream:
                match = camera.match(event.metadata.user_timestamp if event.metadata else 0)
                if not match or camera.k is None:
                    continue
                stamp, pose, depth = match
                image = event.frame.convert(rtc.VideoBufferType.RGB24)
                rgb: np.ndarray = np.frombuffer(image.data, np.uint8).reshape(
                    image.height, image.width, 3
                )
                rgb = cv2.resize(
                    rgb,
                    (640, round(640 * image.height / image.width)),
                    interpolation=cv2.INTER_AREA,
                )
                frame = Frame(sid, stamp, pose, camera.k, depth, rgb, ms())
                if camera.selector.accept(frame):
                    await add(frame)
        finally:
            await stream.aclose()

    def subscribed(
        track: rtc.Track, pub: rtc.RemoteTrackPublication, person: rtc.RemoteParticipant
    ) -> None:
        if person.identity.startswith("sensor:") and isinstance(track, rtc.RemoteVideoTrack):
            sid = person.identity[7:]
            schedule(video(track, sid, cameras.setdefault(sid, Camera())))

    room.on("track_subscribed", subscribed)
    room.on("data_received", packet)
    room.on("participant_disconnected", lambda person: cameras.pop(person.identity[7:], None))
    await room.connect(grant["url"], grant["token"], options=rtc.RoomOptions(auto_subscribe=False))
    if ready:
        ready.touch()

    async def watch_room() -> None:
        while room.isconnected():
            await asyncio.sleep(2)
        raise ConnectionError("Room disconnected")

    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(builder.publish())
            group.create_task(builder.improve())
            group.create_task(follow(builder.writer))
            group.create_task(archive.run())
            group.create_task(watch_room())
    finally:
        for task in tasks:
            task.cancel()
        await room.disconnect()
