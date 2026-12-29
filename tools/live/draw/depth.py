"""DA3METRIC only. No reference image, pose, or identifier leaves this worker."""

import io

import cv2
import numpy as np

from draw.build import Estimate
from draw.contract import Camera, DrawError
from vision.worker import Remote, jpeg, modal_remote


def metric(scene: str) -> Estimate:
    remote: Remote | None = None

    async def estimate(rgb: np.ndarray, camera: Camera) -> tuple[np.ndarray, float]:
        nonlocal remote
        try:
            if remote is None:
                remote = await modal_remote(scene, dense=True)()
            data = await remote([jpeg(rgb, camera.width, 95)], True)
            with np.load(io.BytesIO(data), allow_pickle=False) as result:
                raw = result["metric_raw"][0].astype(np.float32)
            h, w = raw.shape
            scale = (camera.fx * w / camera.width + camera.fy * h / camera.height) / 600
            depth = cv2.resize(raw, camera.size, interpolation=cv2.INTER_NEAREST_EXACT)
            return depth * scale, scale
        except Exception as exc:
            raise DrawError("unavailable", billed=False) from exc

    return estimate
