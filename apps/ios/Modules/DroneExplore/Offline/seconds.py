"""One ledger entry per 50 ms simulated interval, including the launch and landing."""

import csv
import itertools
import json
import math
import sys
from collections import Counter
from pathlib import Path


def classify(t):
    if t["flight"] != "flying":
        return "aircraft", t["flight"]
    if t["reason"] != "explorer":
        return "refused", t["reason"]
    if math.hypot(*t["rate"]) > 0.05:
        return "moving", "travel"
    if t.get("routeIssue"):
        return "hover", "return proof"
    if t["phase"] == "land" or t["landing"]:
        return "hover", "landing"
    if t.get("padWaitReason") or t["pad"]:
        return "hover", "pad"
    if t.get("searchReason"):
        return "hover", t["searchReason"]
    if t["returning"]:
        return "hover", "home"
    if not t["lock"] or not t["cameraLock"]:
        return "hover", "fix"
    if t["turn"]:
        return "hover", "bearing"
    return "hover", "await command"


def report(folder):
    outcome = json.loads((folder / "outcome.json").read_text())
    ticks = list(map(json.loads, (folder / "ticks.jsonl").read_text().splitlines()))
    ledger = Counter()
    refusals = Counter()
    rows = []
    metres = 0.0
    # The first tick is after phone setup. Charge through the last interval.
    for a, b in itertools.pairwise(ticks):
        assert b["i"] == a["i"] + 1 and abs(b["time"] - a["time"] - 0.05) < 1e-6
        group, reason = classify(a)
        ledger[group, reason] += 1
        condition = ""
        if group == "refused":
            # F can record several simultaneous vetoes. Keep the original
            # array and use its first entry only for the exclusive totals.
            condition = (a["causes"] or ["unspecified"])[0]
            refusals[reason, condition] += 1
        rows.append(
            (
                a["i"],
                round(a["time"], 3),
                0.05,
                group,
                reason,
                condition,
                a.get("returnReason"),
                a.get("padWaitReason"),
            )
        )
        if a["flight"] == "flying":
            metres += math.dist(a["truth"], b["truth"])
    assert sum(ledger.values()) == len(ticks) - 1
    print(
        folder,
        "3D/close {:.2f} {:.2f}".format(
            100 * outcome["surface"], 100 * outcome["room"]["close"]
        ),
        f"metres {metres:.2f}",
        "contact",
        outcome["contact"],
        "landed",
        outcome["landed"],
    )
    for group in ["moving", "hover", "refused", "aircraft"]:
        seconds = {k: n / 20 for (g, k), n in sorted(ledger.items()) if g == group}
        print(group, f"{sum(seconds.values()):.2f}", seconds)
    with (folder / "seconds.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "tick",
                "start_s",
                "length_s",
                "group",
                "reason",
                "first_condition",
                "return",
                "pad",
            ]
        )
        writer.writerows(rows)
    for reason in sorted({r for r, _ in refusals}):
        print(
            reason, {k: n / 20 for (r, k), n in sorted(refusals.items()) if r == reason}
        )
    score = None
    for row in (folder / "worker.log").read_text().splitlines():
        if row.startswith("ROOM_SCORE "):
            score = row.split()[2:]
        if row.startswith("ROOM_END "):
            print(row, score)


if __name__ == "__main__":
    for directory in sys.argv[1:]:
        report(Path(directory))
