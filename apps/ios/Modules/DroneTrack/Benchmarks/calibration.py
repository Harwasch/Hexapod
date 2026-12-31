"""Score motion availability and spatial calibration. CSV frame numbers are zero-based."""

import csv
import math
import sys
from pathlib import Path
from statistics import mean

OUT = Path.home() / ".cache/drone-scan/out/c/replay"


def load(root, name):
    with (root / f"{name}.csv").open() as stream:
        rows = []
        for i, row in enumerate(csv.DictReader(stream)):
            r = {k: float(v) for k, v in row.items() if k not in ("state", "cue")}
            r["actual"] = math.dist(
                [r[k] for k in "xyz"], [r["p" + k] for k in "xyz"]
            )
            r["bound"] = r.get("bound", 3 * r["error"])
            if not math.isfinite(r["bound"]) and math.isfinite(r["actual"]):
                r["bound"] = 3 * r["error"]
            r["name"] = name
            r["frame"] = i
            r.setdefault("usable", r["confidence"] > 0.5)
            r["cue"] = row.get("cue", "camera")
            if not r["usable"]:
                r["cue"] = "weak" if math.isfinite(r["actual"]) else "none"
            rows.append(r)
    if not rows:
        raise ValueError(f"Empty {name}")
    return rows


def rms(rows, key):
    return math.sqrt(mean(r[key] ** 2 for r in rows))


def calibration(label, rows):
    for kind in ("camera", "coast", "gps", "weak", "none"):
        group = [r for r in rows if r["cue"] == kind]
        if not group:
            continue
        if kind == "none":
            print(label, kind, len(group))
            continue
        one = sum(r["actual"] <= r["error"] for r in group)
        three = sum(r["actual"] <= r["bound"] for r in group)
        worst = max(group, key=lambda r: r["actual"])
        print(
            label, kind, len(group),
            f"RMS actual/sigma {rms(group,'actual'):.4f}/{rms(group,'error'):.4f} m",
            f"inside 1σ {one} ({100*one/len(group):.2f}%) bound {three} ({100*three/len(group):.2f}%)",
            f"max {worst['actual']:.4f} m at {worst['name']}:{worst['frame']}",
        )


def transit(name, rows):
    count = len(rows)
    legal = sum(r["usable"] and r["limit"] > 0 and r["actual"] <= r["bound"] for r in rows)
    fits = sum(r["usable"] and r["clearance"] >= r["bound"] for r in rows)
    lock = sum(r["cue"] == "camera" for r in rows)
    # Last approach to within 2 m of the spin, at image texture.
    end = max((i for i, r in enumerate(rows) if math.hypot(r["x"], r["z"]) > 2), default=-1)
    first = next((i for i in range(end+1, count) if rows[i]["textured"]), None)
    delay = math.inf
    if first is not None:
        delay = next((r["t"] - rows[first]["t"] for r in rows[first:] if r["cue"] == "camera"), math.inf)
    print(
        name, f"camera {lock}, bound fits {fits}/{count}, motion {legal}/{count} ({100*legal/count:.2f}%)",
        f"return {rows[-1]['actual']:.4f} m, textured approach {delay:.2f} s",
        f"depth {10*mean(r['depth'] for r in rows):.2f} Hz, sky {sum(r['sky'] for r in rows):g}",
        f"far bearings {sum(r['distant'] >= 12 for r in rows)} frames",
    )
    times = sorted(r["ms"] for r in rows)
    print(name, f"p95/max {times[int(0.95*(count-1))]:.2f}/{times[-1]:.2f} ms,",
          f"{sum(t > 25 for t in times)} above 25 ms")
    cpu = sorted(r["cpuMS"] for r in rows if "cpuMS" in r)
    if cpu:
        print(name, f"CPU p95/max {cpu[int(.95*(count-1))]:.2f}/{cpu[-1]:.2f} ms")
    return legal / count >= .95 and delay <= 2 and times[-1] <= 25 and mean(
        r["depth"] for r in rows
    ) >= .1 and not any(r["sky"] for r in rows)


def score(root):
    all_rows = []
    missed = []
    for group, names in [
        ("coarse", ["high-9", "high-8"]),
        ("original", [f"site-{i}" for i in range(8, 12)]),
        ("indoor", [f"route-{i}" for i in range(8)]),
        ("short", [f"home-{i}" for i in range(8)]),
        ("TUM", ["freiburg"]),
    ]:
        if group in ("indoor", "short", "TUM") and not (root / f"{names[0]}.csv").exists():
            continue
        subset = []
        for name in names:
            rows = load(root, name)
            if group in ("coarse", "original"):
                passed = transit(name, rows)
                if not passed and group == "coarse":
                    missed.append(name)
                calibration(name, rows)
            subset.extend(rows)
        calibration(group, subset)
        if group == "indoor":
            calibration("far", [r for r in subset if r["far"]])
        all_rows.extend(subset)
    for filename, column in (("outside-sigma", "error"), ("outside-bound", "bound")):
        violations = [r for r in all_rows if r["actual"] > r[column]]
        with (root / f"{filename}.csv").open("w") as stream:
            w = csv.DictWriter(stream, fieldnames="name frame flight t cue confidence actual error bound".split(), extrasaction="ignore")
            w.writeheader()
            w.writerows(violations)
        print(filename, len(violations))
        if column == "bound" and violations:
            missed.append(filename)
    if missed:
        sys.exit("Missed targets — " + ", ".join(missed))


if __name__ == "__main__":
    score(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT / "full")
