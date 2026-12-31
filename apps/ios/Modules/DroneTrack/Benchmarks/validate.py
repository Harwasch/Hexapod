"""Aggregate only usable locks. Count and retain every velocity or position miss."""

import csv
import math
from pathlib import Path
from statistics import median
import sys


def slow_flight(rows):
    def stats(samples):
        vals = sorted(samples)
        return "/".join(f"{value:.3f}" for value in (
            median(vals), vals[int(.95 * len(vals))], vals[-1]))

    for region, name in (("anchor", "fixed"), ("region", "new")):
        for moving, label in ((False, "hover"), (True, "creep")):
            band = [r for r in rows if r[region] and bool(r["region"]) == (name == "new")
                    and 0 <= r["speed"] <= .30
                    and (r["speed"] > .05) == moving]
            if band:
                print("Simulated", name, label, len(band), "median/p95/max cm/s",
                      "true", stats(100 * r["dv"] for r in band),
                      "stated", stats(100 * r["velocityBound"] for r in band),
                      "ratio", stats(r["dv"] / r["velocityBound"] for r in band))


def summarize(path):
    groups = {}
    misses = []
    paths = sorted(path.glob("*.csv"))
    wide = sorted((path / "wide").glob("*-audit.csv"))
    for file in paths + wide:
        with file.open() as fp:
            rows = list(csv.DictReader(fp))
        if file in wide:
            kind, mode, codec = ("indoor" if int(file.stem.split("-")[2]) < 8 else "outdoor"), "wide", "sim"
        else:
            kind, _, _, mode, codec = file.stem.split("-")
        group = (kind, mode, codec)
        for row in rows:
            v = {k: float(x) for k, x in row.items()}
            groups.setdefault(group, []).append(v)
            if not v["lock"]:
                continue
            if not (0 <= v["error"] <= v["bound"] and 0 <= v["dv"] <= v["velocityBound"]):
                misses.append([file.name, row["i"], row["error"], row["bound"], row["dv"], row["velocityBound"]])
    with (path / "misses.csv").open("w") as fp:
        csv.writer(fp).writerows([["file","i","error","bound","dv","velocityBound"],*misses])
    for key, group in groups.items():
        locked = [r for r in group if r["lock"]]
        print("Simulated", *key, "locks", len(locked), "/", len(group))
        for label, subset in [("fixed", [r for r in locked if r["anchor"]]),
                              ("new", [r for r in locked if r["region"]]), ("all",locked)]:
            if subset:
                values = sorted(r["error"] for r in subset)
                print(label, len(subset), "median/p95 error, median bound cm",
                      *(round(100*x, 2) for x in (median(values),values[int(.95*len(values))],
                                                 median(r["bound"] for r in subset))))
        slow_flight(locked)
        for speed in (0, .3, .6):
            band = [r["velocityBound"] for r in locked if abs(r["speed"]-speed)<.05]
            if band:
                print(speed, "m/s ±.05", len(band), "median speed bound", round(median(band),4))
        if key[1] == "offset":
            observed = [r for r in group if math.isfinite(r["lag"])]
            residuals = [abs(r["estimate"]-r["lag"]) for r in observed]
            outside = sum(e>3*r["sigma"] for e,r in zip(residuals,observed,strict=True))
            print("timing median absolute error ms",round(1000*median(residuals),2),"outside 3σ",outside)
    print("position / velocity misses", len(misses))
    for row in misses:
        print(*row)
    return bool(misses) or len(paths)!=48 or len(wide)!=40


if __name__ == "__main__":
    sys.exit(summarize(Path(sys.argv[1])))
