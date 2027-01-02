"""C's 40-place interruption test, identical delivered pictures across real trackers."""

import argparse
import csv
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from statistics import fmean, median

import position_notice
import compare
import numpy as np
import wall_mode

HERE = compare.HERE
BASE = "70fe4e803"
TRACKERS = (BASE, "7b0cdd3d7")
SIZE = 480 * 270


def pictures(folder, seed, spot):
    stem = folder / f"{seed}-{spot}"
    rows = json.loads(stem.with_suffix(".json").read_text())
    data = stem.with_suffix(".y").read_bytes()
    if len(data) != SIZE * len(rows):
        raise ValueError("Incomplete camera recording")
    last = -1
    for n, row in enumerate(rows):
        i = row["i"]
        if type(i) is not int or not last < i < 56 or not math.isfinite(row["time"]):
            raise ValueError("Invalid picture order")
        last = i
        if i >= 35:
            yield i - 35, data[n * SIZE : (n + 1) * SIZE]


def stats(raw):
    p = np.frombuffer(raw, np.uint8).reshape(270, 480).astype(np.float32)
    edge = (np.abs(np.diff(p, axis=0)).mean() + np.abs(np.diff(p, axis=1)).mean()) / 2
    return float(p.mean()), float(p.std()), float(edge)


def observe(probe, folder, n):
    rows = {}
    for place in range(n):
        seed, spot = 1 + place // 5, place % 5
        frames = list(pictures(folder, seed, spot))
        if not frames:
            raise ValueError("No delivered target pictures")
        output = subprocess.run(
            [probe, folder / f"{seed}.spin"],
            input=b"".join(raw for _, raw in frames),
            stdout=subprocess.PIPE,
            check=True,
        ).stdout.decode()
        for (i, raw), line in zip(frames, output.splitlines(), strict=True):
            count, support, cells, mirror, reason = line.split(",")
            rows[seed, spot, i] = (
                *stats(raw),
                int(count),
                int(support),
                int(cells),
                int(mirror),
                reason,
            )
    with (folder / "images.csv").open("w") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "walls",
                "seed",
                "spot",
                "i",
                "mean",
                "sigma",
                "gradient",
                "corners",
                "support",
                "cells",
                "reflected",
                "search",
                "positionWarning",
            ]
        )
        for key, row in rows.items():
            writer.writerow([folder.name, *key, *row, position_notice.WARNING])
    return rows


def score(path, images):
    seen = set()
    first = {}
    pad = set()
    over = Counter()
    with path.open() as f:
        for row in csv.DictReader(f):
            seed, spot, cold, i, lock = (
                int(row[k]) for k in ("seed", "spot", "cold", "i", "lock")
            )
            key = (seed, spot, i)
            if (cold, key) in seen or cold not in (0, 1) or lock not in (0, 1):
                raise ValueError("Duplicate or invalid tracker result")
            seen.add((cold, key))
            if not lock:
                continue
            for field, limit in [("error", "bound"), ("speed", "speedLimit")]:
                value = float(row[field])
                if field == "speed" and math.isnan(value):
                    continue
                bound = float(row[limit])
                if not 0 <= value < math.inf or not 0 < bound < math.inf:
                    raise ValueError("Invalid usable position")
                over[field] += int(value > bound)
            if i < 0:
                pad.add((seed, spot))
            else:
                group = seed, spot, cold
                first[group] = min(i, first.get(group, 99))
    expected = {(c, k) for c in (0, 1) for k in images}
    expected.update(
        (0, (s, p, i))
        for s, p in {(s, p) for s, p, _ in images}
        for i in range(-35, -31)
    )
    if seen != expected:
        raise ValueError("Missing or foreign tracker result")
    return first, pad, over


def report(out, data, scores, count):
    lines = [
        "# Simulated · real DroneTracker · walls same and own · 100 ms ticks through tick 20",
        "",
        "| Walls | Tracker | Places | Prior | Cold | After interruption | Position over | Speed over | Mirror-only places |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    detail = [
        "| Walls | Tracker | Seed/spot | Prior | Cold tick | Return tick | Mirror | Twin | Weak/image | Unique |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    failed = False
    for (kind, tracker), (first, pad, over) in scores.items():
        mirrors = 0
        for place in range(count):
            s, p = place // 5 + 1, place % 5
            causes = Counter(
                v[-1]
                for (seed, spot, _), v in data[kind].items()
                if (seed, spot) == (s, p)
            )
            mirrors += int(set(causes) == {"mirror"})
            detail.append(
                f"| {kind} | {tracker} | {s}/{p} | {int((s, p) in pad)} | {first.get((s, p, 1), '—')} | {first.get((s, p, 0), '—')} | {causes['mirror']} | {causes['twin']} | {causes['weak'] + causes['image']} | {causes['unique']} |"
            )
        cold = sum(k[2] for k in first)
        lines.append(
            f"| {kind} | {tracker} | {count} | {len(pad)} | {cold} | {len(first) - cold} | {over['error']} | {over['speed']} | {mirrors} |"
        )
        failed |= any(over.values())
    common = sorted(data["own"].keys() & data["same"].keys())
    if not common:
        raise ValueError("No matched pictures")
    lines += [
        "",
        "## Simulated · walls same and own · matched delivered pictures",
        "",
        "| Metric | Pairs | same mean | own mean | Δ mean | Median absolute Δ per picture | p95 absolute Δ per picture | Within 5% |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for j, label in enumerate(
        ["Luma", "RMS contrast", "Mean absolute gradient", "C corners"]
    ):
        a, b = ([data[k][key][j] for key in common] for k in wall_mode.MODES)
        errors = sorted(abs(x - y) for x, y in zip(a, b, strict=True))
        if fmean(a) <= 0 or not all(math.isfinite(v) for v in a + b):
            raise ValueError("Invalid image measurement")
        within = sum(abs(x - y) <= 0.05 * x for x, y in zip(a, b, strict=True))
        delta = (fmean(b) - fmean(a)) / fmean(a)
        lines.append(
            f"| {label} · same → own | {len(a)} | {fmean(a):.3f} | {fmean(b):.3f} | {delta:+.2%} | {median(errors):.3f} | {errors[math.ceil(0.95 * len(errors)) - 1]:.3f} | {within / len(a):.1%} |"
        )
        if count == 40 and abs(delta) > 0.05:
            failed = True
    lines += [
        "",
        "Simulated · same and own. Mean checks use a 5% limit on the full 40 places. Individual pairs vary. The mirror column counts independent whole-map queries. The tracker also applies temporal checks. Missing speed is unscored.",
        "",
        f"Simulated · walls same and own · {'FAIL' if failed else 'full matrix checks passed' if count == 40 else 'prefix only'}",
        "",
        *detail,
        "",
    ]
    text = position_notice.markdown("\n".join(lines))
    (out / "summary.md").write_text(text)
    print(text, flush=True)
    return failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "--places", type=int, choices=range(1, 41), default=40, metavar="1..40"
    )
    parser.add_argument("--simulator", default=wall_mode.SIMULATOR)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True)
    os.chdir(HERE.parents[2])
    sim = compare.revision(args.simulator)
    compare.check_walls(sim, "own")
    refs = {k: compare.revision(k) for k in TRACKERS}
    (out / "refs.json").write_text(
        json.dumps({"F": compare.revision("HEAD"), "S": sim, **refs}, indent=2)
    )
    env = dict(
        os.environ,
        DRONE_READINGS="realistic",
        SWIFT_DETERMINISTIC_HASHING="1",
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
    )
    env.pop("SORTIE_ARCHIVE", None)
    data, scores = {}, {}
    with tempfile.TemporaryDirectory(prefix="places-") as tmp:
        work = Path(tmp)
        compare.prepare(work)
        root = work / "Sources"
        shutil.copyfile(HERE / "benchmark/Places.swift", root / "Compare/Entry.swift")
        for tracker, ref in refs.items():
            # Restore the pinned plant before installing F's readings bridge.
            compare.sources(root, "DroneSimulated", sim)
            build = out / tracker
            build.mkdir()
            binary = compare.build(
                work, ref, compare.revision("2db0eaff8"), build, refs[BASE]
            )
            if tracker == BASE:
                cpp = root / "CTracking"
                subprocess.run(
                    [
                        "clang++",
                        "-std=c++17",
                        "-O3",
                        "-I",
                        cpp,
                        "-I",
                        cpp / "include",
                        HERE / "benchmark/WallProbe.cpp",
                        "-o",
                        work / "probe",
                    ],
                    check=True,
                )
            for kind in wall_mode.MODES:
                folder = out / kind
                folder.mkdir(exist_ok=True)
                env["SORTIE_WALLS"] = kind
                path = folder / f"{tracker}.csv"
                subprocess.run(
                    [
                        binary,
                        folder,
                        path,
                        sys.executable,
                        HERE / "codec.py",
                        str(args.places),
                    ],
                    env=env,
                    check=True,
                )
                if tracker == BASE:
                    data[kind] = observe(work / "probe", folder, args.places)
                scores[kind, tracker] = score(path, data[kind])
                print(
                    "Simulated",
                    tracker,
                    "walls",
                    kind,
                    "places",
                    args.places,
                    flush=True,
                )
    return report(out, data, scores, args.places)


if __name__ == "__main__":
    sys.exit(main())
