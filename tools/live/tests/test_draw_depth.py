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
