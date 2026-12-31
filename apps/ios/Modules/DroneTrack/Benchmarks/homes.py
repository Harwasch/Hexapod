"""Simulated. Compare availability of the real tracker on paired flights."""

import json
import math
from pathlib import Path
import sys


def stats(folder):
    meta = json.loads((folder / "outcome.json").read_text())
    if meta["readings"] != "realistic" or meta["requestedSeconds"] != 750:
        raise ValueError("Incomplete run or different receiver")
    count = fixes = bad = 0
    with (folder / "ticks.jsonl").open() as fp:
        for line in fp:
            row = json.loads(line)
            if row.get("n") is None:
                continue
            count += 1
            if row.get("allowance") is None:
                continue
            fixes += 1
            if not 0 <= row["error"] <= row["allowance"] < math.inf:
                print(folder, "MISS", row["n"], row["error"], row["allowance"])
                bad += 1
    print(folder, fixes, "/", count, "past bound", bad)
    return fixes / count, bad


def compare(root):
    ok = True
    for i in range(1, 9):
        name = f"home-{i}"
        base, _ = stats(root / "base" / name)
        current, bad = stats(root / "candidate" / name)
        if current < base or bad:
            print(name, "failed")
            ok = False
    return ok


if __name__ == "__main__":
    sys.exit(not compare(Path(sys.argv[1])))
