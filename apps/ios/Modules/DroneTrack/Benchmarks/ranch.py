"""Join live estimator decisions with offline geometric observability. Simulated."""

from collections import Counter
import csv
import json
from pathlib import Path
from statistics import median
import subprocess
import sys


def explain(r):
    if not int(r["delivered"]):
        return "link"
    if int(r["lock"]):
        return "usable"
    radius = float(r["radius"])
    if 1 <= radius < float("inf"):
        return "limit"
    if 0 < float(r["confidence"]) <= 0.5:
        return "weak"
    if int(r["features"]) < 24:
        return "features"
    if int(r["visible"]) < 24 and int(r["metric"]) < 15:
        return "range"
    if int(r["spinInliers"]) < 24 and int(r["metric"]) < 15:
        return "association"
    if int(r["spinCells"]) < 5 and int(r["cells"]) < 5:
        return "geometry"
    return "resection"


def score(cache, out, name):
    frames = json.loads((cache / (name + ".json")).read_text())
    poses = "".join(" ".join(map(str, [i, *f["pose"]["position"], *f["pose"]["rotation"]])) + "\n"
                    for i, f in enumerate(frames))
    dest = out / (name + "-audit.csv")
    with dest.open("w") as fp:
        subprocess.run([out.resolve() / "visibility", cache / "spin.bin", cache / (name + ".y")],
                       check=True, input=poses, text=True, stdout=fp)
    rows = []
    with (out / (name + ".csv")).open() as live, dest.open() as audit:
        for a, b in zip(csv.DictReader(live), csv.DictReader(audit), strict=True):
            assert a["i"] == b["i"]
            r = a | b
            r["cause"] = explain(r)
            rows.append(r)
    with (out / (name + "-loss.csv")).open("w") as fp:
        w = csv.DictWriter(fp, list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("Simulated", name, len(rows), Counter(r["cause"] for r in rows))
    start = dict(survey=140, down=140, slow=210).get(name, 150)
    for r in rows:
        if r["cause"] == "usable" and not 0 <= float(r["error"]) <= float(r["radius"]) < 1:
            raise ValueError(f"{name} overrun at {r['i']}")
    for label, part in [("climb", rows[:start]), ("leg", rows[start:])]:
        lost = [r for r in part if r["cause"] not in ("link", "usable")]
        limit = next((float(r["west"]) for r in part if r["cause"] == "limit"), None)
        print(label, len(part), sum(int(r["lock"]) for r in part), "metre", limit)
        if not lost:
            continue
        print("lost feature/pair/visible/metric", *[median(int(r[k]) for r in lost)
              for k in ("features","paired","visible","metric")])
        for source in ("spin","half","plane","long","climb","combined"):
            print(source, sum(int(r[source+"Inliers"])>=24 and int(r[source+"Cells"])>=5 and
                              float(r[source+"RMS"])<=1.48 for r in lost), end=" ")
        print("direction only",sum(int(r["distant"])>=18 for r in lost))


if __name__ == "__main__":
    for mode in sys.argv[3:]:
        score(Path(sys.argv[1]), Path(sys.argv[2]), mode)
