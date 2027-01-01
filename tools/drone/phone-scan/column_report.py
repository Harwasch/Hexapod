"""Score individual launch requests against the cell audit without a new simulation."""
import argparse
import itertools
import json
import math
from pathlib import Path

from owner import limits


def requested(row, pad):
    # Same floor indexing as Volume.freeTravel. The bottom layers belong
    # to pad support, not to air. Braking queries have a different length.
    if row[-1] != 1.32:
        raise ValueError("Expected the full launch")
    x, y, z = row[1:4]
    a, b, c = row[10:13]

    def cells(lo, hi):
        return range(math.floor(lo / 0.16), math.floor(hi / 0.16) + 1)

    xs = cells(x - a, x + a)
    zs = cells(z - c, z + c)
    ys = range(math.floor((pad[1] - 0.032 + 0.04) / 0.16) + 1,
               math.floor((y + b + row[-1]) / 0.16) + 1)
    return xs, ys, zs


def report(folder):
    for site, size in limits(folder).items():
        print(site, "side/top", size)
        rows = []
        all_cells = known = 0
        probes = {}
        for f in sorted(folder.glob(site + "-*/sweeps.txt")):
            with (f.parent / "ticks.jsonl").open() as stream:
                pad = json.loads(next(stream))["truth"]
            possible = {}
            with (f.parent / "cells-mm.txt").open() as stream:
                for line in stream:
                    x, y, z, error, frame = map(int, line.split())
                    all_cells += 1
                    if error >= 0:
                        possible[x, y, z] = error
            known += len(possible)
            missing = {tuple(map(int, s.split())) for s in
                       (f.parent / "untouched.txt").read_text().splitlines()}
            for text in f.read_text().splitlines():
                r = list(map(float, text.split()))
                if r[13] != 1.32:
                    continue
                rows.append((r[10], r[11], r[6] + r[7] - 0.08, r[8]))
                box = requested(r, pad)
                key = (f.parent.name, box)
                if key in probes:
                    continue
                n = math.prod(map(len, box))
                seen = sum(x in box[0] and y in box[1] and z in box[2] for x,y,z in possible)
                probes[key] = (n, seen, missing)
        print("air cells", all_cells, "single-view candidates", known)
        print("calls", len(rows), "ranges cm", [
            (round(100 * min(x), 3), round(100 * max(x), 3)) for x in zip(*rows)
        ])
        best = min(probes, key=lambda key: probes[key][0])
        n, seen, missing = probes[best]
        uncovered = sum(k in missing for k in itertools.product(*best[1]))
        print("distinct boxes", len(probes), "smallest", best[0], n, "single-view", seen,
              "uncovered by pass", uncovered, "least missing on any request",
              min(count - good for count, good, _ in probes.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    report(parser.parse_args().folder)
