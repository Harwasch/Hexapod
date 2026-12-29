"""Offline medium-confidence sweep. Use --traffic separately for real-time Shapes replay."""

import argparse
import asyncio
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from bench import agreement, rough, scan, surface
from bench.fusion_bench import Replay, integrate_frame
from bench.provisional_bench import message, score
from buildup import fusion


@contextmanager
def gain(multiplier: int | None) -> Iterator[None]:
    """One writer at a time. None runs the shipping near-full policy unmodified."""
    if multiplier is None:
        yield
        return

    def scaled(z: np.ndarray) -> np.ndarray:
        # A gain of exactly one would classify a medium look as trusted.
        return np.minimum(0.95, (0.16 * multiplier) / (0.5 + 0.6 * z))

    with patch.object(fusion, "_medium_gain", scaled):
        yield


def sweep(log: list[scan.Frame]) -> dict[str, Replay]:
    writers = [(n, fusion.Fusion(), Replay()) for n in (1, 2, 4, None)]
    for i, frame in enumerate(scan.sample(log, 5)):
        mm, sure, *_ = message(frame)
        # Rotate who goes first. Exclude decoding and switching policies from timing.
        j = i % len(writers)
        for multiplier, volume, replay in writers[j:] + writers[:j]:
            with gain(multiplier):
                integrate_frame(replay, volume, frame, mm, sure)
    return {f"{n}x" if n else "close": replay for n, _, replay in writers}


def run(log: list[scan.Frame]) -> None:
    replays = sweep(log)
    with tempfile.TemporaryDirectory() as tmp:
        smooth = agreement.reference(log, Path(tmp) / "range.csv")
    refs = {"smooth": smooth, "rough": rough.reference(log)}
    for name, replay in replays.items():
        mesh = surface.join(replay.parts.values())
        print(name, "loose count / m²", *surface.loose(mesh))
        print("ms mean / p95", np.mean(replay.times), np.percentile(replay.times, 95))
        for label, (points, near) in refs.items():
            print(label)
            if not len(points):
                raise ValueError("empty reference")
            score(mesh, points, near)


async def traffic(log: list[scan.Frame]) -> None:
    from bench.shape_bench import measure

    for n in (1, None):
        with gain(n):
            result = await measure(log, fusion.Fusion)
        print("1x" if n else "close", "max scheduling delay ms", 1000 * result.late)
        for label, bins in (("with stop", result.buckets), ("live", result.live)):
            print(
                label,
                "mean / peak B/s",
                bins.total() / result.duration,
                max(bins.values(), default=0),
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--traffic", action="store_true")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    log = scan.frames(args.capture)
    if args.traffic:
        asyncio.run(traffic(log))
    else:
        run(log)
