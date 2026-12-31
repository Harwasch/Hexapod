"""Local-only destructive integration test on an isolated, migrated test database."""

import asyncio
import base64
import hashlib
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import aiohttp
import av
import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from buildup.geometry import Frame
from change.__main__ import run as observe
from hub.bridge import authorize
from hub.bridge import run as bridge
from link import Publisher, ms
from register.solve import errors
from register.verify import verify
from register.worker import Placement
from scripts.stack import API, BIN, PY, ROOT, port
from sim.markers import picture
from sim.room import look
from sim.tapo import SIZE, baseline, camera_view, scan_frames

RELAY = ROOT / "apps/worldops-bridge"
LOGIC = RELAY / "tests/bin/Release/net10.0/Logic.dll"
HOST = "127.0.0.1"


async def until(label: str, ready: Callable[[], bool], timeout: float = 30) -> None:
    try:
        async with asyncio.timeout(timeout):
            while not ready():
                await asyncio.sleep(0.1)
    except TimeoutError:
        raise TimeoutError(label) from None


async def ready(port_number: int, proc: subprocess.Popen) -> None:
    async with asyncio.timeout(15):
        while proc.poll() is None:
            try:
                _, writer = await asyncio.open_connection(HOST, port_number)
                writer.close()
                await writer.wait_closed()
                return
            except OSError:
                await asyncio.sleep(0.1)
        raise RuntimeError("Local test service exited")


async def camera(url: str, rgb: np.ndarray, started: asyncio.Event | None = None) -> None:
    with av.open(url, "w", format="rtsp", options={"rtsp_transport": "tcp"}, timeout=3) as output:
        stream = output.add_stream("libx264", rate=8)
        stream.cctx.width, stream.cctx.height = SIZE
        stream.cctx.pix_fmt = "yuv420p"
        stream.cctx.options = {"tune": "zerolatency", "preset": "veryfast", "g": "8", "crf": "17"}
        stream.cctx.thread_count = 1
        while True:
            for packet in stream.encode(av.VideoFrame.from_ndarray(rgb, format="rgb24")):
                output.mux(packet)
                if started:
                    started.set()
                    started = None
            await asyncio.sleep(0.125)


def stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.kill()
        process.wait(timeout=5)


async def exercise(stack: ExitStack, log: Any, private: list[str], report: list[str]) -> None:
    cv2.setNumThreads(1)
    operator, key, secret, user, password = private
    service = secrets.token_urlsafe(32)
    private.append(service)
    # The change worker reads API_WRITE_TOKEN in its own process. Give it
    # only the live machine credential, separate from the owner's client.
    os.environ["API_WRITE_TOKEN"] = service
    db = os.environ["TEST_DATABASE_URL"]
    if not db.startswith("postgresql+psycopg://postgres@127.0.0.1:55441/twin_live_dev_bridge"):
        raise ValueError("Dedicated local bridge database required")
    # Refuse to run over a real installation. Never clean up occupied ports.
    with ExitStack() as sockets:
        for number in (1984, 8554, 11984, 18554):
            probe = sockets.enter_context(socket.socket())
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind((HOST, number))
            probe.listen()
    http, ws, tcp = {port() for _ in range(3)}
    root = f"http://{HOST}:{http}/api/v1"
    room = (
        ROOT / "infra/livekit/local.yaml"
    ).read_text() + f"  tcp_port: {tcp}\n  udp_port: {port(socket.SOCK_DGRAM)}\nport: {ws}\n"

    def start(command: list, **kw: Any) -> subprocess.Popen:
        proc = subprocess.Popen(command, stdout=log, stderr=log, **kw)
        stack.callback(stop, proc)
        return proc

    def start_room() -> subprocess.Popen:
        return start(
            [BIN / "livekit-server"],
            env=dict(os.environ, LIVEKIT_CONFIG=room, LIVEKIT_KEYS=f"{key}: {secret}"),
        )

    start(
        [PY, "-m", "uvicorn", "app.main:app", "--host", HOST, "--port", str(http)],
        cwd=API,
        env=dict(
            os.environ,
            DATABASE_URL=db,
            API_WRITE_TOKEN=operator,
            API_SERVICE_KEYS="live=" + hashlib.sha256(service.encode()).hexdigest(),
            BROWSER_CAMERA="off",
            SCAN_LOCKDOWN="full",
            LIVEKIT_URL=f"ws://{HOST}:{ws}",
            LIVEKIT_API_KEY=key,
            LIVEKIT_API_SECRET=secret,
        ),
    )
    scene = baseline()
    poses = [np.array(look((x, 2.22, 2.42))) for x in [2.9, -1.8, 1.25]]
    models = [(260, 0.0), (680, 0.0), (410, -0.13)]
    images = [camera_view(scene, p, f, d, False) for p, (f, d) in zip(poses, models, strict=True)]
    scan = scan_frames(scene)
    async with aiohttp.ClientSession(headers={"Authorization": "Bearer " + operator}) as client:

        async def request(endpoint: str, data: dict | None = None, method: str = "POST") -> Any:
            async with client.request(
                method, endpoint, json=data, timeout=aiohttp.ClientTimeout(total=10)
            ) as response:
                response.raise_for_status()
                return await response.json() if response.status != 204 else None

        async with asyncio.timeout(30):
            while True:
                try:
                    await request(root + "/health/live", method="GET")
                    break
                except aiohttp.ClientError:
                    await asyncio.sleep(0.2)
        path = (
            root
            + "/scenes/"
            + (await request(root + "/scenes", {"name": "Simulated bridge"}))["id"]
        )
        phone = (
            await request(
                path + "/sensors", {"name": "Simulated scan", "kind": "phone", "simulated": True}
            )
        )["id"]

        async def upload(frame: Frame) -> None:
            element = {
                "id": frame.id,
                "class": "keyframe",
                "layer": "photo",
                "pose": frame.pose.tolist(),
                "bounds": [0] * 6,
                "provenance": "observed",
                "evidenceRefs": [frame.sensor],
            }
            await request(
                path + "/versions",
                {
                    "op": "upsert",
                    "element": element,
                    "expectedVersion": 0,
                    "previewBase64": base64.b64encode(frame.patch()).decode(),
                },
            )

        for frame in scan:
            frame.sensor = phone
            await upload(frame)
        other = (
            root + "/scenes/" + (await request(root + "/scenes", {"name": "Simulated other"}))["id"]
        )
        async with client.post(
            f"{path.replace('/scenes/', '/places/')}/browser-camera",
            json={"device": secrets.token_urlsafe(20)},
        ) as off:
            assert off.status == 404
        # Simulate the optional device client over HTTP. The installed Windows
        # app below has only paste-code pairing and must work independently.
        for action in ("deny", "expire", "approve"):
            async with (
                aiohttp.ClientSession() as pc,
                pc.post(root + "/tapo/device", json={"computer": "Simulated"}) as opened,
            ):
                opened.raise_for_status()
                invitation = await opened.json()
            ticket, poll = invitation["requestId"], invitation["poll"]
            private.extend((ticket, poll))
            preview = await request(root + "/tapo/preview", {"requestId": ticket})
            assert preview["word"] == invitation["word"] and preview["computer"] == "Simulated"
            assert preview["ageSeconds"] >= 0 and not preview["differentNetwork"]
            decision = {
                "requestId": ticket,
                "approve": action != "deny",
                "wordMatches": action != "deny",
            }
            if action == "expire":
                # Advance only this request in the isolated database.
                expire = await asyncio.create_subprocess_exec(
                    PY,
                    "-c",
                    """
import hashlib,os,psycopg,sys
with psycopg.connect(os.environ["TEST_DATABASE_URL"].replace("+psycopg","")) as db:
    db.execute("UPDATE place_pairings SET expires_at=now() WHERE request_hash=%s",
               (hashlib.sha256(sys.stdin.buffer.read()).hexdigest(),))
""",
                    stdin=subprocess.PIPE,
                )
                await expire.communicate(ticket.encode())
                assert expire.returncode == 0
            async with client.post(other + "/tapo/device", json=decision) as response:
                assert response.status == (410 if action == "expire" else 204)
            for target in (other, path):
                async with client.post(
                    target + "/tapo/device", json=dict(decision, approve=True, wordMatches=True)
                ) as replay:
                    assert replay.status == 410
            auth = {"Authorization": "Bearer " + poll}
            async with client.post(root + "/tapo/poll", headers=auth) as response:
                response.raise_for_status()
                result = await response.json()
            assert (
                result["state"]
                == {"approve": "approved", "expire": "expired", "deny": "denied"}[action]
            )
            if action == "approve":
                private.append(result["token"])
                assert len(result["token"]) == 43
                await request(other + "/tapo", method="DELETE")
            else:
                assert result["token"] is None
        await request(other, method="DELETE")
        report.append("PASS device approval, matching word, deny, expire, wrong place, replay")
        # Drive f8edf5a7e's actual Bridge.Pair against the new API. All video,
        # registration, recovery and revocation below use this credential.
        code = (await request(path + "/tapo"))["code"]
        private.append(code)
        fd, write = os.pipe()
        with os.fdopen(fd, "rb") as channel:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "dotnet",
                    LOGIC,
                    root + "/tapo/exchange",
                    stdin=subprocess.PIPE,
                    pass_fds=(write,),
                    env=dict(os.environ, TEST_PIPE=str(write)),
                    stdout=log,
                    stderr=log,
                )
                await proc.communicate((code + "\n").encode())
                assert proc.returncode == 0
            finally:
                os.close(write)
            token = channel.readline().decode().strip()
        assert len(token) == 43
        private.append(token)
        async with aiohttp.ClientSession(headers={"Authorization": "Bearer " + token}) as pc:
            async with pc.get(root + "/tapo/status") as status:
                assert status.status == 200 and (await status.json())["paired"]
            await authorize(pc, root + "/tapo", "lease")
            before = await authorize(pc, root + "/tapo", "publish")
            renewed = await authorize(pc, root + "/tapo", "publish")
            assert len(before) == len(renewed) == 3
            for previous_grant, new in zip(before, renewed, strict=True):
                assert (
                    previous_grant["identity"] == new["identity"]
                    and previous_grant["token"] != new["token"]
                )
                private.extend((previous_grant["token"], new["token"]))
        report.append(
            "PASS installed C# exchange, PC status, lease and grant refresh with browser cameras disabled"
        )
        roster = await request(path + "/sensors", method="GET")
        ids = [s["id"] for s in roster if s.get("bridge")]
        assert len(ids) == 3
        # A separate process with the imported aliases and exact listeners.
        # Synthetic pushes stand in for its private stream1 camera URLs.
        binary = Path(os.environ["T"]) / "go2rtc"
        config = (ROOT / "apps/tapo-relay/relay.yaml").read_text()
        local = f"rtsp://{HOST}:8554/"
        legacy_env = {}
        for i in range(3):
            config += f"  fake{i}: []\n"
            legacy_env[f"TAPO_RELAY_CAMERA_0{i + 1}"] = (
                f"rtsp://{user}:{password}@{HOST}:8554/fake{i}#media=video"
            )
        config_path = Path(stack.enter_context(tempfile.TemporaryDirectory())) / "relay.yaml"
        config_path.write_text(config)
        old = start([binary, "-c", config_path], env=legacy_env)
        await ready(8554, old)
        await ready(1984, old)
        old_stat = config_path.stat()
        fragments = 0

        async def reality_view() -> None:
            # One uninterrupted MSE player socket, with no reconnect path.
            nonlocal fragments
            async with (
                aiohttp.ClientSession() as viewer,
                viewer.ws_connect(f"http://{HOST}:1984/api/ws?src=view-02") as connection,
            ):
                await connection.send_json({"type": "mse", "value": "avc1.640029"})
                async for msg in connection:
                    if msg.type == aiohttp.WSMsgType.BINARY and b"moof" in msg.data:
                        fragments += 1

        async def still_playing() -> None:
            before = fragments
            await until("legacy viewer", lambda: fragments >= before + 3, 12)
            assert old.poll() is None and not player.done()
            assert (
                config_path.read_text() == config
                and config_path.stat().st_mtime_ns == old_stat.st_mtime_ns
            )

        latest: dict[str, float] = {}
        arrival: dict[str, float] = {}
        fresh = asyncio.Event()
        original = Placement.offer
        publisher_frame = Publisher.frame
        mismatches: set[tuple[str, int, int]] = set()

        def thumbnail(rgb: np.ndarray) -> np.ndarray:
            return cv2.resize(rgb, (64, 36), interpolation=cv2.INTER_AREA).astype(np.float32)

        views = [thumbnail(src) for src in images]

        def check_source(stage: str, sid: str, rgb: np.ndarray) -> None:
            if sid not in ids or rgb.std() <= 10:
                return
            frame = thumbnail(rgb)
            distances = [np.mean(np.abs(frame - view)) for view in views]
            best = int(np.argmin(distances)) % len(ids)
            if ids[best] != sid:
                mismatches.add((stage, ids.index(sid), best))

        async def publish(self: Publisher, rgb: np.ndarray, stamp: int) -> None:
            check_source("rtsp", self.sid, rgb)
            await publisher_frame(self, rgb, stamp)

        Publisher.frame = publish  # type: ignore[method-assign]

        def offer(self: Placement, sid: str, rgb: np.ndarray, now: int) -> None:
            check_source("room", sid, rgb)
            if sid in ids and rgb.std() > 10:
                latest[sid] = time.monotonic()
                arrival.setdefault(sid, latest[sid])
                if sid == ids[0] and rgb[:20, :30, 0].mean() > 220 and rgb[:20, :30, 1].mean() < 30:
                    fresh.set()
            original(self, sid, rgb, now)

        Placement.offer = offer  # type: ignore[method-assign]

        def streaming() -> bool:
            return all(time.monotonic() - latest.get(sid, 0) < 2 for sid in ids)

        tasks: list[asyncio.Task] = []

        def launch(job: Any) -> asyncio.Task:
            task = asyncio.create_task(job)
            tasks.append(task)
            return task

        feeding = asyncio.Event()
        launch(camera(local + "fake1", images[1], feeding))
        launch(camera(local + "fake2", images[2]))
        try:
            await asyncio.wait_for(feeding.wait(), 10)
            player = launch(reality_view())
            await still_playing()
            # With view-01 refused, C# checks view-02, detects occupied bridge
            # ports and disposes just its own go2rtc. Reuse its exact sources.
            check = await asyncio.create_subprocess_exec(
                "dotnet",
                LOGIC,
                "--side-by-side",
                binary,
                RELAY / "relay.yaml",
                stdout=subprocess.PIPE,
                stderr=log,
            )
            output, _ = await check.communicate()
            assert check.returncode == 0
            await still_playing()
            report.append("PASS C# refusal, busy ports and child shutdown during legacy playback")
            relay = start([binary, "-c", RELAY / "relay.yaml"], env=json.loads(output))
            await ready(18554, relay)
            await ready(11984, relay)
            server = start_room()
            await ready(ws, server)

            async def calibration(sid: str, previous: int = 0, state: str = "registered") -> dict:
                async with asyncio.timeout(60):
                    while True:
                        value = (await request(path + "/sensors/" + sid, method="GET"))[
                            "calibration"
                        ]
                        if (
                            value
                            and value["version"] > previous
                            and value["registration"] == state
                            and (sid not in ids or "/fused" in value["method"])
                        ):
                            return value
                        await asyncio.sleep(0.25)

            async def check_rig(versions: list[int], condition: str) -> list[int]:
                result = []
                for sid, pose, model, version in zip(ids, poses, models, versions, strict=True):
                    cal = await calibration(sid, version)
                    cm, deg = errors(np.array(cal["pose"]), pose)
                    report.append(
                        f"{condition} {model} {cm:.3f} cm {deg:.3f} deg score {cal['quality']:.3f}"
                    )
                    assert cal["quality"] > 0 and cm <= 2 and deg <= 0.5
                    result.append(cal["version"])
                return result

            started = time.monotonic()
            first = launch(camera(local + "fake0", images[0]))
            worker = launch(observe(path))
            hub = launch(bridge(token, root + "/tapo"))
            await until("first video", streaming)
            versions = await check_rig([0] * 3, "day")
            elapsed = time.monotonic() - started
            joined = time.monotonic() - min(arrival.values())
            report.append(
                f"all 30-frame fits {joined:.3f} s after first frame ({elapsed:.3f} s from startup)"
            )
            assert elapsed < 60
            await still_playing()
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
            await until("camera offline", lambda: time.monotonic() - latest[ids[0]] > 3.5)
            assert time.monotonic() - latest[ids[1]] < 2
            # Change the imagery in place. A stale pre-drop decode cannot satisfy return.
            images[0][:30, :50] = [255, 0, 0]
            start_time = time.monotonic()
            launch(camera(local + "fake0", images[0]))
            await until("camera restart", lambda: streaming() and fresh.is_set(), 10)
            report.append(f"camera restart {time.monotonic() - start_time:.3f} s to new pixels")
            # Pan the mounts at the IR switch, forcing fresh solves.
            for pose, src, (f, d) in zip(poses, images, models, strict=True):
                pose[3:] = (
                    Rotation.from_euler("y", 6, degrees=True) * Rotation.from_quat(pose[3:])
                ).as_quat()
                src[:] = camera_view(scene, pose, f, d, True)[:, :, None]
                views.append(thumbnail(src))
            await check_rig(versions, "IR pan")
            # A services-only restart leaves LiveKit and the publisher running.
            # Discovery must still see this place and a fresh worker must get all feeds.
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            latest.clear()
            assert await request(root + "/scenes/active", method="GET") == [path.rsplit("/", 1)[1]]
            start_time = time.monotonic()
            worker = launch(observe(path))
            await until("worker restart", streaming)
            report.append(f"worker restart {time.monotonic() - start_time:.3f} s")
            stop(server)
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            latest.clear()
            await asyncio.sleep(2)
            start_time = time.monotonic()
            await ready(ws, start_room())
            worker = launch(observe(path))
            await until("room restart", streaming, 60)
            report.append(f"room restart {time.monotonic() - start_time:.3f} s")
            start_time = time.monotonic()
            await request(path + "/tapo", method="DELETE")
            await asyncio.wait_for(asyncio.shield(hub), 8)
            elapsed = time.monotonic() - start_time
            assert elapsed < 8
            assert not await request(root + "/scenes/active", method="GET")
            report.append(f"revoke to publisher exit {elapsed:.3f} s")
            # Test a browser participant without giving the worker pose or depth.
            browser = Publisher(path, "Watch", True, native_height=360)
            browser.intrinsics = [420 / 640, 420 / 360, 0.5, 0.5]
            await browser.connect("Simulated desk", "browser")
            desk = browser.sid
            still = False
            desk_image = np.full((360, 640, 3), 110, np.uint8)

            async def feed() -> None:
                await browser.update()
                while True:
                    await browser.signal(
                        "budget", fixed=still, level="Watch", pin=None, simulated=True
                    )
                    await browser.frame(desk_image, ms())
                    await asyncio.sleep(0.16)

            publisher = launch(feed())
            try:
                await asyncio.sleep(5)
                assert not (await request(path + "/sensors/" + desk, method="GET"))["calibration"]
                still = True
                lost = await calibration(desk, state="lost")
                assert not lost["quality"] and lost["reason"]
                manual = {
                    "method": "manual",
                    "registration": "registered",
                    "pose": poses[0].tolist(),
                    "quality": 0,
                    "intrinsics": lost["intrinsics"],
                    "resolution": lost["resolution"],
                }
                saved = await request(path + "/sensors/" + desk + "/calibration", manual, "PUT")
                assert saved["method"] == "manual" and saved["pose"] == manual["pose"]
                await asyncio.sleep(6)
                assert (await calibration(desk))["method"] == "manual"
                still = False
                moving = await calibration(desk, saved["version"], "drift")
                assert moving["reason"] == "Camera moved"
                assert moving["method"] == "manual" and moving["pose"] == manual["pose"]
                # A fresh automatic mount can still refit on a lens change.
                publisher.cancel()
                await asyncio.gather(publisher, return_exceptions=True)
                await browser.room.disconnect()
                browser = Publisher(path, "Watch", True, native_height=360)
                browser.intrinsics = [420 / 640, 420 / 360, 0.5, 0.5]
                await browser.connect("Simulated automatic desk", "browser")
                desk = browser.sid
                publisher = launch(feed())
                truth = np.array(look((0.5, 2.22, 2.42)))
                desk_image[:] = camera_view(scene, truth, 420, 0, False)
                still = True
                fixed = await calibration(desk)
                cm, deg = errors(np.array(fixed["pose"]), truth)
                report.append(f"browser fixed flip {cm:.3f} cm {deg:.3f} deg")
                assert cm <= 2 and deg <= 0.5
                browser.intrinsics = [580 / 640, 580 / 360, 0.5, 0.5]
                desk_image[:] = camera_view(scene, truth, 580, 0, False)
                changed = await calibration(desk, fixed["version"])
                cm, deg = errors(np.array(changed["pose"]), truth)
                report.append(f"browser lens change {cm:.3f} cm {deg:.3f} deg")
                assert cm <= 2 and deg <= 0.5
                report.append("PASS Not sure, manual save and retention, moving and refix")
                # Hold placement fixed while independently exercising the viewer verifier.
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
                surveyor = (
                    await request(
                        path + "/sensors",
                        {"kind": "phone", "name": "Simulated marker scan", "simulated": True},
                    )
                )["id"]
                for i in range(3):
                    pose = np.r_[0.04 * i, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]
                    rgb, mm = picture(pose)
                    await upload(
                        Frame(surveyor, i, pose, np.array([0.75, 720 / 540, 0.5, 0.5]), mm, rgb)
                    )
                target = np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0])
                desk_image[:] = cv2.resize(
                    picture(target, 630)[0], SIZE, interpolation=cv2.INTER_AREA
                )
                await request(
                    path + "/sensors/" + desk + "/calibration",
                    dict(manual, pose=target.tolist(), intrinsics=[420, 420, 319.5, 179.5]),
                    "PUT",
                )
                result = await verify(path, surveyor)
                report.append("marker viewer " + str(result))
                assert result["passed"] == 1 and result["automatic"] == 0
            finally:
                publisher.cancel()
                await asyncio.gather(publisher, return_exceptions=True)
                await browser.room.disconnect()
            stop(relay)
            await still_playing()
            report.append(
                f"PASS legacy PID and config unchanged, {fragments} MSE fragments on one socket"
            )
        finally:
            Publisher.frame = publisher_frame  # type: ignore[method-assign]
            Placement.offer = original  # type: ignore[method-assign]
            for task in tasks:
                task.cancel()
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for outcome in results:
                if isinstance(outcome, Exception):
                    report.append(type(outcome).__name__)
            await request(path, method="DELETE")
        assert not mismatches, sorted(mismatches)
        report.append("PASS decoded source identity through motion, republish and restarts")


def main() -> None:
    logging.disable(logging.CRITICAL)
    private = ["fake" + secrets.token_hex(20) for _ in range(5)]
    report: list[str] = []
    with tempfile.TemporaryFile() as log:
        try:
            with ExitStack() as stack:
                for fd in (1, 2):
                    backup = os.dup(fd)
                    stack.callback(os.close, backup)
                    stack.callback(os.dup2, backup, fd)
                    os.dup2(log.fileno(), fd)
                asyncio.run(exercise(stack, log, private, report))
                sys.stdout.flush()
                sys.stderr.flush()
        finally:
            log.seek(0)
            output = log.read()
            if any(s.encode() in output for s in private):
                raise AssertionError("Secret found in process output") from None
            print(*report, sep="\n")
    print("PASS bridge integration and secret grep")


if __name__ == "__main__":
    main()
