"""Run from tools/live with python -m scripts.prod_smoke <api origin or /api/v1>.

Scan-start metrics (seconds): `viewerJoinedSeconds` and `roomJoinedSeconds` from the
first request to the viewer's and the phone's room join; `firstLiveElementSeconds`,
`firstSplatSeconds` and `firstShellSeconds` from the phone's join to the first worker
delta a viewer receives, the first splat tile and the first agent shell.

`--cold` measures the first scan after the app opens with everything idle-stopped: it
stops the room and services machines with flyctl (FLY_API_TOKEN, never printed) and
waits until they are stopped, then does what the app does on foreground (POST
/live/wake) and starts the scan `--scan-after` seconds later (default 0, the worst
case). `wake` reports what the wake answered and when both were first seen up.
"""

import argparse
import asyncio
import json
import logging
import os
import re
import signal
import subprocess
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
#: The idle-stopped Fly apps, in the order the app's wake starts them.
LIVE_APPS = ("hex-scene-room", "hex-scene-services")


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


class FirstLive:
    """When a viewer first receives a worker's committed delta (the `state` topic)."""

    def __init__(self) -> None:
        self.start: float | None = None
        self.seconds: float | None = None

    def receive(self, data: rtc.DataPacket) -> None:
        if self.start is None or self.seconds is not None or data.topic != "state":
            return
        if data.participant and data.participant.identity.startswith("worker:"):
            self.seconds = round(time.monotonic() - self.start, 3)


async def scan(
    http: aiohttp.ClientSession,
    scene: str,
    viewer: rtc.Room,
    seconds: int,
    report: Report,
    began: float | None = None,
) -> None:
    phone = Phone(scene)
    first = FirstLive()
    viewer.on("data_received", phone.receive)
    viewer.on("data_received", first.receive)
    try:
        await phone.connect("Simulated iPhone", "phone", report["phone"])
        start = time.monotonic()
        first.start = start
        if began is not None:
            report["roomJoinedSeconds"] = round(start - began, 3)
        async with asyncio.TaskGroup() as group:
            stream = group.create_task(publish(phone, []))
            tiles = group.create_task(wait_for_geometry(http, scene, start, report))
            await asyncio.sleep(seconds)
            stream.cancel()
            await tiles
        report["latencyMs"] = phone.latency()
        if first.seconds is not None:
            report["firstLiveElementSeconds"] = first.seconds
    finally:
        viewer.off("data_received", phone.receive)
        viewer.off("data_received", first.receive)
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


def flyctl(*args: str) -> str:
    # Never the output on failure: it may quote the request.
    result = subprocess.run(
        ["flyctl", *args], check=False, capture_output=True, text=True, timeout=120
    )
    if result.returncode:
        raise RuntimeError(f"flyctl {args[0]} {args[1]} failed")
    return result.stdout


def machine_states(app: str, run: Any = flyctl) -> dict[str, str]:
    rows = json.loads(run("machines", "list", "--app", app, "--json") or "[]") or []
    return {
        str(row.get("id") or row.get("ID")): str(row.get("state") or row.get("State"))
        for row in rows
        if (row.get("state") or row.get("State")) not in ("destroyed", "destroying")
    }


async def stop_live(
    report: Report, run: Any = flyctl, timeout: float = 180, poll: float = 2
) -> None:
    """Stop every live machine and wait until all are stopped: the idle state."""
    began = time.monotonic()
    for app in LIVE_APPS:
        for machine, state in (await asyncio.to_thread(machine_states, app, run)).items():
            if state not in ("stopped", "suspended"):
                await asyncio.to_thread(run, "machine", "stop", machine, "--app", app)
    while True:
        states = [
            state
            for app in LIVE_APPS
            for state in (await asyncio.to_thread(machine_states, app, run)).values()
        ]
        if states and all(state in ("stopped", "suspended") for state in states):
            break
        if time.monotonic() - began > timeout:
            raise TimeoutError("Live machines did not stop")
        await asyncio.sleep(poll)
    report["coldStoppedSeconds"] = round(time.monotonic() - began, 3)


async def wake(http: aiohttp.ClientSession, api: str, report: Report, poll: float = 1) -> None:
    """The app's foreground wake, then poll until both are up (cancelled with the scan)."""
    began = time.monotonic()
    result: Report = {}
    report["wake"] = result
    while True:
        async with http.post(api + "/live/wake") as r:
            r.raise_for_status()
            state = await r.json()
        result.setdefault("first", state)
        if state["room"] in ("up", "unmanaged") and state["services"] in ("up", "unmanaged"):
            result["upSeconds"] = round(time.monotonic() - began, 3)
            return
        await asyncio.sleep(poll)


async def run(
    base: str,
    seconds: int,
    join_only: bool,
    report: Report,
    expected_room: str | None = None,
    cold: bool = False,
    scan_after: float = 0,
) -> None:
    root = api_root(base) + "/scenes"
    scan_id = str(uuid4())
    if cold:
        report["cold"] = True
        await stop_live(report)
    async with (
        aiohttp.ClientSession(
            headers=scene_headers(), timeout=aiohttp.ClientTimeout(total=15)
        ) as http,
        AsyncExitStack() as waking,
    ):
        began = time.monotonic()
        if cold:
            # Polled beside the scan, as the phone's foreground wake runs beside the user.
            task = asyncio.ensure_future(wake(http, api_root(base), report))
            waking.callback(task.cancel)
            await asyncio.sleep(scan_after)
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
                report["viewerJoinedSeconds"] = round(time.monotonic() - began, 3)
                if join_only:
                    return
                report["scanSeconds"] = seconds
                await scan(http, scene, viewer, seconds, report, began)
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
    parser.add_argument(
        "--cold", action="store_true", help="Stop the live machines first (needs FLY_API_TOKEN)"
    )
    parser.add_argument("--scan-after", type=float, default=0, help="Seconds from wake to scan")
    args = parser.parse_args()
    if not os.getenv("API_WRITE_TOKEN") or args.seconds <= 0:
        parser.error("API_WRITE_TOKEN and positive duration required")
    if args.cold and not os.getenv("FLY_API_TOKEN"):
        parser.error("--cold needs FLY_API_TOKEN")
    if args.scan_after < 0:
        parser.error("--scan-after must not be negative")
    task = asyncio.current_task()
    if task:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    report: Report = {"label": "Simulated", "ok": False}
    try:
        await run(
            args.base,
            args.seconds,
            args.join_only,
            report,
            args.expected_room,
            cold=args.cold,
            scan_after=args.scan_after,
        )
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
