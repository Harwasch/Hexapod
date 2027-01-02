"""Compare two matched pilot runs, ignoring only the new provenance field."""

import argparse
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import assumptions
import exits
import sensitivity

BEFORE = "9e85b3b3e"


def compare(old, new, *, legacy_picture=False):
    for folder in (old, new):
        if exits.code(folder) != 0:
            raise ValueError(f"Pilot failed {folder}")
    for name in ("ticks.jsonl", "score-poses.json", "score-motion.json"):
        if (old / name).read_bytes() != (new / name).read_bytes():
            raise ValueError(f"Different {name} in {new}")
    outcome = (new / "outcome.json").read_bytes()
    record = json.loads(outcome)["assumptions"]
    expected = {"legacy_picture": 1} if legacy_picture else {}
    if record != {"overrides": expected, "sha256": assumptions.settings()["sha256"]}:
        raise ValueError(f"Unexpected calibration in {new}")
    # Only the added flat flight diagnostics and inventory are absent from
    # the historical pilot. The original contact and landing values remain.
    outcome = re.sub(rb'"air":\{[^{}]*\},', b"", outcome, count=1)
    without, count = re.subn(
        rb'"assumptions":\{"overrides":\{(?:"legacy_picture":1)?\},"sha256":"[a-f0-9]{64}"\},', b"", outcome
    )
    if count != 1 or without != (old / "outcome.json").read_bytes():
        raise ValueError(f"Different outcomes in {new}")


def check(root, seconds):
    # Use the old harness, plant, optics and codec together. Git supplies the
    # same pinned simulator, tracker, guard and explorer as the new pilot.
    root = root.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        archive = work / "sources.tar"
        subprocess.run(
            ["git", "archive", "-o", archive, BEFORE, "tools/drone/e2e",
             "tools/drone/sim/Sources/ScanSim",
             *[f"apps/ios/Modules/{name}/Sources" for name in ("DroneKit", "Capture", "DroneMission")]],
            check=True,
        )
        with tarfile.open(archive) as tar:
            tar.extractall(work, filter="data")
        before = work / "tools/drone/e2e"
        git = subprocess.check_output(["git", "rev-parse", "--absolute-git-dir"], text=True).strip()
        command = """
import batch, json, sys
from pathlib import Path
out = Path(sys.argv[1])
batch.compile_pilot(out, json.loads(sys.argv[2]), None, "own")
for n in (1,4):
    batch.fly(out, f"homes:{n}", int(sys.argv[3]), scan_person="follow", land_person="none",
              ceiling=None if sys.argv[4]=="real" else "map,pose")
"""
        for arm in sensitivity.ARMS:
            out = work / arm
            subprocess.run(
                [sys.executable, "-c", command, out, json.dumps(sensitivity.REFS), str(seconds), arm],
                cwd=work, check=True, env=dict(os.environ, PYTHONPATH=str(before), GIT_DIR=git),
            )
            for name in ("homes-1", "homes-4"):
                compare(out / name, root / "legacy-picture" / arm / name, legacy_picture=True)
                print("Same tick, pose, motion and prior outcome bytes", name, arm, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--seconds", type=int, default=30)
    options = parser.parse_args()
    check(options.out, options.seconds)
