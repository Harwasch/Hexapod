"""Time every step before the picture model on a made-up place of real scan size.

    heavy uv run python -m sim.draw_bench [--no-mesh] [--worldverse --live 3]

The default models a five-second capture wait. Steps overlap, so process CPU
per step includes concurrent work. For a shared CPU run inside a quota scope:

    systemd-run --user --scope -p CPUQuota=30% -p MemoryMax=4G -p AllowedCPUs=0-3 ...
"""

import argparse
import asyncio
import base64
import io
import json
import math
import os
import resource
import struct
import sys
import time
from collections import Counter, defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import cv2
import numpy as np

from draw import atlas, build, depth, worker, worldverse
from draw.contract import TARGET, Camera
from draw.frames import Evidence, Frame
from draw.scene import SceneCache, original_jpeg
from draw.steps import step
from protocol import Packet
from register.mesh import native

W, H, D = 9.0, 2.7, 11.0


def boxes(rng: np.random.Generator) -> list[tuple[np.ndarray, np.ndarray]]:
    out = [(np.array([0.0, 0, 0]), np.array([W, H, D]))]
    for _ in range(14):
        size = rng.uniform([0.4, 0.4, 0.4], [1.8, 1.6, 1.8])
        out.append((np.append(rng.uniform([0.3, 0], [W - 2, 0.01]), rng.uniform(0.3, D - 2)), size))
    return out


def grid(lo: np.ndarray, size: np.ndarray, step: float) -> tuple[np.ndarray, np.ndarray]:
    points, faces, n = [], [], 0
    for axis in range(3):
        a, b = [i for i in range(3) if i != axis]
        u, v = (max(2, int(size[i] / step) + 1) for i in (a, b))
        s, t = np.meshgrid(np.linspace(0, 1, u), np.linspace(0, 1, v), indexing="ij")
        i = np.arange(u * v).reshape(u, v)
        q = np.stack([i[:-1, :-1], i[1:, :-1], i[1:, 1:], i[:-1, 1:]], -1).reshape(-1, 4)
        for side in (0, 1):
            p = np.zeros((u * v, 3))
            p[:, a], p[:, b], p[:, axis] = (
                s.ravel() * size[a],
                t.ravel() * size[b],
                size[axis] * side,
            )
            points.append(p + lo)
            faces += [q[:, [0, 1, 2]] + n, q[:, [0, 2, 3]] + n]
            n += len(p)
    return np.concatenate(points), np.concatenate(faces)


def glb(points: np.ndarray, faces: np.ndarray, texture: bytes) -> bytes:
    uv = np.mod(points[:, [0, 2]] / 12 + points[:, [1]] / 20, 1).astype("<f4")
    blobs = [points.astype("<f4").tobytes(), uv.tobytes(), faces.astype("<u4").tobytes(), texture]
    views, at = [], 0
    for b in blobs:
        views.append({"buffer": 0, "byteOffset": at, "byteLength": len(b)})
        at += len(b) + -len(b) % 4
    doc = {
        "nodes": [{"mesh": 0}],
        "meshes": [
            {
                "primitives": [
                    {"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 0}
                ]
            }
        ],
        "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
        "textures": [{"source": 0}],
        "images": [{"bufferView": 3}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(points), "type": "VEC3"},
            {"bufferView": 1, "componentType": 5126, "count": len(points), "type": "VEC2"},
            {"bufferView": 2, "componentType": 5125, "count": faces.size, "type": "SCALAR"},
        ],
        "bufferViews": views,
    }
    head = json.dumps(doc).encode()
    head += b" " * (-len(head) % 4)
    body = b"".join(b + bytes(-len(b) % 4) for b in blobs)
    return (
        struct.pack("<4sIII4s", b"glTF", 2, 28 + len(head) + len(body), len(head), b"JSON")
        + head
        + struct.pack("<I4s", len(body), b"BIN\0")
        + body
    )


def look(eye: np.ndarray, at: np.ndarray, width: int, height: int, f: float) -> Camera:
    z = (at - eye) / np.linalg.norm(at - eye)
    x = np.cross(z, [0, 1, 0])
    x /= np.linalg.norm(x)
    pose = np.eye(4)
    pose[:3, :3] = np.column_stack([x, np.cross(z, x), z])
    pose[:3, 3] = eye
    return Camera(width, height, f, f, width / 2, height / 2, pose)


def place(scans: int, parts: int, triangles: int, photo_mesh: bool = True) -> tuple[list, dict]:
    """Element rows and preview bytes, the way the API serves them."""
    rng = np.random.default_rng(7)
    noise = cv2.GaussianBlur(rng.integers(0, 255, (2048, 2048, 3), np.uint8), (0, 0), 3)
    noise = cv2.normalize(noise, None, 40, 230, cv2.NORM_MINMAX)
    texture = cv2.imencode(".jpg", noise, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()
    rows: list = []
    blobs: dict = {}
    room = boxes(rng)
    area = sum(2 * (s[0] * s[1] + s[1] * s[2] + s[0] * s[2]) for _, s in room)
    count = parts if photo_mesh else 1
    step = (2 * area * count / triangles) ** 0.5
    for i in range(count):
        pieces, n = [], 0
        for lo, size in room:
            p, f = grid(lo, size, step)
            pieces.append((p, f + n))
            n += len(p)
        points = np.concatenate([p for p, _ in pieces])
        points = points + rng.normal(0, 0.008, points.shape)
        faces = np.concatenate([f for _, f in pieces])
        # Integer grid sizes round down. Split faces at an edge midpoint
        # to reach the requested total without changing the surface.
        goal = triangles // count + int(i < triangles % count)
        while len(faces) < goal:
            n = min(goal - len(faces), len(faces))
            a, b, c = faces[:n].T
            m = np.arange(len(points), len(points) + n)
            points = np.vstack([points, (points[a] + points[b]) / 2])
            faces = np.vstack([faces[n:], np.column_stack([a, m, c]), np.column_stack([m, b, c])])
        if not photo_mesh:
            for j, chunk in enumerate(np.array_split(faces, 1400)):
                ids, indices = np.unique(chunk.ravel(), return_inverse=True)
                packet = Packet(
                    "add", 0, tuple(points[ids].ravel()), anchor=j, indices=tuple(indices)
                )
                blobs[len(rows)] = packet.encode()
                rows.append(
                    {
                        "id": f"chunk:{j}",
                        "version": len(rows),
                        "layer": "mesh",
                        "class": "chunk",
                        "pose": [0, 0, 0, 0, 0, 0, 1],
                        "evidenceRefs": ["scan0"],
                    }
                )
            break
        blobs[len(rows)] = glb(points, faces, texture)
        rows.append(
            {
                "id": f"real:{i}:lod0",
                "version": len(rows),
                "layer": "real",
                "class": "mesh-lod",
                "lod": 0,
                "pose": [0, 0, 0, 0, 0, 0, 1],
                "evidenceRefs": [f"scan{i}"],
            }
        )
    photo = cv2.resize(noise, (1536, 2048))
    jpeg = cv2.imencode(".jpg", photo, [cv2.IMWRITE_JPEG_QUALITY, 30])[1].tobytes()
    for i in range(scans):
        eye = np.array([rng.uniform(1, W - 1), rng.uniform(1.2, 1.7), rng.uniform(1, D - 1)])
        c = look(eye, np.array([rng.uniform(0, W), 0.8, rng.uniform(0, D)]), 1536, 2048, 1500)
        mm = np.full((192, 144), 2500, "<u2")
        mm[::8, ::8] = 0  # Exercise full-size mesh hole filling for each selected scan.

        data = struct.pack("<4sHH4f", b"T2KF", 144, 192, c.fx / c.width, c.fy / c.height, 0.5, 0.5)
        blobs[len(rows)] = data + mm.tobytes() + jpeg
        rows.append(
            {
                "id": f"photo:{i}",
                "version": len(rows),
                "layer": "photo",
                "class": "keyframe",
                "pose": c.to_pose7(),
                "receivedMs": 1000 + i,
                "evidenceRefs": [f"scan{i % max(1, parts)}"],
            }
        )
    return rows, blobs


def cameras(count: int, size: tuple[int, int] = (1920, 1080)) -> list[Frame]:
    out = []
    for i in range(count):
        eye = np.array([0.3 if i % 2 else W - 0.3, 2.4, 0.3 + (D - 0.6) * (i // 2 % 2)])
        c = look(eye, np.array([W / 2, 0.6, D / 2]), *size, size[0] * 1000 / 1920)
        rgb = np.random.default_rng(i).integers(0, 255, (*size[::-1], 3), np.uint8)
        out.append(Frame(f"camera{i}", 2000, rgb, c, version=1))
    return out


class ReachedRemote(Exception):
    pass


async def main(args: argparse.Namespace) -> None:
    if args.fusion_child:
        await fusion(args.seconds)
        return
    cv2.setNumThreads(1)
    native()  # The production image has already built the library.
    rows, blobs = place(args.scans, args.parts, args.triangles, not args.no_mesh)
    # All simulated photos share pixels, but each has its own lens, pose and depth.
    small = {}
    if args.scans:
        example = original_jpeg(blobs[rows[-1]["version"]])
        rgb = cv2.imdecode(np.frombuffer(example, "B"), cv2.IMREAD_COLOR)
        assert rgb is not None
        thumb = cv2.imencode(".jpg", cv2.resize(rgb, (240, 320)))[1].tobytes()
        small = {
            r["version"]: blobs[r["version"]][: -len(example)] + thumb
            for r in rows
            if r["layer"] == "photo"
        }
    if args.auto or args.early or args.profile:
        await automatic(args, rows, blobs, small)
        return
    cache = SceneCache()
    cold = await measure(args, rows, blobs, small, cache, "cold")
    warm = await measure(args, rows, blobs, small, cache, "warm")
    assert cold == warm


def auto_totals(
    times: dict[str, float], requests: Counter[str], wait: float, *, online: bool
) -> dict:
    # Apply both delivery assumptions to exactly the same measured work.
    finish = times["to_finish"] + wait
    # Online, one read per full four seconds before finish plus the
    # settlement read. With no room, only the 1.5 s HTTP poll is available.
    polls = math.ceil(finish / (4 if online else 1.5))
    return {
        "requested_to_claimed": wait,
        "requested_to_bundle": round(times["to_bundle"] + wait, 3),
        "requested_to_finish": round(finish, 3),
        "browser_requests": {
            "submit": 1,
            "job": polls,
            "status": 1,
            "picture": 1,
            "visible_thumbnail": 1,
        },
        "worker_requests": dict(requests),
    }


def depth_delay(args: argparse.Namespace, count: int) -> float:
    # One warm call includes the first inference. Only GPU work repeats.
    return args.modal + max(0, count - 1) * 0.08


def dense_reply(count: int) -> bytes:
    if not count:
        return b""
    raw = np.linspace(2, 4, 294 * 518, dtype="f").reshape(1, 294, 518)
    data = io.BytesIO()
    if count == 1:
        np.savez(data, metric_raw=raw)
    else:
        np.savez(data, allow_pickle=False, **{f"metric_raw_{i}": raw for i in range(count)})
    return data.getvalue()


async def automatic(args: argparse.Namespace, rows: list, blobs: dict, small: dict) -> None:
    """Run the real poll and job against a local room and in-memory HTTP replies."""
    from draw.contract import DrawBundle, Picture
    from draw.frames import Capture, Row

    room = worker.Room()
    client = worker.Client("simulation", MagicMock(), room)
    target = look(np.array([W / 2, 1.5, 1.0]), np.array([W / 2, 0.9, D - 2]), *TARGET, 800)
    lens = {k: getattr(target, k) for k in ("width", "height", "fx", "fy", "cx", "cy")}
    roster, images = [], {}
    size = tuple(map(int, args.camera.split("x"))) if args.profile else TARGET
    width, height = size
    for frame in cameras((args.live or 3) if args.profile else 3, (width, height)):
        c = frame.camera
        # Narrower profile lenses leave space for winning scan windows.
        images[frame.sensor] = (
            cv2.GaussianBlur(frame.rgb, (7, 7), 1.5) if args.profile else frame.rgb
        )
        cal = {
            "resolution": c.size,
            "pose": c.to_pose7(),
            "version": 1,
            "registration": "registered",
            "createdAt": "1970-01-01T00:00:00Z",
            "intrinsics": [
                c.fx * (3.25 if args.profile else 1),
                c.fy * (3.25 if args.profile else 1),
                c.cx - 0.5,
                c.cy - 0.5,
            ],
        }
        roster.append({"id": frame.sensor, "calibration": cal, "kind": "fixed", "simulated": True})

    if args.profile:
        await profile(args, rows, blobs, small, roster, images, client, target, lens)
        return
    model_delay = 5.0
    estimates = photos = depth_calls = 0
    depth_seconds = 0.0
    times: dict[str, float] = {}
    requests: Counter[str] = Counter()
    start = 0.0
    image = worker.png(images["camera0"])
    engine = worker.Simulated("atlas")
    engine.max_photos = worker.Atlas.max_photos
    deadline = (datetime.now(UTC) + timedelta(seconds=args.deadline)).isoformat()

    async def preview(version: int) -> bytes:
        requests["preview"] += 1
        await asyncio.sleep(args.latency)
        return blobs[version]

    async def thumbnail(version: int) -> bytes:
        requests["thumbnail"] += 1
        await asyncio.sleep(args.latency)
        return small[version]

    async def get(path: str) -> object:
        requests[path.strip("/")] += 1
        if path == "/sensors":
            return roster
        assert path == "/draw/snapshot"
        return {"scans": [], "elements": rows}

    async def post(path: str, body: Row) -> Row | None:
        requests[path.split("/")[-1]] += 1
        if path == "/claim":
            if "to_finish" in times:
                return None
            warm = body.get("warm", False)
            instant = worker.ms() + (-1000 if warm else 4000)
            # Supply the same three sharp frames at each simulated capture.
            for sensor, rgb in images.items():
                room.ring.add(sensor, Capture(instant, rgb, None), instant)
            return {
                "lease": "simulation",
                "job": {
                    "id": "simulation",
                    "instant": instant,
                    "hiddenSensorId": None,
                    "automatic": True,
                    "model": "atlas",
                    "reservedUsd": 1,
                    "deadline": deadline,
                },
            }
        if path.endswith("/progress"):
            return {
                "camera": {**lens, "pose": target.to_pose7()},
                "stage": body["stage"],
                "deadline": deadline,
                "reservedUsd": 1,
            }
        if path.endswith("/fail"):
            raise AssertionError(body)
        if path.endswith("/finish"):
            times["to_finish"] = elapsed()
        return None

    async def remote(frames: list[bytes], metric: bool) -> bytes:
        nonlocal estimates, depth_calls, depth_seconds
        estimates += len(frames)
        depth_calls += 1
        delay = depth_delay(args, len(frames))
        depth_seconds += delay
        await asyncio.sleep(delay)
        return dense_reply(len(frames))

    def elapsed() -> float:
        return round(time.perf_counter() - start, 3)

    async def send(bundle: DrawBundle) -> Picture:
        nonlocal photos
        times["to_bundle"] = elapsed()
        photos = len(bundle.photos)
        assert sum(p.source == "live" for p in bundle.photos) == len(images)
        await asyncio.sleep(model_delay)
        return Picture(image, *TARGET, model_delay, 0, "Simulated")

    try:
        with (
            patch.object(client, "get", get),
            patch.object(client, "post", post),
            patch.object(client, "preview", preview),
            patch.object(client, "thumbnail", thumbnail),
            patch.object(depth, "modal_remote", return_value=AsyncMock(return_value=remote)),
            patch.object(worker, "adapter", return_value=engine),
            patch.object(engine, "draw", send),
        ):
            estimate = depth.metric("simulation")
            if args.early:

                async def draw() -> dict:
                    nonlocal start
                    start = time.perf_counter()
                    await asyncio.sleep(0.05)
                    await worker.poll(client, estimate, False)
                    assert "to_finish" in times and estimates == len(images)
                    return times

                await early(args, client, draw, requests)
                return
            for state in ("first", "repeat"):
                estimates = photos = depth_calls = 0
                depth_seconds = 0.0
                times = {}
                requests = Counter()
                start = time.perf_counter()
                await worker.poll(client, estimate, False)
                assert "to_finish" in times
                # The original worker had neither a wake nor a completion check.
                waits = {"poll": worker.CLAIM_EVERY_S / 2}
                if hasattr(worker, "claims"):
                    await worker.poll(client, estimate, False)
                    waits["notice"] = 0.05
                scenarios = {
                    name: auto_totals(times, requests, delay, online=name == "notice")
                    for name, delay in waits.items()
                }
                if state == "repeat":
                    idle = 60 / worker.CLAIM_EVERY_S
                    print(
                        json.dumps({"idle_per_minute": {"browser": 0, "worker": idle, "added": 0}})
                    )
                    for scenario in scenarios.values():
                        # The next request lands two seconds after finish, halfway
                        # to the first fallback poll. No cancellations or retries.
                        period = scenario["requested_to_finish"] + 2
                        rate = 60 / period
                        total = rate * requests.total()
                        scenario["active_per_minute"] = {
                            "draws": round(rate, 2),
                            "browser": round(rate * sum(scenario["browser_requests"].values()), 1),
                            "worker": round(total, 1),
                            "worker_added": round(total - idle, 1),
                        }
                print(
                    json.dumps(
                        {
                            "state": state,
                            "seconds_from_claim": times,
                            "from_request": scenarios,
                            "photos": photos,
                            "depth_calls": depth_calls,
                            "depth_delay": depth_seconds,
                            "model_delay": model_delay,
                            "preview_delay": args.latency,
                            "live": f"{len(images)} x {width}x{height}",
                            "scans": args.scans,
                            "triangles": args.triangles,
                        }
                    ),
                    flush=True,
                )
    finally:
        if hasattr(client, "cool"):
            await client.cool()


async def profile(
    args: argparse.Namespace,
    rows: list,
    blobs: dict,
    small: dict,
    roster: list,
    images: dict,
    client: worker.Client,
    target: Camera,
    lens: dict,
) -> None:
    """Offline only. Real Atlas packing, validation, inline decode and operation callback."""
    from buildup.worker import Camera as Source
    from draw.contract import DrawBundle
    from draw.frames import Capture, Row

    room = client.room
    room.roster = {r["id"]: r for r in roster}
    room.cameras = {sid: Source(last_frame=worker.ms()) for sid in images}
    roster.extend(
        {"id": f"scan{i}", "simulated": True, "calibration": None} for i in range(args.parts)
    )
    result = cv2.imencode(".jpg", cv2.resize(images["camera0"], TARGET))[1].tobytes()
    result = result.ljust(args.picture_kb * 1000, b"\0")
    inline = base64.b64encode(result).decode()
    seconds: dict[str, float] = defaultdict(float)
    calls: Counter[str] = Counter()
    cold = True
    turn = asyncio.Lock()
    generation = args.atlas if args.atlas is not None else (11 if args.manual else 4.2)
    deadline = datetime.now(UTC) + timedelta(seconds=args.deadline)
    photos = 0

    def record(name: str, start: float) -> None:
        seconds[name] += time.perf_counter() - start
        calls[name] += 1

    async def delay(name: str, duration: float) -> None:
        start = time.perf_counter()
        await asyncio.sleep(duration)
        record(name, start)

    async def remote(frames: list[bytes], metric: bool) -> bytes:
        nonlocal cold
        async with turn:
            duration = depth_delay(args, len(frames)) + (args.cold if cold else 0)
            await delay("modal" if frames else "startup", duration)
            cold = False
        return dense_reply(len(frames))

    async def preview(version: int) -> bytes:
        await asyncio.sleep(args.latency)
        return blobs[version]

    async def get(path: str) -> object:
        await delay(path, args.api)
        if path == "/sensors":
            return roster
        assert path == "/draw/snapshot"
        return {"scans": [], "elements": rows}

    async def post(path: str, body: Row) -> Row | None:
        stage = body.get("stage", path.split("/")[-1])
        if stage == "finish":
            await delay(stage, args.api + len(json.dumps(body)) * 8e-6 / args.mbps)
            return {}
        await delay(stage, args.api)
        if path == "/claim":
            instant = worker.ms() + (-1000 if body.get("warm") else 4000)
            for sid, rgb in images.items():
                room.ring.add(sid, Capture(instant, rgb, None), instant)
            return {
                "lease": "simulation",
                "job": {
                    "id": "simulation",
                    "instant": instant,
                    "hiddenSensorId": None,
                    "automatic": not args.manual,
                    "model": "atlas",
                    "reservedUsd": 1,
                    "deadline": deadline.isoformat(),
                },
            }
        if path.endswith("/fail"):
            raise AssertionError(body)
        return {
            "camera": {**lens, "pose": target.to_pose7()},
            "stage": stage,
            "deadline": deadline.isoformat(),
            "reservedUsd": 1,
            "cleanupPending": True,
        }

    class Offline(worker.Atlas):
        def estimate_usd(self, bundle: DrawBundle) -> float:
            nonlocal photos
            assert bundle.simulated
            photos = len(bundle.photos)
            return 0

        async def _api(self, method: str, path: str, body: dict | None = None) -> dict:
            assert method == "POST" and path == atlas._SUBMIT
            await delay("upload", len(json.dumps(body)) * 8e-6 / args.mbps)
            await delay("atlas", generation)
            await delay("response", len(inline) * 8e-6 / args.mbps)
            return {
                "id": "offline",
                "done": True,
                "response": {"frames": [{"imageAsset": {"base64": inline}}]},
            }

        async def retry_cleanup(self) -> None:
            pass

    def timed(name, fn):
        def run(*a, **kw):
            start = time.perf_counter()
            value = fn(*a, **kw)
            record(name, start)
            return value

        return run

    async def slot(job: worker.Job) -> None:
        await delay("slot", 0)

    async def settled() -> None:
        await delay("notice", 0.05)

    try:
        with (
            patch.object(client, "get", get),
            patch.object(client, "post", post),
            patch.object(client, "preview", preview),
            patch.object(worker.Job, "wait_for_slot", slot),
            patch.object(worker, "adapter", side_effect=lambda *a: Offline("simulation", deadline)),
            patch.object(depth, "modal_remote", return_value=AsyncMock(return_value=remote)),
            patch.object(room, "settled", settled),
            patch.object(Frame, "rectify", timed("rectify", Frame.rectify)),
            patch.object(atlas, "_encode", timed("jpeg+depth", atlas._encode)),
            patch.object(atlas, "encode_depth", timed("log_depth", atlas.encode_depth)),
            patch.object(atlas, "Picture", timed("decode", atlas.Picture)),
            patch.object(build, "choose", timed("choose", build.choose)),
            patch.object(build, "render", timed("guide", build.render)),
        ):
            # The scan was read ahead. Keep its construction out of the measured interval.
            await worker.read_scene(
                rows,
                preview,
                None,
                cache=client.scan_cache,
                small=AsyncMock(side_effect=lambda v: small[v]),
            )
            assert client.scan_cache.value
            estimate = client.metric = depth.metric("simulation")
            client.preload.notice("viewer:sim", True)
            await asyncio.sleep(args.lead)
            if calls["startup"]:
                print(json.dumps({"before_request_startup": round(seconds["startup"], 3)}))
            for state in ["manual"] if args.manual else ["first", "repeat", "moved"]:
                if state == "moved":
                    target = look(
                        np.array([W / 2, 1.5, 1.0]),
                        np.array([W / 2 + 0.4, 0.9, D - 2]),
                        *TARGET,
                        800,
                    )
                seconds.clear()
                for name in ("calibration_history", "guide", "modal"):
                    seconds[name] = 0
                calls.clear()
                stamp = worker.ms() - 1000
                for sid, rgb in images.items():
                    room.ring.add(sid, Capture(stamp, rgb, None), worker.ms())
                start = time.perf_counter()
                cpu = time.process_time()
                await delay("enqueue", args.api)
                await delay("notice", 0.05)
                await worker.poll(client, estimate, False)
                record("total", start)
                seconds["cpu"] = time.process_time() - cpu
                assert calls["finish"] == calls["atlas"] == calls["jpeg+depth"] == 1
                print(
                    json.dumps(
                        {
                            "state": state,
                            "photos": photos,
                            "cameras": len(images),
                            "seconds": {k: round(v, 3) for k, v in seconds.items()},
                            "calls": calls,
                        }
                    ),
                    flush=True,
                )
                await asyncio.gather(*client.cleanups)
                # A new exposure. Colour changes without invalidating the depth estimate.
                for rgb in images.values():
                    rgb ^= 1
    finally:
        await client.cool()
        await client.preload.close()


async def fusion(seconds: int) -> None:
    """Replay staggered scanning phones through the worker's bounded queue and native TSDF."""
    from buildup.fusion import Fusion
    from buildup.shape import Shapes
    from buildup.worker import Camera as Source
    from protocol import PRESETS

    latencies: list[float] = []

    class Timed(Shapes):
        async def step(self, sensor: str, camera: Source | None, final: bool = False) -> None:
            subject = self.subjects[sensor]
            stamps = [item.ms for item in subject.waiting]
            count = subject.frames
            await super().step(sensor, camera, final)
            completed = time.monotonic() * 1000
            latencies.extend(completed - stamp for stamp in stamps[: subject.frames - count])

    async def send(_: bytes) -> None:
        pass

    archive = MagicMock()
    archive.offer = lambda *_: None
    shapes = Timed(Fusion, archive, send)
    cameras = {str(i): Source(scanning=True, k=np.array([0.9, 1.2, 0.5, 0.5])) for i in range(3)}
    for name in cameras:
        shapes.subject(name)
    drive = asyncio.create_task(shapes.run(cameras))
    rate = PRESETS["Scan"].depth * len(cameras)
    grid = np.indices((60, 80))[1]
    depth = tuple(np.where(grid < 40, 1800, 2400).ravel().tolist())
    print("ready", flush=True)
    start = time.monotonic()
    for i in range(rate * seconds):
        due = start + i / rate
        await asyncio.sleep(max(0, due - time.monotonic()))
        sensor = str(i % 3)
        camera = cameras[sensor]
        stamp = round(due * 1000)
        pose = (0.5 * math.sin(i / rate), 0.0, 0.0, 0.0, 0.0, 0.0, 1.0)
        camera.geometry(Packet("pose", stamp, pose))
        packet = Packet("depth", stamp, indices=depth, width=80, height=60)
        camera.geometry(packet)
        shapes.depth(sensor, camera, packet)
    await asyncio.sleep(max(0, start + seconds - time.monotonic()))
    drive.cancel()
    await asyncio.gather(drive, return_exceptions=True)
    print(
        json.dumps(
            {
                "input_fps": rate,
                "processed_fps": round(len(latencies) / seconds, 2),
                "median_ms": round(float(np.median(latencies)), 1),
                "p95_ms": round(float(np.percentile(latencies, 95)), 1),
            }
        )
    )


def rss() -> float:
    return round(
        int(Path("/proc/self/statm").read_text().split()[1])
        * os.sysconf("SC_PAGE_SIZE")
        / (1 << 20),
        1,
    )


async def early(args, client, draw, requests) -> None:
    from contextlib import ExitStack

    from draw import preload, scene

    mode = args.early
    result = {"early": mode, "nice": os.nice(0)}
    process = None
    if mode in ("alone", "normal", "low"):
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "sim.draw_bench",
            "--fusion-child",
            "--seconds",
            str(args.seconds),
            stdout=asyncio.subprocess.PIPE,
        )
        assert process.stdout and await process.stdout.readline() == b"ready\n"
    preload.trim()
    peak = rss()
    result["baseline_mib"] = peak
    reader = client.preload

    async def measure_read() -> None:
        nonlocal peak
        start = time.perf_counter()
        reader.notice("viewer:simulation", True)
        assert reader.task, "preload skipped"
        renew = start + 20
        while reader.task:
            peak = max(peak, rss())
            if time.perf_counter() >= renew:
                renew += 20
                reader.notice("viewer:simulation", True)
            await asyncio.sleep(0.02)
        assert client.scan_cache.value
        result.update(
            read_s=round(time.perf_counter() - start, 2),
            peak_read_mib=max(peak, rss()),
            cache_mib=round(client.scan_cache.size / (1 << 20), 1),
            loaded_mib=rss(),
        )

    try:
        if mode != "alone":
            with ExitStack() as stack:
                if mode == "normal":
                    stack.enter_context(patch.object(preload, "lower_priority", lambda: None))
                    stack.enter_context(patch.object(scene, "INDEX_PAUSE", 0))
                reading = asyncio.create_task(measure_read())
                if mode == "joining":
                    await asyncio.sleep(3)
                    result["request_seconds"] = await draw()
                await reading
                if mode == "ready":
                    result["request_seconds"] = await draw()
                assert requests["thumbnail"] == args.scans
                result["requests"] = dict(requests)
            await reader.close()
            await client.cool()
            await asyncio.sleep(0.2)
            result["dropped_mib"] = rss()
        if process:
            output, _ = await process.communicate()
            assert process.returncode == 0
            result["fusion"] = json.loads(output)
        print(json.dumps(result), flush=True)
    finally:
        if process and process.returncode is None:
            process.terminate()
            await process.wait()


async def measure(
    args: argparse.Namespace, rows: list, blobs: dict, small: dict, cache: SceneCache, state: str
) -> list:

    live = cameras(args.live)
    target = look(np.array([W / 2, 1.5, 1.0]), np.array([W / 2, 0.9, D - 2]), *TARGET, 800)
    end = datetime.now(UTC) + timedelta(seconds=args.deadline)
    engine = worldverse.WorldVerse("simulation", end)
    simulated = worker.Simulated("atlas")
    simulated.max_photos = worker.Atlas.max_photos
    client = MagicMock(spec=worker.Client)
    client.preload = worker.Preload(client)
    client.get.return_value = {"scans": [], "elements": rows}
    client.scan_cache = cache
    lens = {k: getattr(target, k) for k in ("width", "height", "fx", "fy", "cx", "cy")}
    client.post.side_effect = [
        {"camera": {**lens, "pose": target.to_pose7()}},
        {"stage": "drawing", "deadline": end.isoformat(), "reservedUsd": 1},
    ]
    claim = {
        "lease": "simulation",
        "job": {"id": "simulation", "instant": 2000, "hiddenSensorId": None, "reservedUsd": 1},
    }

    async def read(version: int) -> bytes:
        await asyncio.sleep(args.latency)
        return blobs[version]

    async def thumbnail(version: int) -> bytes:
        await asyncio.sleep(args.latency)
        return small[version]

    async def original(version: int) -> bytes:
        return original_jpeg(await read(version))

    async def capture(instant: int, hidden: str | None) -> Evidence:
        await asyncio.sleep(args.capture_wait)
        return Evidence(live, [], None, frozenset())

    async def estimate(rgb: np.ndarray, camera: Camera) -> tuple[np.ndarray, float]:
        return np.full(rgb.shape[:2], 3, np.float32), 1.0

    async def remote(*_args: object) -> None:
        raise ReachedRemote

    client.preview.side_effect = read
    client.thumbnail.side_effect = thumbnail
    client.original.side_effect = original
    client.evidence.side_effect = capture
    job = worker.Job(client, claim, estimate)
    times: dict[str, dict[str, float]] = {}

    def elapsed(start: tuple[float, float]) -> dict[str, float]:
        return {
            "cpu": round(time.process_time() - start[0], 3),
            "wall": round(time.perf_counter() - start[1], 3),
        }

    @asynccontextmanager
    async def timed(name: str) -> AsyncIterator[None]:
        start = time.process_time(), time.perf_counter()
        async with step("model" if name == "worldverse_cpu" else name):
            yield
        times[name] = elapsed(start)

    start = time.process_time(), time.perf_counter()
    with patch.object(worker, "step", timed), patch.object(build, "step", timed):
        async with asyncio.timeout(min(args.deadline, 240)):
            bundle, _, _ = await job.prepare(engine if args.worldverse else simulated)
    times["claim_to_drawing"] = elapsed(start)
    if args.worldverse:
        with patch.object(worldverse, "_request", remote):
            async with timed("worldverse_cpu"):
                try:
                    await engine.draw(bundle)
                except ReachedRemote:
                    pass
    total = elapsed(start)
    photos = [
        (p.source, p.sensor_id, p.captured_at, p.camera.cx, p.camera.cy) for p in bundle.photos
    ]
    assert client.thumbnail.await_count == (args.scans if state == "cold" else 0)
    assert client.original.await_count == len(
        {p.captured_at for p in bundle.photos if p.source == "scan"}
    )
    print(
        json.dumps(
            {
                "live": args.live,
                "scans": args.scans,
                "state": state,
                "thumbnails": client.thumbnail.await_count,
                "originals": client.original.await_count,
                "triangles": len(bundle.mesh.triangles) if bundle.mesh else 0,
                "photos": len(photos),
                "peak_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024,
                "seconds": times,
                "total": total,
            },
        )
    )
    if args.cpu_limit and (
        total["cpu"] > args.cpu_limit or (args.worldverse and times["worldverse_cpu"]["cpu"] > 1)
    ):
        raise SystemExit("CPU budget exceeded")
    return photos


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--early", choices=("ready", "joining", "alone", "normal", "low"))
    parser.add_argument("--seconds", type=int, default=35, help="fusion replay duration")
    parser.add_argument("--fusion-child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--profile", action="store_true", help="time Auto with offline Atlas and RPCs"
    )
    parser.add_argument("--manual", action="store_true", help="one manual draw in --profile")
    parser.add_argument("--camera", default="2304x1296", help="--profile live resolution")
    parser.add_argument("--api", type=float, default=0.125, help="control round trip (seconds)")
    parser.add_argument(
        "--modal", type=float, default=0.5, help="warm call seconds, plus 0.08 per extra window"
    )
    parser.add_argument(
        "--cold", type=float, default=19.5, help="--profile start seconds (disk 19.5, snapshot 6.5)"
    )
    parser.add_argument(
        "--atlas", type=float, help="generation seconds (default 4.2 Auto, 11 manual)"
    )
    parser.add_argument("--picture-kb", type=int, default=1200, help="inline result before base64")
    parser.add_argument("--mbps", type=float, default=25, help="picture and submission transfer")
    parser.add_argument("--lead", type=float, default=12, help="seconds between open and request")
    parser.add_argument("--auto", action="store_true", help="first and repeated automatic draws")
    parser.add_argument("--worldverse", action="store_true", help="include offline path packaging")
    parser.add_argument("--live", type=int, default=0)
    parser.add_argument("--scans", type=int, default=400)
    parser.add_argument("--triangles", type=int, default=320_000)
    parser.add_argument("--parts", type=int, default=7)
    parser.add_argument("--latency", type=float, default=0.15)
    parser.add_argument("--capture-wait", type=float, default=5)
    parser.add_argument("--deadline", type=float, default=600)
    parser.add_argument(
        "--no-mesh", action="store_true", help="1400 TSDF chunks in place of photo GLBs"
    )
    parser.add_argument(
        "--cpu-limit",
        type=float,
        help="fail above this total CPU time or 1 CPU second packaging WorldVerse",
    )
    asyncio.run(main(parser.parse_args()))
