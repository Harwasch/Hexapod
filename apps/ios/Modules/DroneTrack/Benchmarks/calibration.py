"""Score motion availability and spatial calibration. CSV frame numbers are zero-based."""

import csv
import math
import sys
from itertools import groupby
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
    stereo = sum(r["cue"] == "camera" and r.get("stereoInliers", 0) >= 24 for r in rows)
    coast = sum(r["cue"] == "coast" for r in rows)
    gps = sum(r["cue"] == "gps" for r in rows)
    print(name, f"camera {lock}/{count} ({100*lock/count:.2f}%, including {stereo} local stereo),",
          f"coast {coast}, GPS {gps}, unavailable {count-lock-coast-gps}")
    def absence(texture):
        def missing(row):
            return row["cue"] != "camera" and (not texture or row["textured"])
        return max((len(list(part)) for gap, part in groupby(rows, missing) if gap), default=0)
    print(name, f"longest camera gap (all/textured) {absence(False)/10:.1f}/{absence(True)/10:.1f} s")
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
    return legal / count >= .95 and delay <= 2 and absence(True) <= 20 and times[-1] <= 25 and mean(
        r["depth"] for r in rows
    ) >= .2 and not any(r["sky"] for r in rows)


def wide_replays(root):
    rows = []
    for i in range(40):
        site = i % 10
        name = f"seed-{0x9e3779b9 * (i + 1)}-{site}"
        leg = load(root, name)
        if len(leg) != (360 if site < 8 else 700):
            raise ValueError(f"Incomplete replay {name}")
        rows.extend(leg)
    print("40 seeded replays", len(rows), "frames")
    for label, sites in [("homes", range(7)), ("yard", [7]), ("factory", [8]), ("ranch", [9])]:
        group = [r for r in rows if int(r["name"].split("-")[-1]) in sites]
        calibration("wide " + label, group)
        print(label, "usable", sum(bool(r["usable"]) for r in group), "/", len(group),
              "max ms", max(r["ms"] for r in group))
    return rows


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
    if (root.parent / "wide").is_dir():
        all_rows.extend(wide_replays(root.parent / "wide"))
    for filename, column in (("outside-sigma", "error"), ("outside-bound", "bound"), ("confident-misses", "bound")):
        violations = [r for r in all_rows if r["actual"] > r[column]]
        if filename == "confident-misses":
            violations = [r for r in violations if r["usable"]]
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
