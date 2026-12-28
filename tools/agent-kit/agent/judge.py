"""Paired, full-view scoring ported from codex/model-scan-mode scan-to-scene/refine.py."""

from collections.abc import Callable
from statistics import fmean
from typing import Any

import numpy as np

from agent.geometry import Frame
from agent.rendering import Geometry, depth_errors, geometry, render
from agent.scan_assets import default_photos, photo_catalog
from agent.vision import jpeg

Distance = Callable[[np.ndarray, np.ndarray], float]
#: Told of every candidate render: the held frame, its image and depth, and its metrics.
Seen = Callable[[Frame, np.ndarray, np.ndarray, dict[str, float]], None]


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


class _Scores:
    """Aggregate all cameras, keeping only the three highest-LPIPS comparisons."""

    def __init__(self, *, evidence: bool = True) -> None:
        self.evidence = evidence
        self.samples: list[dict[str, float]] = []
        self.worst: list[tuple[float, str]] = []

    def measure(
        self,
        scene: list[Geometry],
        f: Frame,
        distance: Distance,
        current: np.ndarray | None = None,
        seen: Seen | None = None,
    ) -> np.ndarray:
        rendered, depth = render(scene, f)
        if rendered.shape != f.image.shape:
            raise ValueError("render and sensor dimensions differ")
        x, y = (np.asarray(i, dtype=np.float32) / 255 for i in (f.image, rendered))
        mse = float(np.mean((x - y) ** 2, dtype=np.float64))
        metrics = {
            "psnr": min(120.0, float(-10 * np.log10(mse))) if mse else 120.0,
            "lpips": float(distance(x, y)),
            "depthMm": float(np.nanmean(depth_errors(f, depth), dtype=np.float64)),
        }
        if not np.isfinite(list(metrics.values())).all():
            raise ValueError("nonfinite evaluation")
        self.samples.append(metrics)
        if seen:
            seen(f, rendered, depth, metrics)
        error = metrics["lpips"]
        if self.evidence and (len(self.worst) < 3 or error > self.worst[-1][0]):
            panels = (f.image, rendered) if current is None else (f.image, current, rendered)
            self.worst.append((error, jpeg(np.hstack(panels))))
            self.worst.sort(key=lambda entry: -entry[0])
            del self.worst[3:]
        return rendered

    def result(self) -> dict[str, Any]:
        if not self.samples:
            raise ValueError("no evaluation")
        return {
            "metrics": {k: fmean(m[k] for m in self.samples) for k in self.samples[0]},
            "worst": [image for _, image in self.worst],
        }


def score(scene: list[Geometry], held: list[Frame], distance: Distance) -> dict[str, Any]:
    scores = _Scores()
    for frame in held:
        scores.measure(scene, frame, distance)
    return scores.result()


def classical(train: list[Frame]) -> list[Geometry]:
    """Replay the publishable default photo mesh when there is no prebuilt catalog."""
    return geometry(default_photos(*photo_catalog(train)))


def evaluate(
    train: list[Frame],
    held: list[Frame],
    old: list[dict],
    new: list[dict],
    distance: Distance | None = None,
    seen: Seen | None = None,
) -> dict[str, Any]:
    # The classical baseline is built from training photos; a model baseline needs none.
    if not (train or old) or {f.ref for f in train} & {f.ref for f in held}:
        raise ValueError("invalid partition")
    distance = distance or perceptual()
    baseline = geometry(old) if old else classical(train)
    candidate = geometry(new)
    previous, repeat, proposal = _Scores(), _Scores(evidence=False), _Scores()
    for frame in held:
        # Rank by candidate LPIPS to inspect the largest remaining discrepancies.
        # Reuse this exact camera's full-resolution render before JPEG encoding.
        current = previous.measure(baseline, frame, distance)
        # Render and score again from the exact same decoded reference. No
        # extra Modal invocation, texture import, or second set of review images.
        repeat.measure(baseline, frame, distance)
        proposal.measure(candidate, frame, distance, current, seen)
    before, after = previous.result(), proposal.result()
    return {
        "before": before["metrics"],
        "score": after["metrics"],
        "samples": [
            {"ref": frame.ref, "before": a, "repeat": b, "score": c}
            for frame, a, b, c in zip(
                held, previous.samples, repeat.samples, proposal.samples, strict=True
            )
        ],
        "worst": after["worst"],
        "baselineWorst": before["worst"],
    }
