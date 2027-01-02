"""Compare two complete simulated home batches without accepting any change."""

import json
import math
import statistics
import sys
from pathlib import Path

import position_notice
import exits
import wall_mode


def load(root):
    refs = json.loads((root / "refs.json").read_text())
    if any(not refs[k].startswith("70fe4e803") for k in "ACS"):
        raise ValueError("Expected the same joined guard, tracker and aircraft")
    if not refs.get("F"):
        raise ValueError("Missing harness revision")
    rows = []
    for seed in range(1, 9):
        folder = root / f"home-{seed}"
        exits.check(folder)
        outcome = json.loads((folder / "outcome.json").read_text())
        if (
            outcome.get("truncated") is not False
            or outcome.get("seed") != seed
            or outcome.get("tracker") != "DroneTracker"
            or outcome.get("readings") != "realistic"
            or outcome.get("delivery") != "phone"
            or outcome.get("requestedSeconds") != 750
            or not 0 <= outcome["coarse"] <= 1
        ):
            raise ValueError(f"Invalid or partial flight in {folder}")
        home = outcome.get("landingError")
        safe = (
            not outcome["contact"]
            and outcome["landed"]
            and home is not None
            and 0 <= home <= 1
        )
        checked = 0
        end = None
        with (folder / "ticks.jsonl").open() as stream:
            for index, line in enumerate(stream):
                t = json.loads(line)
                if "request" not in t or t["i"] != index:
                    raise ValueError("Missing audited pilot")
                end = t["time"]
                error, bound = t.get("error"), t.get("allowance")
                if bound is not None:
                    if error is None or not 0 < bound < math.inf:
                        raise ValueError(f"Invalid lock in {folder}")
                    safe &= 0 <= error <= bound
                    checked += 1
        if end is None or end != outcome["time"]:
            raise ValueError(f"Incomplete ticks in {folder}")
        rows.append((100 * outcome["coarse"], safe and checked > 0))
    return refs, rows


def compare(best, trial):
    old, new = [[row[0] for row in r] for r in (best, trial)]
    changes = [b - a for a, b in zip(old, new, strict=True)]
    failures = [i for i, (_, safe) in enumerate(trial, 1) if not safe]
    metrics = [f(values) for f in (statistics.median, min) for values in (old, new)]
    return metrics, changes, failures


def main():
    kind = wall_mode.common(Path(p) for p in sys.argv[1:])
    before, after = (load(Path(p)) for p in sys.argv[1:])
    if any(before[0][k] != after[0][k] for k in "ACSF"):
        sys.exit("Expected matched guard, tracker, simulator and harness revisions")
    metrics, changes, unsafe = compare(before[1], after[1])
    median, current, minimum, worst = metrics

    def show(*args):
        print(*args, "· walls", kind, "·", position_notice.WARNING)

    show(
        f"Simulated · real tracker 70fe4e803 · realistic readings · {before[0]['G'][:9]} → {after[0]['G'][:9]}"
    )
    show(f"Coarse median (real tracker) {median:.3f}% → {current:.3f}%")
    show(f"Coarse minimum (real tracker) {minimum:.3f}% → {worst:.3f}%")
    show("Coarse Δ pp, homes 1–8 (real tracker)", *(f"{x:+.3f}" for x in changes))
    show("Safety failures or unverified flights", unsafe)
    if unsafe or current < median or worst < minimum:
        sys.exit("Reject")
    show("Review all eight pairs before joining any change")


if __name__ == "__main__":
    main()
