"""Recheck mounts independently of the change engine's measured-floor requirement."""

import asyncio
import struct
from collections import OrderedDict
from typing import Any

import aiohttp
import cv2
import numpy as np

from buildup.places import unpack
from change.worker import Writer
from link import ms
from register.automatic import Strategy, View, features, locate, reference
from register.burst import WINDOW, Burst
from register.diagnostics import Trace, record
from register.retrieval import describe, shortlist

FIXED_KINDS = {"camera", "rtsp", "onvif", "tapo"}
#: Seconds between two reports of one camera's placement checks.
REPORT_S = 60.0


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


class Placement:
    def __init__(self) -> None:
        self.attempts: asyncio.Queue[tuple[str, dict]] = asyncio.Queue(maxsize=16)
        self.reported: dict[str, float] = {}
        self.active: set[str] = set()
        self.latest: dict[str, Burst] = {}
        self.refs: dict[int, View | None] = {}
        self.index: dict[int, np.ndarray] = {}
        self.wide: OrderedDict[int, View | None] = OrderedDict()
        self.rows: dict[int, dict] = {}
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
        self.latest.pop(sid, None)
        self.daylight.pop(sid, None)
        self.fixed.pop(sid, None)
        self.lenses.pop(sid, None)
        self.active.discard(sid)
        self.forced.discard(sid)

    def offer(self, sid: str, rgb: np.ndarray, now: int) -> None:
        if sid in self.active:
            self.latest.setdefault(sid, Burst()).add(rgb, now)

    async def wide_photo(self, writer: Writer, version: int) -> View | None:
        if version in self.wide:
            self.wide.move_to_end(version)
            return self.wide[version]
        async with writer.http.get(f"{writer.scene}/previews/{version}") as response:
            response.raise_for_status()
            data = await response.read()
        try:
            frame = await asyncio.to_thread(unpack, self.rows[version], data)
            if version not in self.index:
                self.index[version] = await asyncio.to_thread(describe, frame.rgb)
            view = await asyncio.to_thread(reference, frame, robust_depth=True)
        except (ValueError, struct.error, cv2.error, OSError):
            self.index[version] = np.empty((0, 32), np.uint8)
            view = None
        # At most three disjoint camera shortlists worth of full reference data.
        self.wide[version] = view
        if len(self.wide) > 36:
            self.wide.popitem(last=False)
        return view

    async def scan(
        self, writer: Writer, phones: set[str], *, rank: bool = False, standard: bool = True
    ) -> None:
        elements = await writer.request("/elements", method="GET")
        rows = sorted(
            (
                e
                for e in elements
                if e["class"] == "keyframe"
                and e["layer"] == "photo"
                and e["evidenceRefs"]
                and e["evidenceRefs"][0] in phones
            ),
            key=lambda e: e["version"],
        )
        self.rows = {r["version"]: r for r in rows} if rank else {}
        for key in self.index.keys() - self.rows.keys():
            del self.index[key]
            self.wide.pop(key, None)
        # Incremental so a long history cannot consume the entire 30-second tick.
        missing = [v for v in self.rows if v not in self.index]
        for version in missing[:12]:
            await self.wide_photo(writer, version)
        if not standard:
            self.refs.clear()
            return
        if len(rows) > 12:
            rows = [rows[i] for i in np.linspace(0, len(rows) - 1, 12, dtype=int)]
        active = {r["version"] for r in rows}
        self.refs = {k: v for k, v in self.refs.items() if k in active}
        for row in rows:
            version = row["version"]
            if version in self.refs:
                continue
            async with writer.http.get(f"{writer.scene}/previews/{version}") as response:
                response.raise_for_status()
                data = await response.read()
            try:
                frame = unpack(row, data)
                self.refs[version] = await asyncio.to_thread(reference, frame)
            except (ValueError, struct.error, cv2.error, OSError):
                self.refs[version] = None

    async def tick(self, writer: Writer, roster: list[dict[str, Any]]) -> None:
        mounts = {}
        for sensor in roster:
            sid = sensor["id"]
            kind = sensor["kind"].lower()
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
                await writer.request(
                    f"/sensors/{sid}/calibration?expectedVersion={prior['version']}",
                    {
                        "pose": [0, 0, 0, 0, 0, 0, 1],
                        "quality": 0,
                        "registration": "lost",
                        "reason": "Camera moving",
                        "intrinsics": prior["intrinsics"],
                        "resolution": prior["resolution"],
                        "method": "T2/moving",
                    },
                    method="PUT",
                )
            if kind in FIXED_KINDS or (kind == "browser" and self.fixed.get(sid)):
                mounts[sid] = sensor
        self.active = set(mounts)
        for stale in self.latest.keys() - self.active:
            del self.latest[stale]
        for stale in self.manual.keys() - self.active:
            del self.manual[stale]
        for stale in self.daylight.keys() - self.active:
            del self.daylight[stale]
        if not mounts:
            self.index.clear()
            self.wide.clear()
            self.rows.clear()
            self.refs.clear()
            return
        phones = {s["id"] for s in roster if s["kind"] == "phone"}
        tapos = {sid for sid, s in mounts.items() if s["kind"].lower() == "tapo"}
        await self.scan(writer, phones, rank=bool(tapos), standard=len(tapos) != len(mounts))
        standard_refs = [ref for ref in self.refs.values() if ref is not None]
        for sid, sensor in mounts.items():
            tapo = sid in tapos
            if tapo and len(self.index) < len(self.rows):
                continue
            burst = self.latest.get(sid)
            if burst is None or (sample := burst.take(ms())) is None:
                continue
            image, count = sample
            anchor_frame = burst.anchor
            prior = sensor.get("calibration")
            forced = sid in self.forced or bool(
                prior
                and prior.get("resolution")
                and prior["resolution"] != list(image.shape[1::-1])
            )
            self.forced.discard(sid)
            version = prior["version"] if prior else 0
            if forced or (prior and prior["method"] == "manual"):
                self.daylight.pop(sid, None)
            if prior and prior["method"] == "manual" and not forced:
                anchor = self.manual.get(sid)
                if not anchor or anchor[0] != version:
                    self.manual[sid] = (version, image)
                    continue
                if not await asyncio.to_thread(moved, anchor[1], image, False, tapo):
                    continue
            else:
                self.manual.pop(sid, None)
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
            refs = standard_refs
            endpoints = burst.endpoints()
            if tapo:
                ranked = await asyncio.to_thread(shortlist, self.index.copy(), image)
                selected = [await self.wide_photo(writer, key) for key in ranked]
                refs = [v for v in selected if v is not None]
            with Trace(count) as trace:
                record(
                    "scan",
                    photos=len(ranked) if tapo else len(self.refs),
                    version=version,
                    timeMs=ms(),
                )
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
                and prior["method"] != "manual"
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
        # A camera that cannot be placed is tried again every few seconds, with the same answer.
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
