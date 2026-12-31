"""Additional pass criteria after F's survey_report. Read-only, include all losses."""

import argparse
import json
import math
from pathlib import Path


def assess(folder):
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
    return full and not bad and count >= 0.90 * total and home <= 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("count", type=int, choices=(1, 2, 4, 20))
    args = parser.parse_args()
    passed = [assess(args.root / f"survey-{n}") for n in range(1, args.count + 1)]
    raise SystemExit(not all(passed))
