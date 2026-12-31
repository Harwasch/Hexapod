import asyncio
import contextlib
import json
import struct
from pathlib import Path

import cv2
import numpy as np
import pytest
from livekit import rtc

from buildup.geometry import Frame, Selector, fit, splat_tiles, supported_depth
from buildup.worker import WAITING_FRAMES, Camera, Tile, VideoPairing
from protocol import Packet
from sim.room import BASE, path, render, scan_still


def example() -> Frame:
    pose = path(0)
    rgb, depth = render(BASE, pose, 360)
    return Frame("phone", 1000, np.array(pose), np.array([0.72, 1.28, 0.5, 0.5]), depth, rgb)


def test_pose_sharpness_and_revisits() -> None:
    frame = example()
    selector = Selector()
    assert selector.candidate(1000, frame.pose)
    sharp = frame.rgb
    frame.rgb = cv2.GaussianBlur(sharp, (51, 51), 12)
    assert not selector.accept(frame)
    frame.rgb = sharp
    assert selector.accept(frame)
    assert not selector.candidate(1200, np.array(path(2)))
    assert selector.candidate(2000, np.array(path(2)))
    assert not selector.candidate(2000, frame.pose * [1, 1, 1, -1, -1, -1, -1])
    turned = frame.pose.copy()
    turned[3:] = [0, 1, 0, 0]
    assert selector.candidate(2000, turned)


def test_frame_vector_and_clock_gates() -> None:
    vectors = json.loads((Path(__file__).parents[3] / "packages/live/fixtures/v1.json").read_text())
    cam = Camera()
    for item in vectors["controls"]:
        if item["topic"] == "frame" and '"k"' in item["body"]:
            cam.update("frame", item["body"].encode())
    assert cam.k is not None and np.array_equal(cam.k, example().k)
    stamp = cam.last_frame
    cam.update("pose", Packet("pose", stamp, path(0)).encode())
    cam.update("depth", Packet("depth", stamp, width=1, height=1, indices=(1000,)).encode())
    assert cam.match(stamp) is None
    cam.update("budget", b'{"level":"Scan"}')
    assert cam.match(stamp) is not None
    assert cam.match(stamp + 101) is None
    cam.update("budget", b'{"level":"Live"}')
    assert cam.match(stamp) is None


def test_ray_centres_and_patch_bytes() -> None:
    frame = example()
    frame.pose = np.array([1, 2, 3, 0, 0, 0, 1.0])
    frame.depth = np.array([[0, 0, 0], [0, 2000, 0], [0, 0, 0]])
    samples = frame.samples()
    assert samples.shape == (1, 8)
    assert samples[0, :3].tolist() == [1, 2, 1]
    assert np.allclose(frame.world_to_camera() @ [1, 2, 1, 1], [0, 0, 2, 1])
    patch = frame.patch()
    assert struct.unpack_from("<4sHH", patch) == (b"T2KF", 3, 3)
    assert np.frombuffer(patch, "<u2", 9, 24).tolist() == frame.depth.flatten().tolist()
    image = cv2.imdecode(np.frombuffer(patch[42:], np.uint8), 1)
    assert image is not None and image.shape == frame.rgb.shape


def test_robust_fit_and_spz_roundtrip() -> None:
    samples = np.array(
        [
            [0, 0, 0, 1, 0, 0, 0.05, 1],
            [0.01, 0, 0, 1, 0, 0, 0.05, 1],
            [0.03, 0, 0, 0, 0, 1, 0.05, 0.2],
            [1, 0, 0, 0, 1, 0, 0.1, 0.2],
        ]
    )
    cloud = fit([samples[:2], samples[2:]])
    assert len(cloud.means) == 2
    assert cloud.means[0, 0] < samples[:3, 0].mean()
    assert cloud.rgb[0, 0] > 0.9
    assert cloud.scales[1, 0] > cloud.scales[0, 0]
    # Office: close surfaces drew 1-2 cm splats on a 4 cm grid, a dot grid with gaps.
    near = fit([np.array([[0, 0, 0, 1, 1, 1, 0.01, 1], [0.04, 0, 0, 1, 1, 1, 0.01, 1]])])
    assert np.all(near.scales >= 0.5 * np.ptp(near.means[:, 0]))
    assert cloud.opacity[0] > cloud.opacity[1]
    data = splat_tiles.unpack_spz(cloud.spz())
    assert np.allclose(data["x"], cloud.means[:, 0], atol=0.5 / 4096)
    assert data["f_dc_0"][0] > 0 > data["f_dc_0"][1]
    f = example()
    tile = Tile([f], cloud).element()
    assert tile["evidenceRefs"] == [f.id]
    assert tile["provenance"] == "inferred"


def test_reliable_startup_still_needs_its_own_depth() -> None:
    cam = Camera()
    f = example()
    jpg = scan_still(f.rgb)
    assert jpg
    message = json.dumps(
        {
            "ms": 1000,
            "k": f.k.tolist(),
            "pose": f.pose.tolist(),
            "jpeg": jpg,
        }
    ).encode()
    assert len(message) < 15 * 1024
    assert cam.still("phone", message) is None
    for ms in [999, 1000]:
        cam.update(
            "depth", Packet("depth", ms, width=80, height=60, indices=tuple(f.depth.flat)).encode()
        )
        still = cam.still("phone", message)
        if ms == 999:
            assert still is None
        else:
            assert still and cam.selector.accept(still)
            assert still.id == f.id
            assert cam.still("phone", message) is None


def test_reject_mixed_returns_before_projection_and_fit():
    from buildup.worker import valid_depth

    step = np.full((60, 80), 1200, np.uint16)
    step[:, 40:] = 3400
    step[30, 40] = 2200
    packet = Packet("depth", 0, indices=tuple(step.flat), width=80, height=60)
    depth = valid_depth(packet)
    assert depth is not None and not depth[30, 40]
    assert depth[20, 20] == 1200 and depth[20, 60] == 3400


def test_registered_views_share_one_replaceable_tile():
    from buildup.places import fuse

    first = example()
    again = example()
    again.sensor = "other"

    def patch(frame):
        return {
            "id": f"kf:{frame.sensor}:start0",
            "pose": frame.pose.tolist(),
            "evidenceRefs": [frame.sensor],
        }, frame.patch()

    a, one = fuse([patch(first)])
    b, two = fuse([patch(first), patch(again)])
    assert a["id"] == b["id"] == "tile:place"
    assert b["evidenceRefs"] == ["kf:phone:start0", "kf:other:start0"]
    assert len(splat_tiles.unpack_spz(one)["x"]) == len(splat_tiles.unpack_spz(two)["x"])


async def test_pending_tile_cannot_resurrect_a_moved_visit():
    from unittest.mock import MagicMock

    import aiohttp
    import pytest

    from buildup.worker import Writer

    writer = Writer("http://localhost", MagicMock())
    writer.retired.add("phone")
    with pytest.raises(aiohttp.ClientError, match="Retired scan"):
        await writer.commit(
            {"id": "tile:place", "evidenceRefs": ["kf:other:1", "kf:phone:2"]}, b"tile"
        )


def test_full_resolution_views_are_read_at_1024():
    """Quality Fast keyframes (apps/api app/worker/photo.py) reach 1920 px."""
    import pytest

    from buildup.places import unpack

    frame = example()
    big = Frame(
        frame.sensor,
        frame.ms,
        frame.pose,
        frame.k,
        frame.depth,
        cv2.resize(frame.rgb, (1920, round(1920 * frame.rgb.shape[0] / frame.rgb.shape[1]))),
    )
    row = {"pose": frame.pose.tolist(), "evidenceRefs": [frame.sensor]}
    view = unpack(row, big.patch())
    assert max(view.rgb.shape[:2]) == 1024
    assert view.rgb.shape[1] / view.rgb.shape[0] == pytest.approx(
        frame.rgb.shape[1] / frame.rgb.shape[0], rel=0.01
    )
    huge = Frame(
        frame.sensor,
        frame.ms,
        frame.pose,
        frame.k,
        frame.depth,
        cv2.resize(frame.rgb, (2560, 1440)),
    )
    with pytest.raises(ValueError, match="Oversized"):
        unpack(row, huge.patch())


@pytest.mark.asyncio
async def test_a_sensors_first_tile_gathers_briefly() -> None:
    from buildup.worker import Builder

    class Recorder:
        def __init__(self) -> None:
            self.committed: list[tuple[str, float]] = []

        async def commit(self, element: dict, blob: bytes, expected: int = 0) -> int:
            self.committed.append((element["id"], asyncio.get_running_loop().time()))
            return 1

    writer = Recorder()
    builder = Builder(writer, None, gather=0.3, first=0.05)  # type: ignore[arg-type]
    loop = asyncio.get_running_loop()
    task = asyncio.create_task(builder.publish())
    try:
        first = example()
        start = loop.time()
        await builder.add(first)
        async with asyncio.timeout(2):
            while not any(k.startswith("tile:") for k, _ in writer.committed):
                await asyncio.sleep(0.005)
        assert loop.time() - start < 0.2
        second = example()
        second.ms = 3000
        start = loop.time()
        await builder.add(second)
        async with asyncio.timeout(2):
            while sum(k.startswith("tile:") for k, _ in writer.committed) < 2:
                await asyncio.sleep(0.005)
        # Later keyframes still gather into a shared tile.
        assert loop.time() - start >= 0.3
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    assert [k for k, _ in writer.committed] == [
        "kf:phone:1000",
        "tile:kf:phone:1000",
        "kf:phone:3000",
        "tile:kf:phone:3000",
    ]


def test_first_tile_colours_match_held_out_frames_better_than_single_pixels() -> None:
    """PSNR of a 2-frame tile against clean views it never saw (VP8-like noisy input)."""
    from scipy.spatial import cKDTree  # type: ignore[import-untyped]

    from buildup.geometry import supported_depth

    rng = np.random.default_rng(5)
    lens = np.array([0.72, 1.28, 0.5, 0.5])

    def frame(t: float, clean: bool = False) -> Frame:
        pose = path(t)
        rgb, mm = render(BASE, pose, 360)
        if not clean:
            rgb = np.clip(rgb + rng.normal(0, 8, rgb.shape), 0, 255).astype(np.uint8)
            _, jpeg = cv2.imencode(".jpg", rgb, [cv2.IMWRITE_JPEG_QUALITY, 60])
            decoded = cv2.imdecode(jpeg, cv2.IMREAD_UNCHANGED)
            assert decoded is not None
            rgb = decoded
        return Frame("p", int(t * 1000), np.array(pose), lens, supported_depth(mm), rgb)

    def centre_pixels(f: Frame) -> np.ndarray:
        h, w = f.depth.shape
        y, x = np.nonzero((f.depth >= 150) & (f.depth <= 10000))
        rows, cols = f.rgb.shape[:2]
        return f.rgb[((y + 0.5) / h * rows).astype(int), ((x + 0.5) / w * cols).astype(int)] / 255

    def psnr(tile: list[np.ndarray]) -> float:
        cloud = fit(tile)
        tree = cKDTree(cloud.means)
        errors = []
        for t in (0.3, 0.9):
            held = frame(t, clean=True)
            distance, nearest = tree.query(held.samples()[:, :3])
            near = distance < 0.03
            errors.append((cloud.rgb[nearest[near]] - centre_pixels(held)[near]) ** 2)
        return float(10 * np.log10(1 / np.concatenate(errors).mean()))

    train = [frame(0.0), frame(0.6)]
    samples = [f.samples() for f in train]
    single = [
        np.column_stack((s[:, :3], centre_pixels(f), s[:, 6:]))
        for f, s in zip(train, samples, strict=True)
    ]
    # 26.7 vs 25.6 dB when measured; the single-pixel colours are the old sampler.
    assert psnr(samples) >= psnr(single) + 0.5


def envelope(packet: Packet, sensor: str = "phone", estimated: object = True) -> bytes:
    import base64

    return json.dumps(
        {
            "sensorId": sensor,
            "estimated": estimated,
            "packet": base64.b64encode(packet.encode()).decode(),
        }
    ).encode()


def test_only_vision_or_the_named_sensor_can_supply_estimates() -> None:
    from buildup.worker import estimated_geometry

    p = Packet("pose", 1000, path(0))
    body = envelope(p)
    for identity in (
        "sensor:other",
        "viewer:phone",
        "preview:phone",
        "worker:abc",
        "worker:vision:bad",
    ):
        assert estimated_geometry(identity, body, {"phone"}) is None
    for identity in ("sensor:phone", "worker:vision"):
        assert estimated_geometry(identity, body, set()) is None
        for bad in (False, 1, "true", None):
            assert estimated_geometry(identity, envelope(p, estimated=bad), {"phone"}) is None
        assert estimated_geometry(identity, envelope(Packet("remove", 1000)), {"phone"}) is None
        assert estimated_geometry(identity, body.ljust(15 * 1024), {"phone"}) is None
        result = estimated_geometry(identity, body, {"phone"})
        assert result and result[0] == "phone" and result[1].estimated


async def test_estimated_pair_uses_normal_clocks_and_marks_stored_evidence() -> None:
    from unittest.mock import AsyncMock

    from buildup.worker import Builder, estimated_geometry

    f = example()
    cam = Camera(scanning=True)
    cam.update("frame", json.dumps({"ms": f.ms, "k": f.k.tolist()}).encode())
    depth = Packet("depth", f.ms, width=80, height=60, indices=tuple(f.depth.flat))
    for sender, p in (("worker:vision", depth), ("sensor:phone", Packet("pose", f.ms, path(0)))):
        body = envelope(p)
        assert len(body) < 15 * 1024
        routed = estimated_geometry(sender, body, {f.sensor})
        assert routed
        cam.geometry(routed[1])
    assert cam.match(f.ms + 21) is None
    match = await cam.match_video(f.ms)
    assert match and match[3] and match[0] == f.ms
    still = cam.still(
        f.sensor,
        json.dumps(
            {"ms": f.ms, "k": f.k.tolist(), "pose": f.pose.tolist(), "jpeg": scan_still(f.rgb)}
        ).encode(),
    )
    assert still and still.estimated
    writer = AsyncMock()
    await Builder(writer, None).add(still)
    row = writer.commit.await_args.args[0]
    assert row["provenance"] == "inferred"
    assert row["evidenceRefs"] == [f.sensor, "estimated:true"]
    tile = Tile([f, still], fit([f.samples()])).element()
    assert "estimated:true" in tile["evidenceRefs"]


def browser_camera(f: Frame) -> Camera:
    notice = {"ms": f.ms, "k": f.k.tolist(), "color": "bt709-full", "rotation": 0}
    cam = Camera(scanning=True)
    cam.update("frame", json.dumps(notice).encode())
    return cam


def test_a_browser_frame_waits_for_its_late_estimate() -> None:
    from buildup.worker import estimated_geometry, kept_jpeg

    f = example()
    cam = browser_camera(f)
    assert cam.awaits_estimates
    h, w = f.rgb.shape[:2]
    # Pure red as Chromium encodes it: full-range BT.709.
    planes = (
        np.full((h, w), 54, np.uint8),
        np.full((h // 2, w // 2), 99, np.uint8),
        np.full((h // 2, w // 2), 255, np.uint8),
    )
    cam.keep(f.ms, f.k, kept_jpeg(planes, f.k, 0, cam.color))
    # The camera has moved on by the time the GPU answers.
    for later in range(33, 19_000, 33):
        cam.keep(f.ms + later, f.k, b"")
    depth = Packet("depth", f.ms, width=80, height=60, indices=tuple(f.depth.flat))
    for packet in (Packet("pose", f.ms, tuple(f.pose)), depth):
        assert cam.late(f.sensor, f.ms) is None
        routed = estimated_geometry("worker:vision", envelope(packet), {f.sensor})
        assert routed
        cam.geometry(routed[1])
    frame = cam.late(f.sensor, f.ms)
    assert frame and frame.ms == f.ms and frame.estimated
    red = frame.rgb.reshape(-1, 3).mean(axis=0)
    assert red[0] > 240 and red[1] < 12 and red[2] < 12
    cam.keep(f.ms + 20_001, f.k, b"")
    assert cam.late(f.sensor, f.ms) is None  # memory stays bounded


def test_a_fixed_browser_camera_keeps_no_frames() -> None:
    f = example()
    cam = browser_camera(f)
    cam.keep(f.ms, f.k, b"")
    cam.update("budget", b'{"level":"Scan","fixed":true}')
    assert not cam.awaits_estimates and not cam.past
    cam.update("budget", b'{"level":"Scan","fixed":false}')
    assert cam.awaits_estimates


def test_kept_frames_stay_bounded_when_the_clock_steps_back_or_scanning_stops() -> None:
    f = example()
    cam = browser_camera(f)
    for i in range(1000):
        cam.keep(100_000 + i, f.k, b"")
    assert len(cam.past) == 600
    cam.keep(5000, f.k, b"")
    assert [kept[0] for kept in cam.past] == [5000]
    # A short scan's estimates come after Stop, so its frames wait for them there.
    cam.update("budget", b'{"level":"Idle"}')
    cam.keep(5033, f.k, b"")  # still being compressed at the stop
    assert [kept[0] for kept in cam.past] == [5000]
    cam.update("budget", b'{"level":"Scan"}')
    assert not cam.past


def test_only_a_browser_without_its_own_pose_keeps_frames() -> None:
    f = example()
    phone = Camera(scanning=True)
    phone.update("frame", json.dumps({"ms": f.ms, "k": f.k.tolist()}).encode())
    assert phone.color is None and not phone.awaits_estimates
    webxr = browser_camera(f)
    webxr.update("pose", Packet("pose", f.ms, tuple(f.pose)).encode())
    assert not webxr.awaits_estimates


def test_estimated_pose_interpolation_does_not_taint_later_measured_frames() -> None:
    from buildup.worker import estimated_geometry

    cam = Camera(scanning=True)
    cam.update("frame", b'{"ms":1000,"k":[1,1,0.5,0.5]}')
    cam.update("pose", Packet("pose", 990, path(0)).encode())
    routed = estimated_geometry("worker:vision", envelope(Packet("pose", 1030, path(1))), {"phone"})
    assert routed
    cam.geometry(routed[1])
    for stamp in (990, 1000):
        cam.update("depth", Packet("depth", stamp, width=1, height=1, indices=(900,)).encode())
    interpolated = cam.match(1000)
    assert interpolated and interpolated[3]
    measured = cam.match(990)
    assert measured and not measured[3]


async def test_room_uses_roster_and_only_full_mesh_reaches_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from buildup import worker

    room = Mock()
    monkeypatch.setattr(worker.rtc, "Room", lambda: room)
    monkeypatch.setattr(worker, "join", AsyncMock())
    monkeypatch.setattr(worker, "post", AsyncMock())
    monkeypatch.setattr(asyncio.get_running_loop(), "add_signal_handler", Mock())
    camera = Camera()
    monkeypatch.setattr(worker, "Camera", lambda: camera)

    async def inspect(room, archive, jobs, tasks):
        for job in jobs:
            job.close()
        receive = dict(call.args for call in room.on.call_args_list)["data_received"]

        def send(sender, topic, data):
            receive(
                SimpleNamespace(
                    participant=SimpleNamespace(identity=sender, attributes={}),
                    topic=topic,
                    data=data,
                )
            )

        body = envelope(Packet("pose", 1000, path(0)))
        writer = archive.writer
        writer.roster = {"phone"}
        send("worker:vision", "geometry.v1", body)
        assert not camera.poses
        writer.roster_until = asyncio.get_running_loop().time() + 3
        send("worker:vision", "geometry.v1", body)
        send("worker:other", "geometry.v1", body)
        assert len(camera.poses) == 1 and camera.poses[0].estimated
        face = Packet("add", 1, values=(0, 0, 0, 1, 0, 0, 0, 1, 0), anchor=7, indices=(0, 1, 2))
        send("sensor:phone", "mesh.preview.v1", face.encode())
        send("worker:vision", "mesh", face.encode())
        assert not archive.pending
        face.kind = "update"
        send("sensor:phone", "mesh", face.encode())
        assert archive.pending["mesh:phone:7"].data == face.encode()
        room.local_participant.publish_data = AsyncMock()
        sample = example()
        message = json.dumps(
            {
                "ms": 1000,
                "pose": sample.pose.tolist(),
                "k": sample.k.tolist(),
                "jpeg": scan_still(sample.rgb),
            }
        ).encode()
        send("sensor:phone", "still", message)
        await asyncio.sleep(0)
        room.local_participant.publish_data.assert_not_called()
        depth = Packet("depth", 1000, width=80, height=60, indices=tuple(sample.depth.flat))
        send("sensor:phone", "depth", depth.encode())
        monkeypatch.setattr(worker.Builder, "add", AsyncMock())
        send("sensor:phone", "still", message)
        await asyncio.gather(*tasks)
        room.local_participant.publish_data.assert_awaited_once_with(
            "1000", topic="still.ack.v1", reliable=True, destination_identities=["sensor:phone"]
        )
        writer.retired.add("phone")
        send("worker:vision", "geometry.v1", body)
        assert len(camera.poses) == 1

    monkeypatch.setattr(worker, "serve", inspect)
    await worker.run("scene")


def phone_camera(f: Frame, stamps: list[int]) -> Camera:
    """A walking phone whose video and poses are here and whose depth is not."""
    camera = Camera(k=f.k, scanning=True)
    for i, stamp in enumerate(stamps):
        pose = f.pose + np.array([0.3 * i, 0, 0, 0, 0, 0, 0])
        camera.poses.append(Packet("pose", stamp, values=tuple(pose)))
    return camera


def late_depth(f: Frame, stamp: int) -> Packet:
    h, w = f.depth.shape
    return Packet("depth", stamp, width=w, height=h, indices=tuple(f.depth.ravel().tolist()))


def held(camera: Camera, f: Frame, stamp: int) -> bool:
    found = camera.early(stamp)
    if found:
        none = np.zeros((0, 0), np.uint16)
        camera.wait(Frame("phone", stamp, found[0], f.k, none, f.rgb, 0, found[1]))
    return found is not None


def test_a_phone_frame_waits_for_depth_that_comes_seconds_late() -> None:
    f, stamps = example(), [1000, 2000, 3000, 4000]
    camera = phone_camera(f, stamps)
    assert all(held(camera, f, s) for s in stamps)
    # The third depth never came. The others are seconds behind the video.
    done = [camera.complete(late_depth(f, s)) for s in (1000, 2000, 4000)]
    assert [d.ms for d in done if d] == [1000, 2000, 4000]
    assert [round(float(d.pose[0] - f.pose[0]), 1) for d in done if d] == [0, 0.3, 0.9]
    assert all(d and np.array_equal(d.depth, supported_depth(f.depth)) for d in done)
    assert not camera.waiting


def test_a_phone_frame_whose_depth_was_lost_is_not_held() -> None:
    f = example()
    camera = phone_camera(f, [1000, 2000])
    camera.depths.append(late_depth(f, 1500))
    assert not held(camera, f, 1000)
    assert held(camera, f, 2000)


def test_waiting_phone_frames_keep_the_spacing_and_stay_bounded() -> None:
    f = example()
    camera = phone_camera(f, [1000])
    assert held(camera, f, 1000)
    camera.poses.append(Packet("pose", 2000, values=tuple(f.pose)))
    assert not held(camera, f, 2000)  # the same view again
    assert camera.waiting.maxlen == WAITING_FRAMES
    camera.update("budget", b'{"level": "Watch"}')
    camera.update("budget", b'{"level": "Scan"}')
    assert not camera.waiting


def test_only_a_frames_own_stamp_may_wait() -> None:
    from test_pairing import video_event

    pairing = VideoPairing("phone")
    event = video_event(np.zeros((2, 2), np.uint8), 7)
    assert not pairing.exact(event, 1000)  # guessed from its arrival
    pairing.anchor = (7, 1000)
    assert pairing.exact(event, 1000)
    event.timestamp_us = 8
    assert not pairing.exact(event, 1000)
    event.timestamp_us = 9
    event.metadata = rtc.FrameMetadata(user_timestamp=5)
    assert pairing.exact(event, 5)


@pytest.mark.asyncio
async def test_photos_waiting_to_be_saved_stay_bounded() -> None:
    from buildup.worker import PHOTOS_WAITING, Builder

    saved = asyncio.Event()

    class Slow:
        async def commit(self, element: dict, blob: bytes, expected: int = 0) -> int:
            await saved.wait()
            return 1

    builder = Builder(Slow(), None)  # type: ignore[arg-type]
    tasks = []
    while builder.room():
        tasks.append(asyncio.create_task(builder.add(example())))
        await asyncio.sleep(0)
    assert len(tasks) == PHOTOS_WAITING
    saved.set()
    await asyncio.gather(*tasks)
    assert builder.room() and len(builder.pending["phone"]) == PHOTOS_WAITING
