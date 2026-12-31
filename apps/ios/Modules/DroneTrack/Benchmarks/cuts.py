"""Simulated loss attribution from the short clips. Do not score a full path here."""

import csv
from pathlib import Path
from statistics import mean, median
import sys


def rows(path):
    with path.open() as f:
        return [{k: float(v) for k, v in row.items()} for row in csv.DictReader(f)]


def summarize(folder):
    failed = False
    for site, segments in (
        ("survey", [0, 80, 120, 150, 200, 1700, 1900, 7000, 7150, 7200]),
        ("door", [0, 50, 80, 97, 117, 145, 200]),
    ):
        samples = rows(folder / (site + ".csv"))
        if not samples:
            raise ValueError(site)
        for start, end in zip(segments, segments[1:]):
            if end - start > 200:
                continue
            span = [r for r in samples if start <= r["i"] < end]
            if not span:
                raise ValueError(f"{site} {start} empty")
            attempts = [r for r in span if r["baseline"]]
            fixed = [r for r in span if r["ok"]]
            failures = [int(r["i"]) for r in fixed if not 0 <= r["error"] <= r["bound"] < 1]
            if failures:
                print("OVERRUN", site, failures)
                failed = True
            def total(key):
                return int(sum(r[key] for r in span))
            def avg(key):
                return round(mean(r[key] for r in span), 1)
            print(site, start, len(span), "fixed", total("anchor"),
                  "baseline cm", len(attempts),
                  round(100 * median(r["baseline"] for r in attempts), 1) if attempts else "-",
                  "per frame", *(avg(k) for k in ("tried", "paired", "failed", "parallax",
                  "disagree", "made", "kept", "surviving")),
                  "keys", total("key"), "evicted", total("evicted"),
                  "weak", sum(r["confidence"] <= .5 for r in span),
                  "limit", sum(1 <= r["bound"] < float("inf") for r in span),
                  "frontier", int(sum(r.get("frontier", 0) for r in span)),
                  "revision", total("revised"), "max ms", round(max(r["ms"] for r in span),2))
            print("search", *(total(k) for k in ("control","local","search","compared",
                  "candidates","fresh","place","verified")),
                  "visibility", *(avg(k) for k in ("fixed","light","dy","angle")),
                  "bound m", round(max((r["bound"] for r in fixed),default=0),3))
    return failed


if __name__ == "__main__":
    sys.exit(summarize(Path(sys.argv[1])))
