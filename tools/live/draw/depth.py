"""DA3METRIC only. No reference image, pose, or identifier leaves this worker."""

import asyncio
import io
from time import monotonic

import cv2
import numpy as np

from draw.contract import Camera, DrawError
from vision.worker import Remote, jpeg, modal_remote


class Metric:
    """One lazy remote and one optional start per room, shared with real work."""

    def __init__(self, scene: str):
        self.scene = scene
        self.remote: Remote | None = None
        self.single_only = False
        self.dispatched = asyncio.Event()
        self.starting: asyncio.Task[None] | None = None
        self.next_start = 0.0

    async def connect(self) -> Remote:
        if self.remote is None:
            # Constructing a handle does not start a GPU. Never block a real
            # request behind a slow speculative client initialization.
            handle = await modal_remote(self.scene, dense=True, warm_dispatched=self.dispatched)()
            self.remote = self.remote or handle
        return self.remote

    def warm(self) -> None:
        if (self.starting and not self.starting.done()) or monotonic() < self.next_start:
            return
        # A viewer renews every 20 s. Coalesce renewals from other viewers.
        self.next_start = monotonic() + 18
        self.dispatched.clear()
        self.starting = asyncio.create_task(self.start())

    async def start(self) -> None:
        try:
            remote = await self.connect()
            await remote([], True)
        except Exception:  # noqa: BLE001 - speculation must never fail a draw
            # Don't poll a closed budget on each renewal.
            self.next_start = float("inf")
        finally:
            if self.starting is asyncio.current_task():
                self.starting = None

    def stop(self, *, shutdown: bool = False) -> None:
        if self.next_start == float("inf"):
            self.next_start = 0
        task = self.starting
        if task and not task.cancelling() and (shutdown or not self.dispatched.is_set()):
            task.cancel()

    async def __call__(self, rgb: np.ndarray, camera: Camera) -> tuple[np.ndarray, float]:
        return (await self.many([(rgb, camera)]))[0]

    async def _raw(self, images: list[bytes]) -> list[np.ndarray]:
        remote = await self.connect()
        if len(images) > 1 and not self.single_only:
            data = await remote(images, True)
            with np.load(io.BytesIO(data), allow_pickle=False) as result:
                if result.files != ["metric_raw"]:
                    return [result[f"metric_raw_{i}"][0] for i in range(len(images))]
                # Older deployments inferred all views jointly. Discard that reply
                # and use single calls for the rest of this connection.
                self.single_only = True
        maps = []
        for image in images:
            data = await remote([image], True)
            with np.load(io.BytesIO(data), allow_pickle=False) as result:
                maps.append(result["metric_raw"][0])
        return maps

    async def many(
        self, windows: list[tuple[np.ndarray, Camera]]
    ) -> list[tuple[np.ndarray, float]]:
        try:
            # Prepare the real input during startup. A failed or cancelled
            # speculation has no authority over the draw's own reservation.
            images = [
                await asyncio.to_thread(jpeg, rgb, camera.width, 95) for rgb, camera in windows
            ]
            maps = await self._raw(images)
            self.next_start = monotonic() + 9
            estimates = []
            for (_, camera), raw in zip(windows, maps, strict=True):
                h, w = raw.shape
                scale = (camera.fx * w / camera.width + camera.fy * h / camera.height) / 600
                depth = cv2.resize(
                    raw.astype(np.float32), camera.size, interpolation=cv2.INTER_NEAREST_EXACT
                )
                estimates.append((depth * scale, scale))
            return estimates
        except Exception as exc:
            raise DrawError("unavailable", billed=False) from exc


def metric(scene: str) -> Metric:
    return Metric(scene)
