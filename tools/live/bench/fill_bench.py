"""Local journal and snapshot replay. Run from tools/live with CAPTURE SNAPSHOT [--traffic].

The journal has whole anchor revisions but no send log. Use the phase 2 matched
batch histories in time order, never the viewer's retained fragments. The
capture must already be unpacked. No server, transport or image export.
"""

import argparse
import asyncio
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
from scipy.spatial import cKDTree  # type: ignore[import-untyped]

from bench import agreement, rebuild, rough, scan, surface
from bench.fusion_bench import Replay
from bench.provisional_bench import message, split
from buildup.fusion import Fusion
from protocol import Packet

Batch = tuple[float, bytes]


def batches(root: Path, snapshot: Path) -> list[Batch]:
    events, _, _ = rebuild.match(root, snapshot, None)
    result = []
    seen: set[str] = set()
    for t, key, mesh, size in events:
        assert mesh is not None
        v, f = mesh
        packet = Packet(
            "update" if key in seen else "add",
            1 + round(1000 * t),
            tuple(v.ravel()),
            int(key),
            indices=tuple(f.ravel()),
        ).encode()
        assert len(packet) == size
        result.append((t, packet))
        seen.add(key)
    return result


def replay(
    log: list[scan.Frame],
    packets: Sequence[Batch],
    snapshot: Callable[[float, Replay], None] | None = None,
) -> Replay:
    volume, result = Fusion(), Replay()
    frames = list(scan.sample(log, 5))
    j = 0
    for frame in frames:
        mm, sure, *_ = message(frame)
        start = perf_counter()
        while j < len(packets) and packets[j][0] <= frame.time - log[0].time:
            volume.fill(packets[j][1])
            j += 1
        volume.integrate(frame.pose, frame.k, mm, 1.0, sure)
        if frame is frames[-1]:
            # Include any last batches after the last sampled exposure.
            for _, packet in packets[j:]:
                volume.fill(packet)
        while changes := volume.dirty(256):
            for key, v, f in changes:
                result.replace(
                    frame.time,
                    key,
                    (v, f) if len(f) else None,
                    22 + v.nbytes + f.nbytes if len(f) else 14,
                )
        result.finish(frame.time, (perf_counter() - start) * 1000)
        if snapshot:
            snapshot(frame.time - log[0].time, result)
    return result


def score(mesh: scan.Geometry, points: np.ndarray, near: np.ndarray) -> tuple[float, ...]:
    shown = surface.samples(mesh)
    covered = cKDTree(shown).query(points, distance_upper_bound=np.nextafter(0.05, np.inf))[0]
    errors, ids = cKDTree(points).query(shown)
    return split(covered <= 0.05, near) + split(errors > 0.05, near[ids])


async def traffic(log: list[scan.Frame], packets: list[Batch]) -> None:
    from bench.shape_bench import measure

    for name, stream in (("today", []), ("fill", packets)):
        result = await measure(log, Fusion, stream, stop=packets[-1][0])
        print(name, "s", result.duration, "max scheduling delay ms", 1000 * result.late)
        for label, bins in (("with stop", result.buckets), ("live", result.live)):
            print(label, "mean / peak B/s", bins.total() / result.duration, max(bins.values()))


def run(log: list[scan.Frame], packets: list[Batch]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        smooth = agreement.reference(log, Path(tmp) / "range.csv")
    refs = {"smooth": smooth, "rough": rough.reference(log)}
    for name, stream in (("today", []), ("fill", packets)):
        result = replay(log, stream)
        mesh = surface.join(result.parts.values())
        print(name, "loose count / m²", *surface.loose(mesh))
        print("ms mean / p95", np.mean(result.times), np.percentile(result.times, 95))
        for label, (points, near) in refs.items():
            print(label, "coverage then junk, all / near / far", *score(mesh, points, near))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--traffic", action="store_true")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    log = scan.frames(args.capture)
    packets = batches(args.capture, args.snapshot)
    if args.traffic:
        asyncio.run(traffic(log, packets))
    else:
        run(log, packets)
