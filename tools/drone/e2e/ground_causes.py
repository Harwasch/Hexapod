"""First veto per clean frame. Compare a diagnostic replay with archived decisions."""

import csv
import sys
from collections import Counter
from pathlib import Path

CAUSES = (
    "Clear", "Resolution", "Coverage", "Depth", "Registration", "Reference FOV",
    "Exposure", "Texture", "Residual", "Line", "Boundary", "Input",
)


def read(path):
    with path.open() as f:
        return [r for r in csv.DictReader(f) if r["object"] in {"clean", "rotors"}]


def reason(row):
    if int(row["clear"]):
        return "Clear"
    if int(row["failure"]):
        return CAUSES[int(row["failure"])]
    return "Boundary" if int(row["matched"]) else "Input"


def reconcile(replay, archived):
    """Always preserve the original verdict. Require direct evidence for a discrepancy."""
    if all(replay[k] == archived[k] for k in ("matched", "clear")):
        return replay
    if archived["matched"] == archived["clear"] == "0":
        window = max(0.03, abs(float(archived["error"]))) + 0.006
        near = float(archived["height"]) + 0.032 + window <= 1.5
        limits = {"rms": 8, "worst": 12, "peak": 44 if near else 36,
                  "bias": 9 if near else 5, "broad": 3.2}
        if any(float(archived[k]) > cap for k, cap in limits.items()):
            return dict(archived, failure="8")
    raise ValueError(f"Unresolved discrepancy at {archived['seed']}")


def report(rows, archived):
    keys = ("floor", "height", "seed", "pitch", "object", "reference", "error")
    if len(rows) != 1080 or len(archived) != len(rows):
        raise ValueError("Incomplete diagnostic replay")
    for a, b in zip(rows, archived, strict=True):
        if any(a[k] != b[k] for k in keys):
            raise ValueError(f"Replay diverged at {a['seed']}")
    differences = sum(a["clear"] != b["clear"] for a, b in zip(rows, archived))
    rms = sum(a["rms"] != b["rms"] for a, b in zip(rows, archived))
    rows = [reconcile(a, b) for a, b in zip(rows, archived, strict=True)]
    clean = [r for r in rows if r["object"] == "clean"]
    shadows = [r for r in rows if r["object"] == "rotors"]
    print("# First veto in the original unseen set\n")
    print(f"Of {len(rows)} re-encoded controls, {rms} RMS values and {differences} verdicts differed.")
    print("Use the original verdict and its measured residual for each disagreement.\n")
    print("| Group | N | " + " | ".join(CAUSES) + " |")
    print("| --- |" + " ---: |" * (len(CAUSES) + 1))

    def line(label, inputs):
        counts = Counter(reason(r) for r in inputs)
        print(f"| {label} | {len(inputs)} | " + " | ".join(str(counts[c]) for c in CAUSES) + " |")

    line("Clean", clean)
    for key, suffix in (("height", " m"), ("floor", ""), ("pitch", "°")):
        for value in sorted({r[key] for r in clean}):
            line(value + suffix, [r for r in clean if r[key] == value])
    for view, ref in ((True, "down"), (False, "down"), (False, "approach")):
        label = "Down" if view else "Approach"
        line(f"{label} vs {ref}", [
            r for r in clean if (r["pitch"] == "-85") == view and r["reference"] == ref
        ])
    line("Own shadow", shadows)
    print("""
Each count gives the first veto in the comparison, so rows sum to N.
The replay checks all verdicts and scene identifiers against the archived run.
Coverage is clipping of the live square. Reference FOV includes the margin
for aligning the earlier picture. Registration includes a search beyond
the allowed window or competing matches. Residual includes RMS, peak or
area differences after alignment. Boundary and input are the Swift output
and input checks. Compare the reference rows to see the effect of angle.
These are associations. Neither angle nor a lighting change can be inferred
from a large residual alone.

Ordinary clean repeats have no injected light change or drone shadow. The
last row gives separate drone shadow controls. Untextured regions can already
fail registration before the local texture test runs.""")
    paired = [r for r in shadows if all(x["clear"] == "1" for x in clean if x["seed"] == r["seed"])]
    print(f"\nOf {len(paired)} shadow cases with two clean passes, "
          f"{sum(r['clear'] == '0' for r in paired)} were refused.")


if __name__ == "__main__":
    report(read(Path(sys.argv[1])), read(Path(sys.argv[2])))
