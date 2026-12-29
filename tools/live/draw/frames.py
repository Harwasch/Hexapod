"""Time-indexed decoded sensor evidence. No scan data participates in frame selection."""

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

import cv2
import numpy as np

from buildup.geometry import to_sensor
from draw.contract import Camera, SkippedSensor, SkipReason

Row = dict[str, Any]
TOLERANCE_MS = 1000  # one full Idle period, either side of enqueue
HISTORY_MS = 5000
CONTEXT = (640, 360)


def millis(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


def sharpness(rgb: np.ndarray) -> float:
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_32F).var())


@dataclass(frozen=True)
class Frame:
    sensor: str
    stamp: int
    rgb: np.ndarray
    camera: Camera
    depth: np.ndarray | None = None
    radial: tuple[float, float] = (0, 0)
    version: int | None = None  # None for a scan keyframe
    moving: bool = False

    def pinhole(self, size: tuple[int, int] = CONTEXT) -> Camera:
        c = self.camera
        w, h = size
        x, y = w / c.width, h / c.height
        return Camera(w, h, c.fx * x, c.fy * y, c.cx * x, c.cy * y, c.c2w)

    def rectify(self, out: Camera) -> tuple[np.ndarray, np.ndarray | None]:
        """Map output rays directly to each native grid. Depth is planar throughout."""
        c = self.camera
        y, x = np.ogrid[: out.height, : out.width]
        u, v = (x + 0.5 - out.cx) / out.fx, (y + 0.5 - out.cy) / out.fy
        r2 = u * u + v * v
        k1, k2 = self.radial
        factor = 1 + r2 * (k1 + k2 * r2)
        a = (c.fx * u * factor + c.cx) / c.width
        b = (c.fy * v * factor + c.cy) / c.height

        def sample(data: np.ndarray, method: int) -> np.ndarray:
            h, w = data.shape[:2]
            return cv2.remap(
                data,
                (a * w - 0.5).astype("f"),
                (b * h - 0.5).astype("f"),
                method,
                borderMode=cv2.BORDER_REPLICATE,
            )

        return sample(self.rgb, cv2.INTER_LINEAR), (
            sample(self.depth, cv2.INTER_NEAREST) if self.depth is not None else None
        )


@dataclass(frozen=True)
class Capture:
    stamp: int  # clock-corrected UTC milliseconds
    rgb: np.ndarray
    calibration: Row | None
    moving: bool = False
    pose: tuple[float, ...] | None = None
    depth: np.ndarray | None = None
    sender_ms: int | None = None
    phone_orientation: tuple[np.ndarray, int | None] | None = None

    @property
    def size(self) -> int:
        return self.rgb.nbytes + (0 if self.depth is None else self.depth.nbytes)

    def place(self, sensor: str) -> Frame | SkipReason:
        cal = self.calibration
        if self.moving and self.pose is None:
            return "no_pose"
        if not cal or cal.get("registration") != "registered" or not cal.get("resolution"):
            return "unplaced"
        w, h = cal["resolution"]
        rgb = self.rgb
        if self.phone_orientation and self.pose:
            lens, turn = self.phone_orientation
            rgb = to_sensor(rgb, lens, np.array(self.pose), turn)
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
    def __init__(self, budget: int = 192 << 20):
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
                if stamp < now - HISTORY_MS:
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
        if not now - HISTORY_MS <= frame.stamp <= now + TOLERANCE_MS or frame.size > self.budget:
            return
        if frame.stamp in self.frames.get(sid, {}):
            self.remove(sid, frame.stamp)
        self.frames.setdefault(sid, {})[frame.stamp] = frame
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

    def pick(self, sid: str, instant: int) -> Frame | SkipReason:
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
            if sharpness(frames[t].rgb) >= 12:  # same cutoff as buildup.geometry.Selector
                return frames[t].place(sid)
        return "blurry"


@dataclass(frozen=True)
class Evidence:
    live: list[Frame]
    skipped: list[SkippedSensor]
    held: Frame | None


def collect(ring: Ring, roster: list[Row], instant: int, hidden: str | None) -> Evidence:
    """Separate the held camera before coverage, depth, or context assembly."""
    live, skipped = [], []
    held = None
    for sensor in roster:
        sid = sensor["id"]
        item = ring.pick(sid, instant)
        if sid == hidden:
            if isinstance(item, Frame):
                held = replace(item, depth=None)
        elif isinstance(item, Frame):
            live.append(item)
        else:
            if (
                item == "no_frame"
                and (sensor.get("calibration") or {}).get("registration") != "registered"
            ):
                item = "unplaced"
            skipped.append(SkippedSensor(sid, item))
    return Evidence(live, skipped, held)
