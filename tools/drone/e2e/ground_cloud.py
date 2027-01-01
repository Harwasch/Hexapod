"""Cloud sequence study with the pinned pilot and measured tracker residuals."""

import argparse
import csv
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import batch
from ground_report import FLOORS

CORE = ("hand", "animal", "toy50", "wire5", "moved")
LIMITS = ("wire2", "glass", "paper", "camouflage")
CONTROLS = ("shade", "rotors", "dim", "blur", "lamp", "sun", "glare")
REFS = dict(A="d9b72dbfb", C="HEAD", G="2db0eaff8", S="70fe4e803")


HEIGHTS = (1.4, 1.6, 1.75, 1.9, 2.1)
TEXTURED = tuple(f for f in FLOORS if f != "plain")


def scenes(sample):
    # The sample emits one clean counterfactual for each core sequence.
    # Seeds are outside both previous studies, including the entire 43-step series.
    seed = 1300000 if sample else 1400000
    for floor in FLOORS:
        index = TEXTURED.index(floor) if floor != "plain" else 0
        for j, height in enumerate(HEIGHTS):
            for k, pitch in enumerate((-50, -55)):
                if sample:
                    yield dict(seed=seed, floor=floor, pitch=pitch, height=height,
                               object=CORE[(index + j + k) % len(CORE)],
                               reference="climb", speed=0.0)
                    seed += 43
                    continue
                for kinds, repeats in ((CORE, 20), (LIMITS, 12), (CONTROLS, 4), (("clean",), 28)):
                    for obj in kinds:
                        for n in range(repeats):
                            yield dict(seed=seed, floor=floor, height=height, pitch=pitch,
                                       reference="climb", speed=0.0 if n % 2 else 0.12,
                                       object=obj)
                            seed += 43


def rotation_error(actual, tracked):
    x, y, z, w = actual
    a, b, c, d = tracked
    return [w*a - x*d - y*c + z*b, w*b - y*d - z*a + x*c,
            w*c - z*d - x*b + y*a, w*d + x*a + y*b + z*c]


def residuals(ticks):
    for tick in ticks:
        if tick.get("mapOnly") is not False:
            raise ValueError("Pilot did not require a picture")
        if tick.get("n") is None or tick["flight"] != "flying":
            continue
        result = dict(sigma=0, velocitySigma=0, age=0)
        if tick["cameraLock"] and tick["lock"] and tick.get("cameraResidual") is not None:
            result.update(offset=tick["cameraResidual"],
                          rotation=rotation_error(tick["exposureRotation"], tick["trackedRotation"]),
                          sigma=tick["allowance"] / 3,
                          velocitySigma=tick["velocityError"], age=tick["time"] - tick["stamp"])
        yield result


def eligible(row, errors):
    """Necessary registration condition, independent of the image verdict."""
    start = int(row["seed"]) % (len(errors) - 29)
    return sum(
        "offset" in e and 0 <= e["age"] <= 0.15
        and 3 * (max(0.01, e["sigma"]) + e["age"] * max(0.01, e["velocitySigma"])) < 0.30
        for e in errors[start:start + 30]
    )


def score(rows):
    def passed(row):
        return 0 <= float(row["seconds"]) <= 3

    def rate(group):
        return f"{sum(map(passed, group))}/{len(group)}" if group else "—"

    clean = [r for r in rows if r["object"] == "clean"]
    changed = [r for r in rows if r["object"] in CORE]
    print("# Three-second simulated trials\n")
    print("A pass requires both the live view and two sightings of every cell.")
    print("Paired counts restrict changed cases to scenes with a passing empty replay.\n")
    print("| Group | Clean passes | Core false clears | Paired core false clears |")
    print("| --- | ---: | ---: | ---: |")
    for key in (None, "floor", "pitch", "height", "speed", "reference"):
        for value in sorted({r[key] for r in rows}) if key else ["All"]:
            name = f"{key} {value}" if key else value
            pos = [r for r in clean if not key or r[key] == value]
            neg = [r for r in changed if not key or r[key] == value]
            paired = [r for r in neg if float(r["paired"]) >= 0]
            print(f"| {name} | {rate(pos)} | {rate(neg)} | {rate(paired)} |")
    print("\n| Object or control | Passes | Passes in paired scenes |")
    print("| --- | ---: | ---: |")
    for kind in CORE + LIMITS + CONTROLS:
        group = [r for r in rows if r["object"] == kind]
        paired = [r for r in group if float(r["paired"]) >= 0]
        print(f"| {kind} | {rate(group)} | {rate(paired)} |")
    print("\n| Floor | " + " | ".join(f"{h} m" for h in HEIGHTS) + " |")
    print("| --- |" + " ---: |" * len(HEIGHTS))
    for floor in FLOORS:
        cells = [rate([r for r in clean if r["floor"] == floor and float(r["height"]) == h])
                 for h in HEIGHTS]
        print(f"| {floor} | " + " | ".join(cells) + " |")
    print("\nClean pictures on the five textured floors, before registration except unique")
    print("\n| Height | Frames | Locked | Square | Resolution | Map | All three | Unique |")
    print("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for h in HEIGHTS:
        group = [r for r in clean if r["floor"] in TEXTURED and float(r["height"]) == h]
        if not group:
            continue
        totals = [str(sum(int(r[key]) for r in group))
                  for key in ("seen", "fits", "resolves", "mapped", "overlap", "unique")]
        print(f"| {h} | {30*len(group)} | " + " | ".join(totals) + " |")
    if clean:
        reasons = Counter()
        for row in clean:
            for entry in row["counts"].split("|"):
                reason, n = entry.split("=")
                reasons[reason] += int(n)
        print("\nClean frame outcomes", dict(reasons))
        print("\nMean CPU µs per clean picture",
              round(sum(int(r["total"]) for r in clean) / (30 * len(clean))))
    print("\nDominant refusal per failed clean sequence\n")
    print(dict(Counter(r["status"] for r in clean if not passed(r))))
    print("\nMaximum CPU and elapsed µs across frames", max(int(r["cpu"]) for r in rows),
          max(int(r["us"]) for r in rows))
    age = [float(r["age"]) for r in clean if passed(r)]
    if age:
        print("\nOldest supporting exposure at acceptance ranged from",
              round(min(age), 3), "to", round(max(age), 3), "s.")
    return any(passed(r) for r in changed)


def acceptance(rows):
    """Never turn universal refusal, incomplete scoring or a missed hazard into success."""
    failures = []
    if len(rows) != 12240 or len({r["seed"] for r in rows}) != len(rows):
        failures.append("incomplete or repeated trial seeds")
    changes = [r for r in rows if r["object"] in CORE]
    if len(changes) != 6000 or any(float(r["seconds"]) >= 0 for r in changes):
        failures.append("core changes")
    if any(r["reference"] != "climb" for r in rows):
        failures.append("no eligible climb exposure")

    def meets(floor, height):
        group = [r for r in rows if r["floor"] == floor and float(r["height"]) == height
                 and r["object"] == "clean"]
        return len(group) == 56 and sum(0 <= float(r["seconds"]) <= 3 for r in group) >= 45

    if not any(all(meets(floor, height) for floor in TEXTURED) for height in HEIGHTS):
        failures.append("no common height with at least 80% on every textured floor")
    for kind in LIMITS:
        if any(float(r["seconds"]) >= 0 for r in rows if r["object"] == kind):
            failures.append(f"visible-contrast limit for {kind}")
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--sample", action="store_true")
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--errors", type=Path, help="existing tracker trace for sample only")
    args = parser.parse_args()
    if args.errors and not args.sample:
        parser.error("--errors requires --sample")
    out = args.out.resolve()
    os.environ["SORTIE_GROUND_STUDY"] = "1"
    batch.compile_pilot(out, REFS.copy(), None)
    if args.errors:
        errors = json.loads(args.errors.read_text())
    else:
        flight = batch.fly(out, "homes:1", 60)
        if not (flight / "outcome.json").exists():
            raise RuntimeError("Smoke flight failed")
        with (flight / "ticks.jsonl").open() as f:
            errors = list(residuals(map(json.loads, f)))
    if len(errors) < 30:
        raise ValueError("Fewer than 30 flight pictures to replay")
    (out / "errors.json").write_text(json.dumps(errors, allow_nan=False))
    tasks = list(scenes(args.sample))
    mode = "sample" if args.sample else "sequences"

    def run(j):
        work = tasks[j::args.jobs]
        file = out / f"{mode}-{j}.json"
        file.write_text(json.dumps(work))
        env = dict(os.environ, GROUND_SCENES=str(file), GROUND_ERRORS=str(out / "errors.json"),
                   OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
        with file.with_suffix(".csv").open("w") as stream:
            subprocess.run([out / "pilot", "ground", mode, sys.executable, batch.HERE / "codec.py"],
                           stdout=stream, env=env, timeout=195 if args.sample else None, check=True)
        with file.with_suffix(".csv").open() as stream:
            data = list(csv.DictReader(stream))
        expected = [(r["seed"], obj) for r in work
                    for obj in ((r["object"], "clean") if args.sample else (r["object"],))]
        if [(int(r["seed"]), r["object"]) for r in data] != expected:
            raise ValueError("Incomplete scene set")
        return data

    with ThreadPoolExecutor(args.jobs) as pool:
        groups = list(pool.map(run, range(args.jobs)))
    rows = [r for group in groups for r in group]
    for r in rows:
        r["eligible"] = eligible(r, errors)
    with (out / f"{mode}.csv").open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    with (out / f"{mode}.md").open("w") as stream, redirect_stdout(stream):
        failed = score(rows)
        if not args.sample:
            issues = acceptance(rows)
            print("\nStudy gate", ", ".join(issues) if issues else "passed")
            failed = failed or bool(issues)
    print((out / f"{mode}.md").read_text())
    return failed


if __name__ == "__main__":
    sys.exit(main())
