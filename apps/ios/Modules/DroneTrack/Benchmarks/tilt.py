"""Simulated tilt and return diagnostics. Oracle poses go to Visibility only."""
import csv
import json
from pathlib import Path
import subprocess
from statistics import mean
import sys


def audit(cache, root, name):
    source = json.loads((cache / (name + ".json")).read_text())
    poses = "".join(" ".join(map(str, [r["index"], *r["truth"]["position"],
                                      *r["truth"]["rotation"]])) + "\n" for r in source)
    spin = cache / ("phone-4.bin" if name == "climb" else "phone-1.bin")
    with (root / (name + "-oracle.csv")).open("w") as fp:
        subprocess.run([root / "visibility", spin, cache / (name + ".y")],
                       check=True, input=poses, text=True, stdout=fp)


def rows(file):
    with file.open() as fp:
        return {int(r["i"]): {k: float(v) for k, v in r.items()} for r in csv.DictReader(fp)}


def report(cache, root, name):
    if not name.startswith("door"):
        if (root / "visibility").exists():
            audit(cache, root, name)
        oracle = rows(cache / (name + "-oracle.csv")) if not (root / "visibility").exists() else rows(root / (name + "-oracle.csv"))
    else:
        oracle = {}
    data = rows(root / (name + ".csv"))
    edges = {
        "hold": [0, 80, 140, 170, 200, 240, 280],
        "tilt": [0, 80, 140, 170, 200, 240, 280],
        "pad": [0, 80, 90, 100, 110, 120, 130, 150],
        "climb": [0, 50, 65, 80, 110],
        "survey": [0, 80, 140, 170, 200, 1700, 1900, 7000, 7200],
        "returns": [0, 80, 140, 170, 200, 1700, 1900, 3420, 3620, 5140, 5340, 6860, 7060, 7160, 7200],
    }.get(name, [0, 95, 140, 200])
    print("Simulated", name, "n received ok anchored pitch height travel metric bearings made"
          " | projected ground lower scaleRejected direct plane coarse combined cells"
          " | placeCandidates verified lastFix worstRatio maxMS")
    for start, end in zip(edges, edges[1:]):
        if end-start > 200:
            continue
        part = [r | oracle.get(i, {}) for i, r in data.items() if start <= i < end]
        fixes = [r for r in part if r["ok"]]
        if not part:
            raise ValueError(f"{name} {start} empty")
        def avg(k):
            return round(mean(r.get(k, 0) for r in part), 1)
        print(name, start, len(part), len(fixes), sum(int(r["anchor"]) for r in fixes),
              *(avg(k) for k in ("pitch", "height", "west", "metric", "bearings", "made")), "|",
              *(avg(k) for k in ("visible", "baseGround", "lower", "outScale", "spinInliers",
                 "planeInliers", "halfInliers", "combinedInliers", "combinedCells")), "|",
              *(int(sum(r[k] for r in part)) for k in ("place", "verified")),
              int(fixes[-1]["i"]) if fixes else "-",
              round(max((r["error"]/r["bound"] for r in fixes), default=0),3),
              round(max(r["ms"] for r in part),2))
        for r in fixes:
            if not 0 <= r["error"] <= r["bound"] < 1:
                raise ValueError(f"{name} overrun {r}")


if __name__ == "__main__":
    for mode in sys.argv[3:]:
        report(Path(sys.argv[1]), Path(sys.argv[2]), mode)
