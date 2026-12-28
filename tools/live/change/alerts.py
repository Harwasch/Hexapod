"""Stills around each change of a fixed camera's view, for the owner's own alerts.

Nothing is looked at here beyond "did the picture change". A few small stills from just
before the change until it settles go to the API (apps/api/app/api/v1/alerts.py), which asks
the model and records what it found. They are held in memory only, and only while the API
says this place has alerts (`X-Live-Alerts` on the roster). Needs no placement and no floor:
a camera that was just plugged in already counts.
"""

import asyncio
import base64
import logging
from collections import deque
from dataclasses import dataclass, field

import aiohttp
import cv2
import numpy as np

from change.worker import Message, Writer, instant
from link import ms
from movers.single import Trigger
from register.worker import FIXED_KINDS

SAMPLE_MS = 500
#: The still before the change is about this much older than the change.
BEFORE = 4
STILLS = 8
#: Between two stills. A view that never rests is looked at ever less often, down to one
#: check in about half a minute, so a busy room does not use up the day's checks by noon.
PACE_MS, SLOWEST_MS = 900, 4000
#: No further change for this long: it is over, and the last still shows how it ended.
SETTLED_MS = 3000
RESTED_MS = 10_000
REFRESH_S = 5
WAITING = 6
OLD_MS = 300_000
RETRY_S = 5
WIDTH = 768

Still = tuple[int, np.ndarray]


@dataclass
class Clip:
    sensor: str
    stills: list[Still]


def small(rgb: np.ndarray) -> np.ndarray:
    height, width = rgb.shape[:2]
    if width <= WIDTH:
        return rgb.copy()  # The decoder may reuse its buffer.
    size = (WIDTH, round(height * WIDTH / width))
    return cv2.resize(rgb, size, interpolation=cv2.INTER_AREA)


def encode(clip: Clip) -> Message:
    frames = []
    for stamp, rgb in clip.stills:
        _, data = cv2.imencode(
            ".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 80]
        )
        frames.append({"at": instant(stamp), "jpegBase64": base64.b64encode(data).decode()})
    return {"sensorId": clip.sensor, "frames": frames}


@dataclass
class Watch:
    sensor: str
    gate: Trigger = field(default_factory=Trigger)
    before: deque[Still] = field(default_factory=lambda: deque(maxlen=BEFORE))
    stills: list[Still] = field(default_factory=list)
    sampled: int = -SAMPLE_MS
    moved: int = 0
    due: int = 0
    pace: float = PACE_MS
    ended: int = -RESTED_MS

    def offer(self, stamp: int, rgb: np.ndarray) -> Clip | None:
        """Take a frame. A clip comes back when a change is over, or eight stills are full."""
        if stamp - self.sampled < SAMPLE_MS:
            return None
        self.sampled = stamp
        reference = self.gate.reference
        self.gate.wake(rgb)
        changed = reference is not None and self.gate.reference is not reference
        if changed:
            self.moved = stamp
        if not self.stills:
            if not changed or not self.before:
                self.before.append((stamp, small(rgb)))
                return None
            rested = stamp - self.ended >= RESTED_MS
            self.pace = PACE_MS if rested else min(SLOWEST_MS, self.pace * 1.5)
            self.stills = [self.before[0], (stamp, small(rgb))]
            self.due = stamp + round(self.pace)
            return None
        settled = stamp - self.moved >= SETTLED_MS
        if stamp < self.due and not settled:
            return None
        self.stills.append((stamp, small(rgb)))
        self.due = stamp + round(self.pace)
        if not settled and len(self.stills) < STILLS:
            return None
        clip = Clip(self.sensor, self.stills)
        self.stills, self.ended = [], stamp
        self.before.clear()
        self.before.append(clip.stills[-1])
        return clip


class Alerts:
    def __init__(self) -> None:
        self.kinds: dict[str, str] = {}
        self.watches: dict[str, Watch] = {}
        self.waiting: deque[Clip] = deque(maxlen=WAITING)

    def calibrate(self, roster: list[Message], on: bool) -> None:
        self.kinds = {
            s["id"]: s["kind"].lower()
            for s in roster
            if on and not s.get("simulated") and s["kind"].lower() in {*FIXED_KINDS, "browser"}
        }
        for sid in self.watches.keys() - self.kinds.keys():
            self.leave(sid)
        if not on:
            self.waiting.clear()

    def wants(self, sid: str, fixed: bool | None) -> bool:
        kind = self.kinds.get(sid)
        # A camera in someone's hand changes its view all the time.
        return kind is not None and (kind != "browser" or fixed is True)

    def offer(self, sid: str, stamp: int, rgb: np.ndarray) -> None:
        watch = self.watches.setdefault(sid, Watch(sid))
        if clip := watch.offer(stamp, rgb):
            self.waiting.append(clip)

    def leave(self, sid: str) -> None:
        self.watches.pop(sid, None)

    async def refresh(self, writer: Writer) -> None:
        roster: list[Message] = []
        on = False
        try:
            async with writer.http.get(writer.scene + "/sensors") as response:
                response.raise_for_status()
                roster = await response.json()
                on = response.headers.get("X-Live-Alerts") == "on"
        finally:
            # No clear yes, no stills.
            self.calibrate(roster, on)

    async def send(self, writer: Writer, clip: Clip) -> None:
        body = await asyncio.to_thread(encode, clip)
        for last in (False, True):
            try:
                hits = await writer.request("/alerts/check", body)
            except aiohttp.ClientResponseError as exc:
                if exc.status in (403, 429) or last:
                    raise
            except (aiohttp.ClientError, TimeoutError):
                if last:
                    raise
            else:
                for hit in hits:
                    await writer.announce({"op": "event", "event": hit["event"]}, hit["revision"])
                return
            # A repeat cannot mark the same moment twice: the API checks the time.
            await asyncio.sleep(RETRY_S)

    async def run(self, writer: Writer) -> None:
        due = 0.0
        while True:
            try:
                clock = asyncio.get_running_loop().time()
                if clock >= due:
                    due = clock + REFRESH_S
                    await self.refresh(writer)
                if self.waiting:
                    clip = self.waiting.popleft()
                    if ms() - clip.stills[-1][0] < OLD_MS:
                        await self.send(writer, clip)
            except (aiohttp.ClientError, TimeoutError) as exc:
                logging.getLogger(__name__).warning("Alert check failed (%s)", type(exc).__name__)
            await asyncio.sleep(0.2)
