"""One claim, one server authorization, at most one adapter call."""

import asyncio
import base64
import contextlib
import io
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Any

import aiohttp
import numpy as np
from PIL import Image, ImageDraw

from draw.atlas import Atlas
from draw.build import Estimate, PreparedViews, build, live_inputs, windows
from draw.contract import TARGET, Adapter, Camera, DrawBundle, DrawError, ErrorCode, Model, Picture
from draw.depth import Metric, metric
from draw.frames import TOLERANCE_MS, Evidence, Frame, Ring, Row, collect, millis
from draw.preload import Preload
from draw.room import Room
from draw.scene import SceneCache, original_jpeg, read_scene, scene_rows
from draw.steps import Steps, step, tracking
from draw.worldverse import WorldVerse
from link import ms, scene_headers
from register.mesh import Mesh
from supervisor.jobs import scene_job


def png(rgb: np.ndarray) -> bytes:
    out = io.BytesIO()
    Image.fromarray(rgb).save(out, "PNG")
    return out.getvalue()


class Simulated:
    max_photos = 12

    def __init__(self, name: Model):
        self.name = name

    def estimate_usd(self, bundle: DrawBundle) -> float:
        return 0

    async def draw(self, bundle: DrawBundle) -> Picture:
        image = Image.fromarray(bundle.guide.rgb if bundle.guide else bundle.photos[0].rgb)
        ImageDraw.Draw(image).text(
            (20, 20), "Simulated", font_size=40, stroke_width=2, stroke_fill="black"
        )
        return Picture(png(np.asarray(image)), *TARGET, 0, 0, "Simulated")


def adapter(name: Model, job_id: str, deadline: datetime) -> Adapter:
    if name == "worldverse":
        return WorldVerse(job_id, deadline)
    if name == "atlas":
        atlas = Atlas(job_id, deadline)
        if atlas.available:
            return atlas
    raise DrawError("unavailable", billed=False)


#: Asking for work. Every place that is awake asks, and the API runs on a fraction of a core:
#: once a second, with the roster each time, was two requests in five it answered (2026-12-30).
CLAIM_EVERY_S = 4
WARM_SECONDS = 60
AUTO_PHOTOS = 6


async def unknown(rgb: np.ndarray, camera: Camera) -> tuple[np.ndarray, float]:
    return np.zeros(rgb.shape[:2], np.float32), 1.0


class Client:
    def __init__(self, scene: str, http: aiohttp.ClientSession, room: Room):
        self.scene, self.http, self.room = scene, http, room
        self.scan_cache = SceneCache()
        self.preload = Preload(self)
        room.view = self.preload.notice
        room.refresh = self.sensor_joined
        self.updating: asyncio.Task[None] | None = None
        self.arrivals: set[str] = set()
        # A readiness timeout can leave one conversion running. Queue selection
        # behind it so the same frame is never measured concurrently.
        self.pixels = ThreadPoolExecutor(max_workers=1)
        self.prepared: PreparedViews = {}
        self.metric: Metric | None = None
        self.presence = False  # Legacy viewers do not send open or close.
        self.filling = False
        self.warm_until = 0
        self.claim_ring: Ring | None = None
        self.renewal: asyncio.Task[None] | None = None
        self.cleanups: set[asyncio.Future[None]] = set()

    async def post(self, path: str, body: Row) -> Row | None:
        async with self.http.post(self.scene + "/draw" + path, json=body) as r:
            r.raise_for_status()
            return await r.json()

    async def heartbeat(self, job_id: str, lease: str, **fields: object) -> None:
        await self.post(f"/jobs/{job_id}/heartbeat", dict(lease=lease, **fields))

    async def get(self, path: str) -> Any:
        async with self.http.get(self.scene + path) as r:
            r.raise_for_status()
            return await r.json()

    async def preview(self, version: int) -> bytes:
        async with self.http.get(f"{self.scene}/previews/{version}") as r:
            r.raise_for_status()
            return await r.read()

    async def thumbnail(self, version: int) -> bytes:
        async with self.http.get(f"{self.scene}/previews/{version}?max=320") as r:
            r.raise_for_status()
            return await r.read()

    async def original(self, version: int) -> bytes:
        return original_jpeg(await self.preview(version))

    async def refresh(self) -> list[Row]:
        roster = await self.get("/sensors")
        self.room.roster = {r["id"]: r for r in roster}
        return roster

    def sensor_joined(self, sid: str) -> asyncio.Task[None]:
        async def update() -> None:
            # Only repeat if an event during the read named a missing sensor.
            while self.arrivals:
                self.arrivals.clear()
                with suppress(aiohttp.ClientError, TimeoutError, ValueError):
                    await self.refresh()
                self.arrivals.difference_update(self.room.roster)

        self.arrivals.add(sid)
        if self.updating is None or self.updating.done():
            self.updating = asyncio.create_task(update())
        if self.renewal:
            self.filling = True
        return self.updating

    def opened(self) -> None:
        self.presence = True
        if not self.preload.drawing:
            if self.renewal is None:
                self.filling = True
            self.warm()
            if (
                self.metric
                and self.room.placed_rgb()
                and not any(camera.scanning for camera in self.room.cameras.values())
            ):
                self.metric.warm()

    def closed(self) -> None:
        if not self.preload.drawing:
            # A draw already in progress can finish populating this cache
            # after the viewer closed and the renewal stopped.
            self.prepared.clear()
        if self.metric:
            self.metric.stop()
        if self.renewal:
            # A claimed job keeps its own reference to the capture window.
            self.renewal.cancel()
            self.reset()

    async def ready(self) -> None:
        # The warm window ends at claim. Wait *before* claiming for the first
        # usable exposure, since later pixels cannot be moved into that window.
        ring = self.room.ring
        loop = asyncio.get_running_loop()
        self.filling = False
        with suppress(TimeoutError):
            async with asyncio.timeout(2):
                if self.updating and not self.updating.done():
                    await asyncio.shield(self.updating)
                pending = {
                    sid
                    for sid, row in self.room.roster.items()
                    if sid in self.room.cameras
                    and (
                        row.get("kind") == "phone"
                        or (row.get("calibration") or {}).get("registration") == "registered"
                    )
                }
                while pending and ring is self.room.ring:
                    ring.changed.clear()
                    for sid in list(pending):
                        # Keep just the timestamps while the ring is changing.
                        for stamp in reversed(list(ring.frames.get(sid, {}))):
                            if ring is not self.room.ring:
                                return
                            raw = ring.frames.get(sid, {}).get(stamp)
                            if raw is None or not ms() - 2 * TOLERANCE_MS <= stamp <= ms():
                                continue
                            sharp = await loop.run_in_executor(self.pixels, raw.is_sharp)
                            del raw
                            if sharp and stamp in ring.frames.get(sid, {}):
                                pending.remove(sid)
                                break
                    if pending:
                        await ring.changed.wait()

    async def renew(self) -> None:
        try:
            while ms() < self.warm_until:
                self.room.ring.trim(ms())
                with suppress(Exception):
                    async with asyncio.timeout(1):
                        await self.room.boost()
                await asyncio.sleep(min(4, max(0, self.warm_until - ms()) / 1000))
        finally:
            if self.renewal is asyncio.current_task():
                self.reset()

    def warm(self, through: int = 0) -> None:
        if self.presence and not self.preload.viewers:
            return
        # Cold startup can itself take over a minute. Keep the prepared
        # windows through this job, then start the ordinary 60 s idle timer.
        self.warm_until = max(through, ms() + WARM_SECONDS * 1000)
        if self.renewal is None:
            self.room.ring = Ring(history_ms=2 * TOLERANCE_MS)
            self.renewal = asyncio.create_task(self.renew())
        self.room.until = self.warm_until

    async def cool(self) -> None:
        if self.updating:
            self.updating.cancel()
            await asyncio.gather(self.updating, return_exceptions=True)
        if self.metric and self.metric.starting:
            task = self.metric.starting
            self.metric.stop(shutdown=True)
            await asyncio.gather(task, return_exceptions=True)
        if self.renewal:
            self.renewal.cancel()
            await asyncio.gather(self.renewal, return_exceptions=True)
        self.reset()

    def reset(self) -> None:
        self.renewal = None
        self.filling = False
        self.room.ring.changed.set()
        self.room.until = self.warm_until = 0
        self.room.ring = Ring()
        self.prepared.clear()
        if not self.preload.viewers and not self.preload.drawing:
            self.preload.drop()

    async def evidence(self, instant: int, hidden: str | None) -> Evidence:
        ring = self.claim_ring or self.room.ring
        self.claim_ring = None
        if ring is not self.room.ring:
            return await self.match(ring, instant, hidden)
        if self.renewal:
            # Older APIs may ignore warm and still choose a future instant.
            if instant > ms():
                await asyncio.sleep((instant + TOLERANCE_MS - ms()) / 1000)
            with self.room.pause():
                return await self.match(ring, instant, hidden)
        self.room.until = instant + TOLERANCE_MS
        try:
            await self.room.boost()
            await asyncio.sleep(max(0, (self.room.until - ms()) / 1000))
        finally:
            self.room.until = 0
            self.room.ring = Ring()
        return await self.match(ring, instant, hidden)

    async def match(self, ring: Ring, instant: int, hidden: str | None) -> Evidence:
        roster = await self.refresh()
        phones = [r for r in roster if r.get("kind") == "phone"]
        if phones:
            async with self.http.get(self.scene + "/draw/phones") as response:
                response.raise_for_status()
                placed = set(await response.json())
            for phone in phones:
                phone["placed"] = phone["id"] in placed
        for sensor in roster:
            sid = sensor["id"]
            cal = sensor["calibration"]
            if cal and sid in ring.frames:
                history = [cal]
                if millis(cal["createdAt"]) > min(ring.frames[sid]) and cal["version"] > 1:
                    history = await self.get(f"/sensors/{sid}/calibration")
                ring.calibrate(sid, history)
        return await asyncio.get_running_loop().run_in_executor(
            self.pixels, collect, ring, roster, instant, hidden, dict(self.room.paths)
        )


class Deletion:
    """Report on the original lease even after the job has settled."""

    def __init__(self, client: Client, job: str, lease: str, engine: Atlas):
        self.client, self.job, self.lease, self.engine = client, job, lease, engine
        engine.on_operation = self.operation

    async def report(self, **fields: object) -> None:
        for attempt in range(3):
            try:
                async with asyncio.timeout(2):
                    await self.client.post(
                        f"/jobs/{self.job}/progress", dict(lease=self.lease, **fields)
                    )
                return
            except (aiohttp.ClientError, OSError, ValueError):
                if attempt < 2:
                    await asyncio.sleep(0.25 * 2**attempt)
        # The intent remains open. Recovery can also find a lost ID by trace.

    async def operation(self, operation: str, terminal: bool) -> None:
        await self.report(stage="operation", operationId=operation, terminal=terminal)

    @scene_job
    async def run(self) -> None:
        await self.engine.retry_cleanup()
        await self.report(
            stage="cleanup", unconfirmedAssets=self.engine.leftover, terminal=self.engine.terminal
        )


@scene_job
async def recover(client: Client) -> None:
    for record in await client.get("/draw/cleanup"):
        target = dict(record["camera"])
        camera = Camera.from_pose7(target.pop("pose"), **target)
        engine = Atlas(record["jobId"], datetime.fromtimestamp(record["end"], UTC))
        engine.restore(
            record["operationId"], record["start"], record["end"], camera, record["frames"]
        )
        await Deletion(client, record["jobId"], record["lease"], engine).run()


def sent_photos(engine: Adapter, bundle: DrawBundle) -> list[Row]:
    # WorldVerse numbers reference files in bundle order. Its nearest live
    # anchor starts the camera path without moving a reference.
    photos = engine._ordered(bundle) if isinstance(engine, Atlas) else bundle.photos
    return [
        {"source": p.source, "sensorId": p.sensor_id, "offsetMs": p.offset_ms}
        if p.source == "live"
        else {"source": p.source, "sensorId": p.sensor_id, "revision": p.scan_revision}
        for p in photos
    ]


class Job:
    def __init__(self, client: Client, claim: Row, estimate: Estimate, simulate: bool = False):
        self.client, self.lease, self.job = client, claim["lease"], claim["job"]
        self.estimate, self.simulate = estimate, simulate
        self.steps = Steps(self.report)
        self.reporting = True
        self.record_context = claim.get("recordContext", False)
        self.report_lock = asyncio.Lock()
        self.billed = False
        self.cost: float | None = None
        self.deletion: Deletion | None = None
        self.resources = contextlib.ExitStack()

    async def send(self, path: str, **body: object) -> Row | None:
        url = f"/jobs/{self.job['id']}/" + path
        fields = dict(lease=self.lease, **body)
        if self.record_context and (path in ("finish", "fail") or "photos" in body):
            if self.job.get("automatic") and self.steps.current:
                fields["diagnostics"] = {
                    "step": self.steps.current,
                    "stepSeconds": self.steps.seconds.copy(),
                }
            try:
                return await self.client.post(url, fields)
            except aiohttp.ClientResponseError as error:
                # A rollout can switch servers after claim. Replay only this
                # rejected write on the same lease, never the adapter call.
                if error.status not in (400, 422):
                    raise
                self.record_context = False
        fields = {k: v for k, v in fields.items() if k not in ("photos", "diagnostics")}
        return await self.client.post(url, fields)

    async def wait_for_slot(self) -> None:
        # Each place has a separate process on the same supervisor. Wait before
        # authorizing so the job stays cancellable and the lease keeps renewing.
        if folder := os.getenv("LIVE_STATE"):
            import fcntl

            slot = self.resources.enter_context((Path(folder) / "draw-atlas.lock").open("a"))
            while True:
                try:
                    fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return
                except BlockingIOError:
                    await asyncio.sleep(0.1)

    async def report(self, name: str | None, seconds: dict[str, float]) -> None:
        if name and self.job.get("automatic"):
            return  # Piggyback timings on authorization and settlement.
        # Serialize updates so the periodic heartbeat cannot overwrite a newer step.
        try:
            async with self.report_lock, asyncio.timeout(2):
                if name and self.reporting:
                    try:
                        await self.client.heartbeat(
                            self.job["id"], self.lease, step=name, stepSeconds=seconds.copy()
                        )
                        return
                    except aiohttp.ClientResponseError as error:
                        if error.status not in (400, 422):
                            raise
                        self.reporting = False  # Older API rejects extra lease fields.
                await self.send("heartbeat")
        except aiohttp.ClientResponseError as error:
            if error.status in (404, 409):
                raise
        except (aiohttp.ClientError, OSError, ValueError):
            pass

    async def capture(
        self, instant: int, hidden: str | None, group: asyncio.TaskGroup
    ) -> tuple[Evidence, Camera, str | None]:
        # No held calibration to report in Auto. Get the authoritative
        # target concurrently with the roster and scan snapshot.
        preparing = (
            group.create_task(self.send("progress", stage="preparing"))
            if self.job.get("automatic") and not hidden
            else None
        )
        evidence = await self.client.evidence(instant, hidden)
        held = evidence.held
        if hidden and not held:
            raise DrawError("no_frame", billed=False)
        extra: Row = {}
        if held:
            extra = {"realPhotoOffsetMs": held.stamp - instant, "calibrationVersion": held.version}
            held = held.upright()
            view = held.windows(single=True)[0]
            extra["realPhotoCamera"] = {
                "width": view.width,
                "height": view.height,
                "pose": view.to_pose7(),
                "fx": view.fx,
                "fy": view.fy,
                "cx": view.cx,
                "cy": view.cy,
            }
        prepared = (
            await preparing
            if preparing
            else await self.send("progress", stage="preparing", **extra)
        )
        if not prepared:
            raise DrawError("rejected", billed=False)
        lens = dict(prepared["camera"])
        target = Camera.from_pose7(lens.pop("pose"), **lens)
        real = None
        if held:
            rgb, _ = await asyncio.to_thread(held.rectify, target)
            real = base64.b64encode(await asyncio.to_thread(png, rgb)).decode()
        return evidence, target, real

    async def prepare(self, engine: Adapter) -> tuple[DrawBundle, str | None, Row]:
        instant, hidden = self.job["instant"], self.job["hiddenSensorId"]
        automatic = self.job.get("automatic", False)
        limit = min(AUTO_PHOTOS, engine.max_photos) if automatic else engine.max_photos
        cache = self.client.prepared if automatic else None
        metadata: asyncio.Future[list[Row]] = asyncio.get_running_loop().create_future()

        async def read() -> tuple[list[Frame], Mesh | None, set[str]]:
            async with step("read_scan"):
                rows = await self.client.preload.snapshot()
                metadata.set_result(rows)
                if loaded := await self.client.preload.join(rows, hidden):
                    return loaded
                return await read_scene(
                    rows,
                    self.client.preview,
                    hidden,
                    cache=self.client.scan_cache,
                    small=self.client.thumbnail,
                )

        try:
            async with asyncio.TaskGroup() as group:
                scan = group.create_task(read())
                async with step("capture"):
                    evidence, target, real = await self.capture(instant, hidden, group)
                    if automatic:
                        self.client.warm(millis(self.job["deadline"]))
                    views = windows(evidence.live)

                def classify(selected: set[str]) -> bool:
                    simulated = selected <= evidence.simulated_sensors
                    if isinstance(engine, Atlas):
                        engine.check_inputs(simulated)
                    return simulated

                early = None
                guaranteed = limit if engine.name == "atlas" else (limit + 1) // 2
                if views and len(views) <= min(8, guaranteed):
                    rows = await metadata
                    # Every live window will win. While previews are in flight,
                    # check a superset including even a possible TSDF fallback.
                    possible = {
                        e["evidenceRefs"][0] for pool in scene_rows(rows, hidden) for e in pool
                    }
                    possible.update(f.sensor for f in evidence.live)
                    if hidden:
                        possible.add(hidden)
                    # An unused fallback may be real. Defer to the exact check below.
                    with suppress(DrawError):
                        classify(possible)
                        early = group.create_task(
                            live_inputs(
                                [(i, f, c) for i, (f, c) in enumerate(views)], self.estimate, cache
                            )
                        )

                scans, mesh, sources = await scan
                if hidden:
                    sources.add(hidden)

                def selected(ids: set[str]) -> bool:
                    sources.update(ids)
                    return classify(sources)

                bundle = await build(
                    target,
                    instant,
                    evidence.live,
                    scans,
                    evidence.skipped,
                    mesh,
                    limit,
                    self.estimate,
                    strict_scans=engine.name == "atlas",
                    early=early,
                    cache=cache,
                    geometry=self.client.scan_cache.key if self.client.scan_cache.value else None,
                    repeat=self.client.scan_cache.repeat if automatic else None,
                    original=self.client.original,
                    classify=selected,
                )
        except ExceptionGroup as errors:
            # TaskGroup has cancelled and drained every sibling. Preserve the
            # originating DrawError (including billing) or transport failure.
            raise errors.exceptions[0] from None

        async with step("authorize"):
            estimate = engine.estimate_usd(bundle)
            if not 0 <= estimate <= self.job["reservedUsd"]:
                raise DrawError("over_limit", billed=False)
            extra = {}
            if isinstance(engine, Atlas):
                if automatic:
                    self.resources.callback(engine.encode_ahead(bundle))
                await self.wait_for_slot()
                extra["atlasFrames"] = len(bundle.photos)
            allowed = await self.send(
                "progress",
                stage="drawing",
                estimateUsd=estimate,
                photos=sent_photos(engine, bundle),
                sourceSensorIds=sorted(sources),
                skipped=[{"sensorId": s.sensor_id, "reason": s.reason} for s in bundle.skipped],
                **extra,
            )
            if not allowed or allowed["stage"] != "drawing" or allowed["reservedUsd"] < estimate:
                raise DrawError("rejected", billed=False)
            if isinstance(engine, Atlas):
                if not allowed.get("cleanupPending"):
                    raise DrawError("unavailable", billed=False)
                self.deletion = Deletion(self.client, self.job["id"], self.lease, engine)
            if ms() >= millis(allowed["deadline"]):
                raise DrawError("timeout", billed=False)
            return bundle, real, allowed

    async def work(self) -> None:
        model = self.job["model"]
        engine: Adapter = (
            Simulated(model)
            if self.simulate
            else adapter(model, self.job["id"], datetime.fromisoformat(self.job["deadline"]))
        )
        async with asyncio.timeout(240):
            bundle, real, allowed = await self.prepare(engine)
        async with step("model"):
            self.billed = True
            try:
                picture = await engine.draw(bundle)
            except asyncio.CancelledError:
                if isinstance(engine, Atlas):
                    self.billed = engine.may_be_billed
                raise
            if picture.cost_usd > allowed["reservedUsd"]:
                raise DrawError("over_limit", billed=True)
            self.cost = picture.cost_usd
            result = {
                "picture": base64.b64encode(picture.data).decode(),
                "realPhoto": real,
                "seconds": picture.seconds,
                "costUsd": self.cost,
                "modelVersion": picture.model_version,
            }

        async with step("finish"):
            # The job timeout bounds both the requests and the backoff. Only replay settlement.
            delay = 1
            while True:
                try:
                    await self.send("finish", **result)
                    return
                except aiohttp.ClientResponseError as error:
                    if 400 <= error.status < 500 and error.status not in (408, 429):
                        raise
                except (aiohttp.ClientError, OSError, ValueError):
                    pass
                await asyncio.sleep(delay)
                delay = min(10, delay * 2)

    async def watch(self) -> None:
        automatic = self.job.get("automatic", False)
        while True:
            await asyncio.sleep(10 if automatic else 5)
            await self.report(None if automatic else self.steps.current, self.steps.seconds)

    async def run(self) -> None:
        try:
            with self.resources:
                await self.settle()
        finally:
            if self.deletion:
                task = asyncio.ensure_future(self.deletion.run())
                self.client.cleanups.add(task)
                task.add_done_callback(self.client.cleanups.discard)

    async def settle(self) -> None:
        remaining = (millis(self.job["deadline"]) - ms()) / 1000
        token = tracking.set(self.steps)
        code: ErrorCode | None = None
        try:
            if remaining <= 0:
                raise TimeoutError
            async with asyncio.timeout(remaining):
                work, watch = asyncio.create_task(self.work()), asyncio.create_task(self.watch())
                try:
                    done, _ = await asyncio.wait((work, watch), return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                    return
                finally:
                    work.cancel()
                    watch.cancel()
                    await asyncio.gather(work, watch, return_exceptions=True)
        except DrawError as error:
            code, self.billed = error.code, error.billed
        except TimeoutError:
            code = "timeout"
        except asyncio.CancelledError:
            code = "cancelled"
            raise
        except aiohttp.ClientError:
            code = "unavailable"
        except ValueError:
            code = "invalid_bundle"
        except Exception:  # noqa: BLE001 - never expose an arbitrary adapter error
            code = "internal"
        finally:
            tracking.reset(token)
            if code is not None:
                if self.steps.current:
                    with suppress(aiohttp.ClientError):
                        await self.report(self.steps.current, self.steps.seconds)
                if (
                    self.billed
                    and self.job["model"] == "worldverse"
                    and code in ("timeout", "provider_error")
                ):
                    self.cost = self.job["reservedUsd"]
                with suppress(aiohttp.ClientError, TimeoutError, ValueError):
                    async with asyncio.timeout(2 if code == "cancelled" else None):
                        await self.send(
                            "fail", errorCode=code, billed=self.billed, costUsd=self.cost
                        )


@scene_job
async def poll(client: Client, estimate: Estimate, simulate: bool) -> bool:
    if client.filling is True and client.preload.viewers:
        await client.ready()
    warm = client.warm_until > ms()
    # A poll sent just before cooldown can return just after it.
    with client.room.pause() if warm else contextlib.nullcontext() as client.claim_ring:
        claim = await client.post("/claim", {"warm": True} if warm else {})
    if not claim:
        client.claim_ring = None
        return False
    client.preload.drawing = True
    try:
        if not warm:
            with contextlib.suppress(aiohttp.ClientError, TimeoutError):
                await client.refresh()
        await Job(client, claim, estimate, simulate).run()
    finally:
        client.preload.drawing = False
        if not client.preload.viewers and (
            client.preload.drop_after_draw or not (claim["job"].get("automatic") or client.renewal)
        ):
            client.preload.drop()
        client.claim_ring = None
        # A lost hint falls back to the authenticated job poll.
        with suppress(Exception):
            async with asyncio.timeout(1):
                await client.room.settled()
        if client.preload.viewers or (claim["job"].get("automatic") and not client.presence):
            client.warm()
        elif client.presence:
            client.closed()
    return True


async def claims(
    client: Client, estimate: Estimate, simulate: bool, listener: asyncio.Future[None]
) -> None:
    """One consumer owns both the claim and its job. Notices carry no authority."""
    room = client.room
    due = next_notice = 0.0
    finished = False
    while not listener.done():
        now = monotonic()
        regular = finished or now >= due
        if not regular and not (room.requested.is_set() and now >= next_notice):
            # Drop duplicates, including packets arriving during an empty claim.
            room.requested.clear()
            await room.wait_for_draw(due - now)
            continue
        room.requested.clear()
        if regular:
            due = now + CLAIM_EVERY_S
        else:
            next_notice = now + 1
        # A finished or cancelled job consumes any pending notice with one
        # immediate check. Never run an independent poll alongside a job.
        finished = room.connection is not None and await poll(client, estimate, simulate)


async def run(scene: str, simulate: bool = False) -> None:
    room = Room()
    async with aiohttp.ClientSession(
        headers=scene_headers(), timeout=aiohttp.ClientTimeout(total=20)
    ) as http:
        client = Client(scene, http, room)
        atlas = not simulate and bool(os.getenv("WORLDLABS_API_KEY"))
        early = os.getenv("ORGANIZATIONS") == "true" and os.getenv("DATA_EXPORT") == "true"
        if atlas and early:
            await recover(client)
        try:
            await client.refresh()
        except aiohttp.ClientResponseError as error:
            if early and error.status == 404:
                room.view = None
                await client.preload.close()
                return
            raise
        listener = asyncio.create_task(room.listen(scene))
        client.metric = None if simulate else metric(scene)
        estimate = client.metric or unknown
        try:
            if atlas and not early:
                await recover(client)
            await claims(client, estimate, simulate, listener)
            listener.result()
            raise RuntimeError("Room disconnected")
        finally:
            room.view = None
            room.refresh = None
            client.pixels.shutdown(wait=False, cancel_futures=True)
            await client.cool()
            await client.preload.close()
            listener.cancel()
            for task in client.cleanups:
                task.cancel()
            await asyncio.gather(listener, *client.cleanups, return_exceptions=True)
