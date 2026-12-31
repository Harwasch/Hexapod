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
from vision import worker


def test_dense_output_keeps_native_samples_and_skips_the_camera_model(monkeypatch):
    modal = MagicMock()
    for decorator in (modal.App.return_value.cls, modal.enter, modal.method):
        decorator.return_value = lambda item: item
    monkeypatch.setitem(sys.modules, "modal", modal)
    module = runpy.run_path(str(Path(__file__).resolve().parents[3] / "infra/modal/live_vision.py"))
    model = module["Vision"]()
    model.torch, model.metric, model.multi = MagicMock(), MagicMock(), MagicMock()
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


async def test_dense_call_requires_and_settles_live_gpu_lease(monkeypatch):
    modal = MagicMock()
    invoke = AsyncMock(return_value=b"reply")
    modal.Cls.from_name.return_value.return_value.window.remote.aio = invoke
    monkeypatch.setitem(sys.modules, "modal", modal)
    monkeypatch.setattr(worker, "os", MagicMock(getenv=lambda name, default: default))
    send = AsyncMock(return_value={"state": "capped"})
    monkeypatch.setattr(worker, "Budget", lambda scene: Budget(scene, send))
    monkeypatch.setattr(Lease, "IDLE_S", 0)
    remote = await worker.modal_remote("local", dense=True)()
    with pytest.raises(RuntimeError, match="budget closed"):
        await remote([b"pixels"], True)
    invoke.assert_not_awaited()
    send.return_value = {"state": "gpu"}
    assert await remote([b"pixels"], True) == b"reply"
    invoke.assert_awaited_once_with([b"pixels"], True, False, True)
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
