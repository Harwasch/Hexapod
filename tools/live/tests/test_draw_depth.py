"""Exercise the deployment body and real GPU reservation logic entirely offline."""

import asyncio
import io
import runpy
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest

from buildup.budget import Budget, Lease
from draw import depth
from draw.contract import Camera, DrawError
from vision import worker


@pytest.fixture
def model(monkeypatch):
    modal = MagicMock()
    for decorator in (modal.App.return_value.cls, modal.enter, modal.method):
        decorator.return_value = lambda item: item
    monkeypatch.setitem(sys.modules, "modal", modal)
    module = runpy.run_path(str(Path(__file__).resolve().parents[3] / "infra/modal/live_vision.py"))
    model = module["Vision"]()
    model.torch, model.metric, model.multi = MagicMock(), MagicMock(), MagicMock()
    return model


def test_dense_output_keeps_native_samples_and_skips_the_camera_model(model):
    raw = np.arange(128, dtype=np.float32).reshape(1, 8, 16)
    model.metric.inference.return_value.depth = raw
    photos = [worker.jpeg(np.zeros((8, 16, 3), np.uint8), 16)]
    dense = model.window(photos, True, False, True)
    with np.load(io.BytesIO(dense), allow_pickle=False) as values:
        assert values.files == ["metric_raw"]
        np.testing.assert_array_equal(values["metric_raw"], raw)
    model.multi.inference.assert_not_called()
    prior = model.multi.inference.return_value
    prior.depth = raw
    prior.intrinsics = np.eye(3)[None]
    prior.extrinsics = np.eye(4)[None, :3]
    with np.load(io.BytesIO(model.window(photos, True)), allow_pickle=False) as values:
        np.testing.assert_array_equal(values["metric_raw"], raw[:, ::4, ::4])
        assert "intrinsics" in values and "metric" in values


async def test_many_dense_views_match_independent_calls_at_different_sizes(model):
    def infer(frames):
        (frame,) = frames
        return MagicMock(depth=frame[None, ::2, ::2, 0])

    model.metric.inference.side_effect = infer
    estimate = depth.metric("local")
    remote = estimate.remote = AsyncMock(side_effect=lambda *a: model.window(*a, dense=True))
    windows = [
        (np.full((h, w, 3), w, np.uint8), Camera(w, h, w, h, w / 2, h / 2, np.eye(4)))
        for w, h in [(16, 8), (12, 10)]
    ]
    together = await estimate.many(windows)
    remote.assert_awaited_once()
    assert model.metric.inference.call_count == 2
    model.multi.inference.assert_not_called()
    for (rgb, camera), (actual, scale) in zip(windows, together, strict=True):
        expected, single_scale = await estimate(rgb, camera)
        assert scale == single_scale
        np.testing.assert_array_equal(actual, expected)


async def test_old_dense_reply_is_discarded_and_probed_only_once():
    def reply(frames, metric):
        data = io.BytesIO()
        np.savez(data, metric_raw=np.full((len(frames), 2, 2), 99 if len(frames) > 1 else 3))
        return data.getvalue()

    estimate = depth.metric("local")
    remote = estimate.remote = AsyncMock(side_effect=reply)
    camera = Camera(4, 4, 300, 300, 2, 2, np.eye(4))
    windows = [(np.full((4, 4, 3), i, np.uint8), camera) for i in (0, 255)]
    for _ in range(2):
        for result, scale in await estimate.many(windows):
            np.testing.assert_array_equal(result, 3 * scale)
    a, b = remote.await_args_list[0].args[0]
    assert [call.args[0] for call in remote.await_args_list] == [[a, b], [a], [b], [a], [b]]


async def test_incomplete_dense_reply_fails_without_retry():
    data = io.BytesIO()
    np.savez(data, metric_raw_0=np.ones((1, 2, 2)))
    estimate = depth.metric("local")
    remote = estimate.remote = AsyncMock(return_value=data.getvalue())
    camera = Camera(4, 4, 3, 3, 2, 2, np.eye(4))
    with pytest.raises(DrawError, match="unavailable") as error:
        await estimate.many([(np.zeros((4, 4, 3), np.uint8), camera)] * 2)
    assert not error.value.billed
    remote.assert_awaited_once()


@pytest.mark.parametrize("photos", [[b"one"], [b"one", b"two"]])
async def test_dense_call_requires_and_settles_live_gpu_lease(monkeypatch, photos):
    modal = MagicMock()
    invoke = AsyncMock(return_value=b"reply")
    modal.Cls.from_name.return_value.return_value.window.remote.aio = invoke
    monkeypatch.setitem(sys.modules, "modal", modal)
    monkeypatch.setattr(worker, "os", MagicMock(getenv=lambda name, default: default))
    send = AsyncMock(return_value={"state": "capped"})
    monkeypatch.setattr(worker, "Budget", lambda scene: Budget(scene, send))
    monkeypatch.setattr(Lease, "IDLE_S", 0)
    meter = worker.GpuMeter()
    monkeypatch.setattr(meter, "finish", MagicMock(wraps=meter.finish))
    monkeypatch.setattr(worker, "GpuMeter", lambda: meter)
    remote = await worker.modal_remote("local", dense=True)()
    with pytest.raises(RuntimeError, match="budget closed"):
        await remote(photos, True)
    invoke.assert_not_awaited()
    send.return_value = {"state": "gpu"}
    assert await remote(photos, True) == b"reply"
    invoke.assert_awaited_once_with(photos, True, False, True)
    meter.finish.assert_called_once()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    _, reserve, settle = send.await_args_list
    assert settle.args[1]["settleId"] == reserve.args[1]["reserveId"]
    assert settle.args[1]["seconds"] > 0


@pytest.mark.parametrize("state", ["busy", "capped", "off", "gpu"])
async def test_speculation_has_one_attempt_and_no_idle_lease(monkeypatch, state):
    modal = MagicMock()
    invoke = AsyncMock(return_value=b"")
    modal.Cls.from_name.return_value.return_value.window.remote.aio = invoke
    monkeypatch.setitem(sys.modules, "modal", modal)
    monkeypatch.setattr(worker, "os", MagicMock(getenv=lambda name, default: default))
    send = AsyncMock(return_value={"state": state})
    monkeypatch.setattr(worker, "Budget", lambda scene: Budget(scene, send))
    remote = await worker.modal_remote("local", dense=True)()
    if state == "gpu":
        assert await remote([], True) == b""
        invoke.assert_awaited_once_with([], True, False, True)
        reserve, settle = send.await_args_list
        assert settle.args[1]["seconds"] >= 30
        assert settle.args[1]["settleId"] == reserve.args[1]["reserveId"]
    else:
        with pytest.raises(RuntimeError):
            async with asyncio.timeout(0.3):
                await remote([], True)
        invoke.assert_not_awaited()
        (reserve,) = send.await_args_list
    assert reserve.args[0].endswith("/live/gpu?background=true")


@pytest.mark.parametrize("phase", ["reserve", "start", "settle"])
async def test_draw_joins_only_the_empty_gpu_call(monkeypatch, phase):
    modal = MagicMock()
    blocked, release = asyncio.Event(), asyncio.Event()

    async def pause(stage):
        if stage == phase:
            blocked.set()
            await release.wait()

    async def send(url, body):
        if "background" in url:
            await pause("reserve" if "reserveId" in body else "settle")
        return {"state": "gpu"}

    async def invoke(frames, *args):
        if not frames:
            await pause("start")
            raise RuntimeError("optional start failed")
        return b"pixels"

    modal.Cls.from_name.return_value.return_value.window.remote.aio = invoke
    monkeypatch.setitem(sys.modules, "modal", modal)
    monkeypatch.setattr(worker, "os", MagicMock(getenv=lambda name, default: default))
    monkeypatch.setattr(worker, "Budget", lambda scene: Budget(scene, send))
    remote = await worker.modal_remote("local", dense=True)()
    startup = asyncio.create_task(remote([], True))
    async with asyncio.timeout(2):
        await blocked.wait()
        draw = asyncio.create_task(remote([b"window"], True))
        await asyncio.sleep(0)
        if phase == "start":
            assert not draw.done()
            release.set()
        assert await draw == b"pixels"
        release.set()
        await asyncio.gather(startup, return_exceptions=True)


@pytest.mark.parametrize("duration", [19.5, 61])
async def test_draw_joins_disk_start_until_deployed_timeout(monkeypatch, duration):
    loop = asyncio.get_running_loop()
    clock = loop.time
    elapsed = 0.0
    monkeypatch.setattr(loop, "time", lambda: clock() + elapsed)
    started, joined, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    events = []

    async def invoke(frames, *args):
        if not frames:
            events.append("start")
            started.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                events.append("cancel")
                raise
            events.append("ready")
            return b""
        events.append("draw")
        data = io.BytesIO()
        np.savez(data, metric_raw=np.ones((1, 2, 2)))
        return data.getvalue()

    modal = MagicMock()
    modal.Cls.from_name.return_value.return_value.window.remote.aio = invoke
    monkeypatch.setitem(sys.modules, "modal", modal)
    monkeypatch.setattr(worker, "os", MagicMock(getenv=lambda name, default: default))
    send = AsyncMock(return_value={"state": "gpu"})
    monkeypatch.setattr(worker, "Budget", lambda scene: Budget(scene, send))
    remote = await worker.modal_remote("local", dense=True)()

    async def observe(frames, metric):
        if frames:
            joined.set()
        return await remote(frames, metric)

    estimate = depth.metric("local")
    estimate.remote = observe
    estimate.warm()
    start = estimate.starting
    await started.wait()
    elapsed = 12
    camera = Camera(4, 4, 3, 3, 2, 2, np.eye(4))
    draw = asyncio.create_task(estimate(np.zeros((4, 4, 3), np.uint8), camera))
    await joined.wait()
    elapsed = duration
    await asyncio.sleep(0.001)  # Let any expired timeout fire before the GPU replies.
    release.set()
    await asyncio.gather(start, draw)
    assert events == ["start", "ready" if duration < 60 else "cancel", "draw"]


async def test_close_during_admission_returns_the_grant_without_starting_gpu():
    reserved, reply = asyncio.Event(), asyncio.Event()
    sent = []

    async def send(url, body):
        sent.append(body)
        if "reserveId" in body:
            reserved.set()
            await reply.wait()
        return {"state": "gpu"}

    async def start():
        async with Lease(Budget("local", send), background=True):
            pytest.fail("closed viewer started a GPU")

    task = asyncio.create_task(start())
    await reserved.wait()
    task.cancel()
    reply.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert sent[1] == {"settleId": sent[0]["reserveId"], "seconds": 0}


@pytest.fixture
def accelerator(monkeypatch):
    modal = MagicMock()
    invoke = AsyncMock(return_value=b"")
    modal.Cls.from_name.return_value.return_value.window.remote.aio = invoke
    monkeypatch.setitem(sys.modules, "modal", modal)
    monkeypatch.setattr(worker, "os", MagicMock(getenv=lambda name, default: default))
    send = AsyncMock(return_value={"state": "gpu"})
    monkeypatch.setattr(worker, "Budget", lambda scene: Budget(scene, send))
    monkeypatch.setattr(Lease, "IDLE_S", 0)
    return invoke, send


@pytest.mark.parametrize("dense,photos", [(True, []), (True, [b"real"]), (False, [b"live"])])
@pytest.mark.parametrize("error", [TimeoutError, OSError, asyncio.CancelledError])
async def test_ambiguous_dispatch_charges_call_limit_and_tail(accelerator, dense, photos, error):
    invoke, send = accelerator
    remote = await worker.modal_remote("local", dense=dense)()
    invoke.side_effect = error
    with pytest.raises((RuntimeError, asyncio.CancelledError)):
        await remote(photos, True)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    reserve, settle = send.await_args_list
    assert settle.args[1] == {"settleId": reserve.args[1]["reserveId"], "seconds": 90}


def modal_error(name):
    error = type(name, (Exception,), {})
    error.__module__ = "modal.exception"
    return error


async def settled(accelerator, monkeypatch, error):
    invoke, send = accelerator
    monkeypatch.setattr(worker, "time", MagicMock(monotonic=MagicMock(side_effect=[10, 10.5])))
    remote = await worker.modal_remote("local")()
    invoke.side_effect = error
    with pytest.raises(RuntimeError):
        await remote([b"live"], True)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    return send.await_args_list[1].args[1]["seconds"]


@pytest.mark.parametrize("name", sorted(worker.REFUSED))
async def test_refused_call_charges_only_the_wait(accelerator, monkeypatch, name):
    # A page asks again every few seconds: 90 s each would close live 3D for everybody.
    error = modal_error(name.rpartition(".")[2])
    assert await settled(accelerator, monkeypatch, error) == 0.5


@pytest.mark.parametrize(
    "name", ["ServiceError", "InternalError", "ConnectionError", "FunctionTimeoutError"]
)
async def test_unclear_modal_error_keeps_the_full_charge(accelerator, monkeypatch, name):
    assert await settled(accelerator, monkeypatch, modal_error(name)) == 90


def test_refusals_are_real_modal_errors():
    modal = pytest.importorskip("modal")
    for name in worker.REFUSED:
        assert worker.refused(getattr(modal.exception, name.rpartition(".")[2])("no"))


@pytest.mark.parametrize("dispatched", [True, False])
async def test_last_close_during_draw_stops_only_admission(accelerator, dispatched, monkeypatch):
    from draw.room import Room
    from draw.worker import Client

    invoke, send = accelerator
    blocked, release = asyncio.Event(), asyncio.Event()

    async def pause(*args):
        blocked.set()
        await release.wait()
        return {"state": "gpu"}

    if dispatched:
        monkeypatch.setattr(worker, "time", MagicMock(monotonic=MagicMock(side_effect=[10, 29.5])))
        invoke.side_effect = pause
    else:
        send.side_effect = pause
    client = Client("", MagicMock(), Room())
    estimate = client.metric = depth.metric("local")
    estimate.warm()
    task = estimate.starting
    await blocked.wait()
    client.preload.drawing = True
    client.closed()
    if dispatched:
        client.preload.drawing = False
        client.closed()
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(task, return_exceptions=True)
    assert invoke.await_count == int(dispatched)
    assert task.cancelled() is not dispatched
    reserve, settle = send.await_args_list
    assert settle.args[1]["settleId"] == reserve.args[1]["reserveId"]
    assert settle.args[1]["seconds"] == (49.5 if dispatched else 0)


async def test_shutdown_cancels_outstanding_start_at_full_bound(accelerator):
    from draw.room import Room
    from draw.worker import Client

    invoke, send = accelerator
    started = asyncio.Event()

    async def blocked(*args):
        started.set()
        await asyncio.Future()

    invoke.side_effect = blocked
    client = Client("", MagicMock(), Room())
    client.metric = depth.metric("local")
    client.metric.warm()
    await started.wait()
    client.closed()
    await asyncio.wait_for(client.cool(), 1)
    assert send.await_args_list[-1].args[1]["seconds"] == 90


async def test_lost_reply_after_limit_charges_actual_duration(accelerator, monkeypatch):
    invoke, send = accelerator
    monkeypatch.setattr(worker, "time", MagicMock(monotonic=MagicMock(side_effect=[10, 80])))
    invoke.side_effect = OSError
    remote = await worker.modal_remote("local", dense=True)()
    with pytest.raises(RuntimeError):
        await remote([], True)
    assert send.await_args_list[-1].args[1]["seconds"] == 100
