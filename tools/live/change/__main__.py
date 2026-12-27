"""Observe a calibrated room from a worker participant: python -m change <scene URL>."""

import asyncio
import json
import logging
import struct
import sys
from collections.abc import Iterator
from typing import Any

import aiohttp
import cv2
import numpy as np
from livekit import rtc

from buildup.worker import intrinsics, valid_pose
from change.objects import Objects
from change.people import People, lost
from change.view import Camera, Frame
from change.worker import BaselinePending, Message, Writer
from link import ms
from protocol import Packet, offset
from register.check import drifted
from register.streams import FrameColors, follow_video
from register.worker import Placement


class Receiver:
    """Join video and recent auxiliary samples by authenticated sensor identity."""

    def __init__(self, people: People | None = None) -> None:
        self.people = people
        self.placement = Placement()
        self.colors = FrameColors()
        self.cameras: dict[str, Camera] = {}
        self.fixed: set[str] = set()
        self.phones: set[str] = set()
        self.lenses: dict[str, tuple[float, ...]] = {}
        self.poses: dict[str, Packet] = {}
        self.depths: dict[str, Packet] = {}
        self.times: dict[str, int] = {}
        self.clocks: dict[str, tuple[int, float]] = {}
        self.pending: dict[str, Frame] = {}
        self.accepted: dict[str, int] = {}

    def disable_people(self) -> None:
        if self.people:
            if self.people.loading:
                self.people.loading.cancel()
            self.people.reset()
            self.people = None

    async def refresh(self, writer: Writer) -> list[dict[str, Any]]:
        allowed = False
        try:
            roster, allowed = await writer.roster()
        finally:
            if not allowed:
                self.disable_people()
        if allowed and self.people is None:
            self.people = People()
        self.calibrate(roster)
        if self.people:
            grant = writer.object_grant
            if not grant:
                self.people.objects = None
            else:
                if not self.people.objects or self.people.objects.grant != grant:
                    self.people.objects = None
                    rows = await writer.request("/elements", method="GET")
                    self.people.objects = Objects(grant, rows)
                    for watch in self.people.watches.values():
                        watch.latest = None
                self.people.objects.calibrate(roster)
        return roster

    def calibrate(self, roster: list[dict[str, Any]]) -> None:
        # Single-camera tracks never supply furniture votes or duplicate the
        # legacy foreground tracker. Simulated replay keeps its own path.
        if self.people:
            self.people.calibrate(roster)
            roster = [s for s in roster if s["id"] not in self.people.sources]
        # Neither eligible camera kind may fall back to the legacy tracker
        # when the place has no grant. Placement still sees their frames.
        roster = [
            s
            for s in roster
            if not s.get("bridge") and (s.get("kind") != "browser" or s.get("simulated"))
        ]
        self.cameras.clear()
        self.fixed.clear()
        self.phones = {
            s["id"] for s in roster if s.get("kind") == "phone" and not s.get("calibration")
        }
        for sensor in roster:
            cal = sensor.get("calibration")
            if sensor.get("kind") == "tapo":
                self.fixed.add(sensor["id"])
                if not cal or cal.get("registration") != "registered":
                    continue
            if cal and cal["quality"] > 0 and cal.get("registration") not in ("drift", "lost"):
                # OpenCV stores integer pixel centres. The renderer uses a 384x216
                # image with its origin at the outer corner of the first pixel.
                fx, fy, cx, cy = cal["intrinsics"]
                pose = tuple(cal["pose"])
                if cal.get("resolution"):
                    width, height = cal["resolution"]
                    cx, cy = cx + 0.5, cy + 0.5
                else:
                    width, height = 2 * cx, 2 * cy  # legacy centred calibrations
                if min(fx, fy, width, height) > 0 and np.linalg.norm(pose[3:]) > 0:
                    sx, sy = 384 / width, 216 / height
                    self.cameras[sensor["id"]] = Camera(pose, (fx * sx, fy * sy, cx * sx, cy * sy))

        for sid in self.pending.keys() - self.cameras.keys():
            self.pending.pop(sid)

    def leave(self, person: rtc.RemoteParticipant) -> None:
        if person.identity.startswith("sensor:"):
            sid = person.identity[7:]
            self.placement.leave(sid)
            if self.people:
                self.people.retire(sid)
            for cache in (
                self.times,
                self.clocks,
                self.poses,
                self.depths,
                self.accepted,
                self.pending,
            ):
                cache.pop(sid, None)

    def data(self, packet: rtc.DataPacket) -> None:
        if not packet.participant or not packet.participant.identity.startswith("sensor:"):
            return
        sid = packet.participant.identity[7:]
        now = ms()
        try:
            if packet.topic == "pong":
                body = json.loads(packet.data)
                sent, remote = int(body["sent"]), int(body["remote"])
                if 0 <= now - sent < self.clocks.get(sid, (1000, 0))[0]:
                    self.clocks[sid] = (now - sent, offset(sent, remote, now))
            elif packet.topic == "budget":
                notice = json.loads(packet.data)
                if isinstance(notice, dict) and isinstance(notice.get("fixed"), bool):
                    self.placement.budget(sid, notice["fixed"])
                    if self.people and notice["fixed"] is False:
                        self.people.retire(sid)
            elif packet.topic == "frame":
                self.colors.data(packet)
                timing = json.loads(packet.data)
                self.times[sid] = int(timing["ms"])
                self.placement.lens(sid, intrinsics(timing) if "k" in timing else None)
                self.lenses.pop(sid, None)
                if sid in self.phones and "k" in timing:
                    self.lenses[sid] = tuple(intrinsics(timing) * [384, 216, 384, 216])
            elif packet.topic in ("depth", "pose"):
                p = Packet.decode(packet.data)
                if p.kind == "depth" and p.width and p.height:
                    self.depths[sid] = p
                elif (
                    p.kind == "pose"
                    and np.isfinite(p.values).all()
                    and np.linalg.norm(p.values[3:]) > 0
                ):
                    self.poses[sid] = p
        except (struct.error, ValueError, KeyError, TypeError, OverflowError):
            return

    def receive(self, sid: str, rgb: np.ndarray, now: int) -> None:
        self.placement.offer(sid, rgb, now)
        if sid in self.phones:
            current = self.poses.get(sid)
            if (
                not current
                or sid not in self.lenses
                or not valid_pose(np.array(current.values))
                or abs(current.ms - self.times.get(sid, 0)) >= 150
            ):
                return
            self.cameras[sid] = Camera(current.values, self.lenses[sid])
        single = self.people and sid in self.people.sources
        if not single and sid not in self.cameras:
            return
        remote = self.times.get(sid)
        stamp = round(remote - self.clocks.get(sid, (0, 0))[1]) if remote else now
        # WebRTC can deliver synthetic black preroll before the first capture,
        # and repeat decoded frames under congestion. Neither is new evidence.
        if (
            not now - 500 <= stamp <= now + 100
            or stamp <= self.accepted.get(sid, -1)
            or np.ptp(rgb[::8, ::8]) < 8
        ):
            return
        self.accepted[sid] = stamp
        pose = self.poses.get(sid)
        if single and self.people:
            self.people.offer(
                sid, stamp, rgb, self.placement.fixed.get(sid), pose.values if pose else None
            )
            return
        camera = self.cameras[sid]
        if sid in self.fixed:
            if pose and drifted(np.array(camera.pose), np.array(pose.values)):
                self.pending.pop(sid, None)
                return
        elif pose and remote and abs(pose.ms - remote) < 150:
            camera = Camera(pose.values, camera.intrinsics)
        depth = self.depths.get(sid)
        mm = None
        if depth and remote and abs(depth.ms - remote) < 150:
            mm = np.array(depth.indices, np.uint16).reshape(depth.height, depth.width)
        self.pending[sid] = Frame(
            sid, stamp, camera, cv2.resize(rgb, (384, 216), interpolation=cv2.INTER_AREA), mm
        )

    async def read(self, sid: str, track: rtc.Track) -> None:
        stream = rtc.VideoStream(track, capacity=1, format=rtc.VideoBufferType.I420)
        try:
            async for sample in stream:
                self.receive(sid, self.colors.rgb(sid, sample.frame), ms())
        finally:
            await stream.aclose()


def batches(ops: list[Message]) -> Iterator[list[Message]]:
    # The API links each remove to the marked lost event immediately after it.
    start = 0
    while len(ops) - start > 128:
        end = start + 128
        if ops[end - 1]["op"] == "remove":
            end -= 1
        yield ops[start:end]
        start = end
    yield ops[start:]


async def run(scene: str) -> None:
    writer = Writer(scene)
    receiver = Receiver()
    tasks: set[asyncio.Task[None]] = set()

    follow_video(writer.room, tasks, receiver.read)
    writer.room.on("data_received", receiver.data)
    writer.room.on("participant_disconnected", receiver.colors.leave)
    writer.room.on("participant_disconnected", receiver.leave)
    try:
        connected = False
        reality = None
        delay = 0.5
        refresh = 0
        last_roster: set[str] | None = None
        while not connected or writer.room.isconnected():
            try:
                if not connected:
                    await writer.connect(subscribe=True)
                    connected = True
                    tasks.add(asyncio.create_task(receiver.placement.follow(writer)))
                if reality is None:
                    reality = await writer.load()
                    if receiver.people:
                        receiver.people.reset()
                if ms() >= refresh:
                    roster = await receiver.refresh(writer)
                    phones = {s["id"] for s in roster if s.get("kind") == "phone"}
                    if last_roster is not None and phones != last_roster:
                        reality = await writer.load()
                        receiver.pending.clear()
                        if receiver.people:
                            receiver.people.reset()
                            receiver.calibrate(roster)
                    last_roster = phones
                    await writer.room.local_participant.publish_data(
                        json.dumps({"sent": ms()}), topic="ping", reliable=False
                    )
                    if writer.queue and writer.queue.pending():
                        await writer.refine()
                    refresh = ms() + 3000
                people = receiver.people
                await asyncio.sleep(0.02 if people and people.watches else 0.09)
                # Hold a partial cohort briefly for the slower decoder.
                if (
                    0 < len(receiver.pending) < len(receiver.cameras)
                    and ms() - min(f.ms for f in receiver.pending.values()) < 140
                ):
                    continue
                frames = list(receiver.pending.values())
                receiver.pending.clear()
                # Leave a decoder jitter window before declaring a missed observation.
                stamp = max((f.ms for f in frames), default=ms() - 200)
                ops = reality.step(stamp, frames)
                if people:
                    for key, kind in reality.previous_people.items():
                        ops.extend(lost(key, kind, ms()))
                    reality.previous_people.clear()
                    ops.extend(await people.tick(reality.tiles.boxes))
                for batch in batches(ops):
                    await writer.publish(batch)
                if people and people.objects and ms() < refresh:
                    tracker = people.objects
                    writes = await asyncio.to_thread(tracker.batch, ms(), reality.tiles.boxes)
                    if writes:
                        tracker.committed(writes, await writer.commit(writes))
                delay = 0.5
            except BaselinePending:
                await asyncio.sleep(3)
            except (aiohttp.ClientError, TimeoutError) as exc:
                # A failed response can follow a committed batch. Recover the
                # durable head before analysing new frames instead of reposting.
                logging.getLogger(__name__).warning("Observation paused (%s)", type(exc).__name__)
                reality = None
                refresh = 0
                await asyncio.sleep(delay)
                receiver.pending.clear()
                delay = min(delay * 2, 8.0)
    finally:
        if receiver.people and receiver.people.loading:
            tasks.add(receiver.people.loading)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await writer.close()


if __name__ == "__main__":
    cv2.setNumThreads(1)
    asyncio.run(run(sys.argv[1]))
