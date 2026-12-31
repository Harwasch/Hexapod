"""Simulated. Fail on a single missing fix, excess error or increased limit."""
from collections import Counter
import csv
import math
import sys
from pathlib import Path


def read(path):
    with path.open() as f:
        rows = list(csv.DictReader(f))
    by_id = {(int(row["seed"]), int(row["i"])): row for row in rows}
    if len(by_id) != len(rows) or set(k[0] for k in by_id) != {1, 3, 5, 7}:
        raise ValueError("Missing or duplicate exposures")
    return by_id


def quantiles(values):
    if not values:
        return "absent"
    values.sort()
    return "/".join(f"{100*values[math.ceil(len(values)*p)-1]:.3f}" for p in (.5, .9, 1))


def compare(root):
    old, current = (read(root / (n + ".csv")) for n in ("old", "current"))
    if old.keys() != current.keys():
        raise ValueError("Unpaired exposures")
    problems = []
    print("Simulated. Seed band tracker usable/all. Median/p90/max cm or cm/s.",
          "position limit, position error, speed limit, speed error (where reported)")
    for seed in (1, 3, 5, 7):
        for band in ("rest", "slow", "transition"):
            keys = [k for k, v in old.items() if k[0] == seed and v["band"] == band]
            if not keys:
                raise ValueError("Missing group")
            for name, data in [("70fe4e803", old), ("current", current)]:
                fixes = [data[k] for k in keys if data[k]["lock"] == "1"]
                print(seed, band, name, f"{len(fixes)}/{len(keys)}",
                      *(quantiles([float(r[f]) for r in fixes if r[f] != "NA"])
                        for f in ("bound", "error", "radius", "delta")))
                if name == "current" and fixes and "visual" in fixes[0]:
                    print("  same pictures, 3-sigma terms cm (unaged)",
                          *(f"{f}={quantiles([float(r[f]) for r in fixes])}"
                            for f in ("visual", "exposure", "clock", "floor")),
                          "anchored", sum(r["fixed"] == "1" for r in fixes),
                          "two-key", sum(r["precise"] == "1" for r in fixes))
                if not fixes:
                    problems.append((seed, "-", band, name, "no locks", "", ""))
    for k, a in old.items():
        b = current[k]
        if a["band"] != b["band"] or a["speed"] != b["speed"]:
            raise ValueError("Mismatched truth")
        for name, r in [("old", a), ("current", b)]:
            if r["lock"] == "1":
                if not 0 < float(r["radius"]) < math.inf:
                    problems.append((*k, a["band"], name, "invalid velocity", r["radius"], ""))
                for e, f in [("error", "bound"), ("delta", "radius")]:
                    if e == "delta" and r[e] == "NA":
                        continue
                    if not 0 <= float(r[e]) <= float(r[f]) < math.inf:
                        problems.append((*k, a["band"], name, e, r[e], r[f]))
        if a["lock"] == "1" and a["band"] in ("rest", "slow"):
            if b["lock"] != "1":
                problems.append((*k, a["band"], "current", "lost", 1, 0))
                continue
            for f in ("bound", "radius"):
                if not 0 < float(b[f]) <= float(a[f]) < math.inf:
                    problems.append((*k, a["band"], "current", f, b[f], a[f]))
            if a["delta"] != "NA" and b["delta"] == "NA":
                problems.append((*k, a["band"], "current", "no speed", "", ""))
    with (root / "exceptions.csv").open("w") as fp:
        writer = csv.writer(fp)
        writer.writerow("seed i band tracker problem observed reference".split())
        writer.writerows(problems)
    print(Counter((r[3], r[4]) for r in problems))
    return not any(r[3] != "old" for r in problems)


if __name__ == "__main__":
    sys.exit(int(not compare(Path(sys.argv[1]))))
