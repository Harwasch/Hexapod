"""Compare two complete simulated home batches without accepting any change."""

import json
import math
import statistics
import sys
from pathlib import Path


def load(root):
    refs = json.loads((root / "refs.json").read_text())
    if any(not refs[k].startswith("70fe4e803") for k in "ACS"):
        raise ValueError("Expected the same joined guard, tracker and aircraft")
    if json.loads((root / "readings.json").read_text()) != {
        "mode": "realistic", "source": "7faac9177"
    }:
        raise ValueError("Expected F's realistic receiver")
    rows = []
    for seed in range(1, 9):
        folder = root / f"home-{seed}"
        outcome = json.loads((folder / "outcome.json").read_text())
        if outcome.get("truncated") or not 0 <= outcome["coarse"] <= 1:
            raise ValueError(f"Invalid or partial flight in {folder}")
        home = outcome.get("landingError")
        safe = (not outcome["contact"] and outcome["landed"]
                and home is not None and 0 <= home <= 1)
        checked = 0
        with (folder / "ticks.jsonl").open() as stream:
            for line in stream:
                t = json.loads(line)
                if "request" not in t:
                    raise ValueError("Missing audited pilot")
                error, bound = t.get("error"), t.get("allowance")
                if error is not None and bound is not None:
                    safe &= math.isfinite(bound) and 0 <= error <= bound
                    checked += 1
        rows.append((100 * outcome["coarse"], safe and checked > 0))
    return refs["G"][:9], rows


def compare(best, trial):
    old, new = [list(map(lambda row: row[0], r)) for r in (best, trial)]
    changes = [b - a for a, b in zip(old, new, strict=True)]
    failures = [i for i, (_, safe) in enumerate(trial, 1) if not safe]
    metrics = [f(values) for f in (statistics.median, min) for values in (old, new)]
    return metrics, changes, failures


def main():
    before, after = (load(Path(p)) for p in sys.argv[1:])
    metrics, changes, unsafe = compare(before[1], after[1])
    median, current, minimum, worst = metrics
    print(f"Simulated · real tracker 70fe4e803 · realistic readings · {before[0]} → {after[0]}")
    print(f"Coarse median (real tracker) {median:.3f}% → {current:.3f}%")
    print(f"Coarse minimum (real tracker) {minimum:.3f}% → {worst:.3f}%")
    print("Coarse Δ pp, homes 1–8 (real tracker)", *(f"{x:+.3f}" for x in changes))
    print("Safety failures or unverified flights", unsafe)
    if unsafe or current < median or worst < minimum:
        sys.exit("Reject")
    print("Review all eight pairs before joining any change")


if __name__ == "__main__":
    main()
