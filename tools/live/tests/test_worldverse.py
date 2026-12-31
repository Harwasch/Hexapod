import asyncio
import importlib
import importlib.util
import io
import json
import pickle
import re
import runpy
import sys
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock, MagicMock

import modal
import numpy as np
import pytest
from PIL import Image
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from draw import worldverse as wv
from draw.contract import TARGET, Adapter, Camera, ContextPhoto, DrawBundle, DrawError, render
from register.mesh import Mesh
from sim.draw import INSTANT, MOVE
from sim.draw import camera as room_camera
from sim.room import world
from sim.tapo import baseline

APP_FILE = Path(__file__).resolve().parents[3] / "infra/modal/worldverse.py"
TARGET_CAMERA = Camera(*TARGET, 800, 700, 612.5, 301.5, np.eye(4))


def adapter_for_job() -> wv.WorldVerse:
    return wv.WorldVerse("job", datetime.now(UTC) + timedelta(seconds=600))


def camera(x: float, degrees: float) -> Camera:
    pose = np.eye(4)
    pose[0, 3] = x
    pose[:3, :3] = Rotation.from_euler("y", degrees, degrees=True).as_matrix()
    return Camera(*TARGET, 800, 800, 600, 375, pose)


def photo(c: Camera, i: int) -> ContextPhoto:
    rgb = np.full((c.height, c.width, 3), i, np.uint8)
    return ContextPhoto(
        rgb,
        c,
        np.ones(rgb.shape[:2], np.float32),
        "scan",
        "private-source",
        987654321,
        -1,
        "sensor",
        1.2,
        1.1,
    )


def bundle() -> DrawBundle:
    # The second triangle covers one pixel centre. Even a half-pixel shift misses it.
    point = TARGET_CAMERA.unproject(np.array([[99.2, 50.2, 2], [99.8, 50.2, 2], [99.5, 50.8, 2]]))
    mesh = Mesh(
        np.array([[[-0.1, -0.1, 2], [0.1, -0.1, 2], [0, 0.1, 2]], point]),
        np.zeros((2, 3, 2)),
        np.array([[[17, 92, 251]]], np.uint8),
    )
    return DrawBundle(
        TARGET_CAMERA,
        [photo(camera(0, 120), 80), photo(camera(0.02, 1), 170)],
        987654322,
        mesh=mesh,
    )


def test_path_short_arc_constant_velocity_and_exact_endpoints() -> None:
    start = replace(TARGET_CAMERA, c2w=camera(-2, 170).c2w, fx=500, fy=550, cx=300, cy=421)
    end = replace(TARGET_CAMERA, c2w=camera(1, -170).c2w)
    path = wv.camera_path(start, end)
    assert path[0] is start and path[-1] is end and len(path) == wv.PATH_FRAMES
    for c, t in zip(path, np.linspace(0, 1, wv.PATH_FRAMES), strict=True):
        np.testing.assert_allclose(c.c2w, camera(-2 + 3 * t, 170 + 20 * t).c2w, atol=1e-14)
        np.testing.assert_allclose(
            [c.fx, c.fy, c.cx, c.cy],
            [500 + 300 * t, 550 + 150 * t, 300 + 312.5 * t, 421 - 119.5 * t],
        )


def check_package(root: Path, b: DrawBundle) -> None:
    """Our offline subset of scene_package.load_scene_inputs, read_window and validate_cameras."""
    w, h = TARGET
    meta = json.loads((root / "meta.json").read_bytes())
    assert meta == {
        "width": w,
        "height": h,
        "units": "meters",
        "prompt": "",
        "first_frame": "reference/001.png",
    }
    assert w % 16 == h % 16 == 0
    images = sorted((root / "reference").iterdir())
    for path, p in zip(images, b.photos, strict=True):
        with Image.open(path) as im:
            assert im.mode == "RGB" and im.size == TARGET and im.info == {}
            np.testing.assert_array_equal(np.asarray(im)[0, 0], p.rgb[0, 0])
    first = images.index(root / meta["first_frame"])
    n = wv.PATH_FRAMES
    with np.load(root / "cameras.npz", allow_pickle=False) as a:
        assert set(a.files) == {
            "reference_poses",
            "reference_intrinsics",
            "target_poses",
            "target_intrinsics",
        }
        for prefix, count in [("reference", len(images)), ("target", n)]:
            poses, k = a[prefix + "_poses"], a[prefix + "_intrinsics"]
            assert poses.shape == (count, 4, 4) and k.shape == (count, 3, 3)
            assert poses.dtype == k.dtype == np.float32
            assert np.isfinite(poses).all() and np.isfinite(k).all()
            np.testing.assert_array_equal(poses[:, 3], np.tile([0, 0, 0, 1], (count, 1)))
            r = poses[:, :3, :3].astype(float)
            np.testing.assert_allclose(
                r.transpose(0, 2, 1) @ r, np.broadcast_to(np.eye(3), r.shape), rtol=0, atol=1e-6
            )
            np.testing.assert_allclose(np.linalg.det(r), 1, rtol=0, atol=1e-6)
            np.testing.assert_array_equal(k[:, 2], np.tile([0, 0, 1], (count, 1)))
            assert (k[:, [0, 1], [0, 1]] > 0).all() and not k[:, [0, 1], [1, 0]].any()
        for key in ("poses", "intrinsics"):
            np.testing.assert_array_equal(a["target_" + key][0], a["reference_" + key][first])
        np.testing.assert_array_equal(
            a["reference_poses"], np.array([p.camera.c2w for p in b.photos], np.float32)
        )
        np.testing.assert_array_equal(
            a["target_intrinsics"][0], [[800, 0, 600], [0, 800, 375], [0, 0, 1]]
        )
        np.testing.assert_array_equal(a["target_poses"][-1], b.target.c2w.astype(np.float32))
        np.testing.assert_array_equal(
            a["target_intrinsics"][-1], [[800, 0, 612.5], [0, 700, 301.5], [0, 0, 1]]
        )
    mask = np.load(root / "mask.npy", allow_pickle=False)
    assert mask.shape == (n, h, w, 1) and mask.dtype == np.uint8 and not mask.any()
    rendering = np.load(root / "rendering.npy", mmap_mode="r", allow_pickle=False)
    assert rendering.shape == (n, h, w, 5) and rendering.dtype == np.float32
    assert np.isfinite(rendering).all() and rendering.min() >= 0
    assert rendering[..., :3].max() <= 1 and rendering[..., 4].max() <= 1
    for i, c in enumerate(
        wv.camera_path(Camera(*TARGET, 800, 800, 600, 375, b.photos[first].camera.c2w), b.target)
    ):
        guide = b.render(c)
        np.testing.assert_array_equal(rendering[i, ..., :3], guide.rgb.astype(np.float32) / 255)
        np.testing.assert_array_equal(rendering[i, ..., 3], guide.depth)
        np.testing.assert_array_equal(rendering[i, ..., 4], guide.opacity)
    np.testing.assert_allclose(rendering[-1, 301, 612], [17 / 255, 92 / 255, 251 / 255, 2, 1])
    assert rendering[-1, 50, 99, 4] == 1 and rendering[-1, 49:52, 98:101, 4].sum() == 1
    assert rendering[-1, 0, 0, 3] == rendering[-1, 0, 0, 4] == 0


def test_live_guide_and_anchor_follow_moved_chair() -> None:
    before = baseline()
    before.uv = before.uv.astype(np.float32)
    now = baseline(boxes=world(1, [{"at": 1, "op": "move", "name": "chair", "delta": MOVE}]))
    target = room_camera(0.2)
    scan = render(before, target)
    from draw.worker import sent_photos

    photos = [
        ContextPhoto(
            scan.rgb, target, scan.depth, "scan", "old", INSTANT, 0, "model3d", scan_revision=12
        )
    ]
    for x in (-0.5, 0.3):
        c = room_camera(x)
        live = render(now, c)
        photos.append(ContextPhoto(live.rgb, c, live.depth, "live", str(x), INSTANT, 0, "sensor"))
    b = DrawBundle(target, photos, INSTANT, guide=scan, mesh=before, simulated=True)
    files = wv.package(b)
    assert json.loads(files["meta.json"])["first_frame"] == "reference/002.png"
    assert sent_photos(adapter_for_job(), b) == [
        {"source": "scan", "sensorId": "old", "revision": 12},
        {"source": "live", "sensorId": "-0.5", "offsetMs": 0},
        {"source": "live", "sensorId": "0.3", "offsetMs": 0},
    ]
    for i, p in enumerate(photos):
        with Image.open(io.BytesIO(files[f"reference/{i:03}.png"])) as image:
            np.testing.assert_array_equal(np.asarray(image), p.rgb)
    with np.load(io.BytesIO(files["cameras.npz"])) as cameras:
        np.testing.assert_array_equal(cameras["target_poses"][0], photos[2].camera.c2w.astype("f"))
    live_only = replace(b, photos=photos[1:], mesh=None, guide=None)
    assert wv.package(live_only)["rendering.npy"] == files["rendering.npy"]
    frame = np.load(io.BytesIO(files["rendering.npy"]))[-1]
    # Rays through the old front of the seat and the new seat centre.
    points = np.array([[1.3, 0.555, 0.61], np.array([1.55, 0.555, 0.51]) + MOVE])
    x, y = target.project(points)[:, :2].astype(int).T
    truth = render(now, target)
    assert np.all(frame[y, x, 4] == 1)
    assert frame[y[0], x[0], 3] > scan.depth[y[0], x[0]]
    assert frame[y[1], x[1], 3] < scan.depth[y[1], x[1]]
    # One pixel footprint in depth on the sloping surfaces.
    z = truth.depth[y, x]
    assert np.all(abs(frame[y, x, 3] - z) < z / target.fx)


def test_live_depth_edge_and_magnification() -> None:
    c = camera(0, 0)
    near = replace(photo(c, 51), source="live")
    near.depth[:, 600:] = 2
    near.depth[:, 601:606] = 0
    far = replace(photo(c, 204), source="live", depth=np.full_like(near.depth, 4))
    target = replace(camera(0.02, 0), fx=4000, fy=4000)
    b = DrawBundle(target, [near], near.captured_at + 1)
    frame = np.load(io.BytesIO(wv.package(b)["rendering.npy"]))[-1]
    # At 5x zoom, the near and far sides shift left by 80 and 40 pixels.
    assert np.all(frame[:, :520, 3:] == [1, 1])
    assert not frame[:, 520:560].any()
    assert np.all(frame[:, 560:565, 3:] == [2, 1])
    assert not frame[:, 565:590].any()
    assert np.all(frame[:, 590:, 3:] == [2, 1])
    both = np.load(io.BytesIO(wv.package(replace(b, photos=[near, far]))["rendering.npy"]))[-1]
    np.testing.assert_array_equal(both[:, :520], frame[:, :520])
    assert np.all(both[:, 520:560, 3:] == [4, 1])
    assert np.all(both[:, :520, :3] == np.float32(51 / 255))


def test_close_plane_covers_fractional_pixel_boundaries() -> None:
    c = Camera(*TARGET, 800, 800, 640, 360, np.eye(4))
    live = replace(photo(c, 51), source="live")
    pose = np.eye(4)
    pose[:3, 3] = [0.15, 0, 0.3]
    target = replace(c, fx=2500, fy=2500, c2w=pose)
    b = DrawBundle(target, [live], live.captured_at + 1)
    frames = np.load(io.BytesIO(wv.package(b)["rendering.npy"]))
    assert np.all(frames[..., 4] == 1)
    np.testing.assert_allclose(frames[-1, ..., 3], 0.7)


def test_photo_limit() -> None:
    b = bundle()
    assert adapter_for_job().max_photos == 16
    assert "reference/015.png" in wv.package(replace(b, photos=list(b.photos) * 8))
    with pytest.raises(DrawError, match="over_limit"):
        wv.package(replace(b, photos=[b.photos[0]] * 17))


def test_scan_only_package_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bundle().save(tmp_path / "private")
    b = DrawBundle.load(tmp_path / "private")
    files = wv.package(b)
    assert set(files) == {
        "meta.json",
        "cameras.npz",
        "reference/000.png",
        "reference/001.png",
        "rendering.npy",
        "mask.npy",
    }
    root = tmp_path / "scene"
    (root / "reference").mkdir(parents=True)
    for name, data in files.items():
        (root / name).write_bytes(data)
    check_package(root, b)

    app = runpy.run_path(str(APP_FILE))
    source = app["source"] / "worldverse"
    if source.is_dir() and importlib.util.find_spec("torch"):
        app["check_source"](source)
        # Bypass the top-level __init__ which imports the entire GPU pipeline.
        runtime = ModuleType("wv_loader")
        runtime.__path__ = [str(source)]
        monkeypatch.setitem(sys.modules, "wv_loader", runtime)
        loader = importlib.import_module("wv_loader.data")
        scene = loader.load_scene_inputs(root, width=1280, height=720)
        assert scene.first_frame_image[0, 0, 0] == 170 and scene.reference_images[0, 0, 0, 0] == 80
        assert scene.camera_origin_divisor == 5 and scene.conditioning == "prerendered"
        window = scene.read_window(list(range(wv.PATH_FRAMES)))
        assert window["rendered_depth"][0, -1, 0, 301, 612] == 2


@pytest.fixture
def remote(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    # Run the CPU work inline. Restricted sandboxes block asyncio's socketpair wakeups.
    async def inline(func, *args):
        return func(*args)

    monkeypatch.setattr(asyncio, "to_thread", inline)
    client = MagicMock()
    client.draw.spawn.aio = AsyncMock()
    call = client.draw.spawn.aio.return_value
    call.get.aio = AsyncMock(return_value=(12.5, "ar"))
    call.cancel.aio = AsyncMock()
    lookup = MagicMock()
    lookup.return_value.return_value = client
    monkeypatch.setattr(modal.Cls, "from_name", lookup)
    monkeypatch.setattr(modal.Volume, "from_name", lookup.volume)
    inbox = lookup.volume.return_value
    inbox.batch_upload.aio.return_value.__aenter__.return_value = MagicMock()
    inbox.listdir.aio = AsyncMock(return_value=[])
    inbox.remove_file.aio = AsyncMock()
    inbox.read_file.aio.return_value.aclose = AsyncMock()
    inbox.read_file.aio.return_value.__aiter__.return_value = [png(TARGET)]
    monkeypatch.delenv("VISION_MODAL_TOKEN_ID", raising=False)
    monkeypatch.delenv("VISION_MODAL_TOKEN_SECRET", raising=False)
    monkeypatch.setenv("WORLDVERSE_APP", wv.APP + "-test-local")
    return lookup


def png(size: tuple[int, int]) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size).save(out, "PNG")
    return out.getvalue()


async def test_success(remote: MagicMock) -> None:
    adapter: Adapter = adapter_for_job()
    b = bundle()
    spawn = remote.return_value.return_value.draw.spawn.aio
    inbox = remote.volume.return_value
    upload = inbox.batch_upload.aio.return_value

    async def submitted(folder):
        upload.__aexit__.assert_awaited_once()
        return spawn.return_value

    spawn.side_effect = submitted
    result = await adapter.draw(replace(b, photos=list(b.photos) * 8))
    remote.assert_called_once_with(wv.APP + "-test-local", "WorldVerse", client=None)
    spawn.assert_awaited_once()
    assert len(spawn.call_args.args) == 1 and not spawn.call_args.kwargs
    remote.volume.assert_called_once_with(wv.APP + "-test-local-inbox", client=None, version=2)
    (folder,) = spawn.call_args.args
    assert re.fullmatch(r"[0-9a-f]{32}", folder)
    assert len(pickle.dumps(spawn.call_args.args)) < 1024
    files = {path: f for (f, path), _ in upload.__aenter__.return_value.put_file.call_args_list}
    assert len(files) == 20 and all(isinstance(f, io.BytesIO) for f in files.values())
    assert json.loads(files[f"/{folder}/meta.json"].read())["prompt"] == ""
    assert f"/{folder}/reference/015.png" in files
    inbox.read_file.aio.assert_called_once_with(f"/{folder}/picture.png")
    inbox.remove_file.aio.assert_awaited_once_with(f"/{folder}", recursive=True)
    assert result.data == png(TARGET)
    assert result.seconds == 12.5 and result.model_version == "ar"
    assert result.cost_usd == (12.5 + 5 + 10) * wv.USD_PER_SECOND < adapter.estimate_usd(b)
    assert adapter.estimate_usd(b) == (wv.TIMEOUT + 5 + 10) * wv.USD_PER_SECOND
    spawn.return_value.cancel.aio.assert_not_awaited()


async def test_unbilled_before_submission(remote: MagicMock) -> None:
    b = bundle()
    bad = np.eye(4)
    bad[0, 0] += 1e-6  # Camera accepts this, the upstream wire format does not.
    for invalid, code in [
        (replace(b, mesh=None), "no_guide"),
        (replace(b, photos=[b.photos[0]] * (wv.MAX_PHOTOS + 1)), "over_limit"),
        (replace(b, target=replace(b.target, c2w=bad)), "invalid_bundle"),
    ]:
        with pytest.raises(DrawError) as err:
            await adapter_for_job().draw(invalid)
        assert err.value.code == code and not err.value.billed
    remote.assert_not_called()


async def test_unavailable_before_spawn(remote: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wv, "package", lambda b: {})
    spawn = remote.return_value.return_value.draw.spawn.aio
    spawn.side_effect = modal.exception.NotFoundError("missing")
    with pytest.raises(DrawError) as err:
        await adapter_for_job().draw(bundle())
    assert err.value.code == "unavailable" and not err.value.billed
    spawn.assert_awaited_once()


@pytest.mark.parametrize("code", ["timeout", "provider_error", "invalid_output"])
async def test_remote_errors(remote: MagicMock, monkeypatch: pytest.MonkeyPatch, code: str) -> None:
    monkeypatch.setattr(wv, "package", lambda b: {})
    spawn = remote.return_value.return_value.draw.spawn.aio
    call = spawn.return_value
    if code == "timeout":
        call.get.aio.side_effect = modal.exception.FunctionTimeoutError()
    elif code == "provider_error":
        call.get.aio.side_effect = RuntimeError("private")
    else:
        stream = remote.volume.return_value.read_file.aio.return_value
        stream.__aiter__.return_value = [png((12, 8))]
    with pytest.raises(DrawError) as err:
        await adapter_for_job().draw(bundle())
    assert err.value.code == code and err.value.billed
    spawn.assert_awaited_once()
    call.get.aio.assert_awaited_once_with(timeout=wv.TIMEOUT)
    assert call.cancel.aio.await_count == int(code == "timeout")
    remote.volume.return_value.remove_file.aio.assert_awaited_once_with(
        "/" + spawn.call_args.args[0], recursive=True
    )


@pytest.mark.parametrize("stage", ["upload", "spawn", "call"])
async def test_cancellation(remote: MagicMock, monkeypatch: pytest.MonkeyPatch, stage: str) -> None:
    monkeypatch.setattr(wv, "package", lambda b: {"meta.json": b"{}"})
    inbox = remote.volume.return_value
    upload = inbox.batch_upload.aio.return_value
    spawn = remote.return_value.return_value.draw.spawn.aio
    call = spawn.return_value
    ready, release = asyncio.Event(), asyncio.Event()

    async def wait(*args, **kwargs):
        ready.set()
        await release.wait()
        return call

    events = []
    deleted = asyncio.Event()

    async def remove(path, recursive):
        assert (
            recursive
            and path + "/meta.json" == upload.__aenter__.return_value.put_file.call_args.args[1]
        )
        events.append("delete")
        deleted.set()

    inbox.remove_file.aio.side_effect = remove
    call.cancel.aio.side_effect = lambda: events.append("cancel")
    {"upload": upload.__aexit__, "spawn": spawn, "call": call.get.aio}[stage].side_effect = wait
    task = asyncio.create_task(adapter_for_job().draw(bundle()))
    await asyncio.wait_for(ready.wait(), 2)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(deleted.wait(), 2)
    if stage == "upload":
        spawn.assert_not_awaited()
        assert events == ["delete"]
    else:
        assert events == ["cancel", "delete"]


async def test_deadline_prevents_spawn(remote: MagicMock) -> None:
    adapter = wv.WorldVerse("job", datetime.now(UTC) - timedelta(seconds=1))
    with pytest.raises(DrawError, match="timeout") as err:
        await adapter.draw(bundle())
    assert not err.value.billed
    remote.assert_not_called()


async def test_worker_credentials_and_deadline_during_call(
    remote: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    credentials = AsyncMock()
    client = MagicMock()
    client.from_credentials.aio = credentials
    monkeypatch.setattr(modal, "Client", client)
    for name in ("VISION_MODAL_TOKEN_ID", "VISION_MODAL_TOKEN_SECRET"):
        monkeypatch.setenv(name, "test")
    monkeypatch.setattr(wv, "package", lambda _: {})
    call = remote.return_value.return_value.draw.spawn.aio.return_value

    async def waiting(**kwargs):
        await asyncio.Future()

    call.get.aio.side_effect = waiting
    cancelled = asyncio.Event()
    call.cancel.aio.side_effect = cancelled.set
    b = bundle()
    adapter = wv.WorldVerse("job", datetime.now(UTC) + timedelta(seconds=0.25))
    with pytest.raises(DrawError, match="timeout") as err:
        await asyncio.wait_for(adapter.draw(b), 2)
    assert err.value.billed
    await asyncio.wait_for(cancelled.wait(), 2)
    call.cancel.aio.assert_awaited_once()
    credentials.assert_awaited_once_with("test", "test")
    assert remote.call_args.kwargs["client"] is credentials.return_value
    assert remote.volume.call_args.kwargs["client"] is credentials.return_value
    remote.volume.return_value.remove_file.aio.assert_awaited_once()


async def test_stalled_spawn_cancels_when_handle_arrives(
    remote: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wv, "package", lambda _: {})
    spawn = remote.return_value.return_value.draw.spawn.aio
    release, cancelled = asyncio.Event(), asyncio.Event()

    async def delayed(folder):
        await release.wait()
        return spawn.return_value

    spawn.side_effect = delayed
    spawn.return_value.cancel.aio.side_effect = cancelled.set
    b = bundle()
    adapter = wv.WorldVerse("job", datetime.now(UTC) + timedelta(seconds=0.25))
    with pytest.raises(DrawError, match="timeout") as err:
        await asyncio.wait_for(adapter.draw(b), 2)
    assert err.value.billed
    remote.volume.return_value.remove_file.aio.assert_not_awaited()
    release.set()
    await asyncio.wait_for(cancelled.wait(), 2)
    spawn.assert_awaited_once()
    remote.volume.return_value.remove_file.aio.assert_awaited_once()


@pytest.mark.parametrize("deadline", [True, False])
async def test_upload_error_is_unbilled(remote, monkeypatch, deadline):
    monkeypatch.setattr(wv, "package", lambda _: {"meta.json": b"{}"})
    inbox = remote.volume.return_value
    upload = inbox.batch_upload.aio.return_value

    async def fail(*args):
        if deadline:
            await asyncio.Future()
        raise modal.exception.VolumeUploadTimeoutError("private")

    upload.__aexit__.side_effect = fail
    b = bundle()
    adapter = wv.WorldVerse("job", datetime.now(UTC) + timedelta(seconds=0.25))
    with pytest.raises(DrawError) as err:
        await asyncio.wait_for(adapter.draw(b), 2)
    assert err.value.code == ("timeout" if deadline else "unavailable")
    assert not err.value.billed
    remote.return_value.return_value.draw.spawn.aio.assert_not_awaited()
    path = upload.__aenter__.return_value.put_file.call_args.args[1]
    inbox.remove_file.aio.assert_awaited_once_with(path.removesuffix("/meta.json"), recursive=True)


async def test_stale_inbox_cleanup(remote, monkeypatch):
    monkeypatch.setattr(wv, "package", lambda _: {})
    inbox = remote.volume.return_value
    now = int(time.time())
    directory = modal.types.FileEntryType.DIRECTORY
    stale = "a" * 32
    inbox.listdir.aio.return_value = [
        modal.types.FileEntry(stale, directory, now - 3700, 0),
        modal.types.FileEntry("/" + "b" * 32, directory, now - 3500, 0),
        modal.types.FileEntry("c" * 32, modal.types.FileEntryType.FILE, now - 3700, 0),
        modal.types.FileEntry("other", directory, now - 3700, 0),
    ]
    await adapter_for_job().draw(bundle())
    folder = remote.return_value.return_value.draw.spawn.aio.call_args.args[0]
    assert {c.args[0] for c in inbox.remove_file.aio.await_args_list} == {"/" + stale, "/" + folder}


async def test_delete_failure_keeps_picture_and_logs_only_count(remote, monkeypatch, caplog):
    monkeypatch.setattr(wv, "package", lambda _: {})
    inbox = remote.volume.return_value
    inbox.remove_file.aio.side_effect = RuntimeError("private")
    inbox.listdir.aio.side_effect = RuntimeError("private")
    assert (await adapter_for_job().draw(bundle())).data == png(TARGET)
    assert "deletion unconfirmed: 1" in caplog.text
    assert (
        "private" not in caplog.text and inbox.remove_file.aio.call_args.args[0] not in caplog.text
    )


async def test_png_limit_stops_stream(remote, monkeypatch):
    monkeypatch.setattr(wv, "package", lambda _: {})
    inbox = remote.volume.return_value

    closed = asyncio.Event()

    async def chunks(path):
        try:
            yield b"x" * (16 * 1024 * 1024)
            yield b"x"
            pytest.fail("read past cap")
        finally:
            closed.set()

    inbox.read_file.aio.side_effect = chunks
    with pytest.raises(DrawError, match="invalid_output") as err:
        await adapter_for_job().draw(bundle())
    assert err.value.billed
    inbox.remove_file.aio.assert_awaited_once()
    assert closed.is_set()


async def test_stalled_sweep_does_not_delay_picture(remote, monkeypatch):
    monkeypatch.setattr(wv, "package", lambda _: {})
    inbox = remote.volume.return_value
    release = asyncio.Event()

    async def listing(*args, **kwargs):
        await release.wait()
        return []

    inbox.listdir.aio.side_effect = listing
    try:
        result = await asyncio.wait_for(adapter_for_job().draw(bundle()), 2)
        assert result.data == png(TARGET)
        inbox.listdir.aio.assert_awaited_once()
        inbox.remove_file.aio.assert_awaited_once()
    finally:
        release.set()


async def test_cancellation_during_delete_leaves_cleanup_running(remote, monkeypatch):
    monkeypatch.setattr(wv, "package", lambda _: {})
    started, release, deleted = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def remove(*args, **kwargs):
        started.set()
        await release.wait()
        deleted.set()

    remote.volume.return_value.remove_file.aio.side_effect = remove
    task = asyncio.create_task(adapter_for_job().draw(bundle()))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(deleted.wait(), 2)
