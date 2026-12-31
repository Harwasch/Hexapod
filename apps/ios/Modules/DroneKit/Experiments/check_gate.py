"""Check the rounded team's simulated hover and alternating-leg probe."""

import json
import sys
from collections import Counter
from ctypes import c_float
from math import hypot
from pathlib import Path
from statistics import median


def blocks(rows):
    """Count every refusal once in harness order, then include simultaneous vetoes."""
    first, all_causes = Counter(), Counter()
    errors, limits = [], []
    for row in rows:
        if row["reason"] != "blocked":
            continue
        causes = row.get("causes") or ["unclassified"]
        first[causes[0]] += 1
        all_causes.update(set(causes))
        if "height mismatch" in causes and row.get("bound") is not None:
            # This probe uses camera fixes. F logs the capture radius at
            # age zero. Above its 3 cm floor this is three times pose.error.
            if row["bound"] > 0.03 and row.get("heightError") is not None:
                errors.append(row["heightError"])
                limits.append(0.1 + min(0.1, 2 * row["bound"] / 3))
    return {
        "first": dict(first), "all": dict(sorted(all_causes.items())),
        "height_pairs": len(errors),
        "median_height_limit_m": median(limits) if limits else None,
        "median_height_error_m": median(errors) if errors else None,
    }


def evaluate(rows):
    """Use the first flying tick as t=0, just as the gate's Loss.swift does."""
    start = next((i for i, row in enumerate(rows) if row["flight"] == "flying"), len(rows))
    window = rows[start:start + 2400]
    starts = [row for i, row in enumerate(window) if row["reason"] == "stale"
              and (i == 0 or window[i - 1]["reason"] != "stale")]
    invalid = Counter()
    moves = [0] * 12
    if len(window) != 2400:
        invalid["short"] += 1
    for n, row in enumerate(window):
        if row["i"] != window[0]["i"] + n:
            invalid["sequence"] += 1
        if row["flight"] != "flying" or row["landing"] or row["action"] != "none":
            invalid["interrupt"] += 1
        sticks = {k: c_float(row["sticks"][k]).value for k in ("forward", "right", "up", "turn")}
        if n < 1200:
            if row["phase"] != "hover" or any(sticks.values()):
                invalid["hover"] += 1
        else:
            leg = (n - 1200) // 100
            forward = sticks["forward"] * (1 if leg % 2 == 0 else -1)
            # The simulated full forward stick is 3 m/s. The tracker can
            # rotate a world-space wish into several body axes.
            if row["phase"] != "explore" or not 0 <= forward <= c_float(0.2 / 3).value:
                invalid["leg"] += 1
            moves[leg] += forward > 0
    if not all(moves):
        invalid["no_forward_command"] = moves.count(0)
    return {
        "pass": not invalid, "errors": dict(invalid), "ticks": len(window),
        "hover": dict(Counter(r["reason"] for r in window[:1200])),
        "legs": dict(Counter(r["reason"] for r in window[1200:])),
        "blocks": {"hover": blocks(window[:1200]), "legs": blocks(window[1200:])},
        "moves": moves, "moving_ticks": sum(moves),
        "landing_flags": sum(r["landing"] for r in window),
        "actions": dict(Counter(r["action"] for r in window)),
        "stale_starts": len(starts),
        "starts_over_20cm": sum((r.get("heightError") or 0) > 0.2 for r in starts),
        "leg_height_blocks": sum("height mismatch" in r.get("causes", []) for r in window[1200:]),
        "unlocked": sum(not r["lock"] for r in window),
    }


def main(directory):
    flight = directory / "home-1"
    outcome = json.loads((flight / "outcome.json").read_text())
    refs = json.loads((directory / "refs.json").read_text())
    with (flight / "ticks.jsonl").open() as stream:
        rows = [json.loads(line) for line in stream]
    result = evaluate(rows)
    start = next((i for i, row in enumerate(rows) if row["flight"] == "flying"), len(rows))
    window = rows[start:start + 2400]
    if len(window) == 2400:
        # Truth is read offline only. Report the actual motion separately
        # from the accepted requests, including drift while hovering.
        x, _, z = window[0]["truth"]
        result["hover_radius_m"] = max(
            hypot(row["truth"][0] - x, row["truth"][2] - z) for row in window[:1200]
        )
        result["leg_progress_m"] = [
            (window[n]["truth"][2] - window[n + 99]["truth"][2]) * (-1 if n // 100 % 2 else 1)
            for n in range(1200, 2400, 100)
        ]
        result["pass"] &= min(result["leg_progress_m"]) > 0
    result["refs"] = refs
    result["readings"] = outcome.get("readings")
    result["contact"] = outcome["contact"]
    result["past_bound"] = sum(
        r["error"] > r["allowance"] for r in rows
        if r.get("error") is not None and r.get("allowance") is not None
    )
    result["pass"] &= (
        not result["contact"] and not result["past_bound"]
        and result["readings"] == "realistic" and refs["C"].startswith("70fe4e803")
    )
    text = json.dumps(result, indent=2)
    print(text)
    (directory / "gate.json").write_text(text + "\n")
    return not result["pass"]


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
