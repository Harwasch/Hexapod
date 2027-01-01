"""Paired long flight check. Only route 0 through 7, with exposure ground truth."""

import csv
import math
import sys
from pathlib import Path


def load(path, home):
    with (path / f"route-{home}.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert {int(r["flight"]) for r in rows} == ({0, 1, 2} if home == 6 else {0})
    return rows


def summarize(rows, before):
    longest, start, flight = 0, None, None
    right = silent = wrong = over = over_turn = lost = 0
    worst = 0
    for row, base in zip(rows, before, strict=True):
        assert all(row[k] == base[k] for k in ("flight", "t", "x", "y", "z", "delay"))
        if row["flight"] != flight:
            flight, start = row["flight"], None
        t = float(row["t"])
        if row["usable"] == "0":
            silent += 1
            lost += int(base["usable"])
            if start is None:
                start = t
            longest = max(longest, t + 0.1 - start)
            continue
        if start is not None:
            longest = max(longest, t - start)
            start = None
        delta = math.sqrt(
            sum((float(row[k]) - float(row["p" + k])) ** 2 for k in "xyz")
        )
        angle = float(row["radians"])
        bound, turn = float(row["bound"]), float(row["turnLimit"])
        assert math.isfinite(delta + angle + bound) and turn >= 0
        worst = max(worst, bound)
        over += delta > bound
        over_turn += angle > turn
        if delta <= min(bound, 0.2) and angle <= min(turn, math.radians(5)):
            right += 1
        else:
            wrong += 1
    return [
        len(rows),
        right + wrong,
        right,
        silent,
        wrong,
        over,
        over_turn,
        lost,
        round(longest, 3),
        round(worst, 4),
    ]


if __name__ == "__main__":
    report = csv.writer(sys.stdout)
    report.writerow(
        [
            "route",
            "version",
            "n",
            "locks",
            "right",
            "silent",
            "wrong",
            "over",
            "turn_over",
            "lost",
            "gap",
            "max_bound",
        ]
    )
    for site in range(8):
        baseline = load(Path(sys.argv[1]), site)
        for name in sys.argv[1:]:
            report.writerow(
                [site, Path(name).name, *summarize(load(Path(name), site), baseline)]
            )
