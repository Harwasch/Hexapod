"""Paired, full-view scoring ported from codex/model-scan-mode scan-to-scene/refine.py."""

from collections.abc import Callable
from typing import Any

import numpy as np

from agent.geometry import Frame, Part
from agent.rendering import Geometry, boxes, depth_errors, photo, render
from agent.vision import jpeg

Distance = Callable[[np.ndarray, np.ndarray], float]


def perceptual() -> Distance:
    import lpips
    import torch

    device = "cuda" if torch.cuda.is_available() else "cpu"
    net = lpips.LPIPS(net="alex").eval().to(device)

    def distance(a: np.ndarray, b: np.ndarray) -> float:
        def image(x: np.ndarray) -> Any:
            return torch.from_numpy(x).permute(2, 0, 1).unsqueeze(0).to(device) * 2 - 1

        with torch.inference_mode():
            return net(image(a), image(b)).item()

    return distance


def improves(old: dict[str, float], new: dict[str, float]) -> bool:
    return (
        old.keys() == new.keys() == {"psnr", "lpips", "depthMm"}
        and bool(np.isfinite([*old.values(), *new.values()]).all())
        and old != new
        and new["psnr"] >= old["psnr"]
        and new["lpips"] <= old["lpips"]
        and new["depthMm"] <= old["depthMm"]
    )


def score(scene: list[Geometry], held: list[Frame], distance: Distance) -> dict[str, Any]:
    views = []
    for f in held:
        rendered, depth = render(scene, f)
        if rendered.shape != f.image.shape:
            raise ValueError("render and sensor dimensions differ")
        x, y = (np.asarray(i, dtype=np.float32) / 255 for i in (f.image, rendered))
        mse = float(np.mean((x - y) ** 2, dtype=np.float64))
        metrics = {
            "psnr": float(-10 * np.log10(max(mse, 1e-12))),
            "lpips": float(distance(x, y)),
            "depthMm": float(np.nanmean(depth_errors(f, depth), dtype=np.float64)),
        }
        if not np.isfinite(list(metrics.values())).all():
            raise ValueError("nonfinite evaluation")
        views.append((metrics, jpeg(np.hstack((f.image, rendered)))))
    if not views:
        raise ValueError("no evaluation")
    return {
        "metrics": {k: float(np.mean([m[k] for m, _ in views])) for k in views[0][0]},
        "worst": [img for _, img in sorted(views, key=lambda v: -v[0]["lpips"])[:3]],
    }


def parts(objects: list[dict]) -> list[Part]:
    return [Part.load(p) for obj in objects for p in obj["parts"]]


def evaluate(
    train: list[Frame],
    held: list[Frame],
    old: list[dict],
    new: list[dict],
    distance: Distance | None = None,
) -> dict[str, Any]:
    if not train or {f.ref for f in train} & {f.ref for f in held}:
        raise ValueError("invalid partition")
    distance = distance or perceptual()
    baseline = [boxes(parts(old))] if old else [photo(f) for f in train]
    before = score(baseline, held, distance)
    after = score([boxes(parts(new))], held, distance)
    return {"before": before["metrics"], "score": after["metrics"], "worst": after["worst"]}
