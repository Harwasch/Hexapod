"""Offline-only faster rotation test. Never issue a stick command."""

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

import assumptions
import picture_audit
import rescore


def turn(source, degrees):
    """Synthetic vertical lead-in and yaw sweep with the source receipt schedule."""
    if len(source) < 130:
        raise ValueError("Need 130 frames from a 10 Hz home recording")
    for i, original in enumerate(source[:130]):
        frame = dict(original)
        t = .25 + i / 10
        if frame["n"] != i or abs(frame["time"] - t) > 1e-7:
            raise ValueError("Unexpected exposure cadence")
        angle = math.radians(max(0, i - 30) * degrees)
        point = [0, .06 + min(1.19, max(0, (i - 8) * .055)), 0]
        pose = rescore.pose(point, angle, 0)
        frame.update(time=t, body=pose, camera=pose)
        for key in ("telemetry", "rawTelemetry"):
            if key in frame:
                frame[key] = frame[key] | dict(
                    attitude=[0, math.atan2(math.sin(angle), math.cos(angle)), 0],
                    velocity=[0, .55 if 8 < i <= 30 else 0, 0],
                    height=point[1] - .06,
                )
        yield frame


def run(pilot, trace, degrees, old):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        data = folder / "path.jsonl"
        gray = folder / "images.gray"
        options = folder / "options.json"
        options.write_text(json.dumps({"legacy_picture": int(old)}))
        data.write_text("".join(json.dumps(r) + "\n" for r in turn(trace, degrees)))
        env = dict(os.environ, DRONE_READINGS="perfect-readings", SORTIE_SEED="2",
                   SORTIE_WALLS="same", SWIFT_DETERMINISTIC_HASHING="1",
                   SORTIE_CONTROL_RAW=str(gray), SORTIE_INPUTS=json.dumps(assumptions.settings(options)))
        output = subprocess.check_output(
            [pilot, "control", "home", data, "", sys.executable, rescore.HERE / "codec.py"],
            env=env, timeout=100,
        )
        rows = [json.loads(line) for line in output.splitlines()]
        if len(rows) != 130:
            raise ValueError("Incomplete tracker control")
        submitted = [r for r in rows[31:] if r["submitted"]]
        images = np.fromfile(gray, "u1").reshape(130, *picture_audit.SHAPE)
        measures = list(picture_audit.measure(picture_audit.codec(images)))[31:]
        return dict(degrees=degrees, legacy=old, submitted=len(submitted),
                    locks=sum(r["lock"] for r in submitted), optics=picture_audit.summary(measures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pilot", type=Path)
    parser.add_argument("trace", type=Path, help="Original home seed 2 trace.jsonl")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    frames = [json.loads(r) for r in args.trace.read_text().splitlines()]
    for speed in (3, 6, 8.5):
        for legacy in (True, False):
            print(json.dumps(run(args.pilot, frames, speed, legacy)), flush=True)
