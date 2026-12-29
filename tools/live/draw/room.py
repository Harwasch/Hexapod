"""Keep decoded sensor frames paired to their own notices, poses and depth."""

import asyncio
import json
import struct
from dataclasses import replace

import numpy as np
from livekit import rtc

from buildup.geometry import full_range_rgb
from buildup.worker import Camera, VideoPairing, yuv_planes
from draw.frames import Capture, Ring, Row, millis
from link import join, ms, post
from protocol import Packet, offset
from register.streams import FrameColors, follow_video


class Room:
    def __init__(self) -> None:
        self.connection: rtc.Room | None = None
        self.ring = Ring()
        self.roster: dict[str, Row] = {}
        self.cameras: dict[str, Camera] = {}
        self.colors = FrameColors()
        self.clocks: dict[str, tuple[int, float]] = {}
        self.moving: dict[str, bool] = {}

    def leave(self, person: rtc.RemoteParticipant) -> None:
        if person.identity.startswith("sensor:"):
            sid = person.identity[7:]
            self.colors.leave(person)
            self.cameras.pop(sid, None)
            self.clocks.pop(sid, None)
            self.moving.pop(sid, None)
            self.ring.leave(sid)

    def corrected(self, sid: str, stamp: int) -> int:
        return round(stamp - self.clocks.get(sid, (0, 0))[1])

    def data(self, p: rtc.DataPacket) -> None:
        if not p.participant or not p.participant.identity.startswith("sensor:"):
            return
        sid = p.participant.identity[7:]
        now = ms()
        camera = self.cameras.setdefault(sid, Camera())
        try:
            if p.topic == "pong":
                clock = json.loads(p.data)
                sent, remote = int(clock["sent"]), int(clock["remote"])
                if 0 <= now - sent < self.clocks.get(sid, (1000, 0))[0]:
                    skew = offset(sent, remote, now)
                    self.clocks[sid] = now - sent, skew
                    self.ring.retime(sid, skew, now)
            elif p.topic == "frame":
                self.colors.data(p)
                notice = json.loads(p.data)
                if "k" in notice:
                    camera.update("frame", p.data)
                else:
                    camera.last_frame = int(notice["ms"])
            elif p.topic == "budget":
                fixed = json.loads(p.data).get("fixed")
                if isinstance(fixed, bool):
                    self.moving[sid] = not fixed
            elif p.topic in ("pose", "depth"):
                packet = Packet.decode(p.data)
                if packet.kind != p.topic:
                    return
                camera.geometry(packet)
                # Geometry may cross its video on the wire.
                stamp = self.corrected(sid, packet.ms)
                raw = self.ring.frames.get(sid, {}).get(stamp)
                if raw and raw.sender_ms in (None, packet.ms):
                    self.ring.add(sid, self.paired(raw, camera, packet.ms), now)
        except (KeyError, TypeError, ValueError, struct.error, OverflowError, AttributeError):
            return

    @staticmethod
    def paired(raw: Capture, camera: Camera, stamp: int) -> Capture:
        pose = next((p.values for p in reversed(camera.poses) if p.ms == stamp), raw.pose)
        depth = raw.depth
        for d in reversed(camera.depths):
            if d.ms == stamp:
                depth = np.asarray(d.indices, np.float32).reshape(d.height, d.width) / 1000
                break
        return replace(raw, pose=pose, depth=depth)

    async def video(self, sid: str, track: rtc.Track) -> None:
        stream = rtc.VideoStream(track, capacity=1)
        pairing = VideoPairing(sid)
        camera = self.cameras.setdefault(sid, Camera())
        try:
            async for event in stream:
                sensor = self.roster.get(sid)
                if not sensor:
                    continue
                phone = sensor["kind"] == "phone"
                moving = phone or self.moving.get(sid, sensor["kind"] == "browser")
                prior = pairing.arrival
                remote, planes = pairing.resolve(camera, event)
                if moving and (not remote or pairing.arrival != prior):
                    # A latest-notice guess cannot place a moving camera.
                    continue
                remote = remote or camera.last_frame
                if not remote:
                    continue
                stamp = self.corrected(sid, remote)
                cal = sensor.get("calibration")
                if cal and millis(cal["createdAt"]) > stamp:
                    cal = None
                orientation = None
                if phone:
                    if camera.k is not None:
                        orientation = camera.calibration(remote, bool(event.rotation))
                    rgb = full_range_rgb(*(planes or yuv_planes(event.frame)))
                else:
                    rgb = self.colors.rgb(sid, event.frame)
                frame = Capture(
                    stamp, rgb, cal, moving, sender_ms=remote, phone_orientation=orientation
                )
                self.ring.add(sid, self.paired(frame, camera, remote), ms())
        finally:
            await stream.aclose()

    async def boost(self) -> None:
        room = self.connection
        if room is None:
            return
        await asyncio.gather(
            *(
                room.local_participant.publish_data(
                    json.dumps({"sensorId": identity[7:], "ms": 6000}),
                    topic="boost",
                    reliable=True,
                    destination_identities=[identity],
                )
                for identity in room.remote_participants
                if identity.startswith("sensor:")
            )
        )

    async def listen(self, scene: str) -> None:
        room = rtc.Room()
        tasks: set[asyncio.Task] = set()
        follow_video(room, tasks, self.video)
        room.on("data_received", self.data)
        room.on("participant_disconnected", self.leave)
        try:
            await join(room, await post(scene + "/token", {"role": "worker"}), "draw")
            self.connection = room
            while room.isconnected():
                await room.local_participant.publish_data(
                    json.dumps({"sent": ms()}), topic="ping", reliable=False
                )
                self.ring.trim(ms())
                await asyncio.sleep(2)
        finally:
            self.connection = None
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await room.disconnect()
