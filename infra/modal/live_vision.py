"""Browser camera geometry on an L4: cameras and depth for one window of video frames.

Depth Anything 3 (Apache-2.0 checkpoints only: DA3-BASE for the window's cameras and
depth, DA3METRIC-LARGE for metres). The larger DA3 checkpoints bar commercial use and
must not be used here. The room worker (tools/live/vision) keeps credentials, the
track and every write; this function sees only JPEG frames and returns arrays.
"""

from __future__ import annotations

import io
import os

import modal

DA3_COMMIT = "3d835ec1a5802d64a8b8b15f817a1ab54809bfe4"
MULTI = "depth-anything/DA3-BASE"
METRIC = "depth-anything/DA3METRIC-LARGE"
KEEP = 4

LIVE = "worldops-live-vision"
NAME = os.getenv("LIVE_VISION_APP", LIVE)
app = modal.App(NAME)


def download() -> None:
    from huggingface_hub import snapshot_download

    for repo in (MULTI, METRIC):
        snapshot_download(repo)


image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("git", "libgl1", "libglib2.0-0")
    .pip_install("torch==2.5.1", "torchvision==0.20.1", "xformers==0.0.28.post3")
    .pip_install(f"git+https://github.com/ByteDance-Seed/Depth-Anything-3@{DA3_COMMIT}")
    # DA3 imports addict but its pyproject does not declare it.
    .pip_install("huggingface_hub>=0.25", "pillow>=10", "numpy>=1.26", "addict")
    .run_function(download)
)


# An L4 for each of the people scanning at the same moment, up to as many calls as the API lets
# run at once (MAX_CALLS, apps/api/app/services/live_gpu.py); the room worker meters it against the shared daily live GPU budget
# (tools/live/buildup/budget.py), with the same billed idle as SCALEDOWN_S.
@app.cls(
    image=image,
    gpu="L4",
    cpu=2,
    memory=16384,
    max_containers=4 if NAME == LIVE else 1,
    timeout=60,
    scaledown_window=30,
    enable_memory_snapshot=True,
    experimental_options={"enable_gpu_snapshot": True},
)
class Vision:
    @modal.enter(snap=True)
    def load(self) -> None:
        import numpy as np
        import torch
        from depth_anything_3.api import DepthAnything3

        self.torch = torch
        self.multi = DepthAnything3.from_pretrained(MULTI).to("cuda").eval()
        self.metric = DepthAnything3.from_pretrained(METRIC).to("cuda").eval()
        # A first inference is slow (kernels, memory): done here, not on a walk's first window.
        blank = [np.zeros((294, 518, 3), np.uint8)] * 8
        with torch.inference_mode():
            self.multi.inference(blank)
            self.metric.inference(blank)

    @modal.method()
    def window(
        self, jpegs: list[bytes], metric: bool, ray: bool = False, dense: bool = False
    ) -> bytes:
        """npz: depth [N,h,w], extrinsics [N,3,4] OpenCV w2c, intrinsics [N,3,3] at that
        resolution, and with `metric` every frame's metres [N,h',w'] and the metric
        model's unscaled output (`metric_raw`, metres x 300 / focal). Depth is every
        KEEP-th pixel in f16: the worker's grid is 80 x 60, and full maps made each reply
        about 24 MB. `seconds` is [decode, cameras and depth, metric]. No frames only starts
        the GPU, and gets nothing back. With dense=True, return native metric_raw for
        one placed camera or metric_raw_0, metric_raw_1, ... for independent views."""
        if not jpegs:
            return b""
        import time

        import numpy as np
        from PIL import Image

        clock = [time.monotonic()]
        frames = [np.asarray(Image.open(io.BytesIO(b)).convert("RGB")) for b in jpegs]
        clock.append(time.monotonic())
        with self.torch.inference_mode():
            if dense:
                # Share transport only. Joint inference can change samples and resolution.
                maps = {}
                for i, frame in enumerate(frames):
                    key = "metric_raw" if len(frames) == 1 else f"metric_raw_{i}"
                    maps[key] = np.asarray(self.metric.inference([frame]).depth, np.float32)
                data = io.BytesIO()
                np.savez(data, **maps)
                return data.getvalue()
            # Cameras from the camera decoder. The README calls the ray head (`ray`) more
            # accurate, but on a real 5.9 m office walk at live speed it was worse (12-14 cm
            # of position error, against 10-12 cm, three runs each) and slower.
            p = self.multi.inference(frames, use_ray_pose=ray)
            depth, k = np.asarray(p.depth), np.asarray(p.intrinsics, np.float32)
            small = depth[:, ::KEEP, ::KEEP].astype(np.float16)
            resized = np.array(
                [small.shape[2] / depth.shape[2], small.shape[1] / depth.shape[1], 1]
            )
            out = {
                "depth": small,
                "extrinsics": np.asarray(p.extrinsics, np.float32),
                "intrinsics": (k * resized[None, :, None]).astype(np.float32),
            }
            clock.append(time.monotonic())
            if metric:
                m = self.metric.inference(frames)
                raw = np.asarray(m.depth, np.float32)
                # DA3METRIC predicts no camera, so each frame's focal comes from DA3-BASE,
                # rescaled to the metric depth's width. README: metres = focal * raw / 300.
                focal = (k[:, 0, 0] + k[:, 1, 1]) / 2 * raw.shape[2] / depth.shape[2]
                raw_small = raw[:, ::KEEP, ::KEEP]
                out["metric"] = (raw_small * focal[:, None, None] / 300).astype(np.float16)
                # Unscaled, so a caller that knows the lens better can apply its own focal.
                # The focal is in full-size pixels; `metric_size` is that size.
                out["metric_raw"] = raw_small.astype(np.float16)
                out["metric_size"] = np.array(raw.shape[1:])
        clock.append(time.monotonic())
        out["seconds"] = np.diff(clock)
        data = io.BytesIO()
        np.savez(data, **out)
        return data.getvalue()
