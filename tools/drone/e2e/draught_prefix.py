"""Short real-tracker regression. Cloud only, since this builds two simulators."""

import json
import math
import sys
from pathlib import Path

import batch
import draught
import losses
import wall_mode


def check(out):
    out.mkdir(parents=True)
    refs = {"A": "be0738b54", "C": "7b0cdd3d7", "G": "2db0eaff8", "ground": "829b2b1cb"}
    original, updated = out / "original", out / "updated"
    for folder, sim in [(original, wall_mode.SIMULATOR), (updated, draught.SIMULATOR)]:
        batch.compile_pilot(folder, {**refs, "S": sim}, None, "own")
    before = batch.fly(original, "homes:1", 10)
    after = batch.fly(updated, "homes:1", 10, draught="off")
    for name in ["ticks.jsonl", "veto.jsonl", "outcome.json", "site.json"]:
        if (before / name).read_bytes() != (after / name).read_bytes():
            raise AssertionError(f"Calm control changed {name}")
    if json.loads((after / "outcome.json").read_text()).get("launch") is None:
        raise AssertionError("No airborne comparison")
    windy = out / "gust"
    windy.mkdir()
    wall_mode.record(windy, "own")
    (windy / "pilot").symlink_to(updated / "pilot")
    flight = batch.fly(windy, "homes:1", 10, draught="gust:25:3@5")
    ticks = list(losses.rows(flight / "ticks.jsonl"))
    if not any(any(t["draught"]) for t in ticks) or any(ticks[-1]["draught"]):
        raise AssertionError("Expected one complete gust")
    for tick in ticks:
        expected = 0.25 * min(3, max(0, tick["time"] - 5))
        if abs(math.hypot(*tick["draughtDisplacement"]) - expected) > 1e-9:
            raise AssertionError(f"Wrong gust distance at tick {tick['i']}")
    print(losses.replay(flight))
    print("Simulated · real tracker · own walls · identical calm files and finite gust")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve())
