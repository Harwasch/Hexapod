"""Compare recorder traces with DroneTrack replays. No FlightGuard simulation."""

from collections import Counter
import csv
import json
from pathlib import Path
import sys


def loss(record, raw, fix):
    if not raw:
        if record["link"]["lost"]:
            return "packet"
        if not record["decoded"]:
            return "decode"
        if record["evaluated"] - record["fix"]["time"] > 0.5:
            return "late"
    if int(fix["lock"]):
        return "lock"
    corners, periodic = record["rawFeatures" if raw else "features"]
    if periodic or record["glare"]:
        return "texture"
    if corners <= 25:
        return "corners"
    if record["pivot"]:
        return "pivot"
    return "other"


def compare(site, raw, directory, runs):
    rows = [json.loads(x) for x in (directory / (site + ".jsonl")).read_text().splitlines()]
    key = "direct" if raw else "fix"
    file = site + ("-raw.csv" if raw else "-decoded.csv")
    print(file)
    for run in [None, *runs]:
        fixes = {i: r.get(key) for i, r in enumerate(rows)}
        if run:
            with (run / file).open() as fp:
                replay = {int(p["n"]): p for p in csv.DictReader(fp)}
            assert replay.keys() == {i for i, p in fixes.items() if p is not None}
            fixes = replay
        causes = Counter(loss(r, raw, fixes.get(i)) for i, r in enumerate(rows))
        print(run.name if run else "F", dict(causes))


if __name__ == "__main__":
    for name in ("home", "factory", "factory-centre"):
        for direct in (False, True):
            compare(name, direct, Path(sys.argv[1]), list(map(Path, sys.argv[2:])))
