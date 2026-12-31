"""Compare two complete simulated home batches without accepting any change."""

import json
import math
import statistics
import sys
from pathlib import Path


def matched(control, trial):
    return all(control.get(k) == trial.get(k) for k in "ACSF")


def load(root):
    refs = json.loads((root / "refs.json").read_text())
    native = bool(refs.get("F"))
    if not refs.get("A") or any(not refs[k].startswith("70fe4e803") for k in "CS"):
        raise ValueError("Expected the joined tracker and aircraft")
    if not native and not refs["A"].startswith("70fe4e803"):
        raise ValueError("Expected the same joined guard, tracker and aircraft")
    if not native and json.loads((root / "readings.json").read_text()) != {
        "mode": "realistic", "source": "7faac9177"
    }:
        raise ValueError("Expected F's realistic receiver")
    rows = []
    for seed in range(1, 9):
        folder = root / f"home-{seed}"
        outcome = json.loads((folder / "outcome.json").read_text())
        if native and (outcome.get("seed") != seed or outcome.get("delivery") != "phone"
                       or outcome.get("readings") != "realistic"
                       or outcome.get("tracker") != "DroneTracker"
                       or outcome.get("requestedSeconds") != 750):
            raise ValueError(f"Unexpected harness or flight in {folder}")
        if outcome.get("truncated") is not False or not 0 <= outcome["coarse"] <= 1:
            raise ValueError(f"Invalid or partial flight in {folder}")
        home = outcome.get("landingError")
        safe = (not outcome["contact"] and outcome["landed"]
                and home is not None and 0 <= home <= 1)
        checked = 0
        end = None
        with (folder / "ticks.jsonl").open() as stream:
            for index, line in enumerate(stream):
                t = json.loads(line)
                end = t.get("time")
                if "request" not in t or t.get("i") != index:
                    raise ValueError("Missing audited pilot")
                error, bound = t.get("error"), t.get("allowance")
                if bound is not None:
                    safe &= error is not None and 0 < bound < math.inf and 0 <= error <= bound
                    checked += 1
        if end is None or end != outcome.get("time"):
            raise ValueError(f"Missing final tick in {folder}")
        rows.append((100 * outcome["coarse"], safe and checked > 0))
    return refs, rows


def compare(best, trial):
    old, new = [list(map(lambda row: row[0], r)) for r in (best, trial)]
    changes = [b - a for a, b in zip(old, new, strict=True)]
    failures = [i for i, (_, safe) in enumerate(trial, 1) if not safe]
    metrics = [f(values) for f in (statistics.median, min) for values in (old, new)]
    return metrics, changes, failures


def main():
    before, after = (load(Path(p)) for p in sys.argv[1:])
    if not matched(before[0], after[0]):
        sys.exit("Guard, tracker, physics and harness must match")
    metrics, changes, unsafe = compare(before[1], after[1])
    median, current, minimum, worst = metrics
    print(f"Simulated · real tracker 70fe4e803 · realistic readings")
    print("Guard", before[0]["A"][:9], "Explorer", before[0]["G"][:9], "→", after[0]["G"][:9])
    print(f"Coarse median (real tracker) {median:.3f}% → {current:.3f}%")
    print(f"Coarse minimum (real tracker) {minimum:.3f}% → {worst:.3f}%")
    print("Coarse Δ pp, homes 1–8 (real tracker)", *(f"{x:+.3f}" for x in changes))
    print("Safety failures or unverified flights", unsafe)
    if unsafe or current < median or worst < minimum:
        sys.exit("Reject")
    print("Review all eight pairs before joining any change")


if __name__ == "__main__":
    main()
