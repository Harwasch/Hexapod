import asyncio
import base64
import io
import json
import struct
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import cv2
import numpy as np
import pytest
from PIL import Image

from draw import build, depth, worker
from draw.contract import Camera, DrawBundle, DrawError, render
from draw.frames import Capture, Frame, Ring, collect
from draw.room import Room
from draw.scene import read_scene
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
    ring.add("b", replace(RAW, rgb=RGB * 0), 3000)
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
    assert replace(RAW, rgb=rgb[:640]).place("a") == "aspect_mismatch"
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
    assert build.visibility(good, pts, wall()).tolist() == [True, False, False]
    scans = [replace(good, version=None, sensor=str(i), depth=None, stamp=10) for i in range(4)]
    for live in ([away, good], [good, away]):
        bundle = await build.build(
            TARGET_CAMERA, 3001, live, scans, [], wall(), 2, AsyncMock(side_effect=AssertionError)
        )
        assert [p.source for p in bundle.photos] == ["live", "scan"]
        assert bundle.photos[0].sensor_id == "a" and bundle.photos[0].offset_ms == -1
        assert bundle.photos[0].depth.min() == 9 and bundle.photos[0].depth_source == "sensor"
        assert bundle.photos[1].depth_source == "model3d" and bundle.photos[1].depth.max() == 2
        assert bundle.skipped[0].sensor_id == "away" and bundle.skipped[0].reason == "over_limit"
    assert bundle.guide.opacity.max() == 1
    np.testing.assert_array_equal(bundle.render(TARGET_CAMERA).depth, bundle.guide.depth)


async def test_eight_plus_sharp_scan_and_budgeted_metric(monkeypatch):
    data = io.BytesIO()
    np.savez(data, metric_raw=np.full((1, 180, 320), 3, np.float32))
    remote = AsyncMock(return_value=data.getvalue())
    factory = MagicMock(return_value=AsyncMock(return_value=remote))
    monkeypatch.setattr(depth, "modal_remote", factory)
    live = [placed(str(i)) for i in range(9)]
    scan = replace(placed("scan"), depth=np.ones((4, 4), np.float32), version=None)
    blurry = replace(scan, rgb=RGB * 0, sensor="blur")
    result = await build.build(
        TARGET_CAMERA, 3000, live, [blurry, scan], [], None, 11, depth.metric("local")
    )
    factory.assert_called_once_with("local", dense=True)
    assert remote.await_count == 9
    p = result.photos[0]
    assert p.depth_scale == (400 + 410) / 1200 and p.depth.shape == (360, 640)
    np.testing.assert_allclose(p.depth, 3 * p.depth_scale)
    assert result.photos[9].sensor_id == "scan"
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


async def test_keyframes_fused_surface_and_hidden_filtered_before_reads():
    packet = Packet("add", 0, (-3, -3, -2, 3, -3, -2, 0, 3, -2), indices=(0, 1, 2), color=0x123456)
    read = AsyncMock(side_effect={1: patch_data(), 2: packet.encode()}.__getitem__)
    rows = [
        element("a"),
        element("a", 2, "mesh", "chunk"),
        element("hidden", 3),
        element("hidden", 4, "real", "mesh-lod"),
    ]
    scans, mesh = await read_scene(rows, read, "hidden")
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
    _, mesh = await read_scene(rows, read, None)
    read.assert_awaited_once_with(2)
    result = render(mesh, placed().camera)
    assert result.depth.max() == 2 and result.rgb.max() == 153


def job():
    client = MagicMock(spec=worker.Client)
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
    client.get.return_value = [element("held", 2), element("s")]
    client.preview.return_value = patch_data()
    client.post.side_effect = [
        {"camera": WIRE},
        {"stage": "drawing", "reservedUsd": 1, "deadline": deadline},
        {},
    ]
    ring = Ring()
    ring.add(
        "held",
        Capture(3000, 255 - RGB, CAL, True, tuple(POSE), np.full((4, 4), 99, np.float32)),
        3000,
    )
    ring.add("other", RAW, 3000)
    client.evidence.return_value = collect(ring, [{"id": "held"}, {"id": "other"}], 3000, "held")
    return worker.Job(client, claim, AsyncMock(return_value=(np.ones((360, 640), np.float32), 1.0)))


async def test_hidden_never_enters_ranking_depth_bundle_or_adapter(monkeypatch):
    task = job()
    fake = worker.Simulated("atlas")
    fake.draw = AsyncMock(wraps=fake.draw)
    fake.estimate_usd = MagicMock(return_value=0)
    monkeypatch.setattr(worker, "adapter", lambda name: fake)
    with patch.object(build, "visibility", wraps=build.visibility) as score:
        await task.run()
    assert {c.args[0].sensor for c in score.call_args_list} == {"other", "s"}
    task.client.preview.assert_awaited_once_with(1)
    task.estimate.assert_awaited_once()
    np.testing.assert_array_equal(
        task.estimate.await_args.args[0], placed().rectify(placed().pinhole())[0]
    )
    bundle = fake.draw.await_args.args[0]
    assert isinstance(bundle, DrawBundle) and fake.estimate_usd.call_args.args[0] is bundle
    assert "held" not in repr(bundle) and all(p.depth.max() < 99 for p in bundle.photos)
    first, authorization, finish = task.client.post.await_args_list
    assert first.args[1]["trackedPose"] == POSE and first.args[1]["calibrationVersion"] == 1
    assert authorization.args[1]["stage"] == "drawing"
    assert finish.args[0].endswith("/finish") and finish.args[1]["modelVersion"] == "Simulated"
    real = Image.open(io.BytesIO(base64.b64decode(finish.args[1]["realPhoto"])))
    np.testing.assert_array_equal(
        real, placed(raw=replace(RAW, rgb=255 - RGB)).rectify(TARGET_CAMERA)[0]
    )


async def test_deadline_rejection_cancellation_and_ambiguous_paid_error(monkeypatch):
    fake = worker.Simulated("atlas")
    fake.draw = AsyncMock(side_effect=RuntimeError("private"))
    monkeypatch.setattr(worker, "adapter", lambda _: fake)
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


def test_lazy_registry_and_conditional_supervisor(tmp_path, monkeypatch):
    factory = MagicMock(return_value=worker.Simulated("atlas"))
    module = MagicMock()
    module.Atlas = factory
    importer = MagicMock(return_value=module)
    monkeypatch.setattr(worker.importlib, "import_module", importer)
    assert worker.adapter("atlas").name == "atlas"
    importer.assert_called_once_with("draw.atlas")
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
    assert [f.sensor for f in chosen] == ["a", "new"]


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
    assert all(report[s]["chair_pixels"] for s in ("live", "scan"))
    assert DrawBundle.load(tmp_path).photos[0].depth_source == "estimated"


def test_portrait_phone_waits_for_its_own_orientation():
    raw = replace(
        RAW,
        rgb=np.rot90(RGB, -1),
        moving=True,
        phone_orientation=(np.array([0.6, 1.0, 0.5, 0.5]), 90),
    )
    assert raw.place("phone") == "no_pose"
    frame = placed("phone", replace(raw, pose=tuple(POSE)))
    np.testing.assert_array_equal(frame.rgb, RGB)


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
