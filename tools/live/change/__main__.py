"""Observe a calibrated room from a worker participant: python -m change <scene URL>."""

import asyncio
import json
import logging
import struct
import sys
from typing import Any

import aiohttp
import cv2
import numpy as np
from livekit import rtc

from buildup.worker import intrinsics, valid_pose
from change.view import Camera, Frame
from change.worker import BaselinePending, Writer
from link import ms
from protocol import Packet, offset
from register.check import drifted
from register.worker import Placement


class Receiver:
    """Join video and recent auxiliary samples by authenticated sensor identity."""

    def __init__(self) -> None:
        self.placement = Placement()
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

    def calibrate(self, roster: list[dict[str, Any]]) -> None:
        # Placement consumes bridge frames separately. Keep them out of change and mover evidence.
        roster = [s for s in roster if not s.get("bridge")]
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
                # The local box renderer uses a 384x216 analysis image. Intrinsics
                # for centred, uncropped 16:9 sensors scale with preview resolution.
                fx, fy, cx, cy = cal["intrinsics"]
                pose = tuple(cal["pose"])
                if min(fx, fy, cx, cy) > 0 and np.linalg.norm(pose[3:]) > 0:
                    self.cameras[sensor["id"]] = Camera(
                        pose, (fx * 192 / cx, fy * 108 / cy, 192, 108)
                    )

        for sid in self.pending.keys() - self.cameras.keys():
            self.pending.pop(sid)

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
            elif packet.topic == "frame":
                timing = json.loads(packet.data)
                self.times[sid] = int(timing["ms"])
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
        if sid not in self.cameras:
            return
        camera = self.cameras[sid]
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
        stream = rtc.VideoStream(track, capacity=1, format=rtc.VideoBufferType.RGB24)
        try:
            async for sample in stream:
                f = sample.frame
                self.receive(
                    sid, np.frombuffer(f.data, np.uint8).reshape(f.height, f.width, 3), ms()
                )
        finally:
            await stream.aclose()


async def run(scene: str) -> None:
    writer = Writer(scene)
    receiver = Receiver()
    tasks: set[asyncio.Task[None]] = set()

    def subscribe(
        track: rtc.Track, _: rtc.RemoteTrackPublication, participant: rtc.RemoteParticipant
    ) -> None:
        if participant.identity.startswith("sensor:") and track.kind == rtc.TrackKind.KIND_VIDEO:
            task = asyncio.create_task(receiver.read(participant.identity[7:], track))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    writer.room.on("track_subscribed", subscribe)
    writer.room.on("data_received", receiver.data)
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
                if ms() >= refresh:
                    roster = await writer.request("/sensors", method="GET")
                    phones = {s["id"] for s in roster if s.get("kind") == "phone"}
                    if last_roster is not None and phones != last_roster:
                        reality = await writer.load()
                        receiver.pending.clear()
                    receiver.calibrate(roster)
                    last_roster = phones
                    await writer.room.local_participant.publish_data(
                        json.dumps({"sent": ms()}), topic="ping", reliable=False
                    )
                    if writer.queue and writer.queue.pending():
                        await writer.refine()
                    refresh = ms() + 3000
                await asyncio.sleep(0.09)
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
                await writer.publish(reality.step(stamp, frames))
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
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await writer.close()


if __name__ == "__main__":
    cv2.setNumThreads(1)
    asyncio.run(run(sys.argv[1]))
