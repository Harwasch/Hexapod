"""Run from tools/live with python -m scripts.prod_smoke <api origin or /api/v1>."""

import argparse
import asyncio
import json
import logging
import os
import re
import signal
import time
from contextlib import AsyncExitStack
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import aiohttp
import cv2
import numpy as np
from livekit import rtc

from link import Publisher, ms, scene_headers
from protocol import Packet
from register.scan import Scan
from sim.__main__ import publish
from sim.lidar import LENS
from sim.places import evidence, walk
from sim.reality import HEIGHT, capture, register_rig
from sim.stream import Substream
from sim.tapo import baseline, scan_frames

Report = dict[str, Any]


def api_root(url: str) -> str:
    parsed = urlsplit(url)
    if (
        not parsed.hostname
        or parsed.username
        or parsed.query
        or parsed.fragment
        or (
            parsed.scheme != "https"
            and not (
                parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
            )
        )
    ):
        raise ValueError("Use HTTPS or local HTTP")
    url = url.rstrip("/")
    return url if url.endswith("/api/v1") else url + "/api/v1"


class Phone(Publisher):
    def __init__(self, scene: str):
        super().__init__(scene, "Scan", True, native_height=540)
        self.intrinsics = LENS.tolist()
        self.sent: dict[tuple[str, int], float] = {}
        self.samples: dict[str, list[float]] = {"pose": [], "mesh": []}

    async def send(self, packet: Packet) -> None:
        if packet.topic in self.samples:
            self.sent[packet.topic, packet.ms] = time.monotonic()
        await super().send(packet)

    def receive(self, data: rtc.DataPacket) -> None:
        if not data.participant or data.participant.identity != "sensor:" + self.sid:
            return
        if data.topic not in ("pose", "mesh"):
            return
        now = time.monotonic()
        packet = Packet.decode(data.data)
        sent = self.sent.pop((packet.topic, packet.ms), None)
        if sent is not None:
            self.samples[packet.topic].append(1000 * (now - sent))

    def latency(self) -> Report:
        if not all(self.samples.values()):
            raise RuntimeError("Missing phone samples")
        return {
            topic: {
                "count": len(values),
                "p50": round(float(np.percentile(values, 50)), 2),
                "p95": round(float(np.percentile(values, 95)), 2),
            }
            for topic, values in self.samples.items()
        }


async def wait_for_geometry(
    http: aiohttp.ClientSession, scene: str, start: float, report: Report
) -> None:
    while True:
        async with http.get(scene + "/elements") as r:
            r.raise_for_status()
            rows = await r.json()
        elapsed = round(time.monotonic() - start, 3)
        for row in rows:
            if (
                row["layer"] == "photo"
                and row["class"] == "spz"
                and row.get("id") != "tile:place"
                and "firstSplatSeconds" not in report
            ):
                async with http.get(scene + "/previews/" + str(row["version"])) as r:
                    r.raise_for_status()
                    if not await r.read():
                        raise ValueError("Empty splat")
                report["firstSplatSeconds"] = elapsed
            if row["layer"] == "agent/shell":
                report.setdefault("firstShellSeconds", elapsed)
        if "firstShellSeconds" in report and "firstSplatSeconds" in report:
            return
        await asyncio.sleep(0.5)


async def scan(
    http: aiohttp.ClientSession, scene: str, viewer: rtc.Room, seconds: int, report: Report
) -> None:
    phone = Phone(scene)
    viewer.on("data_received", phone.receive)
    try:
        await phone.connect("Simulated iPhone", "phone", report["phone"])
        start = time.monotonic()
        async with asyncio.TaskGroup() as group:
            stream = group.create_task(publish(phone, []))
            tiles = group.create_task(wait_for_geometry(http, scene, start, report))
            await asyncio.sleep(seconds)
            stream.cancel()
            await tiles
        report["latencyMs"] = phone.latency()
    finally:
        viewer.off("data_received", phone.receive)
        await phone.room.disconnect()


async def observe(
    http: aiohttp.ClientSession, scene: str, viewer: rtc.Room, report: Report
) -> None:
    # Same measured, noisy sweep and compressed fixed-camera bursts as sim.demo.
    source = await asyncio.to_thread(baseline)
    sweep = await asyncio.to_thread(scan_frames, source)
    estimates, checks = await asyncio.to_thread(register_rig, source, Scan(sweep))
    registration: list[Report] = []
    report["registration"] = registration
    seen = set()

    def receive(data: rtc.DataPacket) -> None:
        if data.topic == "pose" and data.participant:
            seen.add(data.participant.identity)

    async with AsyncExitStack() as stack:
        viewer.on("data_received", receive)
        stack.callback(viewer.off, "data_received", receive)
        cameras = []
        for i, side in enumerate(("West", "East")):
            camera = Publisher(scene, "Watch", True, native_height=HEIGHT)
            stack.push_async_callback(camera.room.disconnect)
            await camera.connect("Simulated Tapo " + side, "tapo")
            async with http.put(
                scene + "/sensors/" + camera.sid + "/calibration", json=checks[i]
            ) as r:
                r.raise_for_status()
                result = await r.json()
            registration.append(
                {"mount": side, **{k: result[k] for k in ("registration", "inliers", "residualPx")}}
            )
            if result["registration"] != "registered":
                raise ValueError("Mount lost")
            cameras.append(camera)
        streams = [Substream(HEIGHT * 16 // 9, HEIGHT) for _ in cameras]
        sensors = [c.sid for c in cameras]
        # The third view is the fixture's parked phone. Publish only the two mounts.
        for i in range(25):
            stamp = ms()
            frames = capture(i / 5, stamp, [*sensors, "parked"], streams, estimates)
            for cam, frame in zip(cameras, frames[:2], strict=True):
                await cam.update()
                await cam.send(Packet("pose", stamp, frame.camera.pose))
                await cam.frame(frame.rgb, stamp)
            await asyncio.sleep(0.2)
        if not all("sensor:" + sid in seen for sid in sensors):
            raise RuntimeError("Missing Tapo packets")


async def cleanup(http: aiohttp.ClientSession, scene: str) -> None:
    for attempt in range(3):
        try:
            async with http.delete(scene) as r:
                if r.status != 404:
                    r.raise_for_status()
            async with http.get(scene) as r:
                if r.status == 404:
                    return
        except (aiohttp.ClientError, TimeoutError):
            if attempt == 2:
                raise
        await asyncio.sleep(1)
    raise RuntimeError("Scene still present")


async def create(
    http: aiohttp.ClientSession,
    root: str,
    scan_id: str,
    report: Report,
    hints: Report | None = None,
) -> str:
    try:
        async with http.post(
            root + ("/phone" if hints else ""),
            json={"name": "Simulated production smoke", "scanId": scan_id, **(hints or {})},
        ) as r:
            r.raise_for_status()
            data = await r.json()
            if hints:
                report["phone"] = str(UUID(data["identity"].removeprefix("sensor:")))
                return str(UUID(data["sceneId"]))
            return str(UUID(data["id"]))
    except (TimeoutError, aiohttp.ClientError, ValueError, KeyError, asyncio.CancelledError) as exc:
        if isinstance(exc, aiohttp.ClientResponseError) and 400 <= exc.status < 500:
            raise
        # The transaction may have committed even if the connection dropped.
        async with http.get(root) as r:
            r.raise_for_status()
            rows = await r.json()
        for row in rows:
            if row.get("scanId") == scan_id:
                sid = str(UUID(row["id"]))
                report.update(scene=sid, deleted=False)
                await cleanup(http, root + "/" + sid)
                report["deleted"] = True
                break
        raise


async def revisit(
    http: aiohttp.ClientSession,
    root: str,
    scene: str,
    location: Report,
    frames: list[dict],
    report: Report,
) -> None:
    scan_id = str(uuid4())
    provisional = await create(
        http,
        root,
        scan_id,
        {},
        {"location": location, "provisional": True, "simulated": True, "keyframes": frames[:1]},
    )
    try:
        url = root + "/phone/" + scan_id
        async with http.post(url + "/match", json={"keyframes": frames}) as r:
            r.raise_for_status()
            grant = await r.json()
        if grant["result"] != "matched" or root + "/" + grant["sceneId"] != scene:
            raise RuntimeError("Revisit missed")
        async with http.post(url + "/stop", json={}) as r:
            r.raise_for_status()
        async with http.get(scene + "/snapshot") as r:
            r.raise_for_status()
            scans = (await r.json())["scans"]
        if {row["id"] for row in scans} != {report["scanId"], scan_id}:
            raise RuntimeError("Missing scan history")
        report["revisit"] = True
    finally:
        await cleanup(http, root + "/" + provisional)


async def run(
    base: str, seconds: int, join_only: bool, report: Report, expected_room: str | None = None
) -> None:
    root = api_root(base) + "/scenes"
    scan_id = str(uuid4())
    async with aiohttp.ClientSession(
        headers=scene_headers(), timeout=aiohttp.ClientTimeout(total=15)
    ) as http:
        report["scanId"] = scan_id
        # Simulated hints only. Force the initial place to be fresh so
        # cleanup can never target a previously registered place.
        location = {"latitude": 0, "longitude": 0}
        hints = None
        if not join_only:
            mesh = await asyncio.to_thread(baseline)
            reference, _ = await asyncio.to_thread(walk, mesh, None, 83)
            frames, _ = await asyncio.to_thread(walk, mesh, -0.84, 109)
            hints = {
                "location": location,
                "simulated": True,
                "choice": "new",
                "keyframes": evidence(reference),
            }
        scene_id = await create(http, root, scan_id, report, hints)
        scene = root + "/" + scene_id
        report.update(scene=scene_id, deleted=False)
        try:
            async with asyncio.timeout(seconds + 90), AsyncExitStack() as stack:
                async with http.post(scene + "/token", json={"role": "viewer"}) as r:
                    r.raise_for_status()
                    grant = await r.json()
                if expected_room and grant["url"].rstrip("/") != expected_room.rstrip("/"):
                    raise ValueError("Wrong room endpoint")
                viewer = rtc.Room()
                stack.push_async_callback(viewer.disconnect)
                await viewer.connect(
                    grant["url"], grant["token"], options=rtc.RoomOptions(auto_subscribe=False)
                )
                report["joined"] = True
                if join_only:
                    return
                report["scanSeconds"] = seconds
                await scan(http, scene, viewer, seconds, report)
                async with http.post(root + "/phone/" + scan_id + "/stop", json={}) as r:
                    r.raise_for_status()
                    if not (await r.json())["stoppedAt"]:
                        raise RuntimeError("Scan still active")
                await revisit(http, root, scene, location, evidence(frames), report)
                await observe(http, scene, viewer, report)
                async with http.get(scene + "/elements") as r:
                    r.raise_for_status()
                    tile = next((e for e in await r.json() if e["id"] == "tile:place"), None)
                    if (
                        not tile
                        or len(
                            {
                                ref.split(":")[1]
                                for ref in tile["evidenceRefs"]
                                if ref.startswith("kf:")
                            }
                        )
                        != 2
                    ):
                        raise RuntimeError("Missing multi-scan tile")
                    report["fused"] = True
        finally:
            await cleanup(http, scene)
            report["deleted"] = True


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--seconds", type=int, default=25)
    parser.add_argument("--join-only", action="store_true")
    parser.add_argument("--expected-room", help="Require this signaling URL in the API grant")
    args = parser.parse_args()
    if not os.getenv("API_WRITE_TOKEN") or args.seconds <= 0:
        parser.error("API_WRITE_TOKEN and positive duration required")
    task = asyncio.current_task()
    if task:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    report: Report = {"label": "Simulated", "ok": False}
    try:
        await run(args.base, args.seconds, args.join_only, report, args.expected_room)
        report["ok"] = True
    except (Exception, asyncio.CancelledError) as exc:  # noqa: BLE001 - redact all SDK errors at CLI boundary
        # Never print JWTs, bearer headers, ICE credentials or exception bodies.
        report["error"] = type(exc).__name__
        if isinstance(exc, aiohttp.ClientResponseError):
            # Status and route shape only: ids are replaced and the query dropped.
            route = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "{id}", exc.request_info.url.path)
            report["failed"] = f"{exc.request_info.method} {route} {exc.status}"
    print(json.dumps(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    cv2.setNumThreads(1)
    logging.disable(logging.CRITICAL)
    raise SystemExit(asyncio.run(main()))
