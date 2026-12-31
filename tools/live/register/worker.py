"""Recheck mounts independently of the change engine's measured-floor requirement."""

import asyncio
from dataclasses import dataclass
from typing import Any

import aiohttp
import cv2
import numpy as np

from change.worker import Writer
from link import ms
from register.automatic import Strategy, features, locate, preview_size
from register.burst import WINDOW, Burst
from register.diagnostics import Trace, record
from register.photos import PhotoCache
from register.retrieval import shortlist

FIXED_KINDS = {"camera", "rtsp", "onvif", "tapo"}
#: Seconds between two reports of one camera's placement checks.
REPORT_S = 60.0
RETRY_S = 60.0
MAX_RETRY_S = 15 * 60.0


@dataclass
class Retry:
    after: float
    delay: float
    anchor: np.ndarray | None
    mono: bool

    def changed(self, burst: Burst) -> bool:
        if self.mono != burst.monochrome:
            return True
        if self.anchor is burst.anchor:
            return False
        # A gap or a worker timeout can replace the burst without a pan.
        # Compare the two small stationary anchors using the burst motion test.
        if (
            self.anchor is None
            or burst.anchor is None
            or self.anchor.shape != burst.anchor.shape
            or burst.shifted(self.anchor)
        ):
            return True
        self.anchor = burst.anchor
        return False


def moved(
    before: np.ndarray, after: np.ndarray, pan_only: bool = False, tapo: bool = False
) -> bool:
    """Look for coherent motion independently of scan registration."""
    src, left = features(before, tapo)
    dst, right = features(after, tapo)
    if min(len(src), len(dst)) < 16:
        return False
    matches = [
        m for m, n in cv2.BFMatcher().knnMatch(left, right, k=2) if m.distance < 0.75 * n.distance
    ]
    if len(matches) < 16:
        return False
    xy = src[[m.queryIdx for m in matches]]
    uv = dst[[m.trainIdx for m in matches]]
    transform, mask = cv2.findHomography(xy, uv, cv2.RANSAC, 2)
    if transform is None or mask is None or mask.sum() < max(16, len(matches) * 0.6):
        return False
    keep = mask.ravel() > 0
    if pan_only:
        # Zoom and IR focus breathing move the edges too. Require broad
        # support and a large shift at the centre to invalidate a day mount.
        centre = np.array(before.shape[1::-1], dtype=float) / 2
        projected = cv2.perspectiveTransform(centre.reshape(1, 1, 2), transform)[0, 0]
        return bool(
            cv2.contourArea(cv2.convexHull(xy[keep].astype(np.float32))) > 0.06 * before.size
            and np.linalg.norm(projected - centre) > 0.02 * max(before.shape)
        )
    return bool(np.median(np.linalg.norm(xy - uv, axis=1)[keep]) > 2)


async def report_movement(writer: Writer, sid: str, prior: dict) -> None:
    manual = prior["method"] == "manual"
    await writer.request(
        f"/sensors/{sid}/calibration?expectedVersion={prior['version']}",
        {
            "pose": prior["pose"] if manual else [0, 0, 0, 0, 0, 0, 1],
            "quality": prior["quality"] if manual else 0,
            "registration": "drift" if manual else "lost",
            "reason": "Camera moved" if manual else "Camera moving",
            "intrinsics": prior["intrinsics"],
            "resolution": prior["resolution"],
            "method": "T2/moving",
        },
        method="PUT",
    )


class Placement:
    def __init__(self) -> None:
        self.attempts: asyncio.Queue[tuple[str, dict]] = asyncio.Queue(maxsize=16)
        self.reported: dict[str, float] = {}
        self.retry: dict[str, Retry] = {}
        self.versions: set[int] = set()
        self.active: set[str] = set()
        self.latest: dict[str, Burst] = {}
        self.photos = PhotoCache()
        self.fixed_sources: set[str] = set()
        self.fixed: dict[str, bool] = {}
        self.lenses: dict[str, np.ndarray] = {}
        self.forced: set[str] = set()
        self.manual: dict[str, tuple[int, np.ndarray]] = {}
        self.daylight: dict[str, tuple[dict, np.ndarray | None]] = {}

    def budget(self, sid: str, fixed: bool) -> None:
        if self.fixed.get(sid) == fixed:
            return
        if sid in self.fixed:
            self.forced.add(sid)
        self.daylight.pop(sid, None)
        self.fixed[sid] = fixed
        self.latest.pop(sid, None)
        if not fixed:
            self.active.discard(sid)

    def lens(self, sid: str, k: np.ndarray | None) -> None:
        old = self.lenses.get(sid)
        if old is not None and (k is None or not np.allclose(old, k, rtol=0.001)):
            self.forced.add(sid)
            self.daylight.pop(sid, None)
            self.latest.pop(sid, None)
        if k is None:
            self.lenses.pop(sid, None)
        else:
            self.lenses[sid] = k

    def leave(self, sid: str) -> None:
        self.retry.pop(sid, None)
        self.latest.pop(sid, None)
        self.daylight.pop(sid, None)
        self.fixed.pop(sid, None)
        self.lenses.pop(sid, None)
        self.active.discard(sid)
        self.forced.discard(sid)

    def offer(self, sid: str, rgb: np.ndarray, now: int) -> None:
        if sid in self.active:
            self.latest.setdefault(sid, Burst()).add(rgb, now)

    async def check_manual(self, writer: Writer, sid: str, prior: dict, tapo: bool) -> None:
        self.forced.discard(sid)
        self.daylight.pop(sid, None)
        self.retry.pop(sid, None)
        burst = self.latest.get(sid)
        if prior["registration"] != "registered" or not burst:
            return
        sample = burst.take(ms())
        if not sample:
            return
        image, _ = sample
        # Burst normalizes equal-aspect frames to the same size. A different
        # crop is no evidence of motion. Compare again when the shape returns.
        size = prior.get("resolution")
        if size and (min(size) <= 0 or preview_size(*size) != image.shape[1::-1]):
            return
        anchor = self.manual.get(sid)
        version = prior["version"]
        if not anchor or anchor[0] != version:
            self.manual[sid] = (version, image)
        elif anchor[1].shape == image.shape and await asyncio.to_thread(
            moved, anchor[1], image, False, tapo
        ):
            await report_movement(writer, sid, prior)

    async def tick(self, writer: Writer, roster: list[dict[str, Any]]) -> None:
        mounts = {}
        for sensor in roster:
            sid = sensor["id"]
            kind = sensor["kind"].lower()
            # Remember fixed sources even after retirement, including mesh mounts.
            if kind in FIXED_KINDS:
                self.fixed_sources.add(sid)
            prior = sensor.get("calibration")
            # An explicit hub mesh registration has its own monitor.
            if prior and prior["method"].startswith("mesh/"):
                continue
            if (
                kind == "browser"
                and self.fixed.get(sid) is False
                and prior
                and prior["registration"] == "registered"
            ):
                await report_movement(writer, sid, prior)
            if kind in FIXED_KINDS or (kind == "browser" and self.fixed.get(sid)):
                mounts[sid] = sensor
        self.active = set(mounts)
        for stale in self.latest.keys() - self.active:
            del self.latest[stale]
        for stale in self.manual.keys() - self.active:
            del self.manual[stale]
        for stale in self.daylight.keys() - self.active:
            del self.daylight[stale]
        for stale in self.retry.keys() - self.active:
            del self.retry[stale]
        # Manual movement checks need no scan or retrieval index.
        for sid in list(mounts):
            prior = mounts[sid].get("calibration")
            if prior and prior["method"] == "manual":
                sensor = mounts.pop(sid)
                await self.check_manual(writer, sid, prior, sensor["kind"].lower() == "tapo")
            else:
                self.manual.pop(sid, None)
        if not mounts:
            self.versions.clear()
            self.photos = PhotoCache()
            return
        tapos = {sid for sid, s in mounts.items() if s["kind"].lower() == "tapo"}
        await self.photos.scan(writer, excluded=self.fixed_sources | self.active, rank=bool(tapos))
        if self.versions != self.photos.rows.keys():
            self.versions = set(self.photos.rows)
            self.retry.clear()
        versions = sorted(self.versions)
        if len(versions) > 12:
            versions = [versions[i] for i in np.linspace(0, len(versions) - 1, 12, dtype=int)]
        for sid, sensor in mounts.items():
            tapo = sid in tapos
            if tapo and len(self.photos.index) < len(self.photos.rows):
                continue
            burst = self.latest.get(sid)
            if burst is None:
                continue
            prior = sensor.get("calibration")
            if tapo and prior and prior["method"] == "T2/retry" and prior["registration"] == "lost":
                self.forced.add(sid)
            retry = self.retry.get(sid)
            if retry:
                if sid in self.forced or retry.changed(burst):
                    del self.retry[sid]
                    retry = None
                elif asyncio.get_running_loop().time() < retry.after:
                    # Leave the current sample dirty. A new scan can use it immediately.
                    continue
            if (sample := burst.take(ms())) is None:
                continue
            image, count = sample
            anchor_frame = burst.anchor
            forced = sid in self.forced or bool(
                prior
                and prior.get("resolution")
                and prior["resolution"] != list(image.shape[1::-1])
            )
            self.forced.discard(sid)
            version = prior["version"] if prior else 0
            if forced:
                self.daylight.pop(sid, None)
            mono = burst.monochrome
            day = None
            if mono and not forced:
                # A worker can restart between day and night. Only reuse an
                # automatic full-window colour solve for the same sensor.
                if (
                    prior
                    and "/day/fused" in prior["method"]
                    and prior["registration"] == "registered"
                ):
                    self.daylight.setdefault(sid, (prior, None))
                if sid in self.daylight:
                    day, before = self.daylight[sid]
                    if before is not None and await asyncio.to_thread(
                        moved, before, image, True, tapo
                    ):
                        # Independently detected pan. Re-localize without an anchor.
                        day = None
            endpoints = burst.endpoints()
            ranked = versions
            if tapo:
                ranked = await asyncio.to_thread(shortlist, self.photos.index.copy(), image)
            selected = [await self.photos.view(writer, key, tapo) for key in ranked]
            refs = [v for v in selected if v is not None]
            with Trace(count) as trace:
                record(
                    "scan",
                    photos=len(self.photos.index) if tapo else len(ranked),
                    version=version,
                    timeMs=ms(),
                )
                if tapo:
                    positions = {key: i for i, key in enumerate(sorted(self.photos.rows))}
                    for rank, (key, ref) in enumerate(zip(ranked, selected, strict=True)):
                        ordinal = positions[key]
                        record("scan", iteration=rank, view=ordinal, success=int(ref is not None))
                        if ref is not None:
                            trace.ordinals.append(ordinal)
                result = {}
                try:
                    args = (refs, image, prior, self.lenses.get(sid), endpoints, True, day)
                    if tapo:
                        result = await asyncio.to_thread(
                            locate, *args, strategy=Strategy(tapo=True, chance=True, pool=True)
                        )
                    else:
                        result = await asyncio.to_thread(locate, *args)
                    if (
                        sid not in self.active
                        or sid in self.forced
                        or self.latest.get(sid) is not burst
                        or burst.anchor is not anchor_frame
                    ):
                        record("stale")
                        continue
                finally:
                    if self.attempts.full():
                        self.attempts.get_nowait()
                    self.attempts.put_nowait((sid, trace.payload(result)))
            # Suppressing a duplicate history write must still delay the next solve.
            if result["registration"] == "lost":
                delay = min(MAX_RETRY_S, 2 * retry.delay) if retry else RETRY_S
                self.retry[sid] = Retry(
                    asyncio.get_running_loop().time() + delay, delay, anchor_frame, mono
                )
            else:
                self.retry.pop(sid, None)
            # Publish a full-window refinement once, even if the early pose
            # was already close enough to pass the drift check.
            full = count == WINDOW and result["registration"] == "registered"
            mode = "/mono" if mono else "/day"
            label = mode + ("/fused" if full else "")
            result["method"] = result["method"].replace("/radial", "/radial" + label)
            if mono and day is None:
                self.daylight.pop(sid, None)
            # A stable mount shouldn't append identical history indefinitely.
            if (
                not forced
                and prior
                and mode in prior["method"]
                and prior["registration"] == result["registration"]
                and prior.get("reason") == result["reason"]
                and not result["method"].endswith("/drift")
                and not (full and "/fused" not in prior["method"])
            ):
                if full and not mono:
                    self.daylight.setdefault(sid, (prior, image))
                continue
            await writer.request(
                f"/sensors/{sid}/calibration?expectedVersion={version}", result, method="PUT"
            )
            if full and not mono:
                self.daylight[sid] = (result, image)
            elif not mono:
                self.daylight.pop(sid, None)

    async def send_attempt(self, writer: Writer, every: float = 0) -> None:
        sid, body = await self.attempts.get()
        # Scan or view changes can trigger several solves within one minute.
        clock = asyncio.get_running_loop().time()
        if clock - self.reported.get(sid, -every) < every:
            return
        self.reported[sid] = clock
        try:
            async with asyncio.timeout(3):
                await writer.request(f"/sensors/{sid}/placement-attempts", body)
        except (aiohttp.ClientError, OSError, TimeoutError, ValueError):
            # Diagnostics are best effort, including during a rolling API upgrade.
            pass

    async def report(self, writer: Writer) -> None:
        while True:
            await self.send_attempt(writer, REPORT_S)

    async def follow(self, writer: Writer) -> None:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(self.report(writer))
            await self.watch(writer)

    async def watch(self, writer: Writer) -> None:
        while True:
            try:
                async with asyncio.timeout(30):
                    await self.tick(writer, (await writer.sensors())[0])
            except (aiohttp.ClientError, OSError, TimeoutError, ValueError, cv2.error):
                # The next tick reads a fresh roster, including concurrent deletions.
                self.latest.clear()
            await asyncio.sleep(4)
