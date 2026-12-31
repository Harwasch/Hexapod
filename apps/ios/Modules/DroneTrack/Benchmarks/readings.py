"""Score position, velocity, availability and misses without hiding failed exposures."""

import csv
from pathlib import Path
from statistics import median
import sys
from validate import slow_flight

SITES = {"optics": 150, "door": 150, "ranch": 360, "creep": 150}
MODES = ("realistic", "missing", "zero", "encoded", "drift", "wrong", "camera")


def read(path):
    with path.open() as f:
        return [{k: float(v) for k, v in row.items()} for row in csv.DictReader(f)]


def report(directory):
    failures = []
    print("Simulated · lock/attempt, far locks, median error/bound cm, worst ratio, "
          "position/velocity misses, maps")
    empty = False
    for site, count in SITES.items():
        camera = {r["i"]:r for r in read(directory / f"{site}-camera.csv")
                  if r["lock"] and r["anchor"]}
        for mode in MODES:
            name = f"{site}-{mode}"
            rows = read(directory / f"{name}.csv")
            if not rows or any(not 0 <= r["i"] < count for r in rows):
                raise ValueError(name)
            locks = [r for r in rows if r["lock"]]
            for r in rows:
                if r["depth"] and not 0 <= r["depthRMS"] <= r["claim"] < float("inf"):
                    failures.append((name, int(r["i"]), "depthRMS", r["depthRMS"], r["claim"]))
                if r["sky"]:
                    failures.append((name, int(r["i"]), "sky", r["sky"], 0))
            if not locks:
                empty = True
                print(name, f"0/{count}", "NO FIX")
                continue
            if mode == "realistic":
                print("Simulated slow speed", site)
                slow_flight(locks)
                times = sorted(r["ms"] for r in rows)
                print("Simulated", site, "p95/max ms, >25", round(times[int(.95*len(times))], 2),
                      round(times[-1], 2), sum(t > 25 for t in times))
            if site != "ranch" and mode != "camera":
                compared = [r for r in locks if r["anchor"] and r["i"] in camera]
                excess = [r["bound"] - camera[r["i"]]["bound"] for r in compared]
                unavailable = camera.keys() - {r["i"] for r in locks}
                if excess:
                    print("paired scanned", name, "wider", sum(v > 0 for v in excess),
                          "of", len(excess), "median delta cm", round(100*median(excess), 3),
                          "lost", len(unavailable))
            misses = [0, 0]
            for r in locks:
                for i, (err, bound) in enumerate([("error", "bound"), ("dv", "velocityBound")]):
                    if not 0 <= r[err] <= r[bound] < float("inf"):
                        misses[i] += 1
                        failures.append((name, int(r["i"]), err, r[err], r[bound]))
            print(name, f"{len(locks)}/{count}", int(sum(r["region"] for r in locks)),
                  *(round(median(r[k] for r in locks) * 100, 2) for k in ("error", "bound")),
                  round(max(r["error"] / r["bound"] for r in locks), 3),
                  *misses, int(sum(r["depth"] for r in rows)))
    with (directory / "misses.csv").open("w") as fp:
        csv.writer(fp).writerows([["scenario", "picture", "quantity", "error", "bound"], *failures])
    return bool(failures) or empty


if __name__ == "__main__":
    sys.exit(report(Path(sys.argv[1])))
