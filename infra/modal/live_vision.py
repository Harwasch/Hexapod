"""Browser camera geometry on an L4: cameras and depth for one window of video frames.

Depth Anything 3 (Apache-2.0 checkpoints only: DA3-BASE for the window's cameras and
depth, DA3METRIC-LARGE for metres). The larger DA3 checkpoints are CC BY-NC 4.0 and
must not be used here. The room worker (tools/live/vision) keeps credentials, the
track and every write; this function sees only JPEG frames and returns arrays.
"""

from __future__ import annotations

import io

import modal

DA3_COMMIT = "3d835ec1a5802d64a8b8b15f817a1ab54809bfe4"
MULTI = "depth-anything/DA3-BASE"
METRIC = "depth-anything/DA3METRIC-LARGE"

app = modal.App("worldops-live-vision")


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


# One L4 at most; the room worker meters it against the shared daily live GPU budget
# (tools/live/buildup/budget.py), with the same billed idle as SCALEDOWN_S.
@app.cls(
    image=image, gpu="L4", cpu=2, memory=16384, max_containers=1, timeout=60, scaledown_window=30
)
class Vision:
    @modal.enter()
    def load(self) -> None:
        import torch
        from depth_anything_3.api import DepthAnything3

        self.torch = torch
        self.multi = DepthAnything3.from_pretrained(MULTI).to("cuda").eval()
        self.metric = DepthAnything3.from_pretrained(METRIC).to("cuda").eval()

    @modal.method()
    def window(self, jpegs: list[bytes], metric: bool) -> bytes:
        """npz: depth [N,h,w] f32, extrinsics [N,3,4] OpenCV w2c, intrinsics [N,3,3] at
        depth resolution, conf [N,h,w], and with `metric` the first frame's metres."""
        import numpy as np
        from PIL import Image

        frames = [np.asarray(Image.open(io.BytesIO(b)).convert("RGB")) for b in jpegs]
        with self.torch.inference_mode():
            p = self.multi.inference(frames)
            out = {
                "depth": np.asarray(p.depth, np.float32),
                "conf": np.asarray(p.conf, np.float32),
                "extrinsics": np.asarray(p.extrinsics, np.float32),
                "intrinsics": np.asarray(p.intrinsics, np.float32),
            }
            if metric:
                m = self.metric.inference(frames[:1])
                metric_depth = np.asarray(m.depth, np.float32)[0]
                # DA3METRIC predicts no camera (its intrinsics are None), so take the
                # focal from DA3-BASE's first camera, rescaled to the metric depth's width.
                k = out["intrinsics"][0]
                focal = (k[0, 0] + k[1, 1]) / 2 * metric_depth.shape[1] / out["depth"].shape[2]
                # DA3 README: metric_depth = focal * net_output / 300, focal in pixels.
                out["metric"] = metric_depth * focal / 300
        data = io.BytesIO()
        np.savez(data, **out)
        return data.getvalue()
