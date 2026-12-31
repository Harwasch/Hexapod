"""First failed gate per recorded exposure, including missing deliveries."""

from collections import Counter
import csv
import json
import math
from pathlib import Path
import sys

REASONS = ["unlocked", "cadence", "short baseline", "view changed", "no second view",
           "no match", "measured", "uncertain", "texture"]


def summary(source, folder):
    frames = [json.loads(line) for line in (source / "home.jsonl").read_text().splitlines()]
    for mode in ("decoded", "raw"):
        with (folder / f"home-{mode}.csv").open() as fp:
            rows = {int(row["n"]): row for row in csv.DictReader(fp)}
        counts = Counter()
        moving = Counter()
        for n, frame in enumerate(frames):
            if n in rows:
                row = rows[n]
                reason = REASONS[int(row["reason"])]
                assert (reason == "measured") == bool(int(row["depth"]))
            else:
                reason = "missing"
            counts[reason] += 1
            p = frame["camera"]["position"]
            # Truth only in the offline scorer. Count actual displacement,
            # never integrated path length or orientation change.
            if any(math.dist(p, old["camera"]["position"]) >= 0.03
                   for old in frames[max(0, n-5):n]):
                moving[reason] += 1
        print(folder.name, mode, dict(counts))
        print(">=3cm in 0.5s", sum(moving.values()), dict(moving))
        if moving:
            print("Hz", 10 * moving["measured"] / sum(moving.values()))


if __name__ == "__main__":
    summary(Path(sys.argv[1]), Path(sys.argv[2]))
