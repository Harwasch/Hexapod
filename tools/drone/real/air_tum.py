"""Public scan-only replay. No tracker or telemetry output is needed for this price."""

import json
import os
import sys
import tempfile
from pathlib import Path

if not sys.flags.isolated:
    raise SystemExit("use -I")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cv2

import air
import air_plan
import compose
import faults
import fetch
import score
import tum


def run(exe, seq, whole):
    rec = tum.Recording(seq, whole, evidence=True)
    surface = faults.solid_set(rec, rec.pose, score.rays(seq, False))
    rec.feed = rec.feed[:0]
    rec.sample = rec.sample[:0]
    for mono in (False, True):
        trace = {"targets": set(), "all_votes": True}
        _, _, free, _ = score.run(exe, rec, True, mono, False, audit=trace)
        initial = set(map(tuple, free[:, :3]))
        rows = air.evaluate(rec, mono, initial, trace, {"original": surface})
        print(json.dumps([seq, whole, mono, rows], allow_nan=False), flush=True)


if __name__ == "__main__":
    cv2.setNumThreads(1)
    assert set(air_plan.CHOOSE).isdisjoint(air_plan.REPORT)
    assert set(air_plan.CHOOSE + air_plan.REPORT) == set(fetch.SIZES)
    sequences = {"choose": air_plan.CHOOSE, "report": air_plan.REPORT}[sys.argv[1]]
    with tempfile.TemporaryDirectory() as tmp:
        compose.CACHE = Path(tmp) / "build"
        saved = os.dup(1)
        try:
            os.dup2(2, 1)
            exe = compose.build(
                compose.resolve("f1ab79924"), compose.resolve("b0046a143")
            )
        finally:
            os.dup2(saved, 1)
            os.close(saved)
        for seq in sequences:
            for whole in (False, True):
                run(exe, seq, whole)
