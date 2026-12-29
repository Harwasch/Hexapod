"""One claim, one server authorization, at most one adapter call."""

import asyncio
import base64
import importlib
import io
from contextlib import suppress

import aiohttp
import numpy as np
from PIL import Image, ImageDraw

from draw.build import Estimate, build
from draw.contract import TARGET, Adapter, Camera, DrawBundle, DrawError, ErrorCode, Model, Picture
from draw.depth import metric
from draw.frames import TOLERANCE_MS, Evidence, Row, collect, millis
from draw.room import Room
from draw.scene import read_scene
from link import ms, scene_headers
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
        image = Image.fromarray(bundle.guide.rgb if bundle.guide else bundle.photos[0].rgb).resize(
            TARGET
        )
        ImageDraw.Draw(image).text(
            (20, 20), "Simulated", font_size=40, stroke_width=2, stroke_fill="black"
        )
        return Picture(png(np.asarray(image)), *TARGET, 0, 0, "Simulated")


def adapter(name: Model) -> Adapter:
    factories = {"atlas": "Atlas", "worldverse": "WorldVerse"}
    try:
        factory = factories[name]
        instance: Adapter = getattr(importlib.import_module("draw." + name), factory)()
    except (ImportError, AttributeError, KeyError) as error:
        raise DrawError("unavailable", billed=False) from error
    if instance.name != name:
        raise DrawError("unavailable", billed=False)
    return instance


async def unknown(rgb: np.ndarray, camera: Camera) -> tuple[np.ndarray, float]:
    return np.zeros(rgb.shape[:2], np.float32), 1.0


class Client:
    def __init__(self, scene: str, http: aiohttp.ClientSession, room: Room):
        self.scene, self.http, self.room = scene, http, room

    async def post(self, path: str, body: Row) -> Row | None:
        async with self.http.post(self.scene + "/draw" + path, json=body) as r:
            r.raise_for_status()
            return await r.json()

    async def get(self, path: str) -> list[Row]:
        async with self.http.get(self.scene + path) as r:
            r.raise_for_status()
            return await r.json()

    async def preview(self, version: int) -> bytes:
        async with self.http.get(f"{self.scene}/previews/{version}") as r:
            r.raise_for_status()
            return await r.read()

    async def refresh(self) -> list[Row]:
        roster = await self.get("/sensors")
        self.room.roster = {r["id"]: r for r in roster}
        return roster

    async def evidence(self, instant: int, hidden: str | None) -> Evidence:
        # Wait until both sides of the capture interval have had a chance to arrive.
        await asyncio.sleep(max(0, (instant + TOLERANCE_MS - ms()) / 1000))
        roster = await self.refresh()
        ring = self.room.ring
        for sensor in roster:
            sid = sensor["id"]
            cal = sensor["calibration"]
            if not cal:
                ring.calibrate(sid, [])
            elif sid in ring.frames:
                history = [cal]
                if millis(cal["createdAt"]) > min(ring.frames[sid]) and cal["version"] > 1:
                    history = await self.get(f"/sensors/{sid}/calibration")
                ring.calibrate(sid, history)
        return collect(ring, roster, instant, hidden)


class Job:
    def __init__(self, client: Client, claim: Row, estimate: Estimate, simulate: bool = False):
        self.client, self.lease, self.job = client, claim["lease"], claim["job"]
        self.estimate, self.simulate = estimate, simulate
        self.billed = False
        self.cost: float | None = None

    async def send(self, path: str, **body: object) -> Row | None:
        return await self.client.post(
            f"/jobs/{self.job['id']}/" + path, dict(lease=self.lease, **body)
        )

    async def work(self) -> None:
        instant, hidden = self.job["instant"], self.job["hiddenSensorId"]
        evidence = await self.client.evidence(instant, hidden)
        held = evidence.held
        if hidden and not held:
            raise DrawError("no_frame", billed=False)
        extra: Row = {}
        if held:
            extra = {"realPhotoOffsetMs": held.stamp - instant, "calibrationVersion": held.version}
            if held.moving:
                extra["trackedPose"] = held.camera.to_pose7()
        prepared = await self.send("progress", stage="preparing", **extra)
        if not prepared:
            raise DrawError("rejected", billed=False)
        lens = dict(prepared["camera"])
        target = Camera.from_pose7(lens.pop("pose"), **lens)
        real = None
        if held:
            real = base64.b64encode(png(held.rectify(target)[0])).decode()
        model = self.job["model"]
        engine: Adapter = Simulated(model) if self.simulate else adapter(model)
        scans, mesh = await read_scene(
            await self.client.get("/elements"), self.client.preview, hidden
        )
        bundle = await build(
            target,
            instant,
            evidence.live,
            scans,
            evidence.skipped,
            mesh,
            engine.max_photos,
            self.estimate,
        )
        estimate = engine.estimate_usd(bundle)
        if not 0 <= estimate <= self.job["reservedUsd"]:
            raise DrawError("over_limit", billed=False)
        allowed = await self.send(
            "progress",
            stage="drawing",
            estimateUsd=estimate,
            skipped=[{"sensorId": s.sensor_id, "reason": s.reason} for s in bundle.skipped],
        )
        if not allowed or allowed["stage"] != "drawing" or allowed["reservedUsd"] < estimate:
            raise DrawError("rejected", billed=False)
        if ms() >= millis(allowed["deadline"]):
            raise DrawError("timeout", billed=False)
        self.billed = True
        picture = await engine.draw(bundle)
        if picture.cost_usd > allowed["reservedUsd"]:
            raise DrawError("over_limit", billed=True)
        self.cost = picture.cost_usd
        await self.send(
            "finish",
            picture=base64.b64encode(picture.data).decode(),
            realPhoto=real,
            seconds=picture.seconds,
            costUsd=self.cost,
            modelVersion=picture.model_version,
        )

    async def watch(self) -> None:
        while True:
            await asyncio.sleep(5)
            await self.send("heartbeat")

    async def run(self) -> None:
        remaining = (millis(self.job["deadline"]) - ms()) / 1000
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
            if code is not None:
                with suppress(aiohttp.ClientError, TimeoutError):
                    await self.send("fail", errorCode=code, billed=self.billed, costUsd=self.cost)


@scene_job
async def poll(client: Client, estimate: Estimate, simulate: bool) -> None:
    claim = await client.post("/claim", {})
    if claim:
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
                await poll(client, estimate, simulate)
                if listener.done():
                    listener.result()
                    raise RuntimeError("Room disconnected")
                await asyncio.sleep(1)
                await client.refresh()
        finally:
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
