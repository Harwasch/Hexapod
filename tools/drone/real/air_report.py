"""Reduce only complete predeclared halves, with one trial per recording for that bound."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scipy.stats import beta

from air_plan import CANDIDATES, CHOOSE, REPORT


def upper(k, n):
    if not n:
        return None
    return 100.0 if k == n else round(100 * float(beta.ppf(0.95, k + 1, n - k)), 6)


def read(file, seqs):
    lines = [json.loads(line) for line in Path(file).read_text().splitlines()]
    keys = {(seq, whole, mono) for seq, whole, mono, _ in lines}
    if len(lines) != len(keys) or keys != {
        (s, b, m) for s in seqs for b in (True, False) for m in (True, False)
    }:
        raise ValueError("incomplete experiment")
    return lines


def table(lines, mono):
    result = {}
    for name in ["current", "simple"] + [row[0] for row in CANDIDATES]:
        rows = [(seq, b, d[name]) for seq, b, m, d in lines if m == mono]
        recs = {s for s, b, d in rows}
        failed = {s for s, b, d in rows if d["original"]["wrong"]}
        gaps = [
            d["original"]["gap_deg"] for s, b, d in rows if d["original"]["challengers"]
        ]
        row = result[name] = {
            "recordings": len(recs),
            "failed": len(failed),
            "gap": min(gaps, default=None),
            "recording_upper": upper(len(failed), len(recs)),
        }
        for split in (False, True):
            subset = [d for s, b, d in rows if b == split]
            data = row["blocks" if split else "prefix"] = {
                k: sum(d[k] for d in subset) for k in ("free", "lost", "hull")
            }
            data.update(
                {
                    k: sum(d["original"][k] for d in subset)
                    for k in ("wrong", "surfaces", "wrong_surfaces", "hull_wrong")
                }
            )
            data["upper"] = upper(data["wrong"], data["free"])
            data["surface_upper"] = upper(data["wrong_surfaces"], data["surfaces"])
    return result


def choose(rows):
    def rank(name, angle):
        a, b = rows[name]["prefix"], rows[name]["blocks"]
        return a["hull"] + b["hull"], a["free"] + b["free"], angle

    eligible = []
    for name, n, angle in CANDIDATES:
        row = rows[name]
        if row["failed"] or (row["gap"] is not None and row["gap"] < 2):
            continue
        score = rank(name, angle)
        if score[1]:
            eligible.append((score, name))
    return max(eligible, default=(None, "simple"))[1]


if __name__ == "__main__":
    for mono in (False, True):
        rows = table(read(sys.argv[1], CHOOSE), mono)
        chosen = choose(rows)
        print("pictures" if mono else "depth", "selected", chosen)
        print(json.dumps(rows))
        if len(sys.argv) > 2:
            report = table(read(sys.argv[2], REPORT), mono)
            print("report failures", report[chosen]["failed"])
            print(json.dumps(report))
