"""Summarize adjacent-pair ORB counts in the original six section F metrics CSVs."""

import argparse
import csv
import itertools
from pathlib import Path

CLIPS = {
    "1_xyz": 246,
    "1_rpy": 221,
    "1_desk": 184,
    "1_room": 434,
    "3_nostructure_notexture_far": 139,
    "2_large_with_loop": 1707,
}


def stretches(rows, metres, degrees, minimum=2):
    """Missing poses and long gaps split stretches. Each row describes the preceding interval."""
    def valid(row):
        dt = float(row["dt"])
        return (0 < dt < .15 and 0 <= float(row["speed"]) * dt <= metres
                and 0 <= float(row["turn"]) * dt <= degrees)

    for keep, group in itertools.groupby(rows, key=valid):
        if keep:
            segment = list(group)
            if len(segment) >= minimum:
                yield segment


def describe(name, segments):
    rows = list(itertools.chain.from_iterable(segments))
    pairs = sum(int(row["pairs"]) for row in rows)
    matches = sum(int(row["matches"]) for row in rows)
    print(name, len(segments), len(rows), matches, pairs, round(100 * matches / pairs, 3) if pairs else "-")


def main(folder, minimum):
    clips = {}
    for name in CLIPS:
        with (folder / f"{name}-images.csv").open() as stream:
            clips[name] = list(csv.DictReader(stream))
        if [int(r["i"]) for r in clips[name]] != list(range(CLIPS[name])):
            raise ValueError(f"Expected the original section F frame sequence for {name}")
    print("clip stretches intervals matches descriptors kept%")
    for metres, degrees in [(0, 0), (.001, .1), (.005, .25), (.01, .5)]:
        print("m, degrees per pair", metres, degrees)
        pooled = []
        for name, rows in clips.items():
            segments = list(stretches(rows, metres, degrees, minimum))
            describe(name, segments)
            pooled.extend(segments)
        describe("ALL", pooled)
    describe("Unfiltered", [rows[1:] for rows in clips.values()])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--minimum", type=int, default=2, help="Consecutive intervals per stretch")
    args = parser.parse_args()
    main(args.folder, args.minimum)
