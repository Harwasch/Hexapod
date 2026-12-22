"""Local-only destructive integration test on an isolated, migrated test database."""

import asyncio
import base64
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

from change.__main__ import run as observe
from hub.bridge import run as bridge
from register.solve import errors
from register.worker import Placement
from scripts.stack import API, BIN, PY, ROOT, port
from sim.room import FIXED, look
from sim.tapo import SIZE, baseline, scan_frames, sensor_image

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
    os.environ["API_WRITE_TOKEN"] = operator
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
            LIVEKIT_URL=f"ws://{HOST}:{ws}",
            LIVEKIT_API_KEY=key,
            LIVEKIT_API_SECRET=secret,
        ),
    )
    scene = baseline()
    poses = [np.array(p) for p in [*FIXED, look((0, 2.25, 2.4))]]
    images = [cv2.resize(sensor_image(scene, p), SIZE, interpolation=cv2.INTER_AREA) for p in poses]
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
        for frame in scan:
            frame.sensor = phone
            element = {
                "id": frame.id,
                "class": "keyframe",
                "layer": "photo",
                "pose": frame.pose.tolist(),
                "bounds": [0] * 6,
                "provenance": "observed",
                "evidenceRefs": [phone],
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
        original = Placement.offer

        def offer(self: Placement, sid: str, rgb: np.ndarray, now: int) -> None:
            if sid in ids and rgb.std() > 10:
                latest[sid] = time.monotonic()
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
            first = launch(camera(local + "fake0", images[0]))
            worker = launch(observe(path))
            hub = launch(bridge(token, root + "/tapo"))
            await until("first video", streaming)
            async with asyncio.timeout(40):
                while True:
                    roster = await request(path + "/sensors", method="GET")
                    cals = [s["calibration"] for s in roster if s.get("bridge")]
                    # Startup frames can produce a "lost" record. Its placeholder
                    # pose is unusable. Wait for the worker's next solve.
                    if len(cals) == 3 and all(
                        cal and cal["registration"] == "registered" and cal["quality"] > 0
                        for cal in cals
                    ):
                        break
                    await asyncio.sleep(0.5)
            for cal, pose in zip(cals, poses, strict=True):
                cm, deg = errors(np.array(cal["pose"]), pose)
                report.append(f"placement {cm:.3f} cm {deg:.3f} deg score {cal['quality']:.3f}")
                assert cal["registration"] == "registered" and cm < 2 and deg < 0.5
            await still_playing()
            first.cancel()
            await asyncio.gather(first, return_exceptions=True)
            await until("camera offline", lambda: time.monotonic() - latest[ids[0]] > 3.5)
            assert time.monotonic() - latest[ids[1]] < 2
            start_time = time.monotonic()
            launch(camera(local + "fake0", images[0]))
            await until("camera restart", streaming, 45)
            report.append(f"camera restart {time.monotonic() - start_time:.3f} s")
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
            stop(relay)
            await still_playing()
            report.append(
                f"PASS legacy PID and config unchanged, {fragments} MSE fragments on one socket"
            )
        finally:
            for task in tasks:
                task.cancel()
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for result in results:
                if isinstance(result, Exception):
                    report.append(type(result).__name__)
            await request(path, method="DELETE")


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
