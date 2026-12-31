"""Keep decoded sensor frames paired to their own notices, poses and depth."""

import asyncio
import json
import struct
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import replace
from functools import partial

import numpy as np
from livekit import rtc

from buildup.geometry import decoded_rgb, full_range_rgb
from buildup.shape import PATH
from buildup.track import KEPT, Mark
from buildup.worker import Camera, VideoPairing, yuv_planes
from draw.frames import Capture, Planes, Ring, Row, Video
from link import join, ms, post
from protocol import Packet, offset
from register.streams import FrameColors, follow_video


def legacy_rgb(planes: Planes) -> np.ndarray:
    # Preserve LiveKit's default conversion for senders without colour notices.
    h, w = planes[0].shape
    data = np.concatenate(planes, axis=None)
    frame = rtc.VideoFrame(w, h, rtc.VideoBufferType.I420, memoryview(data))
    rgb = frame.convert(rtc.VideoBufferType.RGB24)
    return np.frombuffer(rgb.data, np.uint8).reshape(h, w, 3)


class Room:
    def __init__(self) -> None:
        self.connection: rtc.Room | None = None
        self.requested = asyncio.Event()
        self.view: Callable[[str, bool], None] | None = None
        self.ring = Ring()
        self.until = 0
        self.roster: dict[str, Row] = {}
        self.refresh: Callable[[str], asyncio.Task[None]] | None = None
        self.cameras: dict[str, Camera] = {}
        self.colors = FrameColors()
        self.clocks: dict[str, tuple[int, float]] = {}
        self.moving: dict[str, bool] = {}
        # Where the live builder says a scanning phone really was (`path.v1`).
        self.paths: dict[str, tuple[Mark, ...]] = {}

    def connected(self, person: rtc.RemoteParticipant) -> None:
        if person.identity.startswith("sensor:") and self.refresh:
            sid = person.identity[7:]
            if sid not in self.roster:
                self.cameras.setdefault(sid, Camera())
                self.refresh(sid)

    def leave(self, person: rtc.RemoteParticipant) -> None:
        if self.view and person.identity.startswith("viewer:"):
            self.view(person.identity, False)
        if person.identity.startswith("sensor:"):
            sid = person.identity[7:]
            self.colors.leave(person)
            self.cameras.pop(sid, None)
            self.clocks.pop(sid, None)
            self.moving.pop(sid, None)
            self.paths.pop(sid, None)
            self.ring.leave(sid)

    @contextmanager
    def pause(self) -> Iterator[Ring]:
        # Detach the only buffered window. Neither renewal nor late packets can
        # evict frames while a claim or its calibration reads are in flight.
        ring = self.ring
        paused = self.ring = Ring(budget=0)
        try:
            yield ring
        finally:
            if self.ring is paused:  # Close or cooldown may have discarded it.
                self.ring = ring

    def placed_rgb(self) -> set[str]:
        """Existing roster and live room signals only. No speculative sensor GET."""
        return {
            sid
            for sid, camera in self.cameras.items()
            if camera.last_frame
            and (not camera.received or ms() - camera.received < 6000)
            and not camera.depths
            and (row := self.roster.get(sid))
            and row.get("kind") != "phone"
            and (cal := row.get("calibration"))
            and cal.get("registration") == "registered"
            and cal.get("resolution")
        }

    def corrected(self, sid: str, stamp: int) -> int:
        return round(stamp - self.clocks.get(sid, (0, 0))[1])

    async def wait_for_draw(self, timeout: float) -> None:
        try:
            await asyncio.wait_for(self.requested.wait(), timeout)
        except TimeoutError:
            pass

    def data(self, p: rtc.DataPacket) -> None:
        if p.topic in ("draw-ready", "draw-open", "draw-close"):
            if p.participant and p.participant.identity.startswith("viewer:") and p.data == b"{}":
                if p.topic == "draw-ready":
                    self.requested.set()
                elif self.view and getattr(p.participant, "attributes", {}).get("draw") == "1":
                    self.view(p.participant.identity, p.topic == "draw-open")
            return
        if p.topic == PATH:
            if p.participant and p.participant.identity.startswith("worker:"):
                with suppress(KeyError, TypeError, ValueError, OverflowError):
                    sid, mark = Mark.read(p.data)
                    marks = self.paths.get(sid, ())
                    if not marks or mark.ms > marks[-1].ms:
                        self.paths[sid] = (*marks[1 - KEPT :], mark)
            return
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
                    stamp = int(notice["ms"])
                    raw = self.ring.frames.get(sid, {}).get(self.corrected(sid, stamp))
                    if raw and raw.sender_ms == stamp and raw.phone_orientation:
                        self.ring.add(sid, self.paired(raw, camera, stamp), now)
                else:
                    camera.last_frame = int(notice["ms"])
                    camera.received = now
            elif p.topic == "budget":
                budget = json.loads(p.data)
                camera.scanning = budget.get("level") == "Scan"
                fixed = budget.get("fixed")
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
        orientation = raw.phone_orientation
        if orientation and orientation[0] is None:
            # Camera.calibration can fall back to the latest lens. A draw needs
            # the exact notice, even when it arrives after the video.
            for timestamp, lens, rotation, _ in reversed(camera.notices):
                if timestamp == stamp:
                    orientation = lens, 0 if orientation[1] == 0 else rotation
                    break
        return replace(raw, pose=pose, depth=depth, phone_orientation=orientation)

    async def video(self, sid: str, track: rtc.Track) -> None:
        stream = rtc.VideoStream(track, capacity=1)
        pairing = VideoPairing(sid)
        camera = self.cameras.setdefault(sid, Camera())
        try:
            if sid not in self.roster and self.refresh:
                await asyncio.shield(self.refresh(sid))
            async for event in stream:
                sensor = self.roster.get(sid)
                if not self.until or not self.ring.budget or not sensor or ms() > self.until:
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
                orientation = None
                planes = planes or yuv_planes(event.frame)
                if phone:
                    orientation = (None, 0 if event.rotation else None)
                    pixels = Video(planes, lambda p: full_range_rgb(*p))
                elif color := self.colors.by_sensor.get(sid):
                    pixels = Video(planes, partial(decoded_rgb, color=color))
                else:
                    pixels = Video(planes, legacy_rgb)
                frame = Capture(
                    stamp, pixels, None, moving, sender_ms=remote, phone_orientation=orientation
                )
                self.ring.add(sid, self.paired(frame, camera, remote), ms())
                del frame, pixels, planes
        finally:
            await stream.aclose()

    async def settled(self) -> None:
        room = self.connection
        if room is None:
            return
        viewers = [
            identity for identity in room.remote_participants if identity.startswith("viewer:")
        ]
        if viewers:
            await room.local_participant.publish_data(
                b"{}", topic="draw-settled", reliable=True, destination_identities=viewers
            )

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
        room.on("participant_connected", self.connected)
        room.on("participant_disconnected", self.leave)
        try:
            await join(room, await post(scene + "/token", {"role": "worker"}), "draw")
            self.connection = room
            while room.isconnected():
                await room.local_participant.publish_data(
                    json.dumps({"sent": ms()}), topic="ping", reliable=False
                )
                await asyncio.sleep(2)
        finally:
            self.connection = None
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await room.disconnect()
