"""Shared publisher. Only video is renegotiated when the dial changes."""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any

import aiohttp
import cv2
import numpy as np
from livekit import rtc

from protocol import PRESETS, Dial, Packet


def ms() -> int:
    return time.time_ns() // 1_000_000


def scene_headers(*, modeling: bool = False) -> dict[str, str]:
    """Only the modeling client may send the scoped bearer to the scene API."""
    scoped = os.getenv("AGENT_WRITE_TOKEN") if modeling else None
    token = scoped or os.getenv("API_WRITE_TOKEN")
    return {"Authorization": "Bearer " + token} if token else {}


async def post(
    url: str, data: dict[str, Any], connector: aiohttp.BaseConnector | None = None
) -> dict[str, Any]:
    headers = scene_headers()
    async with (
        aiohttp.ClientSession(
            headers=headers, connector=connector, connector_owner=connector is None
        ) as session,
        session.post(url, json=data) as response,
    ):
        response.raise_for_status()
        return await response.json()


def join_failure(message: str) -> tuple[str, str]:
    """Stage and a credential-free reason for an SDK ConnectError message."""
    lower = message.lower()
    if "wait_pc_connection" in lower or "connection error" in lower:
        stage = "media"  # signalling joined; the peer connection never reached connected
    elif "signal" in lower or "websocket" in lower or "join" in lower:
        stage = "signal"
    else:
        stage = "join"
    # SDK messages can quote STUN usernames, ICE strings or headers: only a
    # fixed reason name ever reaches the logs.
    for known in ("wait_pc_connection timed out", "signal", "websocket", "timeout", "unauthorized"):
        if known in lower:
            return stage, known
    return stage, "other"


def selected_path(reports: list[list[Any]]) -> str | None:
    """The selected ICE pair's remote end as 'udp 1.2.3.4:7882 host'. Addresses only."""
    for report in reports:
        by_id = {}
        for item in report:
            kind = item.WhichOneof("stats")
            if kind:
                by_id[getattr(item, kind).rtc.id] = item
        for item in report:
            if item.WhichOneof("stats") != "transport":
                continue
            pair = by_id.get(item.transport.transport.selected_candidate_pair_id)
            if pair is None or pair.WhichOneof("stats") != "candidate_pair":
                continue
            remote = by_id.get(pair.candidate_pair.candidate_pair.remote_candidate_id)
            if remote is None or remote.WhichOneof("stats") != "remote_candidate":
                continue
            c = remote.remote_candidate.candidate
            kind = rtc.stats.IceCandidateType.Name(c.candidate_type).lower()
            return f"{c.protocol} {c.address}:{c.port} {kind}"
    return None


async def media_path(room: rtc.Room) -> str | None:
    try:
        async with asyncio.timeout(2):
            stats = await room.get_rtc_stats()
        return selected_path([stats.subscriber_stats, stats.publisher_stats])
    except Exception:  # noqa: BLE001 - diagnostics must never fail a join
        return None


async def join(
    room: rtc.Room,
    grant: dict[str, Any],
    worker: str,
    options: rtc.RoomOptions | None = None,
) -> None:
    """Connect after the SDK's own retries and log one JSON line either way."""
    scene = os.getenv("SCENE_URL", "").rsplit("/", 1)[-1] or None
    try:
        await room.connect(grant["url"], grant["token"], options=options or rtc.RoomOptions())
    except rtc.ConnectError as exc:
        stage, reason = join_failure(exc.message)
        event = {"worker": worker, "scene": scene, "stage": stage, "reason": reason}
        print(json.dumps({"event": "room_join_failed", **event}), flush=True)
        raise
    path = await media_path(room)
    print(
        json.dumps({"event": "room_joined", "worker": worker, "scene": scene, "path": path}),
        flush=True,
    )


class Publisher:
    def __init__(self, scene: str, base: str, simulated: bool, *, native_height: int | None = None):
        self.native_height = native_height
        self.scene = scene
        self.dial = Dial(base)
        self.simulated = simulated
        self.room = rtc.Room()
        self.sid = ""
        self.intrinsics: list[float] | None = None
        self.level = ""
        self.previous: np.ndarray | None = None
        self.source: rtc.VideoSource | None = None
        self.track: rtc.LocalVideoTrack | None = None
        self.report = 0
        self.last_change = 0

    async def connect(self, name: str, kind: str, sid: str | None = None) -> None:
        self.sid = (
            sid
            or (
                await post(
                    self.scene + "/sensors",
                    {"name": name, "kind": kind, "simulated": self.simulated},
                )
            )["id"]
        )
        grant = await post(self.scene + "/token", {"role": "sensor", "sensorId": self.sid})
        self.room.on("data_received", self.control)
        await self.room.connect(
            grant["url"], grant["token"], options=rtc.RoomOptions(auto_subscribe=False)
        )

    def control(self, p: rtc.DataPacket) -> None:
        if not p.participant or p.topic not in ("ping", "pin", "boost"):
            return
        sender = p.participant.identity
        if not sender.startswith(("viewer:", "worker:")):
            return
        try:
            data = json.loads(p.data)
            if not isinstance(data, dict):
                return
            if (
                p.topic == "boost"
                and sender.startswith("worker:")
                and data.get("sensorId") == self.sid
            ):
                self.dial.boost(ms(), data["ms"])
            if p.topic == "ping" and isinstance(data.get("sent"), int):
                asyncio.create_task(
                    self.room.local_participant.publish_data(
                        json.dumps({"sent": data["sent"], "remote": ms()}),
                        topic="pong",
                        reliable=False,
                        destination_identities=[sender],
                    )
                )
            if (
                sender.startswith("viewer:")
                and data.get("sensorId") == self.sid
                and p.topic == "pin"
            ):
                level = data["level"]
                if level is None or level in PRESETS:
                    self.dial.pin = level
                    self.report = 0
        except (ValueError, KeyError, TypeError):
            return

    async def send(self, packet: Packet) -> None:
        await self.room.local_participant.publish_data(
            packet.encode(), topic=packet.topic, reliable=packet.kind != "pose"
        )

    async def signal(self, topic: str, **data: Any) -> None:
        await self.room.local_participant.publish_data(
            json.dumps(data), topic=topic, reliable=topic != "frame"
        )

    async def update(self, sample: np.ndarray | None = None) -> str:
        now = ms()
        difference = 0.0
        if sample is not None:
            thumbnail = cv2.cvtColor(
                cv2.resize(sample, (32, 18), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY
            )
            if self.previous is not None:
                difference = float(cv2.absdiff(self.previous, thumbnail).mean())
            self.previous = thumbnail
        if difference >= 12 and now - self.last_change >= 1000:
            await self.signal("change", ms=now, difference=difference)
            self.last_change = now
        level = self.dial.step(now, difference)
        if level != self.level:
            self.level = level
            self.report = 0
            await self.publish_video()
        if now >= self.report:
            await self.signal("budget", level=level, pin=self.dial.pin, simulated=self.simulated)
            self.report = now + 1000
        return level

    async def publish_video(self) -> None:
        p = PRESETS[self.level]
        if self.track and self.source:
            await self.room.local_participant.unpublish_track(self.track.sid)
            self.source.close()
        height = min(self.native_height or p.height, p.height)
        self.source = rtc.VideoSource(height * 16 // 9, height)
        self.track = rtc.LocalVideoTrack.create_video_track("video", self.source)
        video = rtc.VideoEncoding(max_bitrate=(p.kbps - 80 * p.depth) * 1000, max_framerate=p.fps)
        opts = rtc.TrackPublishOptions(
            source=rtc.TrackSource.SOURCE_CAMERA,
            simulcast=False,
            video_codec=rtc.VideoCodec.VP8,
            video_encoding=video,
            frame_metadata_features=[rtc.FrameMetadataFeature.FMF_USER_TIMESTAMP],
        )
        await self.room.local_participant.publish_track(self.track, opts)

    async def frame(self, rgb: np.ndarray, stamp: int) -> None:
        assert self.source
        h = PRESETS[self.level].height
        h = min(self.native_height or h, h)
        w = h * 16 // 9
        if rgb.shape[:2] != (h, w):
            rgb = cv2.resize(rgb, (w, h))
        self.source.capture_frame(
            rtc.VideoFrame(w, h, rtc.VideoBufferType.RGB24, rgb.tobytes()),
            metadata=rtc.FrameMetadata(user_timestamp=stamp),
        )
        if self.intrinsics:
            await self.signal("frame", ms=stamp, k=self.intrinsics)
        else:
            await self.signal("frame", ms=stamp)
