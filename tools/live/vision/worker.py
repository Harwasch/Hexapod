"""Room worker: camera positions and depth for browser sensors that have none.

`python -m vision <scene URL>` joins the place's room as a worker, watches every
`browser` sensor that is scanning without a position of its own (WebXR browsers send
`pose`; this worker leaves them alone), pairs its decoded frames to their notices by
luma print, as the live builder does, and every few keyframes asks the GPU for that
window's cameras and depth. Each new camera goes back into the room for that sensor:

`geometry.v1` envelopes (protocol v1.10) holding the v1 pose and depth packets at the
frame's own `ms`, sent as `worker:vision`, the one identity buildup trusts for another
participant's geometry. Buildup pairs them with that sensor's own video and stills.

Estimated, not measured: scale comes from a metric depth model on every window,
and position and turn from the overlap with the last window.
GPU time is reserved from the same daily live budget as the preview refinement and
settled after each call.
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
from buildup.geometry import COLORS, decoded_rgb
from buildup.worker import Camera, VideoPairing, yuv_planes
from link import join, post
from protocol import Packet
from vision.track import Track, camera_up, depth_grid, gl_from_w2c, metric_scale, pose7

logger = logging.getLogger(__name__)

#: Keyframe spacing on the sensor clock.
TOPIC = "geometry.v1"
KEY_MS = 330
#: New keyframes per window, and how many of the previous window's it repeats.
STEP, OVERLAP = 5, 3
#: Older keyframes a window may also repeat, so a track that comes back to a view is held
#: to where it first saw it. 0: only the last window's.
ANCHORS = 0
#: An older view helps while it still overlaps the newest: this near, within 40 degrees.
ANCHOR_M, ANCHOR_COS = 1.5, 0.766
#: Longer side of the frames sent to the GPU (DA3's processing size is about 504).
MODEL_SIDE = 518
#: About 20 s of keyframes, far past any GPU wait.
PENDING = 64
#: A first reply slower than this waited for the GPU to start (warm ones take 2-4 s).
COLD_S = 6.0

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
    # Keyframes no window has taken yet, and the last ones a window placed.
    pending: deque[Key] = field(default_factory=lambda: deque(maxlen=PENDING))
    tail: list[Key] = field(default_factory=list)
    overlap: int = OVERLAP
    anchors: int = ANCHORS
    # Placed keyframes the track still knows, for `anchored`.
    placed: dict[int, Key] = field(default_factory=dict)
    color: str = "bt601-video"
    warmed: bool = False
    last_key: int = 0
    track: Track = field(default_factory=Track)
    busy: bool = False

    def next_window(self) -> list[Key] | None:
        """The placed keys that hold the overlap, then STEP new ones, or None for now.

        More than STEP arrive while the GPU works on the last window. They are thinned
        evenly, keeping the newest, so the track stays live and never loses its overlap."""
        if len(self.pending) < STEP:
            return None
        pick = np.linspace(0, len(self.pending) - 1, STEP + 1)[1:].round().astype(int)
        if len(self.pending) == STEP:
            pick = np.arange(STEP)
        fresh = [self.pending[i] for i in pick]
        self.pending.clear()
        return self.anchored() + self.tail + fresh

    def anchored(self) -> list[Key]:
        """Up to `anchors` placed keys that saw what the newest one sees, oldest first."""
        cameras = self.track.cameras
        if not self.anchors or not self.tail or self.tail[-1].ms not in cameras:
            return []
        now = cameras[self.tail[-1].ms]
        first = self.tail[0].ms
        near = [
            ms
            for ms, c in cameras.items()
            if ms < first
            and ms in self.placed
            and np.linalg.norm(c[:3, 3] - now[:3, 3]) < ANCHOR_M
            and c[:3, 2] @ now[:3, 2] > ANCHOR_COS
        ]
        if not near:
            return []
        pick = np.linspace(0, len(near) - 1, min(self.anchors, len(near))).round().astype(int)
        return [self.placed[ms] for ms in np.array(sorted(near))[pick].tolist()]

    def took(self, keys: list[Key]) -> None:
        """The window placed: hold its end for the next overlap, all of it for anchors."""
        self.tail = keys[-self.overlap :]
        if self.anchors:
            self.placed |= {k.ms: k for k in keys}
            self.placed = {ms: k for ms, k in self.placed.items() if ms in self.track.cameras}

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
                body = json.loads(p.data)
                if p.topic == "budget":
                    b.fixed = body.get("fixed") is True
                elif body.get("color") in COLORS:
                    b.color = body["color"]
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
                pixels = decoded_rgb(yuv_planes(event.frame), b.color)
                h, w = pixels.shape[:2]
                b.pending.append(Key(stamp, jpeg(pixels, MODEL_SIDE), h > w, b.up()))
                if not b.busy and (keys := b.next_window()):
                    b.busy = True
                    asyncio.ensure_future(self.window(sid, b, keys))
        finally:
            pairing.report()
            await stream.aclose()

    async def window(self, sid: str, b: Browser, keys: list[Key]) -> None:
        try:
            # Metric depth for the first window, and for every one the scale pulls toward.
            metric = b.track.pull > 0 or not b.track.cameras
            began = time.monotonic()
            result = await self.remote([k.jpeg for k in keys], metric)
            cold = not b.warmed and time.monotonic() - began > COLD_S
            b.warmed = True
            if cold and not b.track.cameras:
                # The GPU was starting (about 20 s) while the camera walked on. Start the
                # track from here: nothing overlaps across a gap that long.
                b.pending.clear()
                return
            await self.place(sid, b, keys, result)
            # Only now: after a lost window the next one still overlaps the track.
            b.took(keys)
        except Exception as error:  # noqa: BLE001 - one lost window never stops the track
            logger.warning("Vision window failed (%s)", type(error).__name__)
        finally:
            b.busy = False

    async def place(self, sid: str, b: Browser, keys: list[Key], result: bytes) -> None:
        with np.load(io.BytesIO(result), allow_pickle=False) as out:
            depth, extrinsics = out["depth"].astype(np.float32), out["extrinsics"]
            metric = out.get("metric", None)
        h, w = depth.shape[1:]
        cameras = [gl_from_w2c(e) for e in extrinsics]
        metres = None
        if metric is not None:
            # Every frame of the window (older apps sent the first alone): one frame's
            # monocular metres are too noisy to set the whole track's scale.
            frames = metric if metric.ndim == 3 else metric[None]
            resized = np.stack([cv2.resize(m.astype(np.float32), (w, h)) for m in frames])
            metres = metric_scale(depth[: len(resized)], resized)
        placed = b.track.add(
            [k.ms for k in keys], cameras, list(depth), up=keys[0].up, metres=metres
        )
        if not placed:
            if b.track.cameras:
                b.track.cameras.clear()  # lost the overlap: start again from the next window
            return
        for stamp, c2w, d in placed:
            portrait = next(k.portrait for k in keys if k.ms == stamp)
            gw, gh, mm = depth_grid(d, portrait)
            pose = Packet("pose", stamp, tuple(pose7(c2w)))
            depth_packet = Packet(
                "depth", stamp, indices=tuple(int(v) for v in mm.ravel()), width=gw, height=gh
            )
            await self.publish(sid, pose, reliable=False)
            await self.publish(sid, depth_packet)

    async def publish(self, sid: str, packet: Packet, *, reliable: bool = True) -> None:
        """One estimate for the named sensor on `geometry.v1` (protocol v1.10): its own
        video, frame notices and stills stay the sensor's; buildup pairs them."""
        await self.room.local_participant.publish_data(
            envelope(sid, packet), topic=TOPIC, reliable=reliable
        )


def envelope(sid: str, packet: Packet) -> bytes:
    body = {
        "sensorId": sid,
        "estimated": True,
        "packet": base64.b64encode(packet.encode()).decode("ascii"),
    }
    return json.dumps(body, separators=(",", ":")).encode()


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
    # Buildup trusts estimates from this exact identity alone.
    grant = await post(scene + "/token", {"role": "worker", "worker": "vision"})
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
