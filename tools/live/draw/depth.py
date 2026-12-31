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
        self.starting: asyncio.Task[None] | None = None
        self.next_start = 0.0

    async def connect(self) -> Remote:
        if self.remote is None:
            # Constructing a handle does not start a GPU. Never block a real
            # request behind a slow speculative client initialization.
            handle = await modal_remote(self.scene, dense=True)()
            self.remote = self.remote or handle
        return self.remote

    def warm(self) -> None:
        if self.starting or monotonic() < self.next_start:
            return
        # A viewer renews every 20 s. Coalesce renewals from other viewers.
        self.next_start = monotonic() + 18
        self.starting = asyncio.create_task(self.start())

    async def start(self) -> None:
        try:
            async with asyncio.timeout(15):
                remote = await self.connect()
                await remote([], True)
        except Exception:  # noqa: BLE001 - speculation must never fail a draw
            # Don't poll a closed budget on each renewal.
            self.next_start = float("inf")
        finally:
            if self.starting is asyncio.current_task():
                self.starting = None

    def stop(self) -> None:
        if self.next_start == float("inf"):
            self.next_start = 0
        if self.starting:
            self.starting.cancel()
            self.starting = None

    async def __call__(self, rgb: np.ndarray, camera: Camera) -> tuple[np.ndarray, float]:
        try:
            # Prepare the real input during startup. A failed or cancelled
            # speculation has no authority over the draw's own reservation.
            image = await asyncio.to_thread(jpeg, rgb, camera.width, 95)
            remote = await self.connect()
            data = await remote([image], True)
            self.next_start = monotonic() + 9
            with np.load(io.BytesIO(data), allow_pickle=False) as result:
                raw = result["metric_raw"][0].astype(np.float32)
            h, w = raw.shape
            scale = (camera.fx * w / camera.width + camera.fy * h / camera.height) / 600
            depth = cv2.resize(raw, camera.size, interpolation=cv2.INTER_NEAREST_EXACT)
            return depth * scale, scale
        except Exception as exc:
            raise DrawError("unavailable", billed=False) from exc


def metric(scene: str) -> Metric:
    return Metric(scene)
