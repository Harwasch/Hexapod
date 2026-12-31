"""One subscriber per scene. Only the derived previews go through the scene API."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import logging
import math
import signal
import struct
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine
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
from scipy.spatial.transform import Rotation, Slerp  # type: ignore[import-untyped]

from buildup.fusion import Fusion
from buildup.geometry import (
    COLORS,
    Cloud,
    Frame,
    Selector,
    decoded_rgb,
    fit,
    full_range_rgb,
    inverted,
    supported_depth,
    to_sensor,
    upright,
)
from buildup.mesh import MeshArchive
from buildup.pairing import COLUMNS, MATCH, ROWS, TIE_MS, best, decode_print, luma_print
from buildup.shape import FINE, PATH, TOPIC, Shapes
from link import join, ms, post, scene_headers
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


def estimated_geometry(identity: str, data: bytes, roster: set[str]) -> tuple[str, Packet] | None:
    """Only a current sensor or the exact vision principal can name that sensor."""
    if len(data) >= 15 * 1024 or (
        identity != "worker:vision" and not identity.startswith("sensor:")
    ):
        return None
    try:
        body = json.loads(data)
        if not isinstance(body, dict) or body.get("estimated") is not True:
            return None
        sid = body["sensorId"]
        if (
            not isinstance(sid, str)
            or sid not in roster
            or identity not in ("worker:vision", "sensor:" + sid)
        ):
            return None
        packet = Packet.decode(base64.b64decode(body["packet"], validate=True))
    except (KeyError, ValueError, TypeError, struct.error, RecursionError):
        return None
    if packet.kind not in ("pose", "depth"):
        return None
    packet.estimated = True
    return sid, packet


# Scan requests both the image and sceneDepth at 15 Hz with the same stamp.
# Allow at most one 60 Hz AR frame of skew, never a whole preview interval.
DEPTH_MS = 20
POSE_MS = 60
# A browser camera's estimated geometry lands seconds after its frame: up to a GPU
# start of about 20 s (HOLD_MS, tools/live/vision). Its frames are kept this
# long, as 640 px JPEGs. No other sensor keeps any.
PAST_MS = 20_000
PAST_FRAMES = 600  # 20 s at 30 fps, about 25 MB; bounds memory whatever the stamps say
# A phone's video and poses are lossy and on time; its depth is reliable and falls seconds
# behind on a clogged link. Frames worth keeping wait this many deep for theirs: about 40 s
# of a walk at the selector's spacing, 0.9 MB each.
WAITING_FRAMES = 48
# On a clogged link the video and the data drift seconds apart, either way round: this much of
# the notices, poses and depths stays, so a late video frame still finds its own.
HISTORY_S = 15
NOTICES, POSES, DEPTHS = 15 * HISTORY_S, 30 * HISTORY_S, 15 * HISTORY_S
# A browser's stamps must only go forward, so it is compared with its latest notices alone: a pan
# back over a view would otherwise find the first pass.
BROWSER_NOTICES = 24
# When the data is the later one, a phone's frame waits for the notice with its print: one frame
# in UNNAMED_MS, at most UNNAMED of them (40 s, about 0.35 MB each).
UNNAMED, UNNAMED_MS = 160, 250
# A slow scan's next notice can fit a frame better than its neighbour did: look this far past.
SETTLED_MS = 300
# A print this near is the frame's own: 0.6 at worst at the phone's lowest bitrate (500 kbps),
# while another look at the same wall scores 1.4 and up. A looser match (MATCH) needs the video
# clock to agree within CLOCK_MS, or a sweep back over a view takes the earlier one's moment.
SURE, CLOCK_MS = 1.0, 500
# The video clock is trusted this long after a frame that was recognised, us.
CLOCK_US = 1_600_000
# Browser frames arrive upright (rotation 0), so no pose is needed to turn them.
LEVEL = np.array([0, 0, 0, 0, 0, 0, 1], dtype=float)


Planes = tuple[np.ndarray, np.ndarray, np.ndarray]


@dataclass
class Unnamed:
    """A phone's video frame whose own notice has not come yet."""

    planes: Planes
    pending: bool
    received: int
    # Its print by the turn applied to it, and the newest notice that fits.
    prints: dict[int, np.ndarray] = field(default_factory=dict)
    fits: int | None = None


@dataclass
class Camera:
    poses: deque[Packet] = field(default_factory=lambda: deque(maxlen=POSES))
    depths: deque[Packet] = field(default_factory=lambda: deque(maxlen=DEPTHS))
    selector: Selector = field(default_factory=Selector)
    k: np.ndarray | None = None
    # Notices and video can arrive out of order. Retain a short sensor-clock history.
    notices: deque[tuple[int, np.ndarray, int | None, np.ndarray | None]] = field(
        default_factory=lambda: deque(maxlen=NOTICES)
    )
    unnamed: deque[Unnamed] = field(default_factory=lambda: deque(maxlen=UNNAMED))
    # Of the held ones: given their moment, and given up.
    found: int = 0
    lost: int = 0
    last_frame: int = 0
    received: int = 0
    scanning: bool = False
    # A pin overrides ObserveDial even when recording changes. Until an
    # unpinned budget arrives, verify removes against the scan roster.
    mesh_scanning: bool | None = None
    # Capability lasts until the participant disconnects, even if unprinted
    # notices eventually evict every printed one.
    printing: bool = False
    # A browser names its encoder's matrix and range. None: a phone, full-range BT.601.
    color: str | None = None
    past: deque[tuple[int, np.ndarray, bytes]] = field(
        default_factory=lambda: deque(maxlen=PAST_FRAMES)
    )
    # A browser camera left standing: tools/live/register places it, nothing is estimated.
    fixed: bool = False
    geometry_received: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    # Phone frames, in the selector's spacing, whose depth has not come yet.
    waiting: deque[Frame] = field(default_factory=lambda: deque(maxlen=WAITING_FRAMES))
    spacing: Selector = field(default_factory=Selector)

    def geometry(self, p: Packet) -> None:
        if p.kind == "pose" and valid_pose(np.array(p.values)):
            self.poses.append(p)
        elif p.kind == "depth" and p.width and p.height:
            self.depths.append(p)
        else:
            return
        self.geometry_received.set()

    def update(self, topic: str, data: bytes) -> None:
        if topic in ("pose", "depth"):
            p = Packet.decode(data)
            if p.kind == topic:
                self.geometry(p)
        elif topic == "frame":
            timing = json.loads(data)
            k = intrinsics(timing)
            stamp = int(timing["ms"])
            turn = timing.get("rotation")
            rotation = turn if type(turn) is int and turn in (0, 90, 180, 270) else None
            expected = decode_print(timing.get("print"))
            if "print" in timing:
                self.printing = True
                if expected is None or stamp <= 0:
                    return  # malformed, never a legacy notice
            if timing.get("color") in COLORS:
                self.color = timing["color"]
            self.k = k
            self.last_frame = stamp
            self.notices.append((stamp, k, rotation, expected))
            self.received = ms()
        elif topic == "budget":
            budget = json.loads(data)
            was, self.scanning = self.scanning, budget["level"] == "Scan"
            if self.scanning and not was:
                self.waiting.clear()
                self.unnamed.clear()
                self.spacing = Selector()
            self.fixed = budget.get("fixed") is True
            # Kept past Stop: a short scan's estimates come after it (tools/live/vision).
            if not self.awaits_estimates or (self.scanning and not was):
                self.past.clear()
            self.mesh_scanning = self.scanning if budget.get("pin") is None else None

    @property
    def rotation(self) -> int | None:
        return self.notices[-1][2] if self.notices else None

    def calibration(self, stamp: int, pending: bool) -> tuple[np.ndarray, int | None]:
        # LiveKit's nonzero enum is a display turn still to be applied. Its
        # buffer remains in sensor space. Zero may mean WebRTC baked in the
        # turn, so use this frame's notice, falling back to gravity if lost.
        for timestamp, k, rotation, _ in reversed(self.notices):
            if timestamp == stamp:
                return k, 0 if pending else rotation
        # match() requires at least one notice. For an unmatched timestamp
        # use the last lens, but do not borrow a different frame's rotation.
        assert self.k is not None
        return self.k, 0 if pending else None

    def pair(self, y: np.ndarray, pending: bool, *, near: int | None = None) -> int | None:
        """Return a print match, or None when the track must use its timing fallback."""
        return self.choose(self.scores(y, pending), near)

    def scores(
        self,
        y: np.ndarray,
        pending: bool,
        prints: dict[int, np.ndarray] | None = None,
        newest: bool = False,
    ) -> list[tuple[int, float]]:
        """How far each notice's print is from this frame.

        `y` is as received. Each candidate is compared in its own sensor
        orientation (its notice's rotation, gravity when it gave none). `prints`
        keeps this frame's own between calls, `newest` takes the last notice only.
        """
        prints = {} if prints is None else prints
        scores = []
        last = 1 if newest else NOTICES if self.color is None else BROWSER_NOTICES
        for stamp, k, rotation, expected in list(self.notices)[-last:]:
            if expected is None:
                continue
            turn = 0 if pending else rotation
            # Cache by the turn actually applied by to_sensor, including its
            # gravity fallback when the notice contradicts the frame shape.
            turned = inverted(y.shape[1], y.shape[0], k)
            if turn is None or (turn % 180 == 90) != turned:
                pose = self.pose_at(stamp)
                if pose is None:
                    continue
                turn = upright(pose, turned)
            if turn not in prints:
                sensor = np.rot90(y, turn // 90)
                if sensor.shape[0] < ROWS or sensor.shape[1] < COLUMNS:
                    continue
                prints[turn] = luma_print(sensor).astype(np.float32)
            scores.append((stamp, float(np.abs(prints[turn] - expected).mean())))
        return scores

    def choose(self, scores: list[tuple[int, float]], near: int | None = None) -> int | None:
        # A phone held still ties with every notice. Searching all the poses for each one held
        # the loop 16 ms a frame, so take the pose with the notice's own stamp when there is one.
        exact: dict[int, np.ndarray] = {}

        def pose_at(stamp: int) -> np.ndarray | None:
            if not exact:
                exact.update((p.ms, np.array(p.values)) for p in reversed(self.poses))
            return exact[stamp] if stamp in exact else self.pose_at(stamp)

        def same(a: int, b: int) -> bool:
            pa, pb = pose_at(a), pose_at(b)
            if pa is None or pb is None:
                return False
            turn = 2 * math.degrees(
                math.acos(
                    min(
                        1.0,
                        abs(
                            float(pa[3:] @ pb[3:])
                            / (np.linalg.norm(pa[3:]) * np.linalg.norm(pb[3:]))
                        ),
                    )
                )
            )
            return bool(np.linalg.norm(pa[:3] - pb[:3]) < 0.01 and turn < 0.5)

        return best(scores, same, near=near)

    def hold(self, planes: Planes, pending: bool) -> None:
        """Keep a frame no notice names yet. Its moment is never guessed: a picture on another
        moment's pose and depth paints the room with the wrong part of itself."""
        now = ms()
        if self.unnamed and now - self.unnamed[-1].received < UNNAMED_MS:
            return
        self.lost += len(self.unnamed) == self.unnamed.maxlen
        self.unnamed.append(Unnamed(small(planes), pending, now))

    def named(self) -> list[tuple[int, Unnamed]]:
        """Held frames whose moment the newest notice settles, oldest first. Call it for each."""
        for item in self.unnamed:
            for at, score in self.scores(item.planes[0], item.pending, item.prints, newest=True):
                if score <= SURE:
                    item.fits = at
        found: list[tuple[int, Unnamed]] = []
        kept = []
        for item in self.unnamed:
            if ms() - item.received > UNNAMED * UNNAMED_MS:
                self.lost += 1  # Its notice never came.
            elif item.fits is None or self.last_frame - item.fits < SETTLED_MS:
                kept.append(item)
            else:
                scores = self.scores(item.planes[0], item.pending, item.prints)
                stamp = self.choose(scores)
                if stamp is None or dict(scores)[stamp] > SURE:
                    self.lost += 1
                else:
                    self.found += 1
                    found.append((stamp, item))
        self.unnamed = deque(kept, maxlen=UNNAMED)
        return found

    def pose_at(self, stamp: int) -> np.ndarray | None:
        if not self.poses:
            return None
        pose = min(self.poses, key=lambda p: abs(p.ms - stamp))
        return np.array(pose.values) if abs(pose.ms - stamp) <= POSE_MS else None

    def between(self, stamp: int, nearest: Packet) -> tuple[np.ndarray, bool]:
        """The pose at `stamp` from the poses either side, when its own was lost.

        Poses travel on the lossy lane with the same stamp as their frame. A
        dropped one left the nearest neighbour, up to 33 ms (one 30 Hz frame)
        off, which a turning phone sees as a degree or more of doubling.
        """
        before = max((p for p in self.poses if p.ms < stamp), key=lambda p: p.ms, default=None)
        after = min((p for p in self.poses if p.ms > stamp), key=lambda p: p.ms, default=None)
        if before is None or after is None or after.ms - before.ms > 2 * POSE_MS:
            return np.array(nearest.values), nearest.estimated
        a, b = np.array(before.values), np.array(after.values)
        t = (stamp - before.ms) / (after.ms - before.ms)
        qa, qb = a[3:] / np.linalg.norm(a[3:]), b[3:] / np.linalg.norm(b[3:])
        if qa @ qb < 0:
            qb = -qb
        turn = Rotation.from_quat([qa, qb])
        q = Slerp([0, 1], turn)([t]).as_quat()[0]
        return np.concatenate((a[:3] + t * (b[:3] - a[:3]), q)), before.estimated or after.estimated

    async def match_video(self, stamp: int) -> tuple[int, np.ndarray, np.ndarray, bool] | None:
        # The phone publishes pose and reliable depth after handing off video.
        # Give them one preview interval to catch up. Only the current frame
        # waits, and the SDK queue holds at most one newer frame.
        if stamp and self.scanning:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(1 / 15):
                    while self.scanning and (
                        not any(d.ms >= stamp for d in reversed(self.depths))
                        or not any(p.ms >= stamp for p in reversed(self.poses))
                    ):
                        self.geometry_received.clear()
                        await self.geometry_received.wait()
        return self.match(stamp)

    def match(self, timestamp: int) -> tuple[int, np.ndarray, np.ndarray, bool] | None:
        """Depth and pose for a video frame captured at `timestamp` (0: unknown)."""
        if not self.scanning or self.k is None or not self.depths or not self.poses:
            return None
        # Never project stale depth across track switches.
        if ms() - self.received > 500:
            return None
        if timestamp:
            # A fallback notice is already approximate. Keep the same tight
            # depth and pose windows as for a printed or timestamped frame.
            stamp, depth_ms = timestamp, DEPTH_MS
        else:
            # An older phone: only the latest notice, which can be frames away.
            stamp, depth_ms = self.last_frame, 100
        depth = min(self.depths, key=lambda p: abs(p.ms - stamp))
        pose = min(self.poses, key=lambda p: abs(p.ms - (stamp if timestamp else depth.ms)))
        if (
            abs(depth.ms - stamp) > depth_ms
            or abs(pose.ms - (stamp if timestamp else depth.ms)) > POSE_MS
        ):
            return None
        if timestamp and pose.ms != stamp:
            values, estimated = self.between(stamp, pose)
        else:
            values, estimated = np.array(pose.values), pose.estimated
        values[3:] /= np.linalg.norm(values[3:])
        if not self.selector.candidate(stamp, values):
            return None
        mm = valid_depth(depth)
        return (stamp, values, mm, estimated or depth.estimated) if mm is not None else None

    def early(self, stamp: int) -> tuple[np.ndarray, bool] | None:
        """The pose of a frame that came before its depth, if it is worth waiting for.

        `stamp` is the frame's own, from its print or metadata: one guessed from arrival
        would put another moment's picture on this pose.
        """
        if not self.scanning or self.k is None or not self.poses:
            return None
        if any(d.ms >= stamp - DEPTH_MS for d in self.depths):
            return None  # Its depth came, or was lost: later depth is here already.
        pose = min(self.poses, key=lambda p: abs(p.ms - stamp))
        if abs(pose.ms - stamp) > POSE_MS:
            return None
        values, estimated = np.array(pose.values), pose.estimated
        if pose.ms != stamp:
            values, estimated = self.between(stamp, pose)
        values[3:] /= np.linalg.norm(values[3:])
        if not self.selector.candidate(stamp, values) or not self.spacing.candidate(stamp, values):
            return None
        return values, estimated

    def wait(self, frame: Frame) -> None:
        if self.spacing.accept(frame):
            self.waiting.append(frame)

    def place(self, sid: str, stamp: int, item: Unnamed) -> Frame | None:
        """A held frame whose moment is now known, with its depth. Without it, it waits on."""
        match, held = self.match(stamp), None
        if match:
            stamp, pose, depth, estimated = match
        else:
            held = self.early(stamp)
            if not held:
                return None
            (pose, estimated), depth = held, np.zeros((0, 0), np.uint16)
        k, turned = self.calibration(stamp, pending=item.pending)
        rgb = sensor_rgb(item.planes, k, pose, turned, self.color)
        frame = Frame(sid, stamp, pose, k, depth, rgb, item.received, estimated)
        if held:
            self.wait(frame)
            return None
        return frame

    def complete(self, depth: Packet) -> Frame | None:
        """The waiting frame this late depth belongs to. The lane keeps its order, so
        frames from before it will get none."""
        while self.waiting and self.waiting[0].ms < depth.ms - DEPTH_MS:
            self.waiting.popleft()
        if not self.waiting or self.waiting[0].ms > depth.ms + DEPTH_MS:
            return None
        frame = self.waiting.popleft()
        mm = valid_depth(depth)
        if mm is None or not self.selector.candidate(frame.ms, frame.pose):
            return None
        frame.depth, frame.estimated = mm, frame.estimated or depth.estimated
        return frame

    @property
    def awaits_estimates(self) -> bool:
        """A browser with no pose of its own (WebXR sends measured ones)."""
        return self.color is not None and not self.fixed and all(p.estimated for p in self.poses)

    def keep(self, stamp: int, k: np.ndarray, jpeg: bytes) -> None:
        if not self.scanning:
            return  # stopped while this frame was being compressed
        if self.past and stamp < self.past[-1][0]:
            self.past.clear()  # the browser's clock stepped back
        self.past.append((stamp, k, jpeg))
        while self.past[0][0] < stamp - PAST_MS:
            self.past.popleft()

    def late(self, sid: str, stamp: int) -> Frame | None:
        """The kept frame an estimate names, once both its pose and its depth are here."""
        pose = next((p for p in reversed(self.poses) if p.ms == stamp and p.estimated), None)
        depth = next((d for d in reversed(self.depths) if d.ms == stamp and d.estimated), None)
        kept = next((f for f in reversed(self.past) if f[0] == stamp), None)
        if pose is None or depth is None or kept is None:
            return None
        mm = valid_depth(depth)
        values = np.array(pose.values)
        values[3:] /= np.linalg.norm(values[3:])
        if mm is None or not self.selector.candidate(stamp, values):
            return None
        image = cv2.imdecode(np.frombuffer(kept[2], np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            return None
        return Frame(sid, stamp, values, kept[1], mm, image[:, :, ::-1], ms(), True)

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
        return Frame(sid, stamp, pose, intrinsics(timing), mm, rgb, ms(), depth.estimated)


def sensor_pixels(
    frame: rtc.VideoFrame, k: np.ndarray, pose: np.ndarray, turned: int | None = None
) -> np.ndarray:
    """A received video frame as a 640-wide RGB image in the camera's own orientation.

    ARKit writes full-range YCbCr, but WebRTC carries no range flag and LiveKit's
    RGB conversion assumes video range, which clips highlights and deepens
    colour. Decode the planes as full range instead. The phone's rotation
    metadata reaches this worker already applied to the pixels (`turned`
    degrees clockwise, or from the pose when unknown), so turn them back to
    match `k` and the depth grid.
    """
    return sensor_rgb(yuv_planes(frame), k, pose, turned)


def yuv_planes(frame: rtc.VideoFrame) -> Planes:
    i420 = frame.convert(rtc.VideoBufferType.I420)
    w, h = i420.width, i420.height
    cw, ch = (w + 1) // 2, (h + 1) // 2
    planes = [i420.get_plane(i) for i in range(3)]
    if any(p is None for p in planes):
        raise ValueError("Missing video plane")
    y = np.frombuffer(planes[0], np.uint8).reshape(h, w)  # type: ignore[arg-type]
    u = np.frombuffer(planes[1], np.uint8).reshape(ch, cw)  # type: ignore[arg-type]
    v = np.frombuffer(planes[2], np.uint8).reshape(ch, cw)  # type: ignore[arg-type]
    return y, u, v


def small(planes: Planes) -> Planes:
    """At most 640 along the long side, copied: the received buffer goes back to the SDK."""
    y, u, v = planes
    scale = 640 / max(y.shape)
    if scale >= 1:
        return y.copy(), u.copy(), v.copy()
    h, w = (2 * round(n * scale / 2) for n in y.shape)
    y = cv2.resize(y, (w, h), interpolation=cv2.INTER_AREA)
    u, v = (cv2.resize(p, (w // 2, h // 2), interpolation=cv2.INTER_AREA) for p in (u, v))
    return y, u, v


def kept_jpeg(planes: Planes, k: np.ndarray, turned: int, color: str | None) -> bytes:
    # Shrink before converting: this runs on every frame, and the colour conversion is
    # most of its cost.
    y, u, v = planes
    size = (u.shape[1], u.shape[0])
    if size[0] >= 640:
        half = (size[0] // 2, size[1] // 2)
        y = cv2.resize(y, size, interpolation=cv2.INTER_AREA)
        u, v = (cv2.resize(p, half, interpolation=cv2.INTER_AREA) for p in (u, v))
    rgb = sensor_rgb((y, u, v), k, LEVEL, turned, color)
    return cv2.imencode(".jpg", rgb[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()


def sensor_rgb(
    planes: Planes,
    k: np.ndarray,
    pose: np.ndarray,
    turned: int | None = None,
    color: str | None = None,
) -> np.ndarray:
    pixels = full_range_rgb(*planes) if color is None else decoded_rgb(planes, color)
    rgb = to_sensor(pixels, k, pose, turned)
    h, w = rgb.shape[:2]
    return cv2.resize(rgb, (640, round(640 * h / w)), interpolation=cv2.INTER_AREA)


@dataclass
class VideoPairing:
    """Clock anchor and cumulative counters for one subscribed video track."""

    sensor: str
    anchor: tuple[int, int] | None = None
    attempts: int = 0
    fallbacks: int = 0
    arrival: int = 0
    reported: int = 0
    # The last stamp is only the newest notice's: whose picture it is, nobody knows.
    guessed: bool = False

    def resolve(self, camera: Camera, event: rtc.VideoFrameEvent) -> tuple[int, Planes | None]:
        metadata_ms = event.metadata.user_timestamp if event.metadata else 0
        self.guessed = False
        if metadata_ms or not camera.printing:
            return metadata_ms, None

        planes = yuv_planes(event.frame)
        self.attempts += 1
        near = None
        if self.anchor:
            previous_us, previous_ms = self.anchor
            if 0 < event.timestamp_us - previous_us < CLOCK_US and any(
                n[0] == previous_ms for n in camera.notices
            ):
                near = previous_ms + (event.timestamp_us - previous_us) // 1000
            else:
                self.anchor = None

        scores = camera.scores(planes[0], pending=bool(event.rotation))
        stamp = camera.choose(scores, near)
        clocked = stamp is not None and near is not None and abs(stamp - near) <= CLOCK_MS
        # Measured for a phone's encoder. A browser's own limit is MATCH.
        phone = camera.color is None
        if stamp is not None and phone and dict(scores)[stamp] > SURE and not clocked:
            stamp = None
        if stamp is not None:
            self.anchor = (event.timestamp_us, stamp) if event.timestamp_us > 0 else None
        else:
            # Never train the clock on a guess. Snap a plausible estimate to
            # a real notice so calibration, depth and pose share its clock.
            self.fallbacks += 1
            if near is not None:
                stamp = min((n[0] for n in camera.notices), key=lambda t: abs(t - near))
                # For a phone the clock may choose among notices that fit, never one that doesn't.
                fits = not phone or dict(scores).get(stamp, math.inf) <= MATCH
                if abs(stamp - near) > TIE_MS or not fits:
                    stamp = None
                    self.anchor = None
            if stamp is None:
                self.arrival += 1
                self.guessed = True
                stamp = camera.last_frame
            if self.fallbacks == 1:
                self.report(camera)
        if self.attempts % 60 == 0:
            self.report(camera)
        return stamp, planes

    def exact(self, event: rtc.VideoFrameEvent, stamp: int) -> bool:
        """Whether `stamp` is this frame's own, not a guess from when it arrived."""
        named = bool(event.metadata and event.metadata.user_timestamp)
        return bool(stamp) and (named or self.anchor == (event.timestamp_us, stamp))

    def report(self, camera: Camera | None = None) -> None:
        if self.attempts != self.reported:
            self.reported = self.attempts
            event = {
                "event": "video_pairing",
                "sensor": self.sensor,
                "attempts": self.attempts,
                "fallbacks": self.fallbacks,
                "arrival": self.arrival,
            }
            if camera:
                event |= {
                    "waiting": len(camera.unnamed),
                    "found": camera.found,
                    "lost": camera.lost,
                }
            print(json.dumps(event), flush=True)


def bounds(points: np.ndarray) -> list[float]:
    return np.concatenate((points.min(axis=0), points.max(axis=0))).tolist()


#: Photo and tile saves under way at once. With one, a save that takes 3 s lets through one
#: photo every 3 s of a scan.
PHOTO_SAVES = 4
#: Photos taken but not saved yet. More than this and the next ones are not taken, so a dead
#: API costs a few 640 px pictures of memory and no more.
PHOTOS_WAITING = 12


class Writer:
    def __init__(self, scene: str, room: rtc.Room):
        self.scene = scene
        self.room = room
        # The surface is saved in order, one request at a time. Photos have their own line: in a
        # scan with slow saves they waited behind it, and 11 of about 60 got through. The server
        # puts all of them in one order, and viewers wait for a revision that is late.
        self.lock = asyncio.Lock()
        self.photos = asyncio.Semaphore(PHOTO_SAVES)
        self.connector: aiohttp.TCPConnector | None = None
        self.retired: set[str] = set()
        self.roster: set[str] = set()
        self.roster_until = 0.0

    def connection(self) -> aiohttp.TCPConnector:
        """One kept connection for saves. The API is a coast away: a new one for every save
        cost three extra crossings. Dropped after 4 s unused, before the server's own 5 s
        limit can close it under a save."""
        if self.connector is None or self.connector.closed:
            self.connector = aiohttp.TCPConnector(keepalive_timeout=4)
        return self.connector

    async def close(self) -> None:
        if self.connector:
            await self.connector.close()

    def lane(self, key: str) -> asyncio.Lock | asyncio.Semaphore:
        return self.lock if key.startswith("mesh:") else self.photos

    async def commit(self, element: dict[str, Any], blob: bytes, expected: int = 0) -> int:
        async with self.lane(element["id"]):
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
            result = await post(self.scene + "/versions", payload, self.connection())
            version = result["version"]
            created = result["createdAt"]
            delta = {
                "op": "upsert",
                "version": version,
                "ms": int(datetime.fromisoformat(created).timestamp() * 1000),
                "element": dict(element, version=version, createdAt=created, supersededAt=None),
            }
            await self.announce(delta)
            return version

    async def remove(self, key: str, expected: int | None = None) -> int:
        async with self.lane(key):
            payload: dict[str, Any] = {"op": "remove", "id": key}
            if expected is not None:
                payload["expectedVersion"] = expected
            result = await post(self.scene + "/versions", payload, self.connection())
            created = result["createdAt"]
            delta = {
                "op": "remove",
                "id": key,
                "version": result["version"],
                "ms": int(datetime.fromisoformat(created).timestamp() * 1000),
            }
            await self.announce(delta)
            return int(result["version"])

    async def batch(self, values: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Many upserts and removes in one atomic request (POST /versions/batch)."""
        async with self.lock:
            async with (
                aiohttp.ClientSession(
                    headers=scene_headers(), connector=self.connection(), connector_owner=False
                ) as http,
                http.post(self.scene + "/versions/batch", json=values) as response,
            ):
                response.raise_for_status()
                results: list[dict[str, Any]] = await response.json()
            await self.announce_all(values, results)
        return results

    async def announce_all(
        self, values: list[dict[str, Any]], results: list[dict[str, Any]]
    ) -> None:
        for value, result in zip(values, results, strict=True):
            created = result["createdAt"]
            delta: dict[str, Any] = {
                "op": value["op"],
                "version": result["version"],
                "ms": int(datetime.fromisoformat(created).timestamp() * 1000),
            }
            if value["op"] == "remove":
                delta["id"] = value["id"]
            else:
                delta["element"] = dict(
                    value["element"],
                    version=result["version"],
                    createdAt=created,
                    supersededAt=None,
                )
            await self.announce(delta)

    async def announce(self, delta: dict[str, Any]) -> None:
        # The write is already persisted. With the room gone (a final drain),
        # nobody is listening here; viewers read it from the snapshot.
        if not self.room.isconnected():
            return
        try:
            await self.room.local_participant.publish_data(
                json.dumps(delta), topic="state", reliable=True
            )
        except (PublishDataError, TimeoutError):
            # The next version gap triggers a snapshot. Never retry a committed
            # HTTP write or suppress the rest of the batch for a room failure.
            logger.warning("Scene revision stored but not announced")

    async def recording_sensors(self) -> set[str]:
        async with (
            aiohttp.ClientSession(headers=scene_headers()) as http,
            http.get(self.scene + "/snapshot") as response,
        ):
            response.raise_for_status()
            rows = (await response.json())["scans"]
            return {row["sensorId"] for row in rows if row["sensorId"] and not row["stoppedAt"]}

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
            "evidenceRefs": [f.id for f in self.frames]
            + (["estimated:true"] if any(f.estimated for f in self.frames) else []),
        }


Refine = Callable[[Tile, int, Writer], Awaitable[None]]


class Builder:
    # Keyframes are gathered this long into one tile, so a room is a few tiles
    # rather than one per keyframe. A sensor's first tile gathers only briefly
    # (its first splat came 4.2 to 7.8 s after the first frame), long enough
    # for the viewer to draw the projected photo before Spark starts loading.
    GATHER = 2.0
    FIRST = 1.0

    def __init__(
        self, writer: Writer, refine: Refine | None, gather: float = GATHER, first: float = FIRST
    ):
        self.writer = writer
        self.refine = refine
        self.gather = gather
        self.first = first
        self.queue: asyncio.Queue[tuple[Tile, int]] = asyncio.Queue(maxsize=2)
        self.available = asyncio.Event()
        self.pending: dict[str, list[tuple[Frame, np.ndarray]]] = {}
        self.tiled: set[str] = set()
        self.saving = 0

    def room(self) -> bool:
        """Whether another photo may be taken now."""
        return self.saving < PHOTOS_WAITING

    async def add(self, frame: Frame) -> None:
        self.saving += 1
        try:
            await self.save(frame)
        finally:
            self.saving -= 1

    async def save(self, frame: Frame) -> None:
        samples = frame.samples()
        element = {
            "id": frame.id,
            "class": "keyframe",
            "layer": "photo",
            "pose": frame.pose.tolist(),
            "bounds": bounds(samples[:, :3]),
            "provenance": "inferred" if frame.estimated else "observed",
            "evidenceRefs": [frame.sensor] + (["estimated:true"] if frame.estimated else []),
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
            await asyncio.sleep(self.gather if self.pending.keys() <= self.tiled else self.first)
            self.available.clear()
            batches, self.pending = self.pending, {}
            for sensor, batch in batches.items():
                self.tiled.add(sensor)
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


async def run(
    scene: str,
    ready: Path | None = None,
    refine: Refine | None = None,
    listen: Callable[[rtc.DataPacket], None] | None = None,
) -> None:
    from buildup.places import follow

    cv2.setNumThreads(1)
    grant = await post(scene + "/token", {"role": "worker"})
    room = rtc.Room()
    builder = Builder(Writer(scene, room), refine)
    archive = MeshArchive(builder.writer)
    cameras: dict[str, Camera] = {}

    async def show(
        data: bytes, topic: str = TOPIC, reliable: bool = True, to: tuple[str, ...] = ("viewer:",)
    ) -> None:
        viewers = [i for i in room.remote_participants if i.startswith(to)]
        if not viewers:
            return
        # Who joins later reads the stored blocks.
        with contextlib.suppress(PublishDataError, TimeoutError):
            await room.local_participant.publish_data(
                data, topic=topic, reliable=reliable, destination_identities=viewers
            )

    # Lossy: the next one, a fifth of a second later, says it all again.
    # Draw is a worker, and places a scanning phone's live picture with it.
    shapes = Shapes(
        Fusion, archive, show, lambda data: show(data, PATH, False, ("viewer:", "worker:"))
    )
    tasks: set[asyncio.Future[None]] = set()

    async def add(frame: Frame) -> None:
        # Last, so that everything before compares the phone's own poses with each other.
        frame.pose = shapes.place(frame.sensor, frame.ms, frame.pose)
        try:
            await builder.add(frame)
        except (aiohttp.ClientError, PublishDataError, TimeoutError):
            logger.warning("Keyframe unavailable")

    async def acknowledge(identity: str, stamp: int) -> None:
        with contextlib.suppress(PublishDataError, TimeoutError):
            await room.local_participant.publish_data(
                str(stamp), topic="still.ack.v1", reliable=True, destination_identities=[identity]
            )

    def schedule(job: Awaitable[None]) -> None:
        task = asyncio.ensure_future(job)
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    def take(sid: str, camera: Camera, stamp: int, item: Unnamed) -> None:
        frame = camera.place(sid, stamp, item)
        if frame and builder.room() and camera.selector.accept(frame):
            schedule(add(frame))

    def packet(p: rtc.DataPacket) -> None:
        if listen is not None:
            listen(p)  # the GPU policy's change bursts (buildup/budget.py)
        if not p.participant or not p.topic or p.participant.attributes.get("bridge") == "tapo":
            return
        identity = p.participant.identity
        if p.topic == "geometry.v1":
            writer = builder.writer
            if asyncio.get_running_loop().time() >= writer.roster_until:
                return
            routed = estimated_geometry(identity, p.data, writer.roster)
            if routed and routed[0] not in writer.retired:
                sid, geometry = routed
                if sid not in cameras:
                    cameras[sid] = Camera()
                camera = cameras[sid]
                camera.geometry(geometry)
                if camera.awaits_estimates:
                    frame = camera.late(sid, geometry.ms)
                    if frame and camera.selector.accept(frame):
                        schedule(add(frame))
            return
        if not identity.startswith("sensor:"):
            return
        sid = identity[7:]
        if sid in builder.writer.retired:
            return
        try:
            if sid not in cameras:
                cameras[sid] = Camera()
            camera = cameras[sid]
            if p.topic == "mesh":
                if shapes.fuses(sid):
                    return  # Its own mesh is the same room in another cut.
                # Only a recording scan's removes are ARKit merges (buildup/mesh.py).
                archive.offer(sid, p.data, scanning=camera.mesh_scanning)
                if camera.scanning:
                    shapes.raw(sid, Packet.decode(p.data).anchor)
                return
            if p.topic == FINE:
                shapes.fine(sid, camera, p.data)
                return
            if p.topic == "still":
                still = camera.still(sid, p.data)
                if still:
                    schedule(acknowledge(identity, still.ms))
                    if camera.selector.accept(still):
                        schedule(add(still))
            else:
                camera.update(p.topic, p.data)
                if p.topic == "frame" and camera.unnamed:
                    for stamp, item in camera.named():
                        take(sid, camera, stamp, item)
                if p.topic == "depth" and camera.depths:
                    shapes.depth(sid, camera, camera.depths[-1])
                    late = camera.complete(camera.depths[-1])
                    if late and camera.selector.accept(late):
                        schedule(add(late))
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
        pairing = VideoPairing(sid)
        try:
            async for event in stream:
                if not camera.scanning or camera.k is None:
                    continue
                if camera.color is not None and camera.fixed:
                    continue
                stamp, planes = pairing.resolve(camera, event)
                if camera.awaits_estimates:
                    # A guess is good enough: pose and depth are made from the picture itself.
                    # A slow pan ties every frame, so without guesses it would get neither.
                    if stamp:
                        k, turned = camera.calibration(stamp, pending=bool(event.rotation))
                        planes = planes or yuv_planes(event.frame)
                        # Every frame, so off the loop that also carries the phones.
                        jpeg = await asyncio.to_thread(
                            kept_jpeg, planes, k, turned or 0, camera.color
                        )
                        camera.keep(stamp, k, jpeg)
                    continue
                if pairing.guessed:
                    camera.hold(planes or yuv_planes(event.frame), bool(event.rotation))
                    continue
                match = await camera.match_video(stamp)
                if not match:
                    held = camera.early(stamp) if pairing.exact(event, stamp) else None
                    if held:
                        pose, estimated = held
                        k, turned = camera.calibration(stamp, pending=bool(event.rotation))
                        rgb = sensor_rgb(
                            planes or yuv_planes(event.frame), k, pose, turned, camera.color
                        )
                        none = np.zeros((0, 0), np.uint16)
                        camera.wait(Frame(sid, stamp, pose, k, none, rgb, ms(), estimated))
                    continue
                stamp, pose, depth, estimated = match
                k, turned = camera.calibration(stamp, pending=bool(event.rotation))
                planes = planes or yuv_planes(event.frame)
                rgb = sensor_rgb(planes, k, pose, turned, camera.color)
                frame = Frame(sid, stamp, pose, k, depth, rgb, ms(), estimated)
                # Not awaited: a slow save must not cost the frames that come meanwhile.
                if builder.room() and camera.selector.accept(frame):
                    schedule(add(frame))
        finally:
            pairing.report(camera)
            await stream.aclose()

    def subscribed(
        track: rtc.Track, pub: rtc.RemoteTrackPublication, person: rtc.RemoteParticipant
    ) -> None:
        if person.identity.startswith("sensor:") and isinstance(track, rtc.RemoteVideoTrack):
            sid = person.identity[7:]
            schedule(video(track, sid, cameras.setdefault(sid, Camera())))

    room.on("track_subscribed", subscribed)
    room.on("data_received", packet)

    def left(person: rtc.RemoteParticipant) -> None:
        if person.identity.startswith("sensor:"):
            cameras.pop(person.identity[7:], None)
            archive.left(person.identity[7:])

    room.on("participant_disconnected", left)
    await join(room, grant, "buildup", rtc.RoomOptions(auto_subscribe=False))
    if ready:
        ready.touch()

    # SIGTERM (a supervisor restart or machine stop) cancels like Ctrl-C, so
    # the final mesh drain below still runs.
    with contextlib.suppress(NotImplementedError, RuntimeError):
        main = asyncio.current_task()
        if main is not None:
            asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, main.cancel)
    try:
        await serve(
            room,
            archive,
            [builder.publish(), builder.improve(), follow(builder.writer), shapes.run(cameras)],
            tasks,
        )
    finally:
        await builder.writer.close()


async def serve(
    room: rtc.Room,
    archive: MeshArchive,
    jobs: list[Coroutine[Any, Any, None]],
    tasks: set[asyncio.Future[None]],
    poll: float = 2.0,
    drain: float = 10.0,
) -> None:
    """Run until the room drops, then persist mesh changes still pending.

    The archive writes shortly after each change over HTTP, not the room, so a
    disconnect or shutdown inside that window would otherwise lose them.
    """

    async def watch_room() -> None:
        while room.isconnected():
            await asyncio.sleep(poll)
        raise ConnectionError("Room disconnected")

    try:
        async with asyncio.TaskGroup() as group:
            for job in jobs:
                group.create_task(job)
            group.create_task(archive.run())
            group.create_task(watch_room())
    finally:
        for task in tasks:
            task.cancel()
        try:
            await asyncio.wait_for(archive.drain(), drain)
        except Exception as exc:  # noqa: BLE001 - shutdown must still disconnect
            logger.warning("Final mesh drain failed (%s)", type(exc).__name__)
        if archive.pending:
            logger.warning("Mesh changes not persisted: %d chunks", len(archive.pending))
        await room.disconnect()
