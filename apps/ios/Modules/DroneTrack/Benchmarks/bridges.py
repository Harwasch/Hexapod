"""Summarize weak bridge bounds without counting them as camera fixes."""

from collections import defaultdict
import csv
import json
from pathlib import Path
import sys


def summary(files):
    ratios = defaultdict(list)
    failed = False
    for file in files:
        with file.open() as fp:
            for row in csv.DictReader(fp):
                r = float(row["ratio"])
                ratios[row["case"]].append(r)
                if not 0 <= r <= 1:
                    failed = True
                    print("MISS", file.name, row)
    for label, samples in sorted(ratios.items()):
        print(label, len(samples), max(samples))
    if failed or not ratios:
        raise ValueError("Missing or unsafe hover measurements")


def recorded(folder, replay):
    data = [json.loads(x) for x in (folder / "home.jsonl").read_text().splitlines()]
    for mode in ("raw", "decoded"):
        path = replay / ("home-" + mode)
        with path.with_suffix(".bridges").open() as fp:
            covered = {int(x["n"]) for x in csv.DictReader(fp) if x["case"] == "recorded"}
        with path.with_suffix(".csv").open() as fp:
            locked = {int(x["n"]) for x in csv.DictReader(fp) if int(x["lock"])}
        seen = False
        spells = []
        for i, row in enumerate(data):
            if row.get("direct" if mode == "raw" else "fix", {}).get("lock"):
                seen = True
            elif seen:
                if not spells or spells[-1][-1] != i - 1:
                    spells.append([])
                spells[-1].append(i)
        print(mode, "original spells", len(spells))
        for label, ids in [("weak alone", covered), ("camera alone", locked)]:
            print(label, "any/full", sum(bool(ids.intersection(s)) for s in spells),
                  sum(ids.issuperset(s) for s in spells))
        summary([path.with_suffix(".bridges")])


if __name__ == "__main__":
    recorded(Path(sys.argv[1]), Path(sys.argv[2]))
    if len(sys.argv) == 4:
        files = sorted(Path(sys.argv[3]).glob("seed-*.bridges"))
        if len(files) != 40:
            raise ValueError("Incomplete wide-seed audit")
        summary(files)
