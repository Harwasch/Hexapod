"""Additional pass criteria after F's survey_report. Read-only, include all losses."""

import argparse
import json
import math
from pathlib import Path


def leg_lengths(ticks, rows):
    # The F survey climbs and descends. A 5 m crossing does not prove a
    # constant-height leg. Measure the first loss separately from a broad
    # fix and include the tilt and acceleration ramps in the denominator.
    heights = []
    legs = {}
    for tick, r in zip(ticks, rows, strict=True):
        if tick["n"] != r["n"] or tick["leg"] != r["leg"]:
            raise ValueError("Misaligned leg")
        x, y, _ = tick["body"]["position"]
        if abs(y - 0.032 * x - 5) <= 0.25:  # Simulated/Sites.swift
            heights.append(r)
        if 8.25 <= tick["time"] < 696.25:
            legs.setdefault(r["leg"], []).append(r)
    for leg, part in legs.items():
        origin = part[0]["distance"]
        end = part[-1]["distance"] - origin
        def first(test):
            item = next((r for r in part if test(r)), None)
            return round(item["distance"] - origin, 2) if item else None
        print("leg", leg, "length m", round(end, 2),
              "first unavailable m", first(lambda r: not r["lock"]),
              "first radius >=1 m", first(lambda r: r["lock"] and r["bound"] >= 1))
    good = sum(r["lock"] and r["bound"] < 1 and r["ratio"] <= 1 for r in heights)
    broad = sum(r["lock"] and r["bound"] >= 1 for r in heights)
    print("4.75–5.25 m AGL", good, "/", len(heights), "sub-metre, broad", broad)
    return bool(heights) and not broad and good >= .90 * len(heights)


def assess(folder):
    meta = json.loads((folder / "outcome.json").read_text())
    if meta.get("readings") != "realistic":
        raise ValueError(f"{folder} lacks realistic receiver evidence")
    ticks = [json.loads(x) for x in (folder / "ticks.jsonl").read_text().splitlines()]
    records = [json.loads(x) for x in (folder / "errors.jsonl").read_text().splitlines()]
    if any(row["n"] != i for i, row in enumerate(records)):
        raise ValueError(f"{folder} missing or reordered pictures")
    locks = [row for row in records if row["lock"]]
    moving = [row for row in locks if "along" in row]
    bad = [r for r in locks if not 0 <= r["error"] <= r["bound"] < math.inf]
    for row in bad:
        print(folder.name, "MISS", row["n"], row["error"], row["bound"])
    full = len(records) == 7200
    # Require an actual position during the final second, never substitute
    # the simulated pilot's landing error or the last lock before a gap.
    returned = [r["error"] for r in locks if 7190 <= r["n"] < 7200]
    count = len(locks)
    total = len(records)
    farthest = max((r["distance"] for r in moving), default=0)
    worst = max((r["ratio"] for r in locks), default=None)
    home = max(returned, default=math.inf)
    print(
        "Simulated", folder.name, f"{count}/{total}", f"{count/total:.2%}",
        "moving fix through m", round(farthest, 2), "worst ratio", worst,
        "return fixes", len(returned), "worst m", home,
    )
    precision = leg_lengths(ticks, records)
    # Four returns over the pad at the scheduled turn or descent.
    # This is a test of the path, even when the optics miss the ground.
    late = False
    for start in (1800, 3520, 5240, 6960):
        next_fix = next((r["n"] for r in locks if r["n"] >= start), math.inf)
        delay = (next_fix - start) / 10
        print(folder.name, "pad crossing", start, "next lock s", delay)
        late |= delay > 5
    return full and precision and not bad and not late and count >= 0.90 * total and home <= 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("count", type=int, choices=(1, 2, 4, 20))
    parser.add_argument("--plain", action="store_true")
    args = parser.parse_args()
    passed = [assess(args.root / f"survey-{cue}{n}")
              for cue in (("",) if args.plain else ("camera-", "gps-"))
              for n in range(1, args.count + 1)]
    raise SystemExit(not all(passed))
