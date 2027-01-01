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


def scenes(sample):
    # Independent seeds, disjoint from both historical splits and local runs.
    # Adjacent seeds select adjacent windows. Spread the repeats across
    # the flight so one prolonged poor fix cannot take an entire group.
    seed = 500000 if sample else 600000
    for floor in FLOORS:
        if sample:
            for n, obj in enumerate(("clean",) * 4 + CORE + ("wire2", "glass", "camouflage")):
                yield dict(seed=seed, floor=floor, pitch=-45 - 5 * (n % 3), height=1.5,
                           object=obj, reference="down" if n == 3 else "similar", speed=0.0)
                seed += 43
            continue
        for pitch, height in [(p, h) for p in (-45, -50, -55) for h in (1.2, 1.5, 2.0)] + [(-85, 2.0)]:
            for kinds, repeats in ((CORE, 20), (LIMITS, 12), (CONTROLS, 4), (("clean",), 28)):
                for obj in kinds:
                    for n in range(repeats):
                        # Keep both speeds and both reference angles in each
                        # four-scene block. Split long looks around the point
                        # where sampling and the reference margins compete.
                        intermediate = pitch != -85 and height == 2.0 and (n // 4) % 2
                        yield dict(seed=seed, floor=floor, height=1.75 if intermediate else height,
                                   pitch=pitch,
                                   reference="similar" if n % 2 else "down",
                                   speed=0.0 if pitch == -85 or n % 4 < 2 else 0.12,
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
        and 3 * (max(0.01, e["sigma"]) + e["age"] * max(0.01, e["velocitySigma"])) + 0.012 <= 0.12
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
    print("\n| Approach | Clean passes | Target |")
    print("| --- | ---: | ---: |")
    for floor in FLOORS:
        for ref in ("similar", "down"):
            group = [r for r in clean if r["floor"] == floor and r["reference"] == ref
                     and int(r["pitch"]) != -85]
            target = {"wood": 90, "carpet": 90, "tiles": 90, "plain": 70}.get(floor)
            print(f"| {floor} {ref} | {rate(group)} | {str(target)+'%' if target else '—'} |")
    clean_approach = [r for r in clean if int(r["pitch"]) != -85]
    print("\nThese counts include outages and all failed registrations.")
    print("For the same clean frames with one quarter of the recorded pose error,",
          sum(float(r["reduced"]) >= 0 for r in clean_approach), "of", len(clean_approach),
          "approaches passed. This diagnostic retains lost locks.")
    if clean and "eligible" in clean[0]:
        print("\nClean sequences with fewer than two frames inside the registration window",
              sum(int(r["eligible"]) < 2 for r in clean), "of", len(clean))
    print("\nSeparate 80 cm diagnostic square, never supplied to the guard")
    for name, group in (("clean", clean), ("core changes", changed)):
        print(f"\n{name} passes", sum(float(r.get("patch", -1)) >= 0 for r in group),
              "of", len(group))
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
    for floor in ("wood", "carpet", "tiles", "plain"):
        minimum = 70 if floor == "plain" else 90
        group = [r for r in rows if r["floor"] == floor and r["object"] == "clean"
                 and int(r["pitch"]) != -85]
        passed = sum(0 <= float(r["seconds"]) <= 3 for r in group)
        if not group or 100 * passed < minimum * len(group):
            failures.append(f"{floor} {passed}/{len(group)} below {minimum}%")
    for kind in LIMITS:
        if any(float(r["seconds"]) >= 0 for r in rows if r["object"] == kind):
            failures.append(f"visible-contrast limit for {kind}")
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--sample", action="store_true")
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=4)
    args = parser.parse_args()
    out = args.out.resolve()
    os.environ["SORTIE_GROUND_STUDY"] = "1"
    batch.compile_pilot(out, REFS.copy(), None)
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
                           stdout=stream, env=env, timeout=120 if args.sample else None, check=True)
        with file.with_suffix(".csv").open() as stream:
            data = list(csv.DictReader(stream))
        if [int(r["seed"]) for r in data] != [r["seed"] for r in work]:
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
