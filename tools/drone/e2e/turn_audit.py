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

import position_notice
import assumptions
import picture_audit
import rescore


def turn(source, degrees):
    """Keep the recorded launch, then yaw at a fixed point with the source receipt schedule."""
    if len(source) < 140:
        raise ValueError("Need 140 frames from a 10 Hz home recording")
    point = source[40]["body"]["position"]
    _, qy, _, qw = source[40]["body"]["rotation"]
    yaw = -2 * math.atan2(qy, qw)
    for i, original in enumerate(source[:140]):
        frame = dict(original)
        t = .25 + i / 10
        if frame["n"] != i or abs(frame["time"] - t) > 1e-7:
            raise ValueError("Unexpected exposure cadence")
        if i <= 40:
            yield frame
            continue
        angle = yaw + math.radians((i - 40) * degrees)
        pose = rescore.pose(point, angle, 0)
        frame.update(time=t, body=pose, camera=pose)
        for key in ("telemetry", "rawTelemetry"):
            if key in frame:
                frame[key] = frame[key] | dict(
                    attitude=[0, math.atan2(math.sin(angle), math.cos(angle)), 0],
                    velocity=[0, 0, 0],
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
        if len(rows) != 140:
            raise ValueError("Incomplete tracker control")
        submitted = [r for r in rows[41:] if r["submitted"]]
        images = np.fromfile(gray, "u1").reshape(140, *picture_audit.SHAPE)
        measures = list(picture_audit.measure(picture_audit.codec(images)))[41:]
        return dict(positionWarning=position_notice.WARNING, degrees=degrees, legacy=old, initial=rows[40]["lock"], submitted=len(submitted),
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
