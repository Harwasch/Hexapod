"""Run from tools/live: uv run python -m bench.fusion_bench CAPTURE --out /outside/repo

CAPTURE is an unpacked pipeline bundle. Optionally add snapshot.json or
elements.json plus previews/<version>, or pass --elements PATH to an exported
snapshot or JSONL MeshArchive write stream with previewBase64. Use --sensor
when a place includes multiple phones and --capture-to-scene for aligned visits.
Use --synthetic instead of CAPTURE to exercise the sweep without any scan.
"""

from __future__ import annotations

import argparse
import csv
import math
import tempfile
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from time import perf_counter

import numpy as np
from scipy.spatial import cKDTree  # type: ignore[import-untyped]

from bench import room, scan, surface
from buildup.fusion import Fusion


@dataclass
class Second:
    frames: int = 0
    ms: float = 0
    sent: int = 0
    triangles: int = 0


class Replay:
    def __init__(self) -> None:
        self.parts: dict[object, scan.Geometry] = {}
        self.seconds: dict[int, Second] = defaultdict(Second)
        self.times: list[float] = []
        self.end = 0.0

    def replace(self, t: float, key: object, mesh: scan.Geometry | None, size: int) -> None:
        self.end = max(self.end, t)
        bucket = self.seconds[int(t)]
        if key in self.parts:
            bucket.triangles -= len(self.parts.pop(key)[1])
        if mesh is not None:
            self.parts[key] = mesh
            bucket.triangles += len(mesh[1])
        bucket.sent += size

    def finish(self, t: float, ms: float) -> None:
        bucket = self.seconds[int(t)]
        bucket.frames += 1
        bucket.ms += ms
        self.times.append(ms)


def fuse(
    log: Iterable[scan.Frame], width: int | None, confident: bool, voxel: float, weight: float = 1.0
) -> Replay:
    replay = Replay()
    volume = Fusion(voxel)
    for frame in log:
        mm = frame.read(width, confident)
        start = perf_counter()
        volume.integrate(frame.pose, frame.k, mm, weight)
        while changes := volume.dirty(256):
            for key, v, f in changes:
                # Exactly Packet.encode's add/update and remove sizes, before transport.
                replay.replace(
                    frame.time,
                    key,
                    (v, f) if len(f) else None,
                    22 + v.nbytes + f.nbytes if len(f) else 14,
                )
        replay.finish(frame.time, (perf_counter() - start) * 1000)
    return replay


def archive(events: Iterable[scan.Change]) -> Replay:
    replay = Replay()
    for t, key, mesh, size in events:
        replay.replace(t, key, mesh, size)
    # No device generation timings are recorded.
    return replay


def timeline(out: Path, name: str, replay: Replay, duration: float) -> None:
    with (out / f"{name}.csv").open("w") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            ["second", "frames", "mean_ms", "bytes", "bytes_per_s", "total_bytes", "triangles"]
        )
        total = triangles = 0
        for i in range(math.ceil(duration)):
            s = replay.seconds[i]
            triangles += s.triangles
            total += s.sent
            writer.writerow(
                [
                    i,
                    s.frames,
                    round(s.ms / s.frames, 3) if s.frames else "",
                    s.sent,
                    round(s.sent / min(duration - i, 1)),
                    total,
                    triangles,
                ]
            )


def run(
    root: Path,
    out: Path,
    elements: Path | None = None,
    sensor: str | None = None,
    alignment: tuple[float, ...] = room.POSE,
    *,
    widths=(80, 128, 256),
    rates=(3, 5, 10, 15),
    sizes=(2, 3, 4),
    filters=(False, True),
) -> None:
    if out.resolve().is_relative_to(Path(__file__).resolve().parents[3]):
        raise ValueError("choose an output directory outside the repository")
    out.mkdir(parents=True, exist_ok=True)
    log = scan.frames(root)
    scan.repeatability(log, out / "range.csv")
    period = float(np.median(np.diff([f.time for f in log])))
    duration = log[-1].time + period
    views = [log[0], log[len(log) // 2], log[-1]]
    # Finer offline grid, all native pixels, high confidence only. Three
    # independent frames must support each sample (two for a two-frame log).
    reference = fuse(log, None, True, 0.015, 0.75 if len(log) > 2 else 1.0)
    mesh = surface.join(reference.parts.values())
    del reference
    points = surface.samples(mesh)
    if not len(points):
        raise ValueError("empty offline reference, check confidence and pose overlap")
    tree = cKDTree(points)
    for i, view in enumerate(views):
        surface.render(mesh, view, out / f"reference-{i}.png")
    del mesh
    table = out / "results.md"
    table.write_text(f"""# Depth replay

{len(log)} tracked depth frames over {duration:.2f} s. Reference uses every native grid,
confidence 2, multi-frame support and a 15 mm TSDF. This shares the fusion algorithm
and is a proxy for geometry. Coverage and junk use a 50 mm cutoff and deterministic
area samples at 10,000/m² capped at two million per surface. Median is shown to
reference. Loose pieces exclude the largest component after welding at 0.1 mm.

Times include integration, full drain and replacement, excluding capture I/O,
networking and scoring. CSV files give per-second growth. B/s counts v1 payloads.
Stored heads show one replay of available bytes from the earliest device time.
Whole anchors show hypothetical unfragmented payload sizes. Neither records CPU
time or true live traffic. Camera views use first, middle and last tracked frames.
Range CSV compares raw depth against a later frame (at least 250 ms) before any
range cut. Paired counts include occlusion, phone motion and pose error.

| Variant | Covered | Junk | Loose | Loose m² | Median mm | Triangles | Frames | Mean ms | p95 ms | B/s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
""")

    def report(name: str, replay: Replay) -> None:
        mesh = surface.join(replay.parts.values())
        coverage, junk, error = surface.compare(tree, mesh)
        pieces, area = surface.loose(mesh)
        elapsed = max(duration, replay.end + period)
        if elapsed > duration + 3600:
            raise ValueError("scene times span over an hour beyond the capture, check --sensor")
        timeline(out, name, replay, elapsed)
        rate = sum(s.sent for s in replay.seconds.values()) / elapsed
        timing = (
            f"{len(replay.times)} | {np.mean(replay.times):.2f} | {np.percentile(replay.times, 95):.2f}"
            if replay.times
            else "— | — | —"
        )
        for i, view in enumerate(views):
            surface.render(mesh, view, out / f"{name}-{i}.png")
        with table.open("a") as stream:
            print(
                f"| {name} | {coverage:.1%} | {junk:.1%} | {pieces} | {area:.4f} | "
                f"{error:.2f} | {len(mesh[1])} | {timing} | {rate:.0f} |",
                file=stream,
                flush=True,
            )

    if elements is None:
        elements = next(
            (
                root / n
                for n in ("snapshot.json", "elements.json", "elements.jsonl")
                if (root / n).is_file()
            ),
            None,
        )
    if elements:
        stored = archive(scan.batches(elements, np.array(alignment), sensor))
        if not stored.seconds:
            raise ValueError("no stored mesh chunks in scene export")
        report("stored", stored)
        del stored
    whole = archive(scan.anchors(root))
    if whole.seconds:
        report("anchors", whole)
    elif (root / "mesh.ply").exists():
        v, f = scan.ply((root / "mesh.ply").read_bytes())
        report("snapshot", archive([(0.0, "snapshot", (v, f), 22 + 12 * len(v) + 6 * len(f))]))
    del whole
    for width, hz, cm, confidence in product(widths, rates, sizes, filters):
        name = f"{width}x{width * 3 // 4}-{hz}Hz-{cm}cm-{'high' if confidence else 'raw'}"
        report(name, fuse(scan.sample(log, hz), width, confidence, cm / 100))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("capture", type=Path, nargs="?")
    inputs.add_argument("--synthetic", action="store_true")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--elements", type=Path)
    parser.add_argument("--sensor")
    parser.add_argument("--capture-to-scene", type=float, nargs=7, default=room.POSE)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = args.capture or Path(tmp)
        if args.synthetic:
            room.bundle(root)
        run(root, args.out, args.elements, args.sensor, args.capture_to_scene)


if __name__ == "__main__":
    main()
