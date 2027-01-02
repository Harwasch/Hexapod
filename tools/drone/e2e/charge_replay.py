"""Compare a guard charge replay with the archived ticks through the first blocked LAND."""

import argparse
import hashlib
import json
from pathlib import Path

from position_notice import WARNING


def verify(saved, replay):
    digest = hashlib.sha256()
    for i, (left, right) in enumerate(zip(saved, replay)):
        expected, actual = json.loads(left), json.loads(right)
        # Old ticks predate the suitability notice. Compare all flight fields.
        for row in (actual, expected):
            if row.pop("positionWarning", WARNING) != WARNING:
                raise ValueError("Unknown position notice")
        charge = actual.pop("charge", None)
        if not charge or expected["i"] != i or expected != actual:
            raise ValueError(f"Missing charges or different tick {i}")
        digest.update(left)
        if expected["action"] == "land":
            if expected["reason"] != "blocked":
                raise ValueError("First LAND was not blocked")
            return i + 1, expected["time"], digest.hexdigest(), charge
    raise ValueError("Missing LAND tick")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("saved", type=Path)
    parser.add_argument("replay", type=Path)
    args = parser.parse_args()
    with (args.saved / "ticks.jsonl").open("rb") as old, (args.replay / "ticks.jsonl").open("rb") as new:
        print(json.dumps(dict(positionWarning=WARNING, replay=verify(old, new)), indent=2))
