"""The same full-frame metrics on both sides of the split."""

import hashlib
import io
from pathlib import Path

import numpy as np
from agent import judge
from agent.geometry import Frame
from PIL import Image

from .inputs import frames
from .model import Row, load_glb


def distance() -> judge.Distance:
    import lpips
    import torch

    weights = Path(torch.hub.get_dir()) / "checkpoints/alexnet-owt-7be5be79.pth"
    if not weights.is_file():
        raise ValueError("LPIPS needs locally cached AlexNet weights")
    # The pinned LPIPS wheel predates Torch's ZIP checkpoint format. Allow the
    # legacy loader only on these exact bundled calibration bytes, never user files.
    calibration = (Path(lpips.__file__).parent / "weights/v0.1/alex.pth").read_bytes()
    if hashlib.sha256(calibration).hexdigest() != (
        "df73285e35b22355a2df87cdb6b70b343713b667eddbda73e1977e0c860835c0"
    ):
        raise ValueError("unexpected LPIPS calibration")
    net = lpips.LPIPS(net="alex", pretrained=False, verbose=False).eval()
    net.load_state_dict(
        torch.load(io.BytesIO(calibration), map_location="cpu", weights_only=False), strict=False
    )

    def measure(a: np.ndarray, b: np.ndarray) -> float:
        with torch.inference_mode():
            images = torch.from_numpy(np.stack((a, b))).permute(0, 3, 1, 2) * 2 - 1
            return float(net(images[:1], images[1:]).item())

    return measure


def training_scores(
    data: bytes, cameras: list[Frame], metric: judge.Distance, out: Path | None = None
) -> Row:
    scene = load_glb(data).geometry()
    scores = judge._Scores(evidence=False)
    if out is not None:
        out.mkdir()
    for i, camera in enumerate(cameras):
        image = scores.measure(scene, camera, metric)
        if out is not None:
            Image.fromarray(np.hstack((camera.image, image))).save(out / f"{i:03}.png")
    metrics: Row = scores.result()["metrics"]
    return metrics


def check(training: Path, data: bytes, out: Path) -> Row:
    cameras = frames(training)
    return {
        "training": len(cameras),
        "metrics": training_scores(data, cameras, distance(), out),
        "comparisons": str(out),
    }


def region(
    camera: Frame, image: np.ndarray, depth: np.ndarray, metrics: dict[str, float]
) -> Row | None:
    """Locate the largest combined error on a 16x12 grid in room coordinates."""
    import cv2
    from agent.rendering import depth_errors

    color = np.abs(camera.image.astype("f4") - image).mean(2) / 255
    error = np.nan_to_num(depth_errors(camera, depth) / 500).clip(0, 1)
    cells = np.maximum(
        *(cv2.resize(a, (16, 12), interpolation=cv2.INTER_AREA) for a in (color, error))
    )
    y, x = np.unravel_index(cells.argmax(), cells.shape)
    h, w = camera.depth.shape
    v, u = np.nonzero(camera.depth)
    near = (abs(u * 16 // w - x) <= 1) & (abs(v * 12 // h - y) <= 1)
    points = camera.points()[near]
    if not len(points):
        return None
    return {"bounds": [*points.min(0).tolist(), *points.max(0).tolist()], "lpips": metrics["lpips"]}
