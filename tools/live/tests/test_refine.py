"""No Modal calls. Exercise both ends of the numerical handoff in memory."""

import importlib.util
import io
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import numpy as np
import pytest

from buildup.geometry import Frame, fit, splat_tiles
from buildup.refine import MODAL, Refiner, improved, pack
from buildup.worker import Tile


def seed() -> Tile:
    frame = Frame(
        "id",
        1,
        np.array([0, 0, 0, 0, 0, 0, 1.0]),
        np.array([1, 1, 0.5, 0.5]),
        np.full((3, 4), 2000, np.uint16),
        np.full((18, 32, 3), 64, np.uint8),
    )
    return Tile([frame], fit([frame.samples()]))


def response(tile: Tile, before: float, after: float) -> bytes:
    result = io.BytesIO()
    np.savez(result, **vars(tile.cloud), loss=[before, after])
    return result.getvalue()


def test_gpu_layout_and_refusal() -> None:
    tile = seed()
    with np.load(io.BytesIO(pack(tile, tile.cloud))) as batch:
        assert batch["targets"].shape == (1, 180, 320, 3)
        assert batch["valid"].all()
        assert np.allclose(batch["means"], tile.cloud.means)
        assert np.array_equal(batch["ks"][0], [[320, 0, 160], [0, 180, 90], [0, 0, 1]])
        assert np.array_equal(batch["views"][0], np.diag([1, -1, -1, 1]))
        assert np.array_equal(batch["ring_means"], batch["means"])
    for value in [1, 2, np.nan, -1]:
        assert improved(response(tile, 1, value), tile.cloud) is None
    other = seed()
    other.cloud.means += 0.5
    assert improved(response(other, 1, 0.5), tile.cloud) is None


async def test_gpu_commit_is_conditional_and_retains_source_views() -> None:
    tile = seed()
    writer = AsyncMock()
    remote = AsyncMock(side_effect=[response(tile, 1, 0.5), response(tile, 0.5, 0.6)])
    refine = Refiner(remote)
    await refine(tile, 11, writer)
    await refine(tile, 12, writer)
    writer.commit.assert_awaited_once()
    args, kwargs = writer.commit.await_args
    assert args[0] == tile.element()
    assert kwargs == {"expected": 11}
    assert len(splat_tiles.unpack_spz(args[1])["x"]) == len(tile.cloud.means)


def test_train_with_cpu_autograd_and_frozen_pipeline_ring(monkeypatch: pytest.MonkeyPatch) -> None:
    # Optional trainer environment. Keep torch out of the LiveKit worker's dependency set.
    torch = pytest.importorskip("torch")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "pipeline"))
    spec = importlib.util.spec_from_file_location(
        "preview_train", MODAL.with_name("live_preview_train.py")
    )
    assert spec and spec.loader
    trainer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(trainer)
    tile = seed()
    n = len(tile.cloud.means)
    draws = []

    def differentiable(**args: Any) -> tuple[Any, None, dict]:
        # A stand-in for the CUDA rasterizer alone. The real ring adapter, losses,
        # autograd, Adam, supervision and exported arrays run on CPU.
        assert args["means"].shape == (2 * n, 3)
        draws.append(args["colors"].detach().clone())
        image = (args["colors"] * args["opacities"][:, None]).mean(0)
        return image.expand(1, args["height"], args["width"], 3), None, {}

    with np.load(io.BytesIO(pack(tile, tile.cloud))) as batch:
        result = trainer.train(batch, differentiable, "cpu", steps=2)
    assert len(draws) == 4
    assert torch.equal(draws[0][n:], draws[-1][n:])
    assert not torch.equal(draws[0][:n], draws[-1][:n])
    assert result["loss"][1] < result["loss"][0]
    assert result["means"].shape == (n, 3)


def test_modal_function_uses_pinned_trainer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Import the real app definition when its optional SDK is on the path. No RPCs."""
    pytest.importorskip("modal")
    from buildup.refine import load_app

    module = load_app()

    def fake_train(argv: list[Any], *, check: bool, timeout: int) -> None:
        assert argv[:2] == ["/opt/trainer/bin/python", "/root/live_preview_train.py"]
        assert check and 0 < timeout < 120
        assert argv[2].read_bytes() == b"seed"
        argv[3].write_bytes(b"fitted")

    monkeypatch.setattr(module.subprocess, "run", fake_train)
    assert module.invoke_trainer(b"seed") == b"fitted"
