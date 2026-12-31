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
import contextlib
import io
import json
import logging
import os
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np
from livekit import rtc

from buildup.budget import Budget, GpuMeter, Lease, sensor_kind
from buildup.geometry import COLORS, decoded_rgb
from buildup.worker import Camera, VideoPairing, yuv_planes
from link import join, post
from protocol import Packet
from vision.depth_filter import DepthFilter
from vision.relock import Anchor, Features, recognize
from vision.track import Track, camera_up, depth_grid, gl_from_w2c, metric_scale, pose7

logger = logging.getLogger(__name__)

#: Keyframe spacing on the sensor clock.
TOPIC = "geometry.v1"
KEY_MS = 330
#: New keyframes per window, and how many of the previous window's it repeats.
STEP, OVERLAP = 5, 3
#: Longer side of the frames sent to the GPU (DA3's processing size is about 504).
MODEL_SIDE = 518
#: About 20 s of keyframes, far past any GPU wait.
PENDING = 64
#: While a backlog is worked off, every third keyframe at most: about 1 s apart, so a
#: window's cameras still see the same things.
MAX_STRIDE = 3
#: Longer without a reply and the GPU has gone back to sleep (it stays up 30 s).
AWAKE_S = 25.0
#: A page that asked for estimates keeps the GPU up by a call this often.
KEEP_S = 15.0
#: And only this long in all while it isn't scanning, however long it is left open.
IDLE_S = 600.0
#: The longest one scan may use the GPU. The page stops itself sooner (Capture.tsx); this
#: holds if it doesn't. The API's daily live GPU budget is the outer limit.
SCAN_S = 12 * 60.0
#: How often a page sends its `budget` (session.ts).
BUDGET_S = 5.0
#: Tells such a page whether the GPU is up, so nobody walks before it is.
READY_TOPIC = "vision"
#: What a start waits for the GPU with: the walk's last 20 s, as long as buildup can still
#: pair an estimate with its frame (tools/live/buildup). About a cold GPU's start.
HOLD_MS = 20_000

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
    color: str = "bt601-video"
    last_key: int = 0
    track: Track = field(default_factory=Track)
    depth_filter: DepthFilter = field(default_factory=DepthFilter)
    anchors: deque[Anchor] = field(default_factory=lambda: deque(maxlen=32))
    focals: list[float] = field(default_factory=list)
    busy: bool = False
    # Cameras placed so far, for the page's guide.
    placed: int = 0
    # Seconds this page has had the GPU kept up without scanning, and when its scan began.
    idled: float = 0.0
    scan_began: float | None = None

    def may_scan(self) -> bool:
        """Whether this scan still has GPU time. Stopping it starts the count again."""
        if not self.camera.scanning:
            self.scan_began = None
            return False
        now = time.monotonic()
        self.scan_began = now if self.scan_began is None else self.scan_began
        return now - self.scan_began < SCAN_S

    def next_window(self) -> list[Key] | None:
        """The placed keys that hold the overlap, then STEP new ones, or None for now.

        More than STEP arrive while the GPU works on the last window. A backlog is worked
        off from its oldest end, thinned to at most MAX_STRIDE, over several windows. One
        window spread over all of a long wait gets cameras many metres apart, whose size
        and overlap are both bad: after a 22 s GPU start it made the walk 46% too long."""
        if len(self.pending) < STEP:
            return None
        stride = min(MAX_STRIDE, len(self.pending) // STEP)
        taken = [self.pending.popleft() for _ in range(stride * STEP)]
        fresh = taken[stride - 1 :: stride]
        # A long outage leaves valid stamps but no reason to believe the new
        # pictures see the same scene. Don't feed stale anchors to the model.
        if self.tail and fresh[0].ms - self.tail[-1].ms > STEP * KEY_MS * MAX_STRIDE:
            return fresh
        return self.tail + fresh

    def hold(self) -> None:
        """Keep the newest HOLD_MS of what waited for the GPU to start."""
        while self.pending and self.pending[-1].ms - self.pending[0].ms > HOLD_MS:
            self.pending.popleft()

    def lens(self, intrinsics: np.ndarray, width: int, height: int) -> float:
        """The camera's focal length over its longer side, from every window so far.

        Metres are proportional to it, and it is one number for one camera, so the size
        settles as the scan goes on instead of following each window's own guess."""
        found = (intrinsics[:, 0, 0] + intrinsics[:, 1, 1]) / 2 / max(width, height)
        self.focals.extend(float(f) for f in found[-STEP:] if np.isfinite(f) and f > 0)
        return float(np.median(self.focals))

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
        self.replied: float | None = None
        self.waking: asyncio.Future[bytes] | None = None

    def awake(self) -> bool:
        return self.replied is not None and time.monotonic() - self.replied < AWAKE_S

    async def wake(self, idle: float = AWAKE_S) -> None:
        """Start the GPU without a window: a start takes about 20 s. One call for all."""
        if self.replied is not None and time.monotonic() - self.replied < idle:
            return
        if self.waking is None or self.waking.done():
            self.waking = asyncio.ensure_future(self.remote([], False))
        await asyncio.shield(self.waking)
        self.replied = time.monotonic()

    async def ready(self, sid: str, b: Browser) -> None:
        """Answer a page that wants estimates: is the GPU up? If not, again once it is."""
        try:
            up = self.awake()
            if not b.camera.scanning:
                if b.idled >= IDLE_S:
                    await self.tell(sid, None)
                    return
                b.idled += BUDGET_S
            await self.tell(sid, up)
            await self.wake(KEEP_S)
            if not up:
                await self.tell(sid, True)
        except Exception as error:  # noqa: BLE001 - the page asks again in 5 s
            logger.warning("Vision GPU did not start (%s)", type(error).__name__)
            await self.tell(sid, None)

    async def follow(self, sid: str, b: Browser, track: str) -> None:
        """Tell the person walking how it goes: pictures placed so far, and whether the last
        window still fitted on ("good") or not ("lost")."""
        with contextlib.suppress(Exception):  # only a hint: never costs the window
            await self.tell(sid, True, placed=b.placed, track=track)

    async def tell(self, sid: str, up: bool | None, **more: object) -> None:
        await self.room.local_participant.publish_data(
            json.dumps({"ready": up, **more}).encode(),
            topic=READY_TOPIC,
            reliable=True,
            destination_identities=["sensor:" + sid],
        )

    def work(self, sid: str, b: Browser) -> None:
        """The next step for this camera, if one is due. What was seen before Stop is still
        worked off after it: a short scan can be over before the GPU is up."""
        if b.busy or (b.camera.scanning and not b.may_scan()):
            return
        if not self.awake():
            if b.camera.scanning:
                b.busy = True
                asyncio.ensure_future(self.start(sid, b))
        elif keys := b.next_window():
            b.busy = True
            asyncio.ensure_future(self.window(sid, b, keys))

    async def start(self, sid: str, b: Browser) -> None:
        """Wake the GPU, then let the track go on from what the camera saw last."""
        try:
            await self.wake()
            b.hold()
        except Exception as error:  # noqa: BLE001 - tried again with the next keyframes
            logger.warning("Vision GPU did not start (%s)", type(error).__name__)
            b.pending.clear()
        finally:
            b.busy = False
        if not b.camera.scanning:
            self.work(sid, b)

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
                    if body.get("estimate") is True and not b.fixed and not b.own_pose:
                        asyncio.ensure_future(self.ready(sid, b))
                elif body.get("color") in COLORS:
                    b.color = body["color"]
                b.camera.update(p.topic, p.data)
                if p.topic == "budget":
                    b.may_scan()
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
                # Guessed moments too: the estimate is of this picture, whatever its name.
                if not stamp or stamp - b.last_key < KEY_MS:
                    continue
                b.last_key = stamp
                pixels = decoded_rgb(yuv_planes(event.frame), b.color)
                h, w = pixels.shape[:2]
                b.pending.append(Key(stamp, jpeg(pixels, MODEL_SIDE), h > w, b.up()))
                self.work(sid, b)
        finally:
            pairing.report()
            await stream.aclose()

    async def window(self, sid: str, b: Browser, keys: list[Key]) -> None:
        try:
            # Metric depth for the first window, and for every one the scale pulls toward.
            metric = b.track.pull > 0 or not b.track.cameras
            result = await self.remote([k.jpeg for k in keys], metric)
            self.replied = time.monotonic()
            await self.place(sid, b, keys, result)
            # Only now: after a lost window the next one still overlaps the track.
            b.tail = keys[-OVERLAP:]
        except Exception as error:  # noqa: BLE001 - one lost window never stops the track
            logger.warning("Vision window failed (%s)", type(error).__name__)
            await self.follow(sid, b, "lost")
        finally:
            b.busy = False
        if not b.camera.scanning:
            self.work(sid, b)

    async def place(self, sid: str, b: Browser, keys: list[Key], result: bytes) -> None:
        before = b.placed
        await self._place(sid, b, keys, result)
        await self.follow(sid, b, "good" if b.placed > before else "lost")

    async def _place(self, sid: str, b: Browser, keys: list[Key], result: bytes) -> None:
        with np.load(io.BytesIO(result), allow_pickle=False) as out:
            depth, extrinsics = out["depth"].astype(np.float32), out["extrinsics"]
            metric = out.get("metric", None)
            raw, size = out.get("metric_raw", None), out.get("metric_size", None)
            lens = out["intrinsics"]
        h, w = depth.shape[1:]
        cameras = [gl_from_w2c(e) for e in extrinsics]
        metres = None
        if metric is not None:
            # Every frame of the window (older apps sent the first alone): one frame's
            # monocular metres are too noisy to set the whole track's scale.
            frames = metric if metric.ndim == 3 else metric[None]
            if raw is not None and size is not None:
                frames = raw * (b.lens(lens, w, h) * max(size) / 300)
            resized = np.stack([cv2.resize(m.astype(np.float32), (w, h)) for m in frames])
            metres = metric_scale(depth[: len(resized)], resized)
        stamps = [k.ms for k in keys]
        anchor = None
        shared = [i for i, t in enumerate(stamps) if t in b.track.cameras]
        start = shared[-1] + 1 if shared else 0
        if start == len(keys):
            return
        # Don't use a good match on one side of a fast turn to vouch for
        # unrelated pictures on the other. A cut at the overlap boundary can
        # be recovered by recognizing the new side alone.
        for i in range(1, len(keys)):
            relative = cameras[i - 1][:3, :3].T @ cameras[i][:3, :3]
            if (
                np.trace(relative) < 1 + 2 * np.cos(np.deg2rad(50))
                or stamps[i] - stamps[i - 1] > STEP * KEY_MS * MAX_STRIDE
            ):
                if i != start:
                    return
                shared = []
        if b.track.cameras and not shared:
            if not b.anchors or metres is None:
                return
            for i in (start, len(keys) - 1):
                f = await asyncio.to_thread(Features.read, keys[i].jpeg, depth[i] * metres, lens[i])
                if f is not None:
                    recovered = await asyncio.to_thread(recognize, b.anchors, f, keys[i].up)
                    if recovered is not None:
                        anchor = (i, recovered)
                        break
            if anchor is None:
                return
        # Transform each observation out of its own moving camera before taking
        # the median. One bad accelerometer sample cannot flip the whole scan.
        ups = [
            c[:3, :3] @ k.up
            for c, k in zip(cameras, keys, strict=True)
            if k.up is not None and np.isfinite(k.up).all()
        ]
        up = cameras[0][:3, :3].T @ np.median(ups, axis=0) if ups else None
        placed = b.track.add(stamps, cameras, list(depth), up=up, metres=metres, anchor=anchor)
        if not placed:
            return
        # Both ends of a turn can be useful on the way back. Thin older
        # views in place rather than forgetting the start on a long walk.
        for stamp, prior, z in (placed[0], placed[-1]):
            i = stamps.index(stamp)
            features = await asyncio.to_thread(Features.read, keys[i].jpeg, z, lens[i])
            if features is not None:
                if len(b.anchors) == b.anchors.maxlen:
                    b.anchors = deque(list(b.anchors)[::2], maxlen=b.anchors.maxlen)
                b.anchors.append(Anchor.make(features, prior))
        for stamp, c2w, d in placed:
            portrait = next(k.portrait for k in keys if k.ms == stamp)
            if b.camera.k is not None:
                d = b.depth_filter.clean(c2w, b.camera.k, d)
            gw, gh, mm = depth_grid(d, portrait)
            if not np.any((mm >= 150) & (mm <= 10000)):
                continue
            pose = Packet("pose", stamp, tuple(pose7(c2w)))
            depth_packet = Packet(
                "depth", stamp, indices=tuple(int(v) for v in mm.ravel()), width=gw, height=gh
            )
            await self.publish(sid, pose, reliable=False)
            await self.publish(sid, depth_packet)
            b.placed += 1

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


async def modal_client() -> Any:
    """Use the live services credentials staged by scene_room.py."""
    import modal

    token = os.getenv("VISION_MODAL_TOKEN_ID", ""), os.getenv("VISION_MODAL_TOKEN_SECRET", "")
    return await modal.Client.from_credentials.aio(*token) if all(token) else None


CALL_LIMIT_S = 60  # Vision.window timeout in infra/modal/live_vision.py

#: Modal answered that it won't take the call: no container ran, so only the wait counts.
#: Named, not imported, so hub-only installs keep working without the SDK. Its ServiceError,
#: InternalError and timeouts stay out: after those the call may still be running.
REFUSED = frozenset(
    "modal.exception." + name
    for name in (
        "AuthError",
        "ConflictError",
        "InvalidError",
        "NotFoundError",
        "PermissionDeniedError",
        "ResourceExhaustedError",
    )
)


def refused(error: BaseException) -> bool:
    kind = type(error)
    return f"{kind.__module__}.{kind.__qualname__}" in REFUSED


def modal_remote(
    scene: str, *, dense: bool = False, warm_dispatched: asyncio.Event | None = None
) -> Callable[[], Awaitable[Remote]]:
    """The deployed L4 class (`modal deploy infra/modal/live_vision.py`), metered
    against the live GPU budget. Without the budget's yes no call is made."""

    async def start() -> Remote:
        import modal

        app = os.getenv("VISION_MODAL_APP", "worldops-live-vision")
        vision = modal.Cls.from_name(app, "Vision", client=await modal_client())()
        lease, meter = Lease(Budget(scene)), GpuMeter()
        # One call at a time from this room: a scan's windows follow each other.
        turn = asyncio.Lock()

        async def invoke(active: Lease, jpegs: list[bytes], metric: bool) -> bytes:
            began = time.monotonic()
            try:
                if dense:
                    result: bytes = await vision.window.remote.aio(jpegs, metric, False, True)
                else:
                    result = await vision.window.remote.aio(jpegs, metric, False)
            except (Exception, asyncio.CancelledError) as error:
                # Losing the reply doesn't stop the remote. Charge the whole
                # possible run without crediting future calls for an unknown tail.
                elapsed = time.monotonic() - began
                if refused(error):
                    active.spend(elapsed)
                else:
                    active.spend(max(CALL_LIMIT_S, elapsed) + meter.scaledown)
                if isinstance(error, asyncio.CancelledError):
                    raise
                raise RuntimeError("Vision accelerator unavailable") from error
            active.spend(meter.finish(began, time.monotonic()))
            return result

        async def remote(jpegs: list[bytes], metric: bool) -> bytes:
            if dense and not jpegs:
                # Speculation takes the turn only for the GPU call. A draw
                # joins that call, never the budget request or settlement.
                paid = meter.paid_until
                active = Lease(Budget(scene), background=True)
                async with active:
                    if turn.locked() or meter.paid_until != paid:
                        return b""  # A draw got there first.
                    # Match Vision.window's timeout. Budget limits its own round trips.
                    async with turn, asyncio.timeout(CALL_LIMIT_S):
                        if warm_dispatched:
                            warm_dispatched.set()
                        return await invoke(active, jpegs, metric)
            async with turn, lease:
                return await invoke(lease, jpegs, metric)

        return remote

    return start
