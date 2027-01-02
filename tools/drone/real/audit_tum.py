"""Offline diagnostic replay of the fixed public TUM set, one split per slot."""

import json
import sys
import tempfile
from pathlib import Path

if not sys.flags.isolated:
    raise SystemExit("use -I")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cv2

import compose
import faults
import fetch
import private_gate
import score
import tum


def run(exe, seq, whole):
    rec = tum.Recording(seq, whole, evidence=True)
    surface, _ = score.cells(rec, False)
    audit = faults.CellAudit(rec, surface)
    for mono in (False, True):
        trace = {"targets": audit.targets}
        out = score.run(exe, rec, True, mono, "helpers", audit=trace)
        result = audit.measure(mono, out, trace)
        # Same map, independent speed-only replay. Don't repeat the cell evidence.
        speed = audit.measure(mono, score.run(exe, rec, True, mono, True), {})
        del speed["scan"]
        result["speed"] = speed
        if not private_gate.numeric(result):
            raise ValueError("unexpected report type")
        print(json.dumps([seq, whole, mono, result], allow_nan=False), flush=True)


if __name__ == "__main__":
    cv2.setNumThreads(1)
    if sys.argv[1] not in ("prefix", "blocks") or not set(sys.argv[2:]) <= set(
        fetch.SIZES
    ):
        raise SystemExit("expected split and optional TUM subsets")
    with tempfile.TemporaryDirectory() as tmp:
        compose.CACHE = Path(tmp) / "build"
        # Leave stdout as JSON lines, including on a cold build.
        import os

        saved = os.dup(1)
        try:
            os.dup2(2, 1)
            exe = compose.build(
                compose.resolve("e24edbfc2"), compose.resolve("b0046a143")
            )
        finally:
            os.dup2(saved, 1)
            os.close(saved)
        for seq in sys.argv[2:] or fetch.SIZES:
            run(exe, seq, sys.argv[1] == "blocks")
