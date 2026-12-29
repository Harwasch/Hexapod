"""Run with two-CPU affinity from tools/live: uv run python -m bench.depth_bench CAPTURE."""

import argparse
import tempfile
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial import cKDTree  # type: ignore[import-untyped]

from bench import agreement, depth, scan, surface
from bench.fusion_bench import fuse_depth
from buildup.fusion import _trusted


def run(root: Path, widths=(80, 128, 192), rates=(5, 15), sizes=(3, 2)) -> None:
    log = scan.frames(root)
    with tempfile.TemporaryDirectory() as tmp:
        points = agreement.measure(log, Path(tmp) / "range.csv")
    if not len(points):
        raise ValueError("empty multi-view reference")
    tree = cKDTree(points)
    print(
        "width Hz cm coverage% junk% median/p90_mm loose_count/m² mean/p95_ms "
        "mean/p95/max_B oversize/frames"
    )
    for width in widths:
        for hz in rates:
            frames, lengths, rims = [], [], []
            for frame in scan.sample(log, hz):
                mm = depth.sample(frame, width)
                payload = depth.encode(mm)
                lengths.append(len(payload))
                received = depth.decode(payload, mm.shape)
                frames.append((frame, received))
                if hz == 15:
                    h, w = mm.shape
                    pixels = (frame.k * [w, h, w, h]).astype(np.float32)
                    rims.append(depth.rims(received, _trusted(received, pixels), pixels))
            if rims:
                for label, values in zip(("jump", "gap"), zip(*rims, strict=True), strict=True):
                    data = np.concatenate(values)
                    summary = np.percentile(data, [50, 90]) if len(data) else "n/a"
                    print("#", width, label, "rim cm (n, median/p90)", len(data), summary)
            # Reserve the same 14 bytes as the v1 depth header.
            over = sum(n + 14 > 15 * 1024 for n in lengths)
            for cm in sizes:
                replay = fuse_depth(frames, cm / 100)
                mesh = surface.join(replay.parts.values())
                coverage, junk, median, p90 = surface.compare_with_p90(tree, mesh)
                count, area = surface.loose(mesh)
                print(
                    width,
                    hz,
                    cm,
                    f"{coverage:.2%} {junk:.2%} {median:.2f}/{p90:.2f} {count}/{area:.2f} "
                    f"{np.mean(replay.times):.2f}/{np.percentile(replay.times, 95):.2f} "
                    f"{np.mean(lengths):.0f}/{np.percentile(lengths, 95):.0f}/{max(lengths)} "
                    f"{over}/{len(lengths)}",
                    flush=True,
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    cv2.setNumThreads(1)
    run(parser.parse_args().capture)
