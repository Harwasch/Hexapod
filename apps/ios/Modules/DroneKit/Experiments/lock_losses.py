"""Count independent losses in F recordings and paired tracker replays."""

from pathlib import Path
import csv
import json
import sys


def spells(samples, stable=0.5):
    """Ignore startup, merge recoveries shorter than the guard's lock interval."""
    result = []
    first = good = None
    for time, valid in samples:
        if first is None:
            if not valid:
                first = time
        elif not valid:
            good = None
        else:
            if good is None:
                good = time
            if time - good >= stable:
                result.append((first, good))
                first = good = None
    if first is not None:
        result.append((first, None))
    return result


def locks(path):
    with path.open() as stream:
        if path.suffix == ".csv":
            # Only for comparing both replays with the same takeoff removed.
            for row in csv.DictReader(stream):
                if float(row["time"]) >= 3.5:
                    yield float(row["time"]), int(row["lock"]) == 1
        else:
            for row in map(json.loads, stream):
                if row["flight"] == "flying":
                    yield row["time"], row["lock"]


if __name__ == "__main__":
    for item in sys.argv[1:]:
        path = Path(item)
        samples = list(locks(path))
        if not samples:
            raise ValueError(f"No samples in {path}")
        episodes = spells(samples)
        print(path, len(samples), "samples", len(spells(samples, 0)), "loss runs",
              len(episodes), "episodes", [
                  (round(t, 2), round(end - t, 2) if end is not None else "open")
                  for t, end in episodes])
