"""The same full-frame metrics on both sides of the split."""

import hashlib
import io
from pathlib import Path

import numpy as np
from agent import judge
from agent.geometry import Frame
from agent.rendering import depth_errors
from PIL import Image

from .batch import Draw, renderer
from .inputs import manifest, read_frames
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


def spread[T](items: list[T]) -> list[T]:
    """Use the same fixed full-resolution training views for every revision."""
    if len(items) <= 12:
        return items
    return [items[i] for i in np.linspace(0, len(items) - 1, 12, dtype=int)]


def measure(
    draw: Draw, f: Frame, distance: judge.Distance, *, seen: judge.Seen | None = None
) -> dict[str, float]:
    """Kit full-frame metrics with an already resident renderer (parity-tested)."""
    rendered, depth = draw(f)
    x, y = (np.asarray(i, dtype=np.float32) / 255 for i in (f.image, rendered))
    mse = float(np.mean((x - y) ** 2, dtype=np.float64))
    metrics = {
        "psnr": min(120.0, float(-10 * np.log10(mse))) if mse else 120.0,
        "lpips": float(distance(x, y)),
        "depthMm": float(np.nanmean(depth_errors(f, depth), dtype=np.float64)),
    }
    if not np.isfinite(list(metrics.values())).all():
        raise ValueError("nonfinite evaluation")
    if seen is not None:
        seen(f, rendered, depth, metrics)
    return metrics


def training_scores(
    data: bytes,
    cameras: list[Frame],
    metric: judge.Distance,
    out: Path | None = None,
    *,
    solid: bool = False,
) -> Row:
    scores = judge._Scores(evidence=False)
    if out is not None:
        out.mkdir()

    def save(f: Frame, image: np.ndarray, depth: np.ndarray, metrics: dict[str, float]) -> None:
        assert out is not None
        pair = Image.fromarray(np.hstack((f.image, image)))
        pair.save(out / f"{len(scores.samples):03}.png", compress_level=1)

    with renderer(load_glb(data, solid=solid).geometry()) as draw:
        for camera in spread(cameras):
            scores.samples.append(measure(draw, camera, metric, seen=save if out else None))
    metrics: Row = scores.result()["metrics"]
    return metrics


def check(training: Path, data: bytes, out: Path, *, solid: bool = False) -> Row:
    rows = manifest(training)
    cameras = read_frames(training, spread(rows))
    return {
        "training": len(cameras),
        "available": len(rows),
        "views": [f.ref for f in cameras],
        "metrics": training_scores(data, cameras, distance(), out, solid=solid),
        "comparisons": str(out),
    }


def region(
    camera: Frame, image: np.ndarray, depth: np.ndarray, metrics: dict[str, float]
) -> Row | None:
    """Locate the largest combined error on a 16x12 grid in room coordinates."""
    import cv2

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
