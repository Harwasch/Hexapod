import asyncio
import base64
import io
import json
import struct
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import aiohttp
import cv2
import numpy as np
import pytest
from PIL import Image

from buildup.geometry import COLORS
from buildup.track import Mark
from draw import build, depth, frames, worker
from draw.contract import Camera, DrawBundle, DrawError, render
from draw.frames import Capture, Frame, Ring, collect
from draw.room import Room
from draw.scene import SceneCache, original_jpeg, placed_rows, read_scene
from protocol import Packet
from register.mesh import Mesh
from sim.tapo import DIST
from supervisor import __main__ as supervisor

POSE = [0, 0, 0, 0, 0, 0, 1]
CAL = {
    "pose": POSE,
    "resolution": [640, 360],
    "intrinsics": [400, 410, 319, 178],
    "registration": "registered",
    "version": 1,
    "createdAt": "1970-01-01T00:00:01Z",
}
RGB = np.random.default_rng(0).integers(256, size=(90, 160, 3), dtype=np.uint8)
RAW = Capture(3000, RGB, CAL)
TARGET_CAMERA = Camera.from_pose7(POSE, width=1280, height=720, fx=800, fy=820, cx=639, cy=357)
WIRE = {"pose": POSE, "width": 1280, "height": 720, "fx": 800, "fy": 820, "cx": 639, "cy": 357}


def placed(sid="a", raw=RAW):
    result = raw.place(sid)
    assert isinstance(result, Frame)
    return result


def test_nearest_sharp_not_arrival_order_and_bounded_by_time_and_bytes():
    ring = Ring(4 * RGB.nbytes)
    for t in [3050, 2980, 3000, 2000, 1000]:
        ring.add("a", Capture(t, RGB if t != 3000 else RGB * 0, CAL), 3100)
    assert ring.pick("a", 3000).stamp == 2980
    assert ring.used == 4 * RGB.nbytes
    ring.add("b", replace(RAW, stamp=3100), 3100)
    assert ring.used == 4 * RGB.nbytes and ring.pick("b", 3000).stamp == 3100
    ring.add("a", replace(RAW, stamp=20000), 3100)
    ring.add("a", replace(RAW, stamp=1), 6000)
    assert ring.pick("a", 6000) == "stale"
    ring.trim(9000)
    assert ring.used == 0 and ring.pick("a", 3000) == "no_frame"
    ring.add("b", replace(RAW, pixels=RGB * 0), 3000)
    assert ring.pick("b", 3000) == "blurry"


def test_history_and_departure_freeze_at_collection():
    ring = Ring()
    newer = CAL | {"version": 2, "createdAt": "1970-01-01T00:00:03.001Z", "pose": [9, *POSE[1:]]}
    ring.add("a", replace(RAW, calibration=newer), 3050)
    ring.add("a", replace(RAW, stamp=3002), 3050)
    ring.calibrate("a", [CAL, newer])
    roster = [{"id": "a", "calibration": newer}]
    snapshot = collect(ring, roster, 3000, None)
    assert ring.pick("a", 3002).version == 2
    ring.leave("a")
    assert collect(ring, roster, 3000, None).skipped[0].reason == "no_frame"
    assert snapshot.live[0].version == 1 and snapshot.live[0].camera.to_pose7() == POSE


def test_registered_real_lens_scaled_centres_depth_steps_and_aspect():
    rgb = cv2.resize(RGB, (1280, 720))
    d = np.array([[1, 5], [1, 5]], np.float32)
    lens = CAL | {"distortion": DIST.tolist()}
    frame = placed(raw=Capture(3000, rgb, lens, depth=d))
    assert (frame.camera.fx, frame.camera.fy, frame.camera.cx, frame.camera.cy) == (
        800,
        820,
        639,
        357,
    )
    out, z = frame.rectify(frame.camera)
    k = np.array([[800.0, 0, 638.5], [0, 820, 356.5], [0, 0, 1]])
    maps = cv2.initUndistortRectifyMap(k, DIST, None, k, frame.camera.size, cv2.CV_32FC1)
    np.testing.assert_array_equal(out, cv2.remap(rgb, *maps, cv2.INTER_LINEAR))
    assert set(np.unique(z)) == {1, 5}
    assert replace(RAW, pixels=rgb[:640]).place("a") == "aspect_mismatch"
    for state in (None, "drift", "lost"):
        assert replace(RAW, calibration=CAL | {"registration": state}).place("a") == "unplaced"


def test_pong_exact_moving_pose_and_late_phone_depth(monkeypatch):
    room = Room()
    monkeypatch.setattr("draw.room.ms", lambda: 3100)
    person = MagicMock(identity="sensor:a")

    def send(topic, data):
        room.data(MagicMock(participant=person, topic=topic, data=data))

    send("pong", b'{"sent":3080,"remote":4090}')
    send("pong", b'{"sent":3000,"remote":3000}')
    assert room.corrected("a", 4000) == 3000
    room.ring.add("a", replace(RAW, moving=True), 3100)
    send("pose", Packet("pose", 4010, (9, *POSE[1:])).encode())
    assert room.ring.pick("a", 3000) == "no_pose"
    send("pose", Packet("pose", 4000, (2, *POSE[1:])).encode())
    send("depth", Packet("depth", 4000, width=1, height=1, indices=(1250,)).encode())
    send("pose", Packet("pose", 4020, (12, *POSE[1:])).encode())
    result = room.ring.pick("a", 3000)
    assert result.camera.to_pose7()[0] == 2
    assert result.depth.item() == 1.25
    room.leave(person)
    assert not room.ring.used and not room.clocks


def wall():
    return Mesh(np.array([[[-5.0, -5, -2], [5, -5, -2], [0, 5, -2]]]), np.zeros((1, 3, 2)), RGB)


async def test_coverage_occlusion_fair_split_and_live_depth_never_scores():
    good = placed(raw=replace(RAW, depth=np.full((3, 4), 9, np.float32)))
    away = replace(good, sensor="away", camera=replace(good.camera, c2w=np.eye(4)))
    pts = np.array([[0.0, 0, -2], [0, 0, -4], [0, 0, 2]])
    assert build.visibility(good, good.windows()[0], pts, wall(), []).tolist() == [
        True,
        False,
        False,
    ]
    scans = [replace(good, version=None, sensor=str(i), depth=None, stamp=10) for i in range(4)]
    for live in ([away, good], [good, away]):
        bundle = await build.build(
            TARGET_CAMERA, 3001, live, scans, [], wall(), 2, AsyncMock(side_effect=AssertionError)
        )
        history, current = bundle.photos
        assert [history.source, current.source] == ["scan", "live"]
        assert current.sensor_id == "a" and current.offset_ms == -1
        assert current.depth.min() == 9 and current.depth_source == "sensor"
        assert history.depth_source == "model3d" and history.depth.max() == 2
        assert bundle.skipped[0].sensor_id == "away" and bundle.skipped[0].reason == "over_limit"
    assert bundle.guide.opacity.max() == 1
    np.testing.assert_array_equal(bundle.render(TARGET_CAMERA).depth, bundle.guide.depth)


async def test_estimated_depth_recovers_scale_without_moving_the_chair():
    # A chair in front of a two-metre wall has moved since the scan.
    metres = np.full((720, 1280), 2, np.float32)
    metres[300:600, 700:950] = 1
    estimate = AsyncMock(return_value=(metres * 0.55, 0.4))
    bundle = await build.build(TARGET_CAMERA, 3000, [placed()], [], [], wall(), 1, estimate)
    photo = bundle.photos[0]
    assert photo.depth_scale == pytest.approx(0.4 / 0.55)
    np.testing.assert_allclose(photo.depth, metres)
    assert photo.depth[400, 800] / photo.depth[400, 500] == 0.5


def test_scan_scale_requires_overlap_and_a_plausible_factor():
    camera = placed().camera
    depth = np.full((90, 160), 1.1, np.float32)
    z = np.zeros_like(depth)
    scan = replace(placed(), version=None, depth=z)
    assert build.depth_factor(camera, depth, None, []) == 1
    z[:8] = 2
    assert build.depth_factor(camera, depth, None, [scan]) == 1
    z[8] = 2
    assert build.depth_factor(camera, depth, None, [scan]) == pytest.approx(1 / 0.55)
    outside = wall()
    outside.triangles[:, :, 2] = 2
    assert build.depth_factor(camera, depth, outside, [scan]) == pytest.approx(1 / 0.55)
    depth[0] = 0
    assert build.depth_factor(camera, depth, None, [scan]) == 1
    for estimate in (0.5, 7):
        depth.fill(estimate)
        assert build.depth_factor(camera, depth, None, [scan]) == 1


async def test_sensor_depth_keeps_its_own_metres():
    sensor = placed(raw=replace(RAW, depth=np.full((3, 4), 1.1, np.float32)))
    estimate = AsyncMock(side_effect=AssertionError)
    bundle = await build.build(TARGET_CAMERA, 3000, [sensor], [], [], wall(), 1, estimate)
    photo = bundle.photos[0]
    assert photo.depth_scale == 1 and photo.depth_source == "sensor"
    np.testing.assert_array_equal(photo.depth, np.float32(1.1))


async def test_eight_plus_sharp_scan_and_budgeted_metric(monkeypatch):
    data = io.BytesIO()
    raw = np.full((1, 180, 320), 3, np.float32)
    np.savez(data, **{f"metric_raw_{i}": raw for i in range(8)})
    remote = AsyncMock(return_value=data.getvalue())
    factory = MagicMock(return_value=AsyncMock(return_value=remote))
    monkeypatch.setattr(depth, "modal_remote", factory)
    live = [placed(str(i)) for i in range(9)]
    scan = replace(placed("scan"), depth=np.ones((4, 4), np.float32), version=None)
    blurry = replace(scan, rgb=RGB * 0, sensor="blur")
    estimate = depth.metric("local")
    result = await build.build(TARGET_CAMERA, 3000, live, [blurry, scan], [], None, 11, estimate)
    factory.assert_called_once_with("local", dense=True, warm_dispatched=estimate.dispatched)
    remote.assert_awaited_once()
    assert len(remote.await_args.args[0]) == 8
    p = result.photos[-1]
    # The estimator scales the two axes independently before averaging.
    assert p.depth_scale == (p.camera.fx * 320 / 1280 + p.camera.fy * 180 / 720) / 600
    assert p.depth.shape == (720, 1280)
    np.testing.assert_allclose(p.depth, 3 * p.depth_scale)
    assert result.photos[0].sensor_id == "scan"
    assert all(p.exposure_gain == 1 for p in result.photos)
    remote.side_effect = RuntimeError
    with pytest.raises(DrawError, match="unavailable"):
        await depth.metric("local")(p.rgb, p.camera)


def patch_data():
    data = io.BytesIO()
    Image.fromarray(RGB).save(data, "JPEG")
    return struct.pack("<4sHH4f2H", b"T2KF", 2, 1, 0.75, 0.9, 0.4, 0.6, 1250, 0) + data.getvalue()


def element(sensor, version=1, layer="photo", kind="keyframe"):
    return {
        "id": "item",
        "pose": POSE,
        "version": version,
        "layer": layer,
        "class": kind,
        "evidenceRefs": [sensor],
        "deviceMs": 1000,
    }


def snapshot(*rows, scans=()):
    return {"scans": list(scans), "elements": list(rows)}


@pytest.mark.parametrize("placement", ["locked", "relocalized", "hand", "approximate"])
async def test_scan_without_a_measured_place_is_never_read(placement):
    task = job()
    task.simulate = True
    task.client.get.return_value = snapshot(
        element("s"),
        element("scan:loose", 7),
        element("loose", 8, "real", "mesh-lod"),
        element("loose", 9, "mesh", "chunk"),
        scans=[
            {"sensorId": "s", "placement": "locked"},
            {"sensorId": None, "placement": "approximate"},
            {"sensorId": "loose", "placement": placement},
        ],
    )
    rows = placed_rows(task.client.get.return_value)
    assert [e["version"] for e in rows] == ([1] if placement == "approximate" else [1, 7, 8, 9])
    if placement == "approximate":
        await task.run()
        assert [c.args for c in task.client.thumbnail.await_args_list] == [(1,)]
        assert {c.args[0] for c in task.client.preview.await_args_list} <= {1}
        assert task.client.post.await_args.args[0].endswith("/finish")


async def test_keyframes_fused_surface_and_hidden_filtered_before_reads():
    packet = Packet("add", 0, (-3, -3, -2, 3, -3, -2, 0, 3, -2), indices=(0, 1, 2), color=0x123456)
    read = AsyncMock(side_effect={1: patch_data(), 2: packet.encode()}.__getitem__)
    rows = [
        element("a"),
        element("a", 2, "mesh", "chunk"),
        element("hidden", 3),
        element("hidden", 4, "real", "mesh-lod"),
    ]
    scans, mesh, sources = await read_scene(rows, read, "hidden")
    assert sources == {"a"}
    assert len(scans) == 1 and read.await_count == 2
    assert scans[0].depth.tolist() == [[1.25, 0]] and scans[0].camera.fx == 120
    assert render(mesh, scans[0].camera).rgb[54, 64].tolist() == [18, 52, 86]


async def test_glb_before_fused_texture_and_pose():
    image = worker.png(np.full((3, 3, 3), 153, np.uint8))
    blob = struct.pack("<9f6f", -3, -3, 0, 3, -3, 0, 0, 3, 0, *([0.5] * 6)) + image
    doc = {
        "bufferViews": [
            {"byteLength": 36},
            {"byteOffset": 36, "byteLength": 24},
            {"byteOffset": 60, "byteLength": len(image)},
        ],
        "accessors": [
            {"componentType": 5126, "type": t, "count": 3, "bufferView": i}
            for i, t in enumerate(["VEC3", "VEC2"])
        ],
        "nodes": [{"mesh": 0, "translation": [0, 0, -1]}],
        "meshes": [
            {"primitives": [{"material": 0, "attributes": {"POSITION": 0, "TEXCOORD_0": 1}}]}
        ],
        "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
        "textures": [{"source": 0}],
        "images": [{"bufferView": 2}],
    }
    head = json.dumps(doc).encode()
    data = (
        struct.pack("<4sIII4s", b"glTF", 2, 28 + len(head) + len(blob), len(head), b"JSON")
        + head
        + struct.pack("<I4s", len(blob), b"BIN\0")
        + blob
    )
    read = AsyncMock(return_value=data)
    rows = [
        element("a", 1, "mesh", "chunk"),
        element("b", 2, "real", "mesh-lod") | {"pose": [0, 0, -1, *POSE[3:]]},
    ]
    _, mesh, sources = await read_scene(rows, read, None)
    assert sources == {"b"}
    read.assert_awaited_once_with(2)
    result = render(mesh, placed().camera)
    assert result.depth.max() == 2 and result.rgb.max() == 153


def job(simulated=()):
    client = MagicMock(spec=worker.Client)
    client.preload = worker.Preload(client)
    client.cleanups = set()
    deadline = (datetime.now(UTC) + timedelta(seconds=30)).isoformat()
    claim = {
        "lease": "lease",
        "job": {
            "id": "job",
            "instant": 3000,
            "hiddenSensorId": "held",
            "model": "atlas",
            "reservedUsd": 1,
            "deadline": deadline,
        },
    }
    client.get.return_value = snapshot(element("held", 2), element("s"))
    client.scan_cache = SceneCache()
    client.thumbnail.return_value = patch_data()
    client.original.return_value = original_jpeg(patch_data())
    held = placed().windows(single=True)[0]
    client.post.side_effect = [
        {"camera": WIRE | {"cx": held.cx, "cy": held.cy, "fx": held.fx, "fy": held.fy}},
        {"stage": "drawing", "reservedUsd": 1, "deadline": deadline, "cleanupPending": True},
        {},
    ]
    ring = Ring()
    ring.add(
        "held",
        Capture(3000, 255 - RGB, CAL, True, tuple(POSE), np.full((4, 4), 99, np.float32)),
        3000,
    )
    ring.add("other", RAW, 3000)
    roster = [{"id": sid, "simulated": sid in simulated} for sid in ("held", "other", "s", "s2")]
    client.evidence.return_value = collect(ring, roster, 3000, "held")
    return worker.Job(
        client, claim, AsyncMock(return_value=(np.ones((720, 1280), np.float32), 1.0))
    )


@pytest.mark.parametrize("real", [None, "held", "other", "s2", "mesh"])
async def test_atlas_checks_live_scan_and_geometry_before_remote_depth(monkeypatch, real):
    monkeypatch.setenv("WORLDLABS_API_KEY", "test")
    monkeypatch.setenv("ATLAS_USD_PER_PICTURE", "0.04")
    monkeypatch.delenv("ATLAS_REAL_PHOTOS", raising=False)
    task = job({"held", "other", "s", "s2"} - {real})
    task.client.get.return_value = snapshot(element("s"), element("s2", 2))
    if real == "mesh":
        # A missing sensor in the roster must fail closed even for geometry alone.
        task.client.get.return_value["elements"].append(element("unknown", 3, "mesh", "chunk"))
        packet = Packet("add", 0, (-3, -3, -2, 3, -3, -2, 0, 3, -2), indices=(0, 1, 2))
        task.client.preview.side_effect = lambda v: packet.encode() if v == 3 else patch_data()
    draw = AsyncMock(side_effect=DrawError("provider_error", billed=False))
    monkeypatch.setattr(worker.Atlas, "draw", draw)
    task.client.post.side_effect = [*task.client.post.side_effect, {}]
    await task.run()
    await asyncio.gather(*task.client.cleanups)
    if real is None:
        assert draw.await_args.args[0].simulated is True
        task.estimate.assert_awaited()
    else:
        draw.assert_not_awaited()
        task.estimate.assert_not_awaited()
        path, body = task.client.post.await_args.args
        assert path.endswith("/fail") and body["errorCode"] == "unavailable"
        assert not body["billed"] and task.client.post.await_count == 2


@pytest.mark.parametrize("outcome", ["success", "failure", "cancel"])
async def test_atlas_cleanup_outlives_draw_and_reports_on_same_lease(monkeypatch, outcome):
    task = job({"held", "other", "s"})
    prepare, authorize, success = task.client.post.side_effect
    task.client.post.side_effect = [prepare, authorize, {}, success, {}]
    engine = worker.Atlas("job", datetime.fromisoformat(task.job["deadline"]))
    monkeypatch.setattr(worker, "adapter", lambda *_: engine)
    monkeypatch.setattr(engine, "estimate_usd", lambda bundle: 0.04)
    release = asyncio.Event()

    async def draw(bundle):
        assert task.client.post.await_args.args[1]["atlasFrames"] == len(bundle.photos)
        await engine._remember("op_a", True)
        task.client.post.assert_awaited_with(
            "/jobs/job/progress",
            {"lease": "lease", "stage": "operation", "operationId": "op_a", "terminal": True},
        )
        engine._assets.update(["a", "b"])
        if outcome == "failure":
            raise DrawError("provider_error", billed=False)
        if outcome == "cancel":
            raise asyncio.CancelledError
        return await worker.Simulated("atlas").draw(bundle)

    async def retry():
        assert task.client.post.await_args.args[0].endswith(("/finish", "/fail"))
        await release.wait()
        engine._assets.clear()

    monkeypatch.setattr(engine, "draw", draw)
    monkeypatch.setattr(engine, "retry_cleanup", retry)
    async with asyncio.timeout(5):
        if outcome == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await task.run()
        else:
            await task.run()
        path, body = task.client.post.await_args.args
        if outcome == "success":
            assert path.endswith("/finish") and "unconfirmedAssets" not in body
        else:
            assert path.endswith("/fail")
        assert len(task.client.cleanups) == 1
        release.set()
        await asyncio.gather(*task.client.cleanups)
    task.client.post.assert_awaited_with(
        "/jobs/job/progress",
        {"lease": "lease", "stage": "cleanup", "unconfirmedAssets": 0, "terminal": True},
    )
    assert not task.client.cleanups


@pytest.mark.parametrize("model", ["atlas", "worldverse"])
async def test_hidden_never_enters_ranking_depth_bundle_or_adapter(monkeypatch, model):
    task = job()
    task.job["model"] = model
    fake = worker.Simulated(model)
    fake.draw = AsyncMock(wraps=fake.draw)
    fake.estimate_usd = MagicMock(return_value=0)
    monkeypatch.setattr(worker, "adapter", lambda *_: fake)
    with (
        patch.object(build, "visibility", wraps=build.visibility) as score,
        patch.object(build, "scan_projection", wraps=build.scan_projection) as project,
    ):
        await task.run()
    # With full live coverage Atlas needs no scan ranking. Geometry still counts as a source.
    ranked = {c.args[0].sensor for c in score.call_args_list + project.call_args_list}
    assert ranked == ({"other"} if model == "atlas" else {"other", "s"})
    task.client.thumbnail.assert_awaited_once_with(1)
    task.client.preview.assert_not_awaited()
    assert all(c.args[0] == 1 for c in task.client.original.await_args_list)
    assert task.estimate.await_count == 2
    np.testing.assert_array_equal(
        task.estimate.await_args.args[0], placed().rectify(task.estimate.await_args.args[1])[0]
    )
    bundle = fake.draw.await_args.args[0]
    assert isinstance(bundle, DrawBundle) and fake.estimate_usd.call_args.args[0] is bundle
    assert "held" not in repr(bundle) and all(p.depth.max() < 99 for p in bundle.photos)
    first, authorization, finish = task.client.post.await_args_list
    assert (
        first.args[1]["realPhotoCamera"]["pose"] == POSE
        and first.args[1]["calibrationVersion"] == 1
    )
    assert authorization.args[1]["stage"] == "drawing"
    assert set(authorization.args[1]["sourceSensorIds"]) == {"other", "s", "held"}
    assert finish.args[0].endswith("/finish") and finish.args[1]["modelVersion"] == "Simulated"
    real = Image.open(io.BytesIO(base64.b64decode(finish.args[1]["realPhoto"])))
    np.testing.assert_array_equal(
        real,
        placed(raw=replace(RAW, pixels=255 - RGB)).rectify(placed().windows(single=True)[0])[0],
    )


async def test_deadline_rejection_cancellation_and_ambiguous_paid_error(monkeypatch):
    fake = worker.Simulated("atlas")
    fake.draw = AsyncMock(side_effect=RuntimeError("private"))
    monkeypatch.setattr(worker, "adapter", lambda *_: fake)
    expired = job()
    expired.job["deadline"] = "1970-01-01T00:00:00Z"
    await expired.run()
    assert expired.client.post.await_args.args[1]["errorCode"] == "timeout"
    rejected = job()
    rejected.client.post.side_effect = [{"camera": WIRE}, None, {}]
    await rejected.run()
    assert rejected.client.post.await_args.args[1]["billed"] is False
    fake.draw.assert_not_awaited()
    task = job()
    await task.run()
    fake.draw.assert_awaited_once()
    assert task.client.post.await_args.args[1] == {
        "lease": "lease",
        "errorCode": "internal",
        "billed": True,
        "costUsd": None,
    }
    task = job()
    began = asyncio.Event()

    async def slow():
        began.set()
        await asyncio.Future()

    task.work = slow
    runner = asyncio.create_task(task.run())
    await began.wait()
    runner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await runner
    assert task.client.post.await_args.args[1]["errorCode"] == "cancelled"


def test_conditional_supervisor(tmp_path):
    active = supervisor.Active(["a", "b"])
    active.draw_only = active.draw = frozenset(["a"])
    start = MagicMock(side_effect=lambda *_: MagicMock(pid=1, poll=MagicMock(return_value=None)))
    sup = supervisor.Supervisor("local", tmp_path, poll=lambda _: active, start=start)
    sup.tick(0)
    assert set(sup.groups["a"].children) == {"draw"}
    assert "draw" not in sup.groups["b"].children
    active.draw_only = frozenset()
    sup.tick(1)
    assert "vision" in sup.groups["a"].children
    active.draw = frozenset()
    sup.tick(2)
    assert "draw" not in sup.groups["a"].children


def test_pressure_preserves_a_window_on_fast_streams():
    ring = Ring(10 * RGB.nbytes)
    for t in range(1000, 6000, 33):
        ring.add("a", replace(RAW, stamp=t), t)
    assert isinstance(ring.pick("a", 4000), Frame)


async def test_bridge_publishes_sender_stamp_without_intrinsics():
    from link import Publisher

    sender = MagicMock(level="Idle", native_height=None, intrinsics=None, signal=AsyncMock())
    await Publisher.frame(sender, RGB, 3000)
    assert sender.source.capture_frame.call_args.kwargs["metadata"].user_timestamp == 3000


def test_clock_revision_between_frame_and_depth(monkeypatch):
    room = Room()
    monkeypatch.setattr("draw.room.ms", lambda: 3100)
    person = MagicMock(identity="sensor:a")
    room.ring.add("a", replace(RAW, stamp=3100, sender_ms=3100), 3100)
    room.data(MagicMock(participant=person, topic="pong", data=b'{"sent":3080,"remote":3190}'))
    data = Packet("depth", 3100, width=1, height=1, indices=(2500,)).encode()
    room.data(MagicMock(participant=person, topic="depth", data=data))
    f = room.ring.pick("a", 3000)
    assert f.stamp == 3000 and f.depth.item() == 2.5


def test_scan_prefers_missing_surface_over_duplicate():
    # Narrow views of opposite ends of the same wall.
    live = placed()
    left = replace(live, camera=replace(live.camera, cx=live.camera.width))
    right = replace(live, camera=replace(live.camera, cx=0))
    z = np.full((90, 160), 2, np.float32)
    duplicate = replace(left, version=None, sensor="duplicate", depth=z)
    new = replace(right, version=None, sensor="new", depth=z)
    points = np.array([[-0.5, 0.0, -2], [0.5, 0.0, -2]])
    chosen, _ = build.choose(TARGET_CAMERA, [left], [duplicate, new], wall(), points, 2)
    assert [f.frame.sensor for f in chosen] == ["new", "a"]


@pytest.mark.parametrize("gap", [False, True], ids=["live-only", "unseen-corner"])
def test_atlas_only_adds_unseen_scan_surfaces(gap):
    left = replace(TARGET_CAMERA, fy=800, cx=1280)
    right = replace(left, cx=0)
    live = replace(placed(), camera=left)
    stale = replace(live, sensor="old", version=None)
    corner = replace(stale, sensor="corner", camera=right, rgb=RGB * 0)
    # This scan adds the unseen corner too, but also sees the old position.
    wide = replace(stale, sensor="wide", camera=replace(left, cx=640))
    points = np.array([[-0.5, 0.0, -2], [0.5, 0.0, -2]])
    scans = [wide, stale, corner] if gap else [wide, stale]
    args = TARGET_CAMERA, [live], scans, wall()
    with patch("draw.frames.sharpness", wraps=frames.sharpness) as sharp:
        chosen, skipped = build.choose(*args, points, 16, strict_scans=True)
    assert [id(c.args[0]) for c in sharp.call_args_list] == (
        [id(live.rgb), id(corner.rgb)] if gap else [id(live.rgb)]
    )
    assert [c.frame.sensor for c in chosen] == (["corner", "a"] if gap else ["a"])
    assert not skipped
    unknown, _ = build.choose(*args, points[:0], 16, strict_scans=True)
    assert [c.frame.sensor for c in unknown] == ["a"]


@pytest.mark.parametrize("known", [False, True])
def test_atlas_scan_only_preserves_ranking_and_limit(known):
    scans = [replace(placed(str(i)), version=None, stamp=i) for i in range(18)]
    points = np.array([[0.0, 0.0, -2]]) if known else np.empty((0, 3))
    args = TARGET_CAMERA, [], scans, wall(), points, 16
    original, _ = build.choose(*args)
    selected, skipped = build.choose(*args, strict_scans=True)
    assert len(selected) == (1 if known else 16) and not skipped
    assert [p.frame.sensor for p in selected] == [p.frame.sensor for p in original]


def test_atlas_caps_live_windows_and_skips_only_unused_sensors():
    live = [placed(str(i)) for i in range(10)]
    assert len(live[0].windows()) == 2
    args = TARGET_CAMERA, live, [], wall(), np.array([[0.0, 0.0, -2]]), 16
    original, _ = build.choose(*args)
    selected, skipped = build.choose(*args, strict_scans=True)
    assert len(selected) == 8
    assert [(c.frame.sensor, c.window.cx, c.window.cy) for c in selected] == [
        (c.frame.sensor, c.window.cx, c.window.cy) for c in original[:8]
    ]
    used = {c.frame.sensor for c in selected}
    assert [(s.sensor_id, s.reason) for s in skipped] == [
        (f.sensor, "over_limit") for f in live if f.sensor not in used
    ]


@pytest.mark.parametrize("model", ["atlas", "worldverse"])
async def test_worker_scan_mix_and_full_depth_reference(monkeypatch, model):
    task = job()
    task.job["model"] = model
    fake = worker.Simulated(model)
    fake.draw = AsyncMock(wraps=fake.draw)
    monkeypatch.setattr(worker, "adapter", lambda *_: fake)
    scans = [replace(placed(f"s{i}"), version=None) for i in range(2)]
    mesh = wall()
    monkeypatch.setattr(worker, "read_scene", AsyncMock(return_value=(scans, mesh, {"s0", "s1"})))
    with patch.object(build, "depth_factor", wraps=build.depth_factor) as factor:
        await task.work()
    bundle = fake.draw.await_args.args[0]
    assert factor.call_count == 2
    for call in factor.call_args_list:
        assert call.args[2] is mesh and call.args[3] is scans
    assert [p.depth_scale for p in bundle.photos if p.source == "live"] == [2, 2]
    ids = [p.sensor_id for p in bundle.photos]
    if model == "atlas":
        assert ids == ["other", "other"]
    else:
        assert ids == ["s0", "other", "other"]
        assert bundle.photos[0].depth_source == "model3d"


async def test_no_scan_or_live_is_unbilled_and_small_face_occludes_large():
    with pytest.raises(DrawError, match="no_context") as exc:
        await build.build(TARGET_CAMERA, 0, [], [], [], None, 1, AsyncMock())
    assert not exc.value.billed
    mesh = wall()
    mesh.triangles = np.concatenate(
        [mesh.triangles, [[[-0.02, -0.02, -1], [0.02, -0.02, -1], [0, 0.02, -1]]]]
    )
    mesh.uv = np.zeros((2, 3, 2))
    view = render(mesh, placed().camera)
    assert view.depth[44, 79] == 1 and view.depth[44, 90] == 2


async def test_scan_only_job_and_hidden_missing_fail_closed():
    task = job()
    task.simulate = True
    task.client.evidence.return_value = collect(Ring(), [], 3000, "held")
    await task.run()
    assert task.client.post.await_args.args[1]["errorCode"] == "no_frame"
    task.client.get.assert_not_called()
    task = job()
    task.simulate = True
    task.job["hiddenSensorId"] = None
    task.client.evidence.return_value = collect(Ring(), [], 3000, None)
    await task.run()
    url, body = task.client.post.await_args.args
    assert url.endswith("/finish") and body["realPhoto"] is None
    task.estimate.assert_not_called()


async def test_fused_uses_scan_color_only():
    from draw.scene import fused

    packet = Packet("add", 0, (-1, -1, -2, 1, -1, -2, 0, 1, -2), indices=(0, 1, 2))
    scan = replace(
        placed(), version=None, rgb=np.full_like(RGB, 77), depth=np.array([[2]], np.float32)
    )
    mesh = fused([(element("s"), packet.encode())], [scan])
    assert render(mesh, scan.camera).rgb[45, 80].tolist() == [77, 77, 77]


async def test_simulated_chair_and_replay(tmp_path):
    from sim.draw import scenario

    report = await scenario(1, tmp_path)
    assert report["simulated"] and report["hidden_excluded"]
    assert report["live"]["photos"] == 3
    for source in ("live", "scan"):
        assert report[source]["chair_pixels_exact"] and sum(report[source]["chair_pixels"])
        assert report[source]["reprojection_px"]["max"] < 0.5
    replay = DrawBundle.load(tmp_path)
    assert replay.simulated is True and replay.photos[-1].depth_source == "estimated"
    for photo in replay.photos:
        if photo.source == "live":
            assert photo.depth_scale == pytest.approx(1 / 0.55, rel=0.03)


def test_portrait_phone_waits_for_its_own_orientation():
    raw = replace(
        RAW,
        calibration=None,
        pixels=np.rot90(RGB, -1),
        moving=True,
        phone_orientation=(np.array([0.6, 1.0, 0.5, 0.5]), 90),
    )
    assert raw.place("phone") == "no_pose"
    frame = placed("phone", replace(raw, pose=tuple(POSE)))
    np.testing.assert_array_equal(frame.rgb, RGB)
    assert (frame.camera.fx, frame.camera.fy, frame.camera.cx, frame.camera.cy) == (96, 90, 80, 45)
    assert frame.live and frame.version is None


async def test_worker_cancels_pending_work_on_lease_loss():
    import aiohttp

    task = job()
    event = asyncio.Event()
    cancelled = asyncio.Event()

    async def drawing():
        event.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    async def lost():
        await event.wait()
        raise aiohttp.ClientError

    task.work = drawing
    task.watch = lost
    await task.run()
    assert cancelled.is_set() and task.client.post.await_args.args[0].endswith("/fail")


def test_upright_full_live_view_and_sliding_scan():
    pose = np.eye(4)
    pose[:3, :3] = [[0, 1, 0], [1, 0, 0], [0, 0, -1]]
    c = Camera(640, 480, 400, 400, 300, 211, pose)
    z = np.arange(480 * 640, dtype="f").reshape(480, 640)
    rgb = np.full((480, 640, 3), 163, np.uint8)
    frame = Frame("a", 3000, rgb, c, z, version=1).upright()
    np.testing.assert_array_equal(frame.depth, np.rot90(z))
    assert frame.camera.c2w[1, 1] == -1
    windows = frame.windows()
    assert len(windows) == 3
    assert all(w.fx == w.fy and w.size == (1280, 720) for w in windows)
    assert windows[1].cy == pytest.approx((windows[0].cy + windows[-1].cy) / 2)
    scans = replace(frame, version=None).windows()
    assert len(scans) == 5
    assert scans[2].cy == pytest.approx(windows[1].cy)
    for w in windows:
        image, d = frame.rectify(w)
        assert image.min() == 163 and d is not None
    assert frame.rectify(windows[0])[1][0, 0] == z[0, -1]
    assert frame.rectify(windows[-1])[1][-1, -1] == z[-1, 0]


def test_only_unused_live_sensors_skipped_and_unseen_scans_do_not_take_slots():
    good = placed()
    away = replace(good, sensor="away", camera=replace(good.camera, c2w=np.eye(4)))
    scan = replace(away, version=None, sensor="back")
    pts = np.array([[0.0, 0.0, -2.0]])
    chosen, skipped = build.choose(TARGET_CAMERA, [good], [scan], wall(), pts, 2)
    assert len(chosen) == 2 and not skipped
    assert all(f.frame.sensor == "a" for f in chosen)
    chosen, skipped = build.choose(TARGET_CAMERA, [good, away], [scan], wall(), pts, 1)
    assert [s.sensor_id for s in skipped] == ["away"]
    assert build.choose(TARGET_CAMERA, [], [scan], wall(), pts[:0], 1)[0]
    assert not build.choose(TARGET_CAMERA, [], [scan], wall(), pts, 1)[0]
    chosen, skipped = build.choose(TARGET_CAMERA, [away], [scan], wall(), pts, 1)
    assert chosen[0].frame.sensor == "away" and not skipped


@pytest.mark.parametrize("missing", ["WORLDLABS_API_KEY", "ATLAS_USD_PER_PICTURE"])
async def test_unconfigured_before_any_upload(monkeypatch, missing):
    monkeypatch.setenv("WORLDLABS_API_KEY", "test")
    monkeypatch.setenv("ATLAS_USD_PER_PICTURE", "0.1")
    monkeypatch.delenv(missing)
    task = job()
    await task.run()
    task.client.evidence.assert_not_awaited()
    task.estimate.assert_not_called()
    assert task.client.post.await_args.args[1] == {
        "lease": "lease",
        "errorCode": "unavailable",
        "billed": False,
        "costUsd": None,
    }


@pytest.mark.parametrize(
    ("name", "code"),
    [("atlas", "provider_error"), ("worldverse", "timeout"), ("worldverse", "provider_error")],
)
async def test_registry_ambiguous_billing_through_fail(monkeypatch, name, code):
    from draw import worldverse
    from draw.atlas import Atlas, AtlasError

    monkeypatch.setenv("WORLDLABS_API_KEY", "test")
    monkeypatch.setenv("ATLAS_USD_PER_PICTURE", "0.1")
    monkeypatch.setenv("ATLAS_REAL_PHOTOS", "on")
    task = job()
    task.job["model"] = name
    task.client.post.side_effect = [*task.client.post.side_effect, {}]
    monkeypatch.setattr(worker, "read_scene", AsyncMock(return_value=([], wall(), set())))
    if name == "atlas":
        transport = AsyncMock(side_effect=AtlasError(code, None, "transport"))
        monkeypatch.setattr(Atlas, "_request", transport)
    else:
        transport = AsyncMock(side_effect=DrawError(code, billed=True))
        monkeypatch.setattr(worldverse, "_request", transport)
    await task.run()
    transport.assert_awaited()
    path, body = task.client.post.await_args.args
    assert path.endswith("/fail")
    assert body == {
        "lease": "lease",
        "errorCode": code,
        "billed": True,
        "costUsd": None if name == "atlas" else 1,
    }
    await asyncio.gather(*task.client.cleanups)


async def test_boost_and_resolution_change_in_one_job():
    room = Room()
    send = AsyncMock()
    room.connection = MagicMock(remote_participants={"sensor:a": 1, "sensor:b": 2, "viewer:v": 3})
    room.connection.local_participant.publish_data = send
    client = worker.Client("", MagicMock(), room)
    client.get = AsyncMock(return_value=[{"id": i, "calibration": CAL} for i in ("a", "b")])
    for sid in ("a", "b"):
        room.ring.add(sid, replace(RAW, pixels=cv2.resize(RGB, (640, 360)), stamp=2900), 3000)
    room.ring.add("a", replace(RAW, pixels=cv2.resize(RGB, (1280, 720)), stamp=3020), 3050)
    task = job()
    snapshot = await client.evidence(3000, None)
    assert [frame.camera.size for frame in snapshot.live] == [(1280, 720), (640, 360)]
    task.client.evidence.return_value = snapshot
    task.job["hiddenSensorId"] = None
    task.simulate = True
    await task.run()
    assert task.client.post.await_args.args[0].endswith("/finish")
    assert [json.loads(c.args[0]) for c in send.await_args_list] == [
        {"sensorId": i, "ms": 6000} for i in ("a", "b")
    ]
    assert all(c.kwargs["topic"] == "boost" for c in send.await_args_list)
    assert not room.until and not room.ring.frames and room.ring.used == 0


async def test_only_selected_scan_decodes_original():
    image = io.BytesIO()
    Image.new("RGB", (1920, 1080), color="white").save(image, "JPEG")
    data = patch_data()[:28] + image.getvalue()
    frames, _, _ = await read_scene(
        [element(str(i), i) for i in range(128)], AsyncMock(return_value=data), None
    )
    assert all("thumbnail" not in vars(f) for f in frames)
    # These tied views all need a thumbnail. Only one full JPEG may be decoded.
    sizes = []
    convert = Image.Image.convert

    def converted(image, *args, **kwargs):
        sizes.append(image.size)
        return convert(image, *args, **kwargs)

    with patch.object(Image.Image, "convert", converted):
        bundle = await build.build(TARGET_CAMERA, 3000, [], frames, [], wall(), 1, AsyncMock())
    assert sizes.count((1920, 1080)) == 1
    assert all(max(f.thumbnail.shape) <= 320 for f in frames)
    assert bundle.photos[0].rgb.shape == (720, 1280, 3)


@pytest.mark.parametrize(
    ("w", "h", "count"),
    [(640, 360, 1), (1920, 1080, 1), (640, 480, 2), (480, 640, 3), (1920, 360, 3)],
)
def test_windows_cover_both_ends_without_padding(w, h, count):
    camera = Camera(w, h, 300, 300, w / 2, h / 2, TARGET_CAMERA.c2w)
    raw = Frame("a", 3000, np.full((h, w, 3), 125, np.uint8), camera, version=1)
    windows = raw.windows()
    assert len(windows) == count
    for window in windows:
        assert raw.rectify(window)[0].min() == 125
    for y, x in [(0.5, 0.5), (h - 0.5, w - 0.5)]:
        point = camera.unproject(np.array([x, y, 2]))
        assert any(
            (win.project(point)[:2] >= 0).all() and (win.project(point)[:2] < win.size).all()
            for win in windows
        )


@pytest.mark.parametrize("radial", [(-0.08, 0.02), (-0.25, 0), (0.15, -0.01)])
def test_distorted_off_center_all_samples_are_valid(radial):
    raw = placed(raw=replace(RAW, pixels=np.full_like(RGB, 255)))
    raw = replace(raw, radial=radial)
    for win in raw.windows():
        assert raw.rectify(win)[0].min() == 255


async def test_no_live_chair_observations(tmp_path):
    from sim.draw import scenario

    report = await scenario(0, tmp_path)
    assert report["live"]["chair_pixels_exact"] is None
    assert report["scan"]["chair_pixels_exact"] is True


@pytest.mark.parametrize("status", [404, 409])
async def test_watch_only_stops_for_lost_lease(monkeypatch, status):
    import aiohttp

    task = job()
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    task.send = AsyncMock(
        side_effect=[
            aiohttp.ServerDisconnectedError(),
            TimeoutError(),
            aiohttp.ClientResponseError(MagicMock(), (), status=503),
            None,
            aiohttp.ClientResponseError(MagicMock(), (), status=status),
        ]
    )
    with pytest.raises(aiohttp.ClientResponseError) as lost:
        await task.watch()
    assert lost.value.status == status and task.send.await_count == 5


async def test_finish_retries_the_same_result_without_another_draw(monkeypatch):
    import aiohttp

    task = job()
    task.watch = asyncio.Event().wait
    task.simulate = True
    prepare, authorize, success = task.client.post.side_effect
    task.client.post.side_effect = [
        prepare,
        authorize,
        TimeoutError(),
        aiohttp.ServerDisconnectedError(),
        aiohttp.ClientResponseError(MagicMock(), (), status=502),
        success,
    ]
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    await task.run()
    attempts = task.client.post.await_args_list[2:]
    assert len(attempts) == 4 and attempts[0].args[0].endswith("/finish")
    assert attempts == [attempts[0]] * 4
    assert [c.args[0] for c in asyncio.sleep.await_args_list] == [1, 2, 4]


async def test_idle_stream_drains_and_phone_needs_its_own_notice(monkeypatch):
    room = Room()
    room.roster["a"] = {"id": "a", "kind": "phone", "calibration": None}
    person = MagicMock(identity="sensor:a")
    monkeypatch.setattr("draw.room.ms", lambda: 3000)
    convert = MagicMock(return_value=RGB)
    monkeypatch.setattr("draw.room.full_range_rgb", convert)
    monkeypatch.setattr("draw.room.yuv_planes", lambda _: (RGB[..., 0],) * 3)

    def notice(topic, data):
        room.data(MagicMock(participant=person, topic=topic, data=data))

    async def events():
        notice("frame", b'{"ms":2999,"k":[1,1,0.5,0.5]}')
        notice("pose", Packet("pose", 3000, tuple(POSE)).encode())
        for end in (0, 4000, 2999):
            room.until = end
            event = MagicMock(rotation=0)
            event.metadata.user_timestamp = 3000
            yield event

    stream = MagicMock(aclose=AsyncMock())
    stream.__aiter__.side_effect = events
    monkeypatch.setattr("draw.room.rtc.VideoStream", lambda *a, **k: stream)
    await room.video("a", MagicMock())
    # An open view keeps every frame but converts only those a draw looks at.
    assert room.ring.frames["a"]
    convert.assert_not_called()
    assert room.ring.pick("a", 3000) == "no_pose"
    convert.assert_called_once()
    notice("frame", b'{"ms":3000,"k":[0.6,1,0.5,0.5]}')
    notice("depth", Packet("depth", 3000, width=1, height=1, indices=(1250,)).encode())
    sensor = room.roster["a"]
    assert collect(room.ring, [sensor], 3000, None).skipped[0].reason == "unplaced"
    frame = collect(room.ring, [sensor | {"placed": True}], 3000, None).live[0]
    assert frame.camera.fx == 96 and frame.depth.item() == 1.25
    http = MagicMock()
    http.get.return_value.__aenter__.return_value = MagicMock(json=AsyncMock(return_value=["a"]))
    client = worker.Client("local", http, room)
    client.get = AsyncMock(return_value=[sensor])
    held = (await client.evidence(3000, "a")).held
    http.get.assert_called_once_with("local/draw/phones")
    assert held.camera.fx == 96 and held.depth is None
    assert convert.call_count == 3  # One measurement and two selections.


async def test_fixed_camera_keeps_the_colour_its_frame_arrived_with(monkeypatch):
    room = Room()
    room.roster["a"] = {"id": "a", "kind": "tapo", "calibration": CAL}
    monkeypatch.setattr("draw.room.ms", lambda: 3000)
    monkeypatch.setattr("draw.room.yuv_planes", lambda _: (RGB[..., 0],) * 3)
    convert = MagicMock(return_value=RGB)
    monkeypatch.setattr("draw.room.decoded_rgb", convert)
    room.until = 4000
    first, second = sorted(COLORS)[:2]
    room.colors.by_sensor["a"] = first

    async def events():
        event = MagicMock(rotation=0)
        event.metadata.user_timestamp = 3000
        yield event

    stream = MagicMock(aclose=AsyncMock())
    stream.__aiter__.side_effect = events
    monkeypatch.setattr("draw.room.rtc.VideoStream", lambda *a, **k: stream)
    await room.video("a", MagicMock())
    room.colors.by_sensor["a"] = second
    convert.assert_not_called()
    raw = room.ring.frames["a"][3000]
    assert raw.rgb is RGB and raw.size == 3 * RGB[..., 0].nbytes
    assert convert.call_args.kwargs == {"color": first}


async def test_sigterm_cancels_worker_and_reports_failure(monkeypatch):
    import signal

    from draw import __main__ as entry

    task = job()
    began = asyncio.Event()

    async def drawing():
        began.set()
        await asyncio.Future()

    task.work = drawing
    monkeypatch.setattr(entry, "run", lambda *_: task.run())
    register = MagicMock()
    monkeypatch.setattr(asyncio.get_running_loop(), "add_signal_handler", register)
    runner = asyncio.create_task(entry.main("local", True))
    await began.wait()
    sig, cancel = register.call_args.args
    assert sig == signal.SIGTERM
    cancel()
    with pytest.raises(asyncio.CancelledError):
        await runner
    assert task.client.post.await_args.args[1]["errorCode"] == "cancelled"


def test_oldest_of_150_scans_wins_on_coverage():
    scan = replace(placed(), version=None)
    narrow = replace(scan, camera=replace(scan.camera, fx=800, fy=800))
    scans = [scan] + [replace(narrow, stamp=i) for i in range(149)]
    points = np.array([[0.0, 0, -2], [0.5, 0, -2]])
    chosen, _ = build.choose(TARGET_CAMERA, [], scans, wall(), points, 1)
    assert chosen[0].frame.stamp == scan.stamp


async def test_parallel_read_capture_and_approved_depth(monkeypatch):
    task = job({"held", "other", "s"})
    engine = worker.Atlas("test", datetime.fromisoformat(task.job["deadline"]))
    monkeypatch.setattr(worker, "adapter", lambda *_: engine)
    monkeypatch.setattr(engine, "estimate_usd", lambda _: 0)
    monkeypatch.setattr(engine, "draw", worker.Simulated("atlas").draw)
    check = MagicMock(wraps=engine.check_inputs)
    monkeypatch.setattr(engine, "check_inputs", check)
    reading = asyncio.Event()
    estimated = asyncio.Event()

    async def read(version):
        reading.set()
        await estimated.wait()
        return patch_data()

    async def capture(*args):
        await reading.wait()
        return task.client.evidence.return_value

    async def estimate(*args):
        check.assert_called_with(True)
        estimated.set()
        return task.estimate.return_value

    task.client.thumbnail.side_effect = read
    task.client.post.side_effect = [*task.client.post.side_effect, {}]
    task.client.evidence.side_effect = capture
    task.estimate.side_effect = estimate
    async with asyncio.timeout(5):
        await task.run()
    assert task.client.post.await_args.args[0].endswith("/finish")
    await asyncio.gather(*task.client.cleanups)
    assert task.estimate.await_count == 2
    assert set(task.steps.seconds) == {
        "capture",
        "read_scan",
        "choose_photos",
        "live_depth",
        "scan_photos",
        "authorize",
        "model",
        "finish",
    }


async def test_read_failure_drains_downloads_and_capture():
    task = job()
    task.simulate = True
    task.client.get.return_value = snapshot(*(element("s", i) for i in range(40)))
    active = 0
    full = asyncio.Event()
    cancelled = asyncio.Event()

    async def capture(*args):
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    async def preview(i):
        nonlocal active
        active += 1
        if active == 4:
            full.set()
        try:
            await full.wait()
            if i == 0:
                raise ValueError
            await asyncio.Future()
        finally:
            active -= 1

    task.client.evidence.side_effect = capture
    task.client.thumbnail.side_effect = preview
    async with asyncio.timeout(3):
        await task.run()
    assert cancelled.is_set() and not active and task.client.thumbnail.await_count == 4
    assert task.client.heartbeat.await_args.kwargs["step"] == "read_scan"
    assert task.client.post.await_args.args[1]["errorCode"] == "invalid_bundle"


async def test_step_timeout_reports_timings_and_stops_thread(monkeypatch, capsys):
    import threading

    from draw.steps import BUDGET
    from register.mesh import checkpoint

    task = job()
    task.simulate = True
    stopped = threading.Event()

    def slow(*args, **kwargs):
        try:
            while True:
                checkpoint()
        finally:
            stopped.set()

    monkeypatch.setitem(BUDGET, "choose_photos", 0.2)
    monkeypatch.setattr(build, "choose", slow)
    await task.run()
    assert stopped.wait(1)
    assert task.client.post.await_args.args[1]["errorCode"] == "timeout"
    fields = task.client.heartbeat.await_args.kwargs
    assert fields["step"] == "choose_photos"
    assert fields["stepSeconds"].keys() >= {"read_scan", "capture", "choose_photos"}
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert all(set(e) == {"event", "worker", "scene", "step", "ms", "ok"} for e in events)
    assert any(e["step"] == "choose_photos" and not e["ok"] for e in events)


async def test_legacy_api_rejects_diagnostics_only():
    import aiohttp

    task = job()
    task.simulate = True
    task.client.heartbeat.side_effect = aiohttp.ClientResponseError(MagicMock(), (), status=422)
    responses = task.client.post.side_effect
    task.client.post.side_effect = lambda path, body: (
        None if path.endswith("/heartbeat") else next(responses)
    )
    await task.run()
    task.client.heartbeat.assert_awaited_once()
    assert task.client.post.await_args.args[0].endswith("/finish")
    assert any(
        c.args[0].endswith("/heartbeat") and c.args[1] == {"lease": "lease"}
        for c in task.client.post.await_args_list
    )


@pytest.mark.parametrize("broken", [False, True])
async def test_idle_asks_for_work_alone_and_a_claim_reads_who_is_there(monkeypatch, broken):
    calls = []

    async def step(name, result=None, error=None):
        calls.append(name)
        if error:
            raise error
        return result

    client = Mock(warm_until=0)
    client.post = lambda path, body: step("claim", claims.pop(0))
    client.refresh = lambda: step("roster", error=aiohttp.ClientError() if broken else None)
    monkeypatch.setattr(worker, "Job", lambda *a: Mock(run=lambda: step("job")))
    claims = [None, None, {"lease": "l", "job": {}}]
    for _ in range(3):
        await worker.poll(client, AsyncMock(), False)
    assert calls == ["claim", "claim", "claim", "roster", "job"]
    assert worker.CLAIM_EVERY_S >= 4


@pytest.mark.parametrize("model", ["atlas", "worldverse"])
async def test_auto_photo_limit(model):
    task = job()
    task.client.prepared = {}
    task.job.update(automatic=True, model=model, hiddenSensorId=None)
    task.client.evidence.return_value = replace(
        task.client.evidence.return_value, live=[placed(str(i)) for i in range(8)], held=None
    )
    bundle, _, _ = await task.prepare(worker.Simulated(model))
    assert len(bundle.photos) == 6
    assert task.estimate.await_count <= 6


async def test_depth_call_only_sends_misses_in_view_order():
    estimate = depth.metric("local")
    data = io.BytesIO()
    np.savez(data, metric_raw=np.ones((1, 3, 4)))
    remote = estimate.remote = AsyncMock(return_value=data.getvalue())
    cache = {}
    fixed = placed()
    camera = fixed.camera
    first = await build.live_inputs([(3, fixed, camera)], estimate, cache)
    new = replace(fixed, sensor="new", rgb=RGB // 2)
    measured = replace(fixed, sensor="measured", depth=np.full((3, 4), 2, np.float32))
    moving = replace(fixed, sensor="moving", moving=True, rgb=RGB * 0)
    views = [(7, moving, camera), (3, fixed, camera), (2, measured, camera), (1, new, camera)]
    data = io.BytesIO()
    np.savez(data, metric_raw_0=np.ones((1, 4, 5)), metric_raw_1=np.full((1, 6, 7), 3))
    remote.return_value = data.getvalue()
    inputs = await build.live_inputs(views, estimate, cache)
    assert remote.await_count == 2
    remote.assert_awaited_with([depth.jpeg(inputs[i][0], camera.width, 95) for i in (7, 1)], True)
    assert inputs[3][1] is first[3][1]
    np.testing.assert_array_equal(inputs[2][1], 2)
    for i, h, w, raw in [(7, 4, 5, 1), (1, 6, 7, 3)]:
        scale = (camera.fx * w / camera.width + camera.fy * h / camera.height) / 600
        assert inputs[i][2] == scale
        np.testing.assert_array_equal(inputs[i][1], np.float32(raw * scale))
    assert set(cache) == {build.view_key(f, camera) for f in (fixed, new)}
    await build.live_inputs([views[1], views[3]], estimate, cache)
    assert remote.await_count == 2


async def test_fixed_depth_reuses_only_unchanged_views_with_same_calibration():
    cache = {}
    estimate = AsyncMock(return_value=(np.ones((720, 1280), np.float32), 1.0))
    frame = replace(placed(), rgb=RGB // 2)

    async def prepare(f):
        return (await build.live_inputs([(0, f, f.windows()[0])], estimate, cache))[0]

    first = await prepare(frame)
    same = await prepare(replace(frame, stamp=3100, rgb=frame.rgb + 20))
    assert same[1] is first[1] and estimate.await_count == 1
    assert (same[0] > first[0]).all()
    identical = await prepare(replace(frame, stamp=3200, rgb=frame.rgb + 20))
    assert identical[0] is same[0]
    # Gradual change must accumulate against the original frame.
    for offset in (8, 24):
        rgb = frame.rgb.copy()
        rgb[:, :80] += offset
        await prepare(replace(frame, rgb=rgb))
    assert estimate.await_count == 2
    await prepare(replace(frame, rgb=rgb, version=2))
    await prepare(replace(frame, rgb=rgb, version=2, moving=True))
    assert estimate.await_count == 4 and not cache


async def test_warm_claim_uses_ring_renews_and_cools(monkeypatch):
    room = Room()
    room.boost = AsyncMock()
    client = worker.Client("", MagicMock(), room)
    client.get = AsyncMock(return_value=[{"id": "a", "calibration": CAL}])
    client.post = AsyncMock(side_effect=[{"job": {"automatic": True}}, None])
    monkeypatch.setattr(worker, "Job", lambda *a: Mock(run=AsyncMock()))
    monkeypatch.setattr(worker, "ms", lambda: 4000)
    estimate = AsyncMock()
    await worker.poll(client, estimate, False)
    await asyncio.sleep(0)
    assert room.until == 64000 and room.ring.budget == 192 << 20
    assert room.boost.await_count == 1
    for stamp in [1999, 3000, 4000]:
        room.ring.add("a", replace(RAW, stamp=stamp), 4000)
    assert list(room.ring.frames["a"]) == [3000, 4000]
    await worker.poll(client, estimate, False)
    client.post.assert_awaited_with("/claim", {"warm": True})
    evidence = await client.evidence(3000, None)
    assert evidence.live[0].stamp == 3000 and room.ring.used
    estimate.assert_not_called()
    await client.cool()
    assert not room.until and not room.ring.used and client.renewal is None


async def test_warm_timer_runs_from_completion_and_stops_renewing(monkeypatch):
    now = 10_000
    room = Room()
    room.boost = AsyncMock()
    client = worker.Client("", MagicMock(), room)
    monkeypatch.setattr(worker, "ms", lambda: now)

    async def tick(delay):
        nonlocal now
        now += round(delay * 1000)

    monkeypatch.setattr(worker.asyncio, "sleep", tick)
    client.warm(through=610_000)
    assert room.until == 610_000
    now += 90_000
    client.warm()
    assert room.until == 160_000
    room.ring.add("a", replace(RAW, stamp=now), now)
    await client.renewal
    assert room.boost.await_count == 15
    assert now == 160_000 and not room.until and not room.ring.used and not client.renewal


async def test_claims_wake_once_and_keep_four_second_poll_when_warm(monkeypatch):
    room = Room()
    room.connection = Mock()
    client = Mock(room=room, warm_until=10**15, renewal=Mock())
    packet = Mock(topic="draw-ready", data=b"{}", participant=Mock(identity="viewer:test"))
    for bad in (Mock(topic="unknown"), Mock(topic="draw-ready", data=b'{"job":1}')):
        bad.participant = packet.participant
        room.data(bad)
    room.data(Mock(topic="draw-ready", data=b"{}", participant=Mock(identity="sensor:fake")))
    assert not room.requested.is_set()

    clock = 0.0
    calls = []
    monkeypatch.setattr(worker, "monotonic", lambda: clock)
    listener = asyncio.Future()
    waits = iter([0.25, 0.5, 4.0, 8.0])

    async def wait(timeout):
        nonlocal clock
        target = next(waits)
        assert clock + timeout == (4 if target <= 4 else 8)
        clock = target
        if target < 4:
            for _ in range(20):
                room.data(packet)
        if target == 8:
            listener.set_result(None)

    async def claim(*_):
        calls.append(clock)
        return False

    monkeypatch.setattr(worker, "poll", claim)
    monkeypatch.setattr(room, "wait_for_draw", wait)
    await worker.claims(client, AsyncMock(), False, listener)
    # First poll, one extra claim for the burst, lost notice caught by fallback.
    assert calls == [0, 0.25, 4]


async def test_notices_during_job_wait_for_one_immediate_followup(monkeypatch):
    room = Room()
    room.connection = Mock()
    listener = asyncio.Future()
    release = asyncio.Event()
    started = asyncio.Event()
    calls = []

    async def claim(*_):
        calls.append(1)
        if len(calls) == 1:
            started.set()
            await release.wait()
            return True
        assert not room.requested.is_set()
        listener.set_result(None)
        return False

    monkeypatch.setattr(worker, "poll", claim)
    task = asyncio.create_task(worker.claims(Mock(room=room), AsyncMock(), False, listener))
    await started.wait()
    for _ in range(20):
        room.requested.set()
        await asyncio.sleep(0)
    assert len(calls) == 1
    release.set()
    await asyncio.wait_for(task, timeout=1)
    assert len(calls) == 2


async def test_lost_notice_runs_the_job_on_the_next_warm_poll(monkeypatch):
    room = Room()
    room.connection = Mock()
    client = Mock(room=room, warm_until=10**15)
    client.post = AsyncMock(side_effect=[None, {"job": {"automatic": True}}, None])
    listener = asyncio.Future()
    clock = 0.0
    run_job = AsyncMock()
    monkeypatch.setattr(worker, "Job", lambda *_: Mock(run=run_job))
    monkeypatch.setattr(worker, "monotonic", lambda: clock)

    async def wait(timeout):
        nonlocal clock
        assert timeout == 4 and not room.requested.is_set()
        if clock:
            listener.set_result(None)
        clock += timeout

    monkeypatch.setattr(room, "wait_for_draw", wait)
    await worker.claims(client, AsyncMock(), False, listener)
    run_job.assert_awaited_once()
    assert client.post.await_count == 3
    client.post.assert_awaited_with("/claim", {"warm": True})


def test_automatic_bench_accounts_for_delivery_and_rounds_up_browser_reads():
    from collections import Counter

    from sim.draw_bench import auto_totals

    times = {"to_bundle": 1, "to_finish": 6}
    calls = Counter(claim=2, finish=1)
    notice = auto_totals(times, calls, 0.05, online=True)
    fallback = auto_totals(times, calls, 2, online=False)
    assert notice["requested_to_bundle"] == 1.05
    assert fallback["requested_to_finish"] == 8
    assert notice["browser_requests"]["job"] == 2
    assert fallback["browser_requests"]["job"] == 6
    assert notice["worker_requests"] == fallback["worker_requests"] == calls


async def test_auto_steps_only_logged_and_watch_renews_plain_lease(monkeypatch, capsys):
    task = job()
    task.job["automatic"] = True

    async def work():
        async with worker.step("capture"):
            raise ValueError

    monkeypatch.setattr(task, "work", work)
    await task.run()
    assert json.loads(capsys.readouterr().out)["step"] == "capture"
    assert "capture" in task.steps.seconds
    task.client.heartbeat.assert_not_awaited()
    assert [c.args[0] for c in task.client.post.await_args_list] == ["/jobs/job/fail"]

    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    task.client.post.side_effect = aiohttp.ClientResponseError(MagicMock(), (), status=409)
    with pytest.raises(aiohttp.ClientResponseError):
        await task.watch()
    sleep.assert_awaited_once_with(10)
    task.client.post.assert_awaited_with("/jobs/job/heartbeat", {"lease": "lease"})
    task.client.heartbeat.assert_not_awaited()


@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("outcome", ["finish", "fail", "cancelled"])
async def test_settled_notice_after_job_only(monkeypatch, automatic, outcome):
    room = Room()
    room.connection = MagicMock()
    room.connection.remote_participants = {
        "viewer:a": Mock(),
        "sensor:b": Mock(),
        "viewer:c": Mock(),
    }
    publish = AsyncMock()
    room.connection.local_participant.publish_data = publish
    client = Mock(room=room, warm_until=0, refresh=AsyncMock())
    client.post = AsyncMock(
        side_effect=[
            None,
            {
                "lease": "lease",
                "job": {
                    "automatic": automatic,
                    "id": "job",
                    "model": "atlas",
                    "deadline": (datetime.now(UTC) + timedelta(seconds=30)).isoformat(),
                },
            },
            {},
        ]
    )

    async def work(self):
        publish.assert_not_awaited()
        if outcome == "cancelled":
            raise asyncio.CancelledError
        if outcome == "fail":
            raise ValueError
        await self.send("finish")

    monkeypatch.setattr(worker.Job, "work", work)
    assert not await worker.poll(client, AsyncMock(), False)
    publish.assert_not_awaited()
    if outcome == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await worker.poll(client, AsyncMock(), False)
    else:
        assert await worker.poll(client, AsyncMock(), False)
    assert client.post.await_args.args[0].endswith("/finish" if outcome == "finish" else "/fail")
    publish.assert_awaited_once_with(
        b"{}", topic="draw-settled", reliable=True, destination_identities=["viewer:a", "viewer:c"]
    )


async def test_restart_only_cleans_pending_operations(monkeypatch):
    client = MagicMock(spec=worker.Client)
    client.preload = worker.Preload(client)
    client.get.return_value = [
        {
            "jobId": "old",
            "lease": "original",
            "operationId": None,
            "camera": WIRE,
            "start": 100,
            "end": 200,
            "frames": 3,
        },
        {
            "jobId": "known",
            "lease": "second",
            "operationId": "op_b",
            "camera": WIRE,
            "start": 200,
            "end": 300,
            "frames": 1,
        },
    ]

    async def cleanup(engine):
        assert engine.leftover == 1
        if not engine.operation:
            assert engine._search[:2] == (100, 200) and engine._search[3] == 3
            await engine._remember("op_a", False)
        engine.terminal = True
        engine._unresolved = engine.operation == "op_b"

    monkeypatch.setattr(worker.Atlas, "retry_cleanup", cleanup)
    await worker.recover(client)
    client.get.assert_awaited_once_with("/draw/cleanup")
    assert [call.args for call in client.post.await_args_list] == [
        (
            "/jobs/old/progress",
            {"lease": "original", "stage": "operation", "operationId": "op_a", "terminal": False},
        ),
        (
            "/jobs/old/progress",
            {"lease": "original", "stage": "cleanup", "unconfirmedAssets": 0, "terminal": True},
        ),
        (
            "/jobs/known/progress",
            {"lease": "second", "stage": "cleanup", "unconfirmedAssets": 1, "terminal": True},
        ),
    ]


async def test_two_places_wait_for_one_submission_slot(tmp_path, monkeypatch):
    monkeypatch.setenv("LIVE_STATE", str(tmp_path))
    first, second = job(), job()
    with second.resources:
        with first.resources:
            await first.wait_for_slot()
            waiting = asyncio.create_task(second.wait_for_slot())
            await asyncio.sleep(0)
            assert not waiting.done()
        await asyncio.wait_for(waiting, 2)


async def test_missing_durable_ack_never_sends(monkeypatch):
    task = job({"held", "other", "s"})
    engine = worker.Atlas("job", datetime.fromisoformat(task.job["deadline"]))
    monkeypatch.setattr(worker, "adapter", lambda *_: engine)
    monkeypatch.setattr(engine, "estimate_usd", lambda _: 0.04)
    draw = AsyncMock()
    monkeypatch.setattr(engine, "draw", draw)
    prepare, authorize, failure = task.client.post.side_effect
    authorize.pop("cleanupPending")
    task.client.post.side_effect = [prepare, authorize, failure]
    await task.run()
    draw.assert_not_awaited()
    path, body = task.client.post.await_args.args
    assert path.endswith("/fail") and not body["billed"]


async def test_solved_scan_lens_scales_and_invalidates_cached_depth():
    row = element("s")
    row["lens"] = {
        "model": "PINHOLE",
        "width": 1280,
        "height": 720,
        "params": {"fx": 800, "fy": 816, "cx": 608, "cy": 352},
    }
    cache = SceneCache()
    read = AsyncMock(return_value=patch_data())
    scans, _, _ = await read_scene([row], read, None, cache=cache)
    camera = scans[0].camera
    assert camera.size == (160, 90)
    assert (camera.fx, camera.fy, camera.cx, camera.cy) == pytest.approx((100, 102, 76, 44))
    p = row["lens"]["params"]
    row["lens"]["model"] = "OPENCV"
    p.update(k1=0.08, k2=-0.01, p1=0.007, p2=-0.004)
    scans, _, _ = await read_scene([row], read, None, cache=cache)
    assert read.await_count == 2
    frame = scans[0]
    # A tangential lens must turn along with the JPEG. Compare against OpenCV's projection.
    pixels = np.array([[0.35, 0.2, 1.0], [-0.2, 0.3, 1.0]])
    k = np.array([[100.0, 0, 76], [0, 102, 44], [0, 0, 1]])
    uv, _ = cv2.projectPoints(
        pixels, np.zeros(3), np.zeros(3), k, np.array([0.08, -0.01, 0.007, -0.004])
    )
    u, v = pixels[:, :2].T
    assert frame.scan_lens
    x, y = frame.scan_lens.turned().pixels(v, -u)
    np.testing.assert_allclose(np.column_stack([160 * (1 - y), 90 * x]), uv[:, 0])
    xyz = build.surface(frame.camera, frame.depth, frame.scan_lens)
    ray = xyz[0] / 1.25
    uv = frame.scan_lens.pixels(ray[0], -ray[1])
    np.testing.assert_allclose(uv, [0.25, 0.5])
    # Without rendered depth, visibility samples the native depth grid.
    depth = np.zeros((90, 160), "f")
    depth[22, 38] = 2
    point = build.surface(frame.camera, depth, frame.scan_lens)
    ids, _ = build.scan_projection(replace(frame, mesh_depth=None, depth=depth), point, None)
    assert ids.tolist() == [0]


@pytest.mark.parametrize("automatic", [False, True])
async def test_context_and_auto_timings_use_existing_requests(monkeypatch, automatic):
    task = job()
    task.record_context = True
    task.job.update(model="worldverse", automatic=automatic, hiddenSensorId=None)
    task.client.prepared = {}
    task.client.evidence.return_value = replace(task.client.evidence.return_value, held=None)
    engine = worker.Simulated("worldverse")
    engine.draw = AsyncMock(wraps=engine.draw)
    monkeypatch.setattr(worker, "adapter", lambda *_: engine)
    await task.run()
    prepare, authorize, finish = [call.args[1] for call in task.client.post.await_args_list]
    assert prepare["stage"] == "preparing" and "photos" not in prepare
    bundle = engine.draw.await_args.args[0]
    assert authorize["photos"] == [
        {"source": "scan", "sensorId": "s", "revision": 1}
        if p.source == "scan"
        else {"source": "live", "sensorId": "other", "offsetMs": 0}
        for p in bundle.photos
    ]
    assert {p["source"] for p in authorize["photos"]} == {"scan", "live"}
    assert authorize["skipped"] and "photos" not in finish
    if automatic:
        task.client.heartbeat.assert_not_awaited()
        assert authorize["diagnostics"]["step"] == "authorize"
        assert "capture" in authorize["diagnostics"]["stepSeconds"]
        assert finish["diagnostics"]["step"] == "finish"
        assert "model" in finish["diagnostics"]["stepSeconds"]


@pytest.mark.parametrize("rejected", [None, "drawing", "finish"])
async def test_context_rolling_upgrade_never_repeats_generation(monkeypatch, rejected):
    task = job()
    task.record_context = rejected is not None
    task.job.update(automatic=True, hiddenSensorId=None)
    task.client.prepared = {}
    task.client.evidence.return_value = replace(task.client.evidence.return_value, held=None)
    engine = worker.Simulated("atlas")
    engine.draw = AsyncMock(wraps=engine.draw)
    monkeypatch.setattr(worker, "adapter", lambda *_: engine)
    prepare, authorize, done = task.client.post.side_effect
    responses = [prepare, authorize, done]
    if rejected:
        index = 1 if rejected == "drawing" else 2
        responses.insert(
            index, aiohttp.ClientResponseError(MagicMock(), (), status=400 if index == 1 else 422)
        )
    task.client.post.side_effect = responses
    await task.run()
    engine.draw.assert_awaited_once()
    calls = [c.args for c in task.client.post.await_args_list]
    assert calls[-1][0].endswith("/finish")
    if rejected:
        path, body = calls[index]
        assert "diagnostics" in body
        assert calls[index + 1] == (
            path,
            {k: v for k, v in body.items() if k not in ("photos", "diagnostics")},
        )
    else:
        assert len(calls) == 3 and not any(
            "photos" in body or "diagnostics" in body for _, body in calls
        )


def viewer_client(monkeypatch):
    from buildup.worker import Camera as Source
    from draw import preload

    monkeypatch.setattr(preload, "enough_memory", lambda: False)
    room = Room()
    room.boost = AsyncMock()
    room.roster = {"a": {"kind": "fixed", "id": "a", "calibration": CAL}}
    room.cameras["a"] = Source(last_frame=worker.ms())
    client = worker.Client("", MagicMock(), room)
    client.get = AsyncMock(return_value=list(room.roster.values()))
    client.metric = depth.metric("local")
    return client


@pytest.mark.parametrize("exit_by", ["close", "leave", "expiry"])
async def test_viewer_warmth_stops_with_last_viewer(monkeypatch, exit_by):
    from draw import preload

    remote = AsyncMock(return_value=b"")
    monkeypatch.setattr(depth, "modal_remote", lambda *a, **kw: AsyncMock(return_value=remote))
    client = viewer_client(monkeypatch)
    monkeypatch.setattr(preload, "OPEN_SECONDS", 0.05)
    room = client.room
    assert not room.until and not remote.called
    for name in ["viewer:1", "viewer:1", "viewer:2"]:
        room.view(name, True)
    await asyncio.sleep(0.01)
    remote.assert_awaited_once_with([], True)
    room.boost.assert_awaited_once()
    room.view("viewer:1", False)
    assert room.until
    if exit_by == "close":
        room.view("viewer:2", False)  # also used by browser inactivity and hidden tabs
    elif exit_by == "leave":
        room.leave(Mock(identity="viewer:2"))
    else:
        await asyncio.sleep(0.07)
    await asyncio.sleep(0)
    assert not room.until and not client.renewal and not room.ring.used
    assert not client.get.called


@pytest.mark.parametrize("reason", ["no camera", "phone", "unplaced", "depth", "scan"])
async def test_open_only_starts_metric_for_live_placed_rgb(monkeypatch, reason):
    client = viewer_client(monkeypatch)
    room = client.room
    remote = AsyncMock()
    monkeypatch.setattr(depth, "modal_remote", lambda *a, **kw: AsyncMock(return_value=remote))
    if reason == "no camera":
        room.cameras.clear()
    elif reason == "phone":
        room.roster["a"]["kind"] = "phone"
    elif reason == "unplaced":
        room.roster["a"]["calibration"] = None
    elif reason == "depth":
        room.cameras["a"].depths.append(Mock())
    else:
        room.cameras["a"].scanning = True
    room.view("viewer:a", True)
    await asyncio.sleep(0.01)
    assert not remote.called
    room.view("viewer:a", False)


async def test_new_ring_waits_for_first_usable_frame_before_warm_claim(monkeypatch):
    client = viewer_client(monkeypatch)
    client.metric = None
    client.post = AsyncMock(return_value=None)
    room = client.room
    room.view("viewer:a", True)
    claim = asyncio.create_task(worker.poll(client, worker.unknown, True))
    await asyncio.sleep(0.01)
    assert not client.post.called
    stamp = worker.ms()
    room.ring.add("a", replace(RAW, stamp=stamp), stamp)
    await asyncio.wait_for(claim, 0.3)
    client.post.assert_awaited_once_with("/claim", {"warm": True})
    room.view("viewer:a", False)


async def test_old_api_future_instant_still_collects_while_warm(monkeypatch):
    client = viewer_client(monkeypatch)
    client.metric = None
    client.room.view("viewer:a", True)
    await asyncio.sleep(0)
    monkeypatch.setattr(worker, "ms", lambda: 10000)

    async def wait(delay):
        assert delay == 5 and client.room.until
        client.room.ring.add("a", replace(RAW, stamp=14000), 14000)

    monkeypatch.setattr(worker.asyncio, "sleep", wait)
    evidence = await client.evidence(14000, None)
    assert evidence.live[0].stamp == 14000
    client.room.view("viewer:a", False)


async def test_renewal_coalesces_then_retouches_and_close_stops_pending(monkeypatch):
    client = viewer_client(monkeypatch)
    now = 100
    monkeypatch.setattr(depth, "monotonic", lambda: now)
    remote = AsyncMock(return_value=b"")
    client.metric.remote = remote
    client.room.view("viewer:a", True)
    await client.metric.starting
    client.room.view("viewer:b", True)
    assert remote.await_count == 1
    now += 20
    waiting = asyncio.Event()

    async def slow(*args):
        waiting.set()
        await asyncio.Future()

    remote.side_effect = slow
    client.room.view("viewer:b", True)
    await waiting.wait()
    pending = client.metric.starting
    client.room.view("viewer:a", False)
    assert not pending.done()
    client.room.view("viewer:b", False)
    await asyncio.gather(pending, return_exceptions=True)
    assert pending.cancelled() and remote.await_count == 2


async def test_auto_reuses_only_exact_scan_windows_and_updates_offsets():
    repeat = build.Repeat()
    scan = replace(placed("scan"), version=None, scan_revision=1, depth=np.ones((4, 4), np.float32))
    jpeg = io.BytesIO()
    Image.fromarray(RGB).save(jpeg, "JPEG")
    get = AsyncMock(return_value=jpeg.getvalue())
    classify = MagicMock(return_value=True)

    async def bundle(instant, key, target=TARGET_CAMERA):
        return await build.build(
            target,
            instant,
            [],
            [scan],
            [],
            None,
            6,
            worker.unknown,
            geometry=key,
            repeat=repeat,
            strict_scans=True,
            original=get,
            classify=classify,
        )

    with patch.object(build, "pick_scans", wraps=build.pick_scans) as pick:
        first = await bundle(3000, (1,))
        second = await bundle(3100, (1,))
        assert pick.call_count == get.await_count == 1 and classify.call_count == 2
        assert second.photos[0].rgb is first.photos[0].rgb
        assert second.photos[0].offset_ms == -100
        await bundle(3200, (1,), replace(TARGET_CAMERA, fx=900))
        assert pick.call_count == 2 and get.await_count == 1
        await bundle(3300, (2,))
        assert pick.call_count == 3 and get.await_count == 2


async def test_cached_geometry_still_ranks_current_live_frames_and_checks_privacy():
    repeat = build.Repeat()
    a, b = placed("a"), placed("b")

    def current(frame, stamp, rgb):
        return replace(frame, stamp=stamp, rgb=rgb, depth=np.ones((4, 4), np.float32))

    async def bundle(live, cache, check):
        return await build.build(
            TARGET_CAMERA,
            3100,
            live,
            [],
            [],
            wall(),
            6,
            worker.unknown,
            geometry=(1,),
            repeat=cache,
            strict_scans=True,
            classify=check,
        )

    prior = [current(a, 3000, RGB), current(b, 3000, RGB // 2)]
    live = [current(a, 3100, RGB // 2), current(b, 3100, RGB)]
    await bundle(prior, repeat, lambda ids: True)
    classify = MagicMock(return_value=False)
    with patch.object(build, "render", side_effect=AssertionError):
        second = await bundle(live, repeat, classify)
    fresh = await bundle(live, None, lambda ids: False)
    classify.assert_called_once_with({"a", "b"})
    assert not second.simulated
    for cached, expected in zip(second.photos, fresh.photos, strict=True):
        assert cached.captured_at == 3100 and cached.sensor_id == expected.sensor_id
        np.testing.assert_array_equal(cached.rgb, expected.rgb)
        np.testing.assert_array_equal(cached.depth, expected.depth)


async def test_ring_retains_only_planes_and_measures_once(monkeypatch):
    import weakref

    client = viewer_client(monkeypatch)
    monkeypatch.setattr(worker, "ms", lambda: 3000)
    seen = []
    planes = (RGB[..., 0].copy(), RGB[::2, ::2, 1].copy(), RGB[::2, ::2, 2].copy())

    def convert(data):
        rgb = RGB.copy() if data[0][0, 0] else np.zeros_like(RGB)
        seen.append(weakref.ref(rgb))
        return rgb

    ring = client.room.ring = Ring(4 * sum(p.nbytes for p in planes))
    for stamp in range(2997, 3001):
        sample = tuple(p.copy() for p in planes)
        sample[0][0, 0] = int(stamp == 2997)
        ring.add("a", Capture(stamp, frames.Video(sample, convert), None), 3000)
    measures = 0
    sharpness = frames.sharpness

    def measure(rgb):
        nonlocal measures
        measures += 1
        return sharpness(rgb)

    monkeypatch.setattr(frames, "sharpness", measure)
    await client.ready()
    assert len(seen) == 4
    assert ring.used == ring.budget and all(ref() is None for ref in seen)
    for _ in range(2):
        chosen = (await client.match(ring, 3000, None)).live[0]
        assert chosen.stamp == 2997 and chosen.sharp >= 12
        del chosen
        # The thread drops its last result just after handing it over.
        await asyncio.get_running_loop().run_in_executor(client.pixels, int)
        assert all(ref() is None for ref in seen)
    assert measures == 4
    assert len(seen) == 6


@pytest.mark.parametrize("ready", [True, False])
async def test_slow_selection_allows_disconnect(monkeypatch, ready):
    import threading

    client = viewer_client(monkeypatch)
    monkeypatch.setattr(worker, "ms", lambda: 3000)
    loop = asyncio.get_running_loop()
    disconnected = threading.Event()

    def leave():
        client.room.leave(Mock(identity="sensor:other"))
        disconnected.set()

    def convert(_):
        loop.call_soon_threadsafe(leave)
        assert disconnected.wait(1)
        return RGB

    ring = client.room.ring
    video = frames.Video((RGB[..., 0],) * 3, convert)
    ring.add("a", Capture(3000, video, CAL), 3000)
    if ready:
        await client.ready()
    else:
        assert (await client.match(ring, 3000, None)).live
    assert disconnected.is_set()


async def test_warm_window_survives_slow_roster_and_renewal(monkeypatch):
    client = viewer_client(monkeypatch)
    now = 11600
    monkeypatch.setattr(worker, "ms", lambda: now)
    room = client.room
    client.warm()
    for t in (10600, 11500):
        room.ring.add("a", replace(RAW, stamp=t), now)

    async def delayed(_):
        nonlocal now
        now = 14000
        await asyncio.sleep(0)  # The independent renewal trims at the new time.
        assert room.boost.await_count
        return list(room.roster.values())

    client.get.side_effect = delayed
    evidence = await client.evidence(10600, "a")
    await client.cool()
    assert evidence.held and evidence.held.stamp == 10600


@pytest.mark.parametrize("joined", [True, False])
async def test_late_sensor_buffered_for_first_warm_claim(monkeypatch, joined):
    client = viewer_client(monkeypatch)
    client.metric = None
    room = client.room
    b = {"id": "b", "kind": "fixed", "calibration": CAL}
    client.get.return_value.append(b)
    monkeypatch.setattr(worker, "ms", lambda: 3000)
    monkeypatch.setattr("draw.room.ms", lambda: 3000)
    monkeypatch.setattr("draw.room.yuv_planes", lambda _: (RGB[..., 0],) * 3)
    monkeypatch.setattr("draw.room.decoded_rgb", lambda *a, **kw: RGB)
    room.colors.by_sensor["b"] = "bt709-full"
    event = MagicMock()
    event.metadata.user_timestamp = 3000
    stream = MagicMock(aclose=AsyncMock())
    stream.__aiter__.return_value = [event]
    monkeypatch.setattr("draw.room.rtc.VideoStream", lambda *a, **kw: stream)
    if joined:
        room.connected(Mock(identity="sensor:a"))
        assert not client.updating
        room.connected(Mock(identity="sensor:b"))
        assert client.updating
    room.view("viewer:a", True)
    await room.video("b", MagicMock())
    client.get.assert_awaited_once_with("/sensors")
    evidence = await client.evidence(3000, "b")
    room.view("viewer:a", False)
    assert evidence.held and evidence.held.sensor == "b"


async def test_claim_response_crossing_renewal_keeps_original_frame(monkeypatch):
    client = viewer_client(monkeypatch)
    now = 4000
    monkeypatch.setattr(worker, "ms", lambda: now)
    client.warm()
    client.room.ring.add("a", RAW, now)

    async def claim(*args):
        nonlocal now
        now = 8500
        await asyncio.sleep(0)
        return {"job": {"automatic": True}}

    async def capture():
        evidence = await client.evidence(3000, "a")
        assert evidence.held and evidence.held.stamp == 3000

    client.post = claim
    monkeypatch.setattr(worker, "Job", lambda *args: Mock(run=capture))
    try:
        await worker.poll(client, worker.unknown, True)
    finally:
        await client.cool()


async def test_video_arriving_during_incomplete_join_read(monkeypatch):
    client = viewer_client(monkeypatch)
    room = client.room
    pending, release = asyncio.Event(), asyncio.Event()
    before = list(room.roster.values())

    async def roster(_):
        if not pending.is_set():
            pending.set()
            await release.wait()
            return before
        return [*before, {"id": "b", "kind": "fixed", "calibration": CAL}]

    client.get.side_effect = roster
    room.connected(Mock(identity="sensor:b"))
    await pending.wait()
    stream = MagicMock(aclose=AsyncMock())
    stream.__aiter__.return_value = []
    monkeypatch.setattr("draw.room.rtc.VideoStream", lambda *a, **k: stream)
    video = asyncio.create_task(room.video("b", MagicMock()))
    await asyncio.sleep(0)
    release.set()
    await video
    assert "b" in room.roster
    assert client.get.await_count == 2


def path_mark(stamp, factor, centre=(0.0, 0.0, 0.0)):
    return Mark(stamp, np.zeros(3), np.array(centre), np.eye(3), factor)


def test_a_scanning_phones_picture_stands_on_the_corrected_path(monkeypatch):
    room = Room()
    monkeypatch.setattr("draw.room.ms", lambda: 3100)
    phone = replace(RAW, sender_ms=3000, moving=True, pose=(2, *POSE[1:]))
    room.ring.add("a", phone, 3100)
    roster = [{"id": "a", "kind": "browser"}]

    def hear(data, who="worker:x"):
        room.data(MagicMock(participant=MagicMock(identity=who), topic="path.v1", data=data))

    def x():
        return collect(room.ring, roster, 3000, None, room.paths).live[0].camera.to_pose7()[0]

    assert x() == 2  # Nothing heard, nothing moved.
    hear(path_mark(2900, 1.1).message("a"))
    assert x() == pytest.approx(2.2)
    # Heard after the picture. It belongs between the two, not to the newest.
    hear(path_mark(3100, 1.3).message("a"))
    assert x() == pytest.approx(2.4) and x() == pytest.approx(2.4)
    assert room.ring.frames["a"][3000].pose[0] == 2
    # Late, foreign and broken ones change nothing.
    hear(path_mark(3050, 1.9).message("a"))
    hear(path_mark(3200, 1.9).message("a"), "sensor:a")
    for bad in (b"{", b"[]", b"{}", path_mark(3200, 5).message("a")):
        hear(bad)
    assert x() == pytest.approx(2.4)
    room.leave(MagicMock(identity="sensor:a"))
    assert not room.paths


def test_a_fixed_camera_never_moves_with_a_path():
    ring = Ring()
    ring.add("a", replace(RAW, sender_ms=3000), 3100)
    fixed = ring.pick("a", 3000)
    moved = ring.pick("a", 3000, (path_mark(2900, 1.5, (1.0, 0, 0)),))
    assert moved.camera.to_pose7() == fixed.camera.to_pose7()
