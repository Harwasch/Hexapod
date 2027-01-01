"""Summaries of already scored rows. Never replay a recording to make a table."""

import csv
import math
import sys
from collections import defaultdict
from pathlib import Path

SIX = [
    "1_xyz",
    "1_rpy",
    "1_desk",
    "1_room",
    "3_nostructure_notexture_far",
    "2_large_with_loop",
]
ORDER = SIX + ["1_floor", "1_desk2"]
LABELS = ["XYZ", "Rotation", "Desk", "Room", "Blank", "Hall", "Floor", "Desk 2"]


def count(rows, key):
    return sum(int(row[key]) for row in rows)


def triple(rows):
    return "/".join(str(count(rows, k)) for k in ("right", "silent", "wrong"))


def collect(paths):
    scores = defaultdict(lambda: defaultdict(dict))
    for path in paths:
        with (Path(path) / "summary.csv").open() as file:
            for row in csv.DictReader(file):
                rows = scores[row["scope"]][row["version"]]
                assert row["seq"] in ORDER and row["seq"] not in rows
                assert int(row["frames"]) == sum(
                    int(row[k]) for k in ("right", "silent", "wrong", "unknown")
                )
                rows[row["seq"]] = row
    return scores


def describe(variants, names):
    header = ["Recording", "n", *variants]
    print("| " + " | ".join(header) + " |")
    print("| --- |" + " ---: |" * (len(header) - 1))
    for seq, label in zip(ORDER, LABELS, strict=True):
        if seq not in names:
            continue
        n = variants["before"][seq]["frames"]
        cells = []
        for rows in variants.values():
            if seq not in rows:
                cells.append("—")
                continue
            row = rows[seq]
            assert row["frames"] == n
            cells.append(
                triple([row]) + (f" + {row['unknown']}?" if int(row["unknown"]) else "")
            )
        print("| " + " | ".join([label, n, *cells]) + " |")
    print()


def totals(variants, names):
    print(
        "| Version | R/S/W | Unknown | Right % | Longest silent s | Max m | Max rad | Unstated turn | Over m / turn | Over m at arrival | Lost | Gained | Started | Carried locks | Oldest s |"
    )
    print("| --- |" + " ---: |" * 14)
    for name, data in variants.items():
        if not set(names) <= data.keys():
            continue
        rows = [data[k] for k in names]
        n = count(rows, "frames")

        def peak(key, rows=rows):
            return max(float(row[key]) for row in rows)

        turn = f"{peak('max_turn'):.4f}" if peak("max_turn") else "—"
        share = 100 * count(rows, "right") / n if n else math.nan
        cells = [
            name,
            triple(rows),
            count(rows, "unknown"),
            f"{share:.2f}",
            f"{peak('gap'):.3f}",
            f"{peak('max_bound'):.4f}",
            turn,
            count(rows, "unstated"),
            f"{count(rows, 'over')}/{count(rows, 'over_turn')}",
            *(
                count(rows, key)
                for key in ("arrival_over", "lost", "gained", "started", "carried")
            ),
            f"{peak('oldest'):.3f}",
        ]
        print("| " + " | ".join(map(str, cells)) + " |")
    print()


if __name__ == "__main__":
    for scope, variants in collect(sys.argv[1:]).items():
        print(f"### {scope.title()}\n")
        describe(variants, variants["before"])
        if set(SIX) <= variants["before"].keys():
            print("#### Original six\n")
            totals(variants, SIX)
        print("#### All listed recordings\n")
        totals(variants, variants["before"])
