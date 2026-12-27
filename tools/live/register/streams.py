"""Keep decoded pixels bound to the current publication for each sensor."""

import asyncio
import json
from collections.abc import Callable, Coroutine
from typing import Any

import numpy as np
from livekit import rtc

from buildup.geometry import COLORS, decoded_rgb
from buildup.worker import yuv_planes


class FrameColors:
    """Keep the encoder's range and matrix with its authenticated publisher."""

    def __init__(self) -> None:
        self.by_sensor: dict[str, str] = {}

    def data(self, packet: rtc.DataPacket) -> None:
        sender = packet.participant
        if packet.topic != "frame" or not sender or not sender.identity.startswith("sensor:"):
            return
        try:
            body = json.loads(packet.data)
        except (ValueError, TypeError):
            return
        color = body.get("color") if isinstance(body, dict) else None
        if isinstance(color, str) and color in COLORS:
            self.by_sensor[sender.identity[7:]] = color

    def leave(self, person: rtc.RemoteParticipant) -> None:
        if person.identity.startswith("sensor:"):
            self.by_sensor.pop(person.identity[7:], None)

    def rgb(self, sid: str, frame: rtc.VideoFrame) -> np.ndarray:
        if color := self.by_sensor.get(sid):
            return decoded_rgb(yuv_planes(frame), color)
        # Older publishers omit color and use LiveKit's default video matrix.
        converted = frame.convert(rtc.VideoBufferType.RGB24)
        return np.frombuffer(converted.data, np.uint8).reshape(frame.height, frame.width, 3)


def follow_video(
    room: rtc.Room,
    tasks: set[asyncio.Task],
    read: Callable[[str, rtc.Track], Coroutine[Any, Any, None]],
) -> None:
    # An unsubscribed VideoStream can keep yielding frames when WebRTC
    # recycles its receiver for another participant. Do not wait for EOF.
    active: dict[str, tuple[str, asyncio.Task]] = {}

    def retire(
        person: rtc.RemoteParticipant, pub: rtc.RemoteTrackPublication | None = None
    ) -> None:
        current = active.get(person.identity)
        if current and (pub is None or current[0] == pub.sid):
            active.pop(person.identity)
            current[1].cancel()

    @room.on("track_subscribed")
    def subscribe(
        track: rtc.Track, pub: rtc.RemoteTrackPublication, person: rtc.RemoteParticipant
    ) -> None:
        if person.identity.startswith("sensor:") and track.kind == rtc.TrackKind.KIND_VIDEO:
            retire(person)
            task = asyncio.create_task(read(person.identity[7:], track))
            active[person.identity] = pub.sid, task
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    room.on("track_unsubscribed", lambda _, pub, person: retire(person, pub))
    room.on("track_unpublished", lambda pub, person: retire(person, pub))
    room.on("participant_disconnected", retire)
