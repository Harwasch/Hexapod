"""Join rotation trace to the proposal's source exposure, never its successor."""

import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np


def reason(events):
    if not events:
        return "not consumed"
    if not events["transfer"]:
        if not events["eligible"]:
            return "earlier return"
        flow, busy, veto, landing = events["eligible"][0]
        if flow:
            return "flow"
        if busy:
            return "pending scan"
        if veto:
            return "veto"
        if landing:
            return "landing"
        raise AssertionError(events)
    _, _, n, c, pairs, unique = events["job"][0]
    if not unique:
        return "ambiguous"
    if n * 3 < pairs:
        return "ratio"
    if n < 14:
        return "support"
    if c < 5:
        return "spread"
    if not events["second"][0][0]:
        return "single"
    if not events["best"][0][0]:
        return "resection"
    if not events["move"]:
        return "resection delta"
    if not events["carried"]:
        return "intervening"
    if not events["attempt"]:
        return "motion"
    if not events["carry"]:
        return "anchor"
    return "held" if events["hold"] and events["hold"][0][0] else "accepted"


def main(root):
    old = root.parent / "place"
    with (old / "v1b-dev/1_rpy-simple.csv").open() as f:
        proposed = list(csv.DictReader(f))
    with (old / "merged-gate/1_rpy-cap1.csv").open() as f:
        checked = list(csv.DictReader(f))
    expected = {int(row["i"]): row for row in checked if row["silent"] == "False"}
    found = {}
    for line in (root / "trace/poses").read_text().splitlines():
        if line.startswith("p "):
            _, i, limit, *_, turn = line.split()
            found[int(i)] = (float(limit), float(turn))
    assert set(found) == set(expected)
    for i, (limit, turn) in found.items():
        assert np.allclose(
            [limit, turn],
            [float(expected[i][k]) for k in ["limit", "turnLimit"]],
            rtol=0,
            atol=1e-8,
        )
    t = np.array([float(row["time"]) + 0.08 for row in checked])
    logs = {}
    active = None
    for line in (root / "trace/events").read_text().splitlines():
        if line.startswith("probe "):
            _, event, *values = line.split()
        elif line.startswith("carry "):
            event, *values = line.split()
        else:
            continue
        if event == "job":
            stamp = float(values[0])
            i = np.argmin(abs(t - stamp))
            assert abs(t[i] - stamp) < 1e-6 and i not in logs
            active = logs[i] = defaultdict(list)
        if active is not None:
            active[event].append(list(map(float, values)))
    groups = defaultdict(list)
    counts = Counter()
    for i, row in enumerate(proposed):
        if row["covered"] != "1" or row["silent"] == "True":
            continue
        log = logs.get(i, {})
        why = reason(log)
        good = row["right"] == "True"
        counts[good, why] += 1
        groups[why].append((i, log))
        if i in found or not good:
            print(
                i,
                "same-time output",
                i in found,
                "good",
                good,
                why,
                "error",
                row["metres"],
                row["radians"],
                "limit",
                row["limit"],
            )
    print(counts)
    for label, items in groups.items():
        print(label, len(items))
        for i, e in items:
            if label == "single":
                data = e["other"]
            elif label == "resection":
                data = max(e["view"], default=[], key=lambda a: a[0])
            elif label == "veto":
                data = e["veto"]
            elif label in ("support", "spread", "ratio"):
                data = e["job"][0][2:]
            else:
                data = {k: v for k, v in e.items() if v and k not in ("other", "view")}
            print(i, data)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
