"""One claim, one server authorization, at most one adapter call."""

import asyncio
import base64
import contextlib
import io
from contextlib import suppress
from datetime import datetime
from typing import Any

import aiohttp
import numpy as np
from PIL import Image, ImageDraw

from draw.atlas import Atlas
from draw.build import Estimate, build, live_inputs, windows
from draw.contract import TARGET, Adapter, Camera, DrawBundle, DrawError, ErrorCode, Model, Picture
from draw.depth import metric
from draw.frames import TOLERANCE_MS, Evidence, Frame, Ring, Row, collect, millis
from draw.room import Room
from draw.scene import SceneCache, original_jpeg, placed_rows, read_scene, scene_rows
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


async def unknown(rgb: np.ndarray, camera: Camera) -> tuple[np.ndarray, float]:
    return np.zeros(rgb.shape[:2], np.float32), 1.0


class Client:
    def __init__(self, scene: str, http: aiohttp.ClientSession, room: Room):
        self.scene, self.http, self.room = scene, http, room
        self.scan_cache = SceneCache()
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

    async def evidence(self, instant: int, hidden: str | None) -> Evidence:
        self.room.until = instant + TOLERANCE_MS
        ring = self.room.ring
        try:
            await self.room.boost()
            await asyncio.sleep(max(0, (self.room.until - ms()) / 1000))
        finally:
            self.room.until = 0
            self.room.ring = Ring()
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
        return collect(ring, roster, instant, hidden)


class Job:
    def __init__(self, client: Client, claim: Row, estimate: Estimate, simulate: bool = False):
        self.client, self.lease, self.job = client, claim["lease"], claim["job"]
        self.estimate, self.simulate = estimate, simulate
        self.steps = Steps(self.report)
        self.reporting = True
        self.report_lock = asyncio.Lock()
        self.billed = False
        self.cost: float | None = None

    async def send(self, path: str, **body: object) -> Row | None:
        return await self.client.post(
            f"/jobs/{self.job['id']}/" + path, dict(lease=self.lease, **body)
        )

    @scene_job
    async def cleanup(self, engine: Atlas) -> None:
        await engine.retry_cleanup()
        with suppress(aiohttp.ClientError, OSError, ValueError):
            await self.send("progress", stage="cleanup", unconfirmedAssets=engine.leftover)

    async def report(self, name: str | None, seconds: dict[str, float]) -> None:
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
        self, instant: int, hidden: str | None
    ) -> tuple[Evidence, Camera, str | None]:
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
        prepared = await self.send("progress", stage="preparing", **extra)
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
        metadata: asyncio.Future[list[Row]] = asyncio.get_running_loop().create_future()

        async def read() -> tuple[list[Frame], Mesh | None, set[str]]:
            async with step("read_scan"):
                rows = placed_rows(await self.client.get("/snapshot"))
                metadata.set_result(rows)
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
                    evidence, target, real = await self.capture(instant, hidden)
                    views = windows(evidence.live)

                def classify(selected: set[str]) -> bool:
                    simulated = selected <= evidence.simulated_sensors
                    if isinstance(engine, Atlas):
                        engine.check_inputs(simulated)
                    return simulated

                early = None
                if views and len(views) <= min(8, (engine.max_photos + 1) // 2):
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
                                [(i, f, c) for i, (f, c) in enumerate(views)], self.estimate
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
                    engine.max_photos,
                    self.estimate,
                    strict_scans=engine.name == "atlas",
                    early=early,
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
            allowed = await self.send(
                "progress",
                stage="drawing",
                estimateUsd=estimate,
                sourceSensorIds=sorted(sources),
                skipped=[{"sensorId": s.sensor_id, "reason": s.reason} for s in bundle.skipped],
            )
            if not allowed or allowed["stage"] != "drawing" or allowed["reservedUsd"] < estimate:
                raise DrawError("rejected", billed=False)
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
            finally:
                if isinstance(engine, Atlas) and engine.leftover:
                    task = asyncio.ensure_future(self.cleanup(engine))
                    self.client.cleanups.add(task)
                    task.add_done_callback(self.client.cleanups.discard)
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
            if isinstance(engine, Atlas) and engine.leftover:
                result["unconfirmedAssets"] = engine.leftover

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
        while True:
            await asyncio.sleep(5)
            await self.report(self.steps.current, self.steps.seconds)

    async def run(self) -> None:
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
async def poll(client: Client, estimate: Estimate, simulate: bool) -> None:
    claim = await client.post("/claim", {})
    if claim:
        # Who is in the room now. The capture starts right after this.
        with contextlib.suppress(aiohttp.ClientError, TimeoutError):
            # The last roster will do. A lost claim would leave the owner waiting.
            await client.refresh()
        await Job(client, claim, estimate, simulate).run()


async def run(scene: str, simulate: bool = False) -> None:
    room = Room()
    async with aiohttp.ClientSession(
        headers=scene_headers(), timeout=aiohttp.ClientTimeout(total=20)
    ) as http:
        client = Client(scene, http, room)
        await client.refresh()
        listener = asyncio.create_task(room.listen(scene))
        estimate = unknown if simulate else metric(scene)
        try:
            while True:
                if room.connection:
                    await poll(client, estimate, simulate)
                if listener.done():
                    listener.result()
                    raise RuntimeError("Room disconnected")
                await asyncio.sleep(CLAIM_EVERY_S)
        finally:
            listener.cancel()
            for task in client.cleanups:
                task.cancel()
            await asyncio.gather(listener, *client.cleanups, return_exceptions=True)
