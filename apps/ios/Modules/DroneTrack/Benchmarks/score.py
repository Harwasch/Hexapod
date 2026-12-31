"""Score every frame including missing poses. Run after all batches via compile."""

import csv
import math
import sys
from itertools import groupby
from pathlib import Path
from statistics import mean

ROOT = Path.home() / ".cache/drone-scan/out/c/replay"


def load(name):
    with (ROOT / f"{name}.csv").open() as stream:
        rows = []
        for row in csv.DictReader(stream):
            values = {k: float(v) for k, v in row.items() if k not in ("state", "cue")}
            values["actual"] = math.dist(
                [values[k] for k in "xyz"], [values["p" + k] for k in "xyz"]
            )
            rows.append(values)
    if not rows:
        raise ValueError(f"No frames in {name}")
    return rows


def quantile(data, p):
    return sorted(data)[int((len(data) - 1) * p)] if data else math.inf


def rms(values):
    return math.sqrt(mean(v * v for v in values)) if values else math.inf


def report(label, frames):
    poses = [r for r in frames if math.isfinite(r["actual"])]
    locks = [r for r in poses if r["usable"]]
    actual = [r["actual"] for r in poses]
    claim = [r["error"] for r in poses]
    worst = max((r["actual"] for r in locks), default=math.inf)
    median, p95 = (quantile(actual, q) for q in (0.5, 0.95))
    print(
        label,
        f"{len(locks)}/{len(frames)} usable ({100 * len(locks) / len(frames):.2f}%)",
        f"{len(poses)} poses, median/p95 {100 * median:.2f}/{100 * p95:.2f} cm",
        f"max usable {100 * worst:.2f} cm, RMS actual/claim {100 * rms(actual):.2f}/{100 * rms(claim):.2f} cm",
        f"depth {10 * mean(r['depth'] for r in frames):.2f} Hz",
    )
    return median < 0.05 and p95 < 0.12 and worst <= 0.2


def gap(rows, textured):
    # 10 Hz exposure stream. Keep batteries separate, including startup.
    def lost(r):
        return not r["usable"] and (not textured or r["textured"])

    return max((len(list(g)) for missing, g in groupby(rows, lost) if missing), default=0)


def timing(frames):
    for field in ("ms", "cpuMS"):
        values = [r[field] for r in frames]
        print(
            field,
            f"p50/p95/max {quantile(values, 0.5):.2f}/{quantile(values, 0.95):.2f}/{max(values):.2f}",
            f"{sum(v > 25 for v in values)} above 25 ms",
        )


def score():
    misses = []
    homes = []
    longest = 0
    far_gap = 0
    for i in range(8):
        rows = load(f"full/route-{i}")
        homes.extend(rows)
        for flight, group in groupby(rows, lambda r: int(r["flight"])):
            leg = list(group)
            label = f"Home {i}.{flight}"
            if not report(label, leg) or not leg[-1]["actual"] < 0.12:
                misses.append(label)
            longest = max(longest, gap(leg, True))
            for beyond, group in groupby(leg, lambda r: r["far"]):
                if beyond:
                    far_gap = max(far_gap, gap(list(group), True))
            print(
                f"Return {100 * leg[-1]['actual']:.2f} cm",
                f"longest gap textured/all {gap(leg, True)/10:.1f}/{gap(leg, False)/10:.1f} s",
            )
    if len(homes) != 31094:
        raise ValueError("Incomplete historical comparison")
    report("Homes", homes)
    timing(homes)
    far = [r for r in homes if r["far"]]
    texture = [r for r in far if r["textured"]]
    if len(far) != 6286:
        raise ValueError("Doorway population changed")
    for label, rows in (("Far", far), ("Far textured", texture)):
        if not report(label, rows):
            misses.append(label)
    print(f"Longest textured far gap {far_gap / 10:.1f} s")
    report("Far locked", [r for r in far if r["usable"]])
    if mean(r["usable"] for r in texture) < 0.95:
        misses.append("95% usable lock")
    if longest > 20:
        misses.append("2 s textured gap")
    if mean(r["depth"] for r in homes) < 0.1:
        misses.append("1 Hz depth")
    sites = []
    for i in range(8, 12):
        rows = load(f"full/site-{i}")
        sites.extend(rows)
        if not report(f"Site {i}", rows):
            misses.append(f"Site {i}")
        print(f"Return {100 * rows[-1]['actual']:.2f} cm")
        if any(r["sky"] for r in rows):
            misses.append(f"Sky depth at site {i}")
    report("Mixed sites", sites)
    distant = [r for r in sites if r["far"]]
    report("Mixed sites beyond 5 m", distant)
    report("Glare", [r for r in sites if r["glare"]])
    if mean(r["depth"] for r in sites) < 0.1:
        misses.append("1 Hz mixed depth")
    isolated = load("timing/route-6")
    if len(isolated) != 700:
        raise ValueError("Incomplete timing run")
    print("One core")
    timing(isolated)
    if max(r["ms"] for r in isolated) > 25:
        misses.append("25 ms wall time")
    if misses:
        sys.exit("Missed targets — " + ", ".join(misses))


if __name__ == "__main__":
    score()
