"""Transport only the seed, small RGB supervision, calibration and a frozen neighbour."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import sys
import time
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from buildup.budget import Budget, Gate, GpuMeter, Policy, sensor_kind
from buildup.geometry import Cloud, splat_tiles
from buildup.worker import Tile, Writer, run
from supervisor.jobs import scene_job

MODAL = Path(__file__).resolve().parents[3] / "infra" / "modal" / "live_preview.py"


def pack(tile: Tile, prior: Cloud | None) -> bytes:
    w, h = 320, 180
    matrices, targets, valid = [], [], []
    for frame in tile.frames:
        fx, fy, cx, cy = frame.k
        matrices.append([[fx * w, 0, cx * w], [0, fy * h, cy * h], [0, 0, 1]])
        targets.append(cv2.resize(frame.rgb, (w, h), interpolation=cv2.INTER_AREA))
        mask = (frame.depth >= 150) & (frame.depth <= 10000)
        valid.append(cv2.resize(mask.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST))
    batch = {key: a.astype(np.float32) for key, a in vars(tile.cloud).items()}
    batch.update(
        views=np.array([f.world_to_camera() for f in tile.frames]),
        ks=np.array(matrices),
        targets=np.array(targets),
        valid=np.array(valid),
    )
    if prior is not None:
        batch.update(
            ring_means=prior.means.astype(np.float32),
            ring_quats=np.tile(np.array([1, 0, 0, 0], np.float32), (len(prior.means), 1)),
            ring_f_dc=((prior.rgb - 0.5) / splat_tiles.SH_C0).astype(np.float32),
            ring_log_scales=np.log(prior.scales).astype(np.float32),
            ring_logit_opacity=np.log(prior.opacity / (1 - prior.opacity)).astype(np.float32),
        )
    data = io.BytesIO()
    np.savez(data, **batch)
    return data.getvalue()


def improved(result: bytes, seed: Cloud) -> Cloud | None:
    with np.load(io.BytesIO(result), allow_pickle=False) as archive:
        before, after = archive["loss"]
        if not 0 <= after < before or not np.isfinite(before):
            return None
        cloud = Cloud(**{key: archive[key] for key in vars(seed)})
    for key, values in vars(cloud).items():
        if values.shape != vars(seed)[key].shape or not np.isfinite(values).all():
            return None
    if (
        np.any(cloud.scales <= 0)
        or np.any(cloud.scales > 0.15)
        or np.any(cloud.opacity <= 0)
        or np.any(cloud.opacity >= 1)
        or np.any(np.abs(cloud.means - seed.means) > 0.04)
    ):
        return None
    return cloud


class Refiner:
    def __init__(self, remote: Callable[[bytes], Awaitable[bytes]], gate: Gate | None = None):
        self.remote = remote
        self.gate = gate
        self.previous: Cloud | None = None

    @scene_job
    async def __call__(self, tile: Tile, version: int, writer: Writer) -> None:
        # Not admitted (always-on camera outside a burst, or today's budget spent): the
        # CPU tile already committed stays as it is.
        if self.gate is not None and not await self.gate.admit(tile.frames[0].sensor):
            return
        prior, self.previous = self.previous, tile.cloud
        # Leave 5s for admission and 30s for scaledown inside the 180s debit.
        async with asyncio.timeout(145):
            result = await self.remote(await asyncio.to_thread(pack, tile, prior))
        cloud = improved(result, tile.cloud)
        if cloud is None:
            return
        refined = Tile(tile.frames, cloud)
        await writer.commit(refined.element(), await asyncio.to_thread(cloud.spz), expected=version)
        self.previous = cloud


def load_app() -> Any:
    spec = importlib.util.spec_from_file_location("live_preview", MODAL)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


async def gpu(scene: str, ready: Path | None) -> None:
    module = load_app()
    meter = GpuMeter()
    budget = Budget(scene)
    policy = Policy(sensor_kind(scene))
    gate = Gate(policy, budget)
    async with AsyncExitStack() as lifetime:
        active = False

        async def remote(payload: bytes) -> bytes:
            nonlocal active
            # Start lazily, after publishing CPU coverage. Cold image builds,
            # network failures and superseded versions never block the next batch.
            began = time.monotonic()
            try:
                if not active:
                    await lifetime.enter_async_context(module.app.run.aio())
                    active = True
                if not gate.still_wanted():
                    await budget.settle(0)
                    raise RuntimeError("Camera burst expired during startup")
                result = await module.refine.remote.aio(payload)
            except Exception as error:
                # The remote may still be running. Keep the full reservation.
                raise RuntimeError("Preview accelerator unavailable") from error
            await budget.settle(meter.finish(began, time.monotonic()))
            return result

        await run(scene, ready, Refiner(remote, gate), policy.observe)
