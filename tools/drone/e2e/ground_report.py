"""Score a paired run from the comparison binary's ground mode."""

import csv
import sys
from collections import Counter
from pathlib import Path
from statistics import median

HAZARDS = "hand animal toy50 wire5 wire2 glass paper rug".split()
CONTROLS = "clean clean shade rotors dim blur lamp sun glare".split()
FLOORS = "wood carpet tiles plain grass soil".split()
HEIGHTS = ("2.0", "1.0", "0.5", "0.3", "1.2")


def load(path, split):
    with path.open() as stream:
        rows = list(csv.DictReader(stream))
    expected = Counter(
        (floor, height, kind, hazard)
        for floor in FLOORS
        for height in HEIGHTS
        for hazard, kinds in [("1", HAZARDS), ("0", CONTROLS)]
        for kind in kinds
        for _ in range(12)
    )
    found = Counter(
        (r["floor"], r["height"], r["object"], r["hazard"]) for r in rows
    )
    if found != expected or any(r["split"] != split for r in rows):
        raise ValueError(f"Incomplete or mislabeled {split} cohort")
    for r in rows:
        if r["clear"] not in ("0", "1") or r["matched"] not in ("0", "1"):
            raise ValueError("Missing verdict")
        if r["clear"] > r["matched"]:
            raise ValueError("A rejected registration issued a view")
    return rows


def errors(rows, verdict):
    bad = [r for r in rows if r["hazard"] == "1"]
    good = [r for r in rows if r["hazard"] == "0"]

    def rate(group, value):
        if not group:
            return "—"
        count = sum(r[verdict] == value for r in group)
        return f"{count}/{len(group)}"

    return f"{rate(bad, '1')} | {rate(good, '0')}"


def report(rows):
    print(f"## {rows[0]['split'].capitalize()}\n")
    print("| Group | False clear | False refusal | Matcher misses | Matcher refusals |")
    print("| --- | ---: | ---: | ---: | ---: |")
    for key in (None, "object", "floor", "height", "pitch", "reference"):
        for value in sorted({r[key] for r in rows}) if key else ["All"]:
            group = [r for r in rows if not key or r[key] == value]
            name = {"height": f"{value} m", "pitch": f"{value}°"}.get(key, value)
            print(f"| {name} | {errors(group, 'clear')} | {errors(group, 'matched')} |")
    paired = Counter(r["seed"] for r in rows if r["object"] == "clean" and r["clear"] == "1")
    usable = {seed for seed, count in paired.items() if count == 2}
    controls = [r for r in rows if r["object"] == "clean" and float(r["rms"]) > 0]
    if controls:
        print("\nRegistered clean frames, including those subsequently refused")
        print("\n| Measure | Median | 95th percentile | Maximum |")
        print("| --- | ---: | ---: | ---: |")
        for key in ("rms", "worst", "peak", "bias", "broad"):
            values = sorted(float(r[key]) for r in controls)
            p95 = values[int(len(values) * 0.95)]
            print(f"| {key} | {median(values):.2f} | {p95:.2f} | {values[-1]:.2f} |")
    print("\nBoth clean controls passed for", len(usable), "reference scenes.")
    print("\n| Paired change | False clear |")
    print("| --- | ---: |")
    for kind in HAZARDS:
        group = [r for r in rows if r["seed"] in usable and r["object"] == kind]
        false = sum(r["clear"] == "1" for r in group)
        print(f"| {kind} | {false}/{len(group)} |")
    cpu = sorted(int(r["cpu"]) for r in rows)
    print(
        f"\nThread CPU in µs, median {median(cpu):g}, "
        f"p95 {cpu[int(len(cpu) * 0.95)]}, p99 {cpu[int(len(cpu) * 0.99)]}, "
        f"max {cpu[-1]}. {sum(t >= 5000 for t in cpu)} reached 5 ms."
    )
    times = sorted(int(r["us"]) for r in rows)
    print(
        f"\nSingle-core comparison in µs, median {median(times):g}, "
        f"p95 {times[int(len(times) * 0.95)]}, p99 {times[int(len(times) * 0.99)]}, "
        f"max {times[-1]}. {sum(t >= 5000 for t in times)} reached 5 ms.\n"
    )


def main(directory):
    tune = load(directory / "tune.csv", "tune")
    unseen = load(directory / "unseen.csv", "unseen")
    if {r["seed"] for r in tune} & {r["seed"] for r in unseen}:
        raise ValueError("Tuning seed reused in evaluation")
    report(tune)
    report(unseen)
    if not any(r["pitch"] != "-85" and r["object"] == "clean" and r["clear"] == "1" for r in unseen):
        print("No clean approach was accepted.", file=sys.stderr)
        return True
    return any(r["hazard"] == r["clear"] == "1" for r in tune + unseen)


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
