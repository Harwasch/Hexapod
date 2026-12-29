"""Offline 128×96, 5 Hz, 3 cm replay. Pin to two CPUs and pass a local capture."""

import argparse
import tempfile
import zlib
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial import cKDTree  # type: ignore[import-untyped]

from bench import agreement, depth, scan, surface
from bench.fusion_bench import fuse_depth


def message(frame: scan.Frame) -> tuple[np.ndarray, np.ndarray, int, int]:
    def sample(grid):
        return scan.nearest(scan.nearest(grid, 256), 128)

    z, confidence = frame.planes()
    mm = sample((np.where(confidence >= 1, z, 0) * 1000).astype(np.uint16))
    payload = depth.encode(mm)
    sure = sample(confidence == 2)
    mask = zlib.compress(np.packbits(sure).tobytes(), level=6)
    restored = np.unpackbits(np.frombuffer(zlib.decompress(mask), "u1")).reshape(mm.shape)
    return depth.decode(payload, mm.shape), restored.astype(bool), len(payload), len(mask)


def split(values: np.ndarray, near: np.ndarray) -> tuple[float, ...]:
    return tuple(
        float(a.mean()) if len(a) else np.nan for a in (values, values[near], values[~near])
    )


def score(mesh: scan.Geometry, points: np.ndarray, near: np.ndarray) -> None:
    shown = surface.samples(mesh)
    covered = cKDTree(shown).query(points, distance_upper_bound=np.nextafter(0.05, np.inf))[0]
    errors, ids = cKDTree(points).query(shown)
    # Use the same reference partition in both directions. A shown point
    # inherits its nearest reference cell's reach, even when over 5 cm away.
    for label, values in [
        ("coverage", split(covered <= 0.05, near)),
        ("junk", split(errors > 0.05, near[ids])),
    ]:
        print(label, "all / near / far", " / ".join(f"{v:.2%}" for v in values))


def run(root: Path) -> None:
    log = scan.frames(root)
    with tempfile.TemporaryDirectory() as tmp:
        points, near = agreement.reference(log, Path(tmp) / "range.csv")
    if not len(points):
        raise ValueError("empty multi-view reference")
    frames, sizes = [], []
    for frame in scan.sample(log, 5):
        mm, sure, payload, mask = message(frame)
        frames.append((frame, mm, sure))
        sizes.append((payload, mask, payload + mask))
    replay = fuse_depth(frames, 0.03)
    mesh = surface.join(replay.parts.values())
    score(mesh, points, near)
    print("loose count / m²", *surface.loose(mesh))
    print("ms mean / p95", np.mean(replay.times), np.percentile(replay.times, 95))
    for label, lengths in zip(("depth", "bitmap", "total"), np.array(sizes).T, strict=True):
        print(
            label, "B mean / p95 / max", lengths.mean(), np.percentile(lengths, 95), lengths.max()
        )
    over = sum(total + 14 > 15 * 1024 for _, _, total in sizes)
    print(f"{over}/{len(frames)} over 15 KiB with header")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    cv2.setNumThreads(1)
    run(parser.parse_args().capture)
