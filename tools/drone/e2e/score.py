"""Compare by *picture*, never by delivery order or the latest known position."""

import json
import math
from collections import Counter


def load_run(directory):
    with (directory / "truth.jsonl").open() as file:
        timeline = [json.loads(line) for line in file]
    samples = [json.loads(p.read_text()) for p in sorted(directory.glob("[0-9]*.json"))]
    return timeline, samples


def score(timeline, samples):
    images = [row for row in timeline if "id" in row]
    index = {row["id"]: row for row in images}
    if not images or not samples or len(index) != len(images):
        raise ValueError("Missing or ambiguous exposure")
    ratios = []
    previous = -1
    last_time = -1
    for sample in samples:
        row = index[sample["id"]]
        if row["index"] <= previous or not last_time < sample["time"] < math.inf:
            raise ValueError("Reordered log")
        previous = row["index"]
        last_time = sample["time"]
        if "bound" not in sample:
            continue
        error = math.dist(row["body"]["position"], sample["body"]["position"])
        if not (math.isfinite(error) and 0 < sample["bound"] < math.inf):
            raise ValueError("Invalid position or bound")
        ratios.append(error / sample["bound"])
    final = timeline[-1]
    return {
        "images": len(images),
        "tracker": "DroneTracker",
        "missing": len(images) - len(samples),
        "unusable": len(samples) - len(ratios),
        "usable": len(ratios),
        "exceeded": sum(x > 1 for x in ratios),
        "worstRatio": max(ratios, default=None),
        "decisions": dict(Counter(s["reason"] for s in samples)),
        "contact": any(t["contact"] for t in timeline),
        "launched": any(t["flight"] == "flying" for t in timeline),
        "landed": final["flight"] == "grounded"
        and any(t["flight"] == "landing" for t in timeline),
        "landingError": final["landingError"],
        "coarse": final["coarse"],
        "close": final["close"],
        "surface": final["surface"],
        "recorded": sum(t["record"] for t in images),
        "fault": final["fault"],
    }
