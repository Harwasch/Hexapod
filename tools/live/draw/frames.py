"""Time-indexed decoded sensor evidence. No scan data participates in frame selection."""

import asyncio
import io
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from functools import cached_property
from typing import Any

import cv2
import numpy as np
from PIL import Image

from buildup.geometry import to_sensor
from buildup.track import Mark, corrected
from draw.contract import TARGET, Camera, SkippedSensor, SkipReason

Row = dict[str, Any]
Planes = tuple[np.ndarray, np.ndarray, np.ndarray]
TOLERANCE_MS = 1000  # one full Idle period, either side of the common instant
HISTORY_MS = 5000


def millis(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


def sharpness(rgb: np.ndarray) -> float:
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_32F).var())


def rectified_edges(edges: np.ndarray, k1: float, k2: float) -> np.ndarray:
    """Invert the four axial edge rays, then inscribe a valid rectangle before any fold."""
    # r' = r(1 + k1 r² + k2 r⁴). Stop at the first zero of dr'/dr.
    roots = np.roots([5 * k2, 3 * k1, 1])
    limit = min((float(r.real) for r in roots if r.imag == 0 and r.real > 0), default=math.inf)

    def factor(r2: np.ndarray) -> np.ndarray:
        return 1 + r2 * (k1 + k2 * r2)

    lo = np.zeros(4)
    hi = np.full(4, math.sqrt(limit) if math.isfinite(limit) else 1.0)
    while np.any(hi * factor(hi**2) < abs(edges)) and not math.isfinite(limit):
        hi *= 2
    for _ in range(48):
        mid = (lo + hi) / 2
        inside = mid * factor(mid**2) <= abs(edges)
        lo, hi = np.where(inside, mid, lo), np.where(inside, hi, mid)

    # The maximum scale along each edge occurs at an endpoint or the quadratic vertex.
    cross = np.repeat([max(lo[2:]), max(lo[:2])], 2)

    def valid(scale: float) -> bool:
        a = (lo * scale) ** 2
        b = a + (cross * scale) ** 2
        peak = np.maximum(factor(a), factor(b))
        if k2 < 0:
            peak = np.maximum(peak, factor(np.clip(-k1 / (2 * k2), a, b)))
        return bool(max(b) <= limit and (lo * scale * peak <= abs(edges)).all())

    low, high = 0.0, 1.0
    for _ in range(48):
        mid = (low + high) / 2
        if valid(mid):
            low = mid
        else:
            high = mid
    return np.copysign(lo * low, edges)


@dataclass(frozen=True)
class ScanLens:
    """Native intrinsics normalized to the JPEG, including tangential distortion."""

    fx: float
    fy: float
    cx: float
    cy: float
    k1: float
    k2: float
    p1: float
    p2: float

    def turned(self) -> "ScanLens":
        return ScanLens(self.fy, self.fx, self.cy, 1 - self.cx, self.k1, self.k2, -self.p2, self.p1)

    def pixels(self, u: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        r2 = u * u + v * v
        radial = 1 + r2 * (self.k1 + self.k2 * r2)
        x = u * radial + 2 * self.p1 * u * v + self.p2 * (r2 + 2 * u * u)
        y = v * radial + 2 * self.p2 * u * v + self.p1 * (r2 + 2 * v * v)
        return self.fx * x + self.cx, self.fy * y + self.cy


@dataclass(frozen=True)
class Frame:
    sensor: str
    stamp: int
    rgb: np.ndarray
    camera: Camera
    depth: np.ndarray | None = None
    radial: tuple[float, float] = (0, 0)
    version: int | None = None  # Only cameras with stored calibration have a version.
    moving: bool = False
    jpeg: bytes | None = None  # encoded scan, full resolution only after selection
    turns: int = 0
    scan_revision: int | None = None  # reduced preview, fetch original only if selected
    mesh_depth: np.ndarray | None = None  # visibility on the whole scan camera, before cropping
    scan_lens: ScanLens | None = None
    capture_sharpness: float | None = None

    @property
    def live(self) -> bool:
        return self.moving or self.version is not None

    @property
    def thumbnail(self) -> np.ndarray:
        if self.jpeg is None:
            return self.rgb
        with Image.open(io.BytesIO(self.jpeg), formats=["JPEG"]) as image:
            image.draft("RGB", (160, 160))
            image.thumbnail((320, 320))
            return np.rot90(np.asarray(image.convert("RGB")), self.turns)

    @cached_property
    def sharp(self) -> float:
        if self.capture_sharpness is not None:
            return self.capture_sharpness
        return sharpness(self.thumbnail)

    def upright(self) -> "Frame":
        # Each counterclockwise quarter turn makes the old right axis point up.
        c = self.camera
        x, y = c.c2w[1, :2]
        n = int(np.argmax([-y, x, y, -x]))
        if not n:
            return self
        lens = self.scan_lens
        for _ in range(n):
            if lens:
                lens = lens.turned()
            pose = c.c2w.copy()
            pose[:, 0], pose[:, 1] = c.c2w[:, 1], -c.c2w[:, 0]
            c = Camera(c.height, c.width, c.fy, c.fx, c.cy, c.width - c.cx, pose)
        return replace(
            self,
            camera=c,
            rgb=np.rot90(self.rgb, n),
            turns=n,
            scan_lens=lens,
            mesh_depth=None if self.mesh_depth is None else np.rot90(self.mesh_depth, n),
            depth=None if self.depth is None else np.rot90(self.depth, n),
        )

    def windows(self, *, single: bool = False) -> list[Camera]:
        """Largest square-pixel window. Translate along the excess axis only."""
        c = self.camera
        w, h = TARGET
        # Work between the outermost sample centres so even upsampling needs no padding.
        edges = np.array([c.cx - 0.5, c.width - 0.5 - c.cx, c.cy - 0.5, c.height - 0.5 - c.cy]) / [
            c.fx,
            c.fx,
            c.fy,
            c.fy,
        ]
        if any(self.radial):
            edges = rectified_edges(edges, *self.radial)
        left, right, top, bottom = edges
        width, height = left + right, top + bottom
        f = float(max((w - 1) / width, (h - 1) / height))
        # Count by full pixel footprints, avoiding an extra sliver for a native 16:9 view.
        count = 1
        if not single:
            if any(self.radial):
                count = math.ceil(max((f * width + 1) / w, (f * height + 1) / h))
            else:
                x, y = c.width * h * c.fy, c.height * w * c.fx
                count = math.ceil(max(x, y) / min(x, y))
            if not self.live and count > 1:
                # Include halfway positions between the minimum covering crops.
                count = min(5, 2 * count - 1)
        return [
            Camera(
                w,
                h,
                f,
                f,
                0.5 + f * left - t * (f * width - w + 1),
                0.5 + f * top - t * (f * height - h + 1),
                c.c2w,
            )
            for t in ([0.5] if count == 1 else np.linspace(0, 1, count))
        ]

    def decoded(self, jpeg: bytes) -> "Frame":
        with Image.open(io.BytesIO(jpeg), formats=["JPEG"]) as image:
            rgb = np.rot90(np.asarray(image.convert("RGB")), self.turns)
        return replace(self, rgb=rgb, jpeg=None)

    def rectify(self, out: Camera) -> tuple[np.ndarray, np.ndarray | None]:
        """Map output rays directly to each native grid. Depth is planar throughout."""
        c = self.camera
        y, x = np.ogrid[: out.height, : out.width]
        u, v = (x + 0.5 - out.cx) / out.fx, (y + 0.5 - out.cy) / out.fy
        a, b = c.fx * u, c.fy * v
        if any(self.radial):
            r2 = u * u + v * v
            k1, k2 = self.radial
            factor = 1 + r2 * (k1 + k2 * r2)
            a, b = a * factor, b * factor
        a = (a + c.cx) / c.width
        b = (b + c.cy) / c.height

        if self.scan_lens:
            # Sample the native JPEG directly, at either preview or original size.
            a, b = self.scan_lens.pixels(u, v)

        rgb = self.rgb if self.jpeg is None else self.decoded(self.jpeg).rgb

        def sample(data: np.ndarray, method: int) -> np.ndarray:
            h, w = data.shape[:2]
            # Undistorted axes are separable until remapping.
            map_x, map_y = np.broadcast_arrays((a * w - 0.5).astype("f"), (b * h - 0.5).astype("f"))
            return cv2.remap(data, map_x, map_y, method)

        return sample(rgb, cv2.INTER_LINEAR), (
            sample(self.depth, cv2.INTER_NEAREST) if self.depth is not None else None
        )


class Video:
    """A decoded frame before colour conversion. The ring fills for as long as the view is
    open and a draw reads a few of its frames, and converting costs more than decoding."""

    def __init__(self, planes: Planes, read: Callable[[Planes], np.ndarray]):
        self.planes = planes
        self.read = read
        self.nbytes = sum(p.nbytes for p in planes)

    @property
    def rgb(self) -> np.ndarray:
        return self.read(self.planes)

    @cached_property
    def sharp(self) -> float:
        # Shared across retiming, late geometry and calibration replacements.
        return sharpness(self.rgb)


@dataclass(frozen=True)
class Capture:
    stamp: int  # clock-corrected UTC milliseconds
    pixels: np.ndarray | Video
    calibration: Row | None
    moving: bool = False
    pose: tuple[float, ...] | None = None
    depth: np.ndarray | None = None
    sender_ms: int | None = None
    phone_orientation: tuple[np.ndarray | None, int | None] | None = None

    @property
    def rgb(self) -> np.ndarray:
        return self.pixels.rgb if isinstance(self.pixels, Video) else self.pixels

    @cached_property
    def sharp(self) -> float:
        return self.pixels.sharp if isinstance(self.pixels, Video) else sharpness(self.pixels)

    def is_sharp(self) -> bool:
        return self.sharp >= 12

    @property
    def size(self) -> int:
        lens = self.phone_orientation[0] if self.phone_orientation else None
        return (
            self.pixels.nbytes
            + (0 if self.depth is None else self.depth.nbytes)
            + (0 if lens is None else lens.nbytes)
        )

    def place(self, sensor: str) -> Frame | SkipReason:
        cal = self.calibration
        if self.moving and self.pose is None:
            return "no_pose"
        if self.phone_orientation:
            lens, turn = self.phone_orientation
            if lens is None or self.pose is None:
                return "no_pose"
            rgb = to_sensor(self.rgb, lens, np.array(self.pose), turn)
            height, width = rgb.shape[:2]
            fx, fy, cx, cy = lens * [width, height, width, height]
            try:
                camera = Camera.from_pose7(
                    self.pose, width=width, height=height, fx=fx, fy=fy, cx=cx, cy=cy
                )
            except ValueError:
                return "no_pose"
            return Frame(sensor, self.stamp, rgb, camera, self.depth, moving=True)
        if not cal or cal.get("registration") != "registered" or not cal.get("resolution"):
            return "unplaced"
        w, h = cal["resolution"]
        rgb = self.rgb
        height, width = rgb.shape[:2]
        if min(w, h) <= 0 or w * height != h * width:
            return "aspect_mismatch"
        x, y = width / w, height / h
        fx, fy, cx, cy = cal["intrinsics"]
        try:
            camera = Camera.from_pose7(
                self.pose if self.moving and self.pose else cal["pose"],
                width=width,
                height=height,
                fx=fx * x,
                fy=fy * y,
                cx=(cx + 0.5) * x,
                cy=(cy + 0.5) * y,
            )
        except ValueError:
            return "unplaced"
        k = list(cal.get("distortion") or []) + [0, 0]
        return Frame(
            sensor,
            self.stamp,
            rgb,
            camera,
            self.depth,
            (k[0], k[1]),
            cal["version"],
            self.moving,
        )


class Ring:
    def __init__(self, budget: int = 192 << 20, history_ms: int = HISTORY_MS):
        self.changed = asyncio.Event()
        self.history_ms = history_ms
        self.frames: dict[str, dict[int, Capture]] = {}
        self.used = 0
        self.budget = budget

    def remove(self, sid: str, stamp: int) -> None:
        self.used -= self.frames[sid].pop(stamp).size
        if not self.frames[sid]:
            del self.frames[sid]

    def leave(self, sid: str) -> None:
        for stamp in list(self.frames.get(sid, {})):
            self.remove(sid, stamp)

    def trim(self, now: int) -> None:
        for sid, frames in list(self.frames.items()):
            for stamp in list(frames):
                if stamp < now - self.history_ms:
                    self.remove(sid, stamp)
        while self.used > self.budget:
            # Prefer thinning the densest histories to starving a slow camera.
            sid = max(self.frames, key=lambda s: (len(self.frames[s]), -min(self.frames[s])))
            times = sorted(self.frames[sid])
            # Keep the endpoints. Discard the sample spanning the shortest interval
            # with its neighbours, so high FPS cannot push the entire history out.
            i = min(range(1, len(times) - 1), key=lambda i: times[i + 1] - times[i - 1], default=0)
            self.remove(sid, times[i])

    def add(self, sid: str, frame: Capture, now: int) -> None:
        if (
            not now - self.history_ms <= frame.stamp <= now + TOLERANCE_MS
            or frame.size > self.budget
        ):
            return
        if frame.stamp in self.frames.get(sid, {}):
            self.remove(sid, frame.stamp)
        self.frames.setdefault(sid, {})[frame.stamp] = frame
        self.changed.set()
        self.used += frame.size
        self.trim(now)

    def retime(self, sid: str, offset: float, now: int) -> None:
        # A better ping can land between video and a delayed depth or pose packet.
        old = list(self.frames.get(sid, {}).values())
        self.leave(sid)
        for frame in old:
            if frame.sender_ms is not None:
                frame = replace(frame, stamp=round(frame.sender_ms - offset))
            self.add(sid, frame, now)

    def calibrate(self, sid: str, history: list[Row]) -> None:
        # A revision may have landed between polls. Bind by capture time before freezing.
        versions = [(millis(c["createdAt"]), c) for c in reversed(history)]
        for stamp, raw in self.frames.get(sid, {}).items():
            cal = next((c for start, c in versions if start <= stamp), None)
            self.frames[sid][stamp] = replace(raw, calibration=cal)

    def pick(self, sid: str, instant: int, path: Sequence[Mark] = ()) -> Frame | SkipReason:
        frames = self.frames.get(sid)
        if not frames:
            return "no_frame"
        near = sorted(
            (t for t in frames if abs(t - instant) <= TOLERANCE_MS),
            key=lambda t: (abs(t - instant), t),
        )
        if not near:
            return "stale"
        for t in near:
            raw = frames[t]
            # Test native pixels (before phone rotation). Reconvert only the winner.
            if raw.is_sharp():
                if path and raw.moving and raw.pose is not None and raw.sender_ms is not None:
                    # Its surface and stored photos stand on the corrected path.
                    pose = corrected(path, raw.sender_ms, np.asarray(raw.pose))
                    raw = replace(raw, pose=tuple(pose.tolist()))
                item = raw.place(sid)
                if isinstance(item, Frame):
                    return replace(item, capture_sharpness=raw.sharp)
                return item
        return "blurry"


@dataclass(frozen=True)
class Evidence:
    live: list[Frame]
    skipped: list[SkippedSensor]
    held: Frame | None
    simulated_sensors: frozenset[str]


def collect(
    ring: Ring,
    roster: list[Row],
    instant: int,
    hidden: str | None,
    paths: Mapping[str, Sequence[Mark]] | None = None,
) -> Evidence:
    """Separate the held camera before coverage, depth, or context assembly."""
    live, skipped = [], []
    held = None
    for sensor in roster:
        sid = sensor["id"]
        phone = sensor.get("kind") == "phone"
        item = (
            "unplaced"
            if phone and not sensor.get("placed")
            else ring.pick(sid, instant, (paths or {}).get(sid, ()))
        )
        if sid == hidden:
            if isinstance(item, Frame):
                held = replace(item, depth=None)
        elif isinstance(item, Frame):
            live.append(item)
        else:
            if (
                item == "no_frame"
                and not phone
                and (sensor.get("calibration") or {}).get("registration") != "registered"
            ):
                item = "unplaced"
            skipped.append(SkippedSensor(sid, item))
    # Include offline sensors too. Their scans may still supply photos or geometry.
    simulated = frozenset(s["id"] for s in roster if s.get("simulated") is True)
    return Evidence(live, skipped, held, simulated)
