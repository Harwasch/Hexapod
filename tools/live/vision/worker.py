"""Room worker: camera positions and depth for browser sensors that have none.

`python -m vision <scene URL>` joins the place's room as a worker, watches every
`browser` sensor that is scanning without a position of its own (WebXR browsers send
`pose`; this worker leaves them alone), pairs its decoded frames to their notices by
luma print, as the live builder does, and every few keyframes asks the GPU for that
window's cameras and depth. Each new camera goes back into the room for that sensor:

- `vision/<sensor>/pose` and `vision/<sensor>/depth`: the v1 binary packets, the
  frame's own `ms`, so the live builder can pair them with its video.
- `vision/<sensor>/still`: `{ms, k, pose, jpeg}` like the phone's `still`, under
  15 KiB, so a builder that has already passed that frame still gets a photo.

Estimated, not measured: scale comes from a metric depth model on the first window,
and later windows are fitted to the overlap. GPU time is reserved from the same
daily live budget as the preview refinement and settled after each call.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import os
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import cv2
import numpy as np
from livekit import rtc

from buildup.budget import Budget, GpuMeter, sensor_kind
from buildup.worker import Camera, VideoPairing
from link import join, post
from protocol import Packet
from vision.track import Track, camera_up, depth_grid, gl_from_w2c, metric_scale, pose7

logger = logging.getLogger(__name__)

#: Keyframe spacing on the sensor clock.
KEY_MS = 330
#: New keyframes per window, and how many of the previous window's it repeats.
STEP, OVERLAP = 5, 3
#: Longer side of the frames sent to the GPU (DA3's processing size is about 504).
MODEL_SIDE = 518
#: The `still` JPEG: at most 320 px wide, the whole message under 15 KiB.
STILL_SIDE, STILL_BYTES = 320, 15 * 1024 - 512

Remote = Callable[[list[bytes], bool], Awaitable[bytes]]


@dataclass
class Key:
    ms: int
    jpeg: bytes
    portrait: bool
    up: np.ndarray | None


@dataclass
class Browser:
    """One browser sensor: its notices, motion, keyframes and track."""

    camera: Camera = field(default_factory=Camera)
    gravity: tuple[list[float], int] | None = None
    own_pose: bool = False
    # Left standing still: placed once by tools/live/register, not tracked here.
    fixed: bool = False
    keys: deque[Key] = field(default_factory=lambda: deque(maxlen=STEP + OVERLAP))
    fresh: int = 0
    last_key: int = 0
    track: Track = field(default_factory=Track)
    busy: bool = False

    def estimating(self) -> bool:
        return self.camera.scanning and not self.own_pose and not self.fixed

    def up(self) -> np.ndarray | None:
        if self.gravity is None:
            return None
        try:
            return camera_up(*self.gravity)
        except (ValueError, TypeError, ZeroDivisionError):
            return None


def jpeg(rgb: np.ndarray, side: int, quality: int = 90) -> bytes:
    h, w = rgb.shape[:2]
    scale = side / max(h, w)
    small = cv2.resize(rgb, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    ok, data = cv2.imencode(".jpg", small[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("JPEG encode failed")
    return data.tobytes()


def still_message(stamp: int, k: list[float], pose: list[float], frame: bytes) -> bytes | None:
    """The `still` body for this frame at the largest JPEG that fits, or None."""
    decoded = cv2.imdecode(np.frombuffer(frame, np.uint8), cv2.IMREAD_COLOR)
    if decoded is None:
        return None
    rgb = decoded[:, :, ::-1]
    for side, quality in ((STILL_SIDE, 80), (STILL_SIDE, 60), (256, 60), (200, 55)):
        body = {"ms": stamp, "k": k, "pose": pose}
        body["jpeg"] = base64.b64encode(jpeg(rgb, side, quality)).decode()
        data = json.dumps(body, separators=(",", ":")).encode()
        if len(data) <= STILL_BYTES:
            return data
    return None


def lens(intrinsics: np.ndarray, width: int, height: int) -> list[float]:
    return [
        float(intrinsics[0, 0] / width),
        float(intrinsics[1, 1] / height),
        float(intrinsics[0, 2] / width),
        float(intrinsics[1, 2] / height),
    ]


class Vision:
    def __init__(self, room: rtc.Room, remote: Remote) -> None:
        self.room, self.remote = room, remote
        self.browsers: dict[str, Browser] = {}

    def packet(self, p: rtc.DataPacket) -> None:
        if not p.participant or not p.participant.identity.startswith("sensor:") or not p.topic:
            return
        sid = p.participant.identity[7:]
        b = self.browsers.get(sid)
        if b is None:
            return
        try:
            if p.topic == "pose":
                b.own_pose = True
            elif p.topic == "motion":
                body = json.loads(p.data)
                g = [float(v) for v in body["g"]]
                if len(g) == 3:
                    b.gravity = (g, int(body.get("screen") or 0))
            elif p.topic in ("frame", "budget"):
                if p.topic == "budget":
                    b.fixed = json.loads(p.data).get("fixed") is True
                b.camera.update(p.topic, p.data)
                self.subscribe(p.participant, b)
        except (KeyError, ValueError, TypeError, OverflowError):
            return

    def subscribe(self, person: rtc.RemoteParticipant, b: Browser) -> None:
        wanted = b.estimating() and b.camera.k is not None
        for pub in person.track_publications.values():
            if pub.subscribed != wanted:
                pub.set_subscribed(wanted)

    async def video(self, track: rtc.Track, sid: str, b: Browser) -> None:
        stream = rtc.VideoStream(track, capacity=1)
        pairing = VideoPairing(sid)
        try:
            async for event in stream:
                if not b.estimating():
                    continue
                stamp, _ = pairing.resolve(b.camera, event)
                if not stamp or stamp - b.last_key < KEY_MS:
                    continue
                b.last_key = stamp
                rgb = event.frame.convert(rtc.VideoBufferType.RGB24)
                pixels = np.frombuffer(rgb.data, np.uint8).reshape(rgb.height, rgb.width, 3)
                frame = jpeg(pixels, MODEL_SIDE)
                b.keys.append(Key(stamp, frame, rgb.height > rgb.width, b.up()))
                b.fresh += 1
                if b.fresh >= STEP and not b.busy:
                    b.busy = True
                    asyncio.ensure_future(self.window(sid, b, list(b.keys)))
        finally:
            pairing.report()
            await stream.aclose()

    async def window(self, sid: str, b: Browser, keys: list[Key]) -> None:
        try:
            first = not b.track.cameras
            result = await self.remote([k.jpeg for k in keys], first)
            b.fresh = 0
            await self.place(sid, b, keys, result)
        except Exception as error:  # noqa: BLE001 - one lost window never stops the track
            logger.warning("Vision window failed (%s)", type(error).__name__)
        finally:
            b.busy = False

    async def place(self, sid: str, b: Browser, keys: list[Key], result: bytes) -> None:
        with np.load(io.BytesIO(result), allow_pickle=False) as out:
            depth, extrinsics, intrinsics = out["depth"], out["extrinsics"], out["intrinsics"]
            metric = out.get("metric", None)
        h, w = depth.shape[1:]
        cameras = [gl_from_w2c(e) for e in extrinsics]
        metres = None
        if metric is not None:
            resized = cv2.resize(metric, (w, h), interpolation=cv2.INTER_LINEAR)
            metres = metric_scale(depth[0], resized)
        placed = b.track.add(
            [k.ms for k in keys], cameras, list(depth), up=keys[0].up, metres=metres
        )
        if not placed:
            if b.track.cameras:
                b.track.cameras.clear()  # lost the overlap: start again from the next window
            return
        by_ms = {k.ms: k for k in keys}
        for stamp, c2w, d in placed:
            key = by_ms[stamp]
            index = next(i for i, k in enumerate(keys) if k.ms == stamp)
            pose = pose7(c2w)
            k = lens(intrinsics[index], w, h)
            gw, gh, mm = depth_grid(d, key.portrait)
            await self.publish(
                sid, "pose", Packet("pose", stamp, tuple(pose)).encode(), reliable=False
            )
            depth_packet = Packet(
                "depth", stamp, indices=tuple(int(v) for v in mm.ravel()), width=gw, height=gh
            )
            await self.publish(sid, "depth", depth_packet.encode())
            body = still_message(stamp, k, pose, key.jpeg)
            if body is not None:
                await self.publish(sid, "still", body)

    async def publish(self, sid: str, kind: str, data: bytes, *, reliable: bool = True) -> None:
        await self.room.local_participant.publish_data(
            data, topic=f"vision/{sid}/{kind}", reliable=reliable
        )


async def run(scene: str, remote: Remote) -> None:
    room = rtc.Room()
    vision = Vision(room, remote)
    kind = sensor_kind(scene)
    tasks: set[asyncio.Future[None]] = set()

    async def admit(person: rtc.RemoteParticipant) -> None:
        if not person.identity.startswith("sensor:"):
            return
        sid = person.identity[7:]
        if await kind(sid) == "browser":
            vision.browsers.setdefault(sid, Browser())

    def schedule(job: Awaitable[None]) -> None:
        task = asyncio.ensure_future(job)
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    def subscribed(
        track: rtc.Track, pub: rtc.RemoteTrackPublication, person: rtc.RemoteParticipant
    ) -> None:
        sid = person.identity[7:]
        if sid in vision.browsers and isinstance(track, rtc.RemoteVideoTrack):
            schedule(vision.video(track, sid, vision.browsers[sid]))

    room.on("participant_connected", lambda person: schedule(admit(person)))
    room.on(
        "participant_disconnected", lambda person: vision.browsers.pop(person.identity[7:], None)
    )
    room.on("track_subscribed", subscribed)
    room.on("data_received", vision.packet)
    grant = await post(scene + "/token", {"role": "worker"})
    await join(room, grant, "vision", rtc.RoomOptions(auto_subscribe=False))
    for person in list(room.remote_participants.values()):
        await admit(person)
    stopped = asyncio.Event()
    room.on("disconnected", lambda *_: stopped.set())
    await stopped.wait()


def modal_remote(scene: str) -> Callable[[], Awaitable[Remote]]:
    """The deployed L4 class (`modal deploy infra/modal/live_vision.py`), metered
    against the live GPU budget. Without the budget's yes no call is made."""

    async def start() -> Remote:
        import modal

        app = os.getenv("VISION_MODAL_APP", "worldops-live-vision")
        vision = modal.Cls.from_name(app, "Vision")()
        budget, meter = Budget(scene), GpuMeter()

        async def remote(jpegs: list[bytes], metric: bool) -> bytes:
            if not await budget.allowed():
                raise RuntimeError("Live GPU budget closed")
            began = time.monotonic()
            try:
                result: bytes = await vision.window.remote.aio(jpegs, metric)
            except Exception as error:
                await budget.settle(meter.finish(began, time.monotonic()))
                raise RuntimeError("Vision accelerator unavailable") from error
            await budget.settle(meter.finish(began, time.monotonic()))
            return result

        return remote

    return start
